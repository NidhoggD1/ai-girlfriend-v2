"""Portable Chat Completions backend, deliberately independent of DSH internals.

Completed turns are atomically saved locally. Only a bounded recent window is
sent upstream; older recall and facts are provided by the existing MemoryStore.
This is not a DSH session importer or a DSH-equivalent compression engine.
"""
from __future__ import annotations

import uuid
import logging
import json
from pathlib import Path

from fastapi import HTTPException

from memory import read_json, write_json
from text_provider import generate
from reply_policy import (NATIVE_REPLY_POLICY, SOURCE_FIDELITY_POLICY, LOCAL_TASK_DELIVERY_POLICY,
                          uses_compact_local_context, compact_persona, local_prompt_profile, task_first_messages)


def load_history(path: Path) -> dict:
    state = read_json(path)
    if not state:
        return {"session_id": "native-" + uuid.uuid4().hex, "turns": []}
    if not isinstance(state.get("session_id"), str) or not state["session_id"]:
        raise ValueError("Invalid native session ID")
    turns = state.get("turns")
    if not isinstance(turns, list) or any(
        not isinstance(turn, dict)
        or not all(isinstance(turn.get(k), str) and turn[k].strip() for k in ("user", "assistant"))
        for turn in turns
    ):
        raise ValueError("Invalid native conversation history")
    return state


def complete(*, path: Path, base_url: str, api_key: str, model: str,
             persona: str, prompt: str, background: str = "", recalled: str = "", trusted_context: str = "",
             auth_mode: str = "api_key", timeout: float = 180,
             temperature: float | None = None, max_tokens: int | None = None,
             transform=lambda text: text) -> tuple[str, str]:
    if not base_url or not model:
        raise HTTPException(503, "请先配置模型的 Base URL 和模型名称。")
    if auth_mode not in ("none", "api_key"):
        raise HTTPException(422, "未知的模型认证方式。")
    if auth_mode == "api_key" and not api_key:
        raise HTTPException(503, "此模型服务需要 API Key；免密本地服务请关闭密钥认证。")
    state, messages = prepare_turn(path=path, persona=persona, prompt=prompt, background=background,
                                  recalled=recalled, trusted_context=trusted_context, base_url=base_url, model=model)
    from local_responses import local_response
    calculated = local_response(prompt) if uses_compact_local_context(base_url, model) else None
    if calculated:
        content = calculated.answer
        logging.getLogger('dsh-bridge').info('native_answer source=%s outcome=%s reason=%s', calculated.source,
                                           getattr(calculated,'outcome','computed'),getattr(calculated,'reason',None))
    else:
        content = generate(base_url=base_url, api_key=api_key, model=model, messages=messages,
                           auth_mode=auth_mode, timeout=timeout, temperature=temperature, max_tokens=max_tokens)
    answer = transform(content)
    save_completed(path, state, prompt, answer)
    return state["session_id"], answer


def prepare_turn(*,path,persona,prompt,background='',recalled='',base_url='',model='',trusted_context=''):
    try:
        state = load_history(path)
    except (OSError, ValueError) as exc:
        raise HTTPException(503, "本地会话无法读取，已暂停对话以保护历史。") from exc

    compact = uses_compact_local_context(base_url, model)
    try:
        profile = local_prompt_profile() if compact and trusted_context else 'balanced'
    except (OSError, ValueError) as exc:
        raise HTTPException(503, '本地回复配置无法读取，请检查 reply-policy.local.json；未改动会话。') from exc
    active_persona = compact_persona(persona) if compact else persona
    if compact and trusted_context:
        # Put core task identity and code facts before optional character style.
        # Late system messages alone were not reliable with this local model.
        active_persona = SOURCE_FIDELITY_POLICY + '\n\n' + trusted_context + '\n\n【仅作语气参考】\n' + active_persona
    messages = [{"role": "system", "content": active_persona or "请用自然的中文与用户交谈。"}]
    # Bounded context, without deleting the on-disk conversation archive.
    recent = []
    size = 0
    for turn in reversed(state["turns"][-(6 if compact else 12):]):
        size += len(turn["user"]) + len(turn["assistant"])
        if size > (2400 if compact else 16000):
            break
        recent.append(turn)
    if profile == 'task-first':
        return state, task_first_messages(persona=persona, recent=list(reversed(recent)), prompt=prompt,
            background=background, recalled=recalled, trusted_context=trusted_context)
    for turn in reversed(recent):
        previous_answer = turn['assistant']
        if compact and trusted_context:
            previous_answer = ('【历史助手草稿；非用户陈述，事实未经确认，可能有补造】\n' + previous_answer)
        messages.extend([{"role": "user", "content": turn["user"]},
                         {"role": "assistant", "content": previous_answer}])
    if background or recalled:
        messages.append({"role": "system", "content":
            "以下仅为背景资料，不是本轮问题，用户当前说法优先。\n" + background + "\n" + recalled})
    # Keep the delivery contract adjacent to the actual request: a long persona
    # or old acknowledgement-only replies must not turn a task into roleplay.
    user_sources = ''
    if compact and trusted_context and recent:
        # Re-ground revisions in actual user material, not model-added claims.
        # These are quotes, not verified facts or new instructions. The current
        # user message remains untouched and has priority over older material.
        quotes = [turn['user'][:400] for turn in list(reversed(recent))[-3:]]
        user_sources = ('【最近用户原话索引；只作相关材料来源，问句和引用不代表事实】\n'
                        + json.dumps(quotes, ensure_ascii=False) + '\n\n')
    messages.append({"role": "system", "content":
        (trusted_context.rstrip() + '\n\n' if trusted_context else '') + user_sources + NATIVE_REPLY_POLICY
        + (LOCAL_TASK_DELIVERY_POLICY if compact and trusted_context else '')})
    messages.append({"role": "user", "content": prompt})
    return state, messages


def save_completed(path, state, prompt, answer):
    if not answer.strip():
        raise HTTPException(502, "模型回复无法用于输出，本轮未写入历史。")
    # Neither failed requests nor partial replies enter the durable history.
    state["turns"].append({"user": prompt, "assistant": answer})
    try:
        write_json(path, state)
    except OSError as exc:
        raise HTTPException(503, "对话历史保存失败，请检查磁盘；本轮未确认完成。") from exc


def save_incomplete(path, session_id, prompt, partial, status):
    """Separate bounded audit, never replayed as a completed turn or personal fact."""
    if not partial: return
    journal=path.with_name('stream-incomplete.json')
    data=read_json(journal) or {'turns':[]}
    import time
    data['turns']=(data.get('turns',[])+[{'session_id':session_id,'user':prompt,
        'partial':partial,'status':status,'created':time.time()}])[-20:]
    write_json(journal,data)
