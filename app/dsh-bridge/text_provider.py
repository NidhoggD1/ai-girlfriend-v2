"""Upstream text protocol boundary; independent of memory and speech services."""
from __future__ import annotations

import httpx
import json
from dataclasses import dataclass
from fastapi import HTTPException
from urllib.parse import urlsplit


def prepare_request(*, base_url: str, api_key: str, model: str, messages: list[dict],
             auth_mode: str = "api_key", timeout: float = 180,
             temperature: float | None = None, max_tokens: int | None = None,
             protocol: str = "chat-completions") -> tuple[dict, dict]:
    if protocol != "chat-completions":
        raise HTTPException(422, "当前仅支持 DeepSeek/OpenAI Chat Completions 文字协议。")
    if not base_url or not model:
        raise HTTPException(503, "请先配置模型的 Base URL 和模型名称。")
    if auth_mode not in ("none", "api_key"):
        raise HTTPException(422, "未知的模型认证方式。")
    if auth_mode == "api_key" and not api_key:
        raise HTTPException(503, "此模型服务需要 API Key；免密本地服务请关闭密钥认证。")
    body = {"model": model, "messages": messages, "stream": False}
    if urlsplit(base_url).hostname == "api.deepseek.com":
        # Spoken replies need answer tokens, not a hidden reasoning budget.
        # Do not send vendor-specific fields to arbitrary compatible services.
        body["thinking"] = {"type": "disabled"}
    elif (urlsplit(base_url).hostname in ("127.0.0.1", "localhost", "::1")
          and urlsplit(base_url).port == 11434 and model.lower().startswith("qwen3.5:")):
        # Known local Ollama endpoint only. Keep the spoken assistant responsive,
        # and don't spend the classifier's small token budget on hidden reasoning.
        body["reasoning_effort"] = "none"
        # The installed model defaults to temperature=1 and presence_penalty=1.5,
        # which is unnecessarily varied for direct instruction following. Scope
        # these defaults to this known local endpoint/model; explicit temperature
        # still wins, and API providers retain their own sampling defaults.
        body["temperature"] = 0.3 if temperature is None else temperature
        body["presence_penalty"] = 0.0
        body["top_p"] = 0.9
    if temperature is not None:
        body["temperature"] = temperature
    if max_tokens is not None:
        body["max_tokens"] = max_tokens
    headers = {"Content-Type": "application/json"}
    if auth_mode == "api_key":
        headers["Authorization"] = "Bearer " + api_key
    return body, headers


def generate(*, base_url: str, api_key: str, model: str, messages: list[dict],
             auth_mode: str = "api_key", timeout: float = 180,
             temperature: float | None = None, max_tokens: int | None = None,
             protocol: str = "chat-completions") -> str:
    body, headers = prepare_request(base_url=base_url, api_key=api_key, model=model,
        messages=messages, auth_mode=auth_mode, temperature=temperature, max_tokens=max_tokens, protocol=protocol)
    try:
        # No implicit system proxy for local model traffic; do not retry paid requests.
        with httpx.Client(timeout=timeout, trust_env=False) as client:
            response = client.post(base_url.rstrip("/") + "/chat/completions", headers=headers, json=body)
            response.raise_for_status()
            content = response.json()["choices"][0]["message"]["content"]
            if not isinstance(content, str) or not content.strip():
                raise ValueError("Empty completion")
            return content.strip()
    except httpx.HTTPStatusError as exc:
        raise HTTPException(502, f"模型服务返回 HTTP {exc.response.status_code}，请检查地址、模型及认证配置。") from exc
    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError) as exc:
        raise HTTPException(502, "模型服务不可达或响应格式无效，本轮未写入历史。") from exc


@dataclass(frozen=True)
class StreamEnd:
    reason: str


async def generate_stream(**options):
    """Real upstream SSE, backpressured by the consumer; cancellation closes HTTP."""
    body, headers = prepare_request(**options)
    body['stream'] = True
    import anyio
    client = httpx.AsyncClient(timeout=options.get('timeout',180),trust_env=False)
    try:
        async with client.stream('POST', options['base_url'].rstrip('/')+'/chat/completions',
                                 headers=headers,json=body) as response:
            response.raise_for_status()
            data=[]; finish=None; chars=0
            async for line in response.aiter_lines():
                if line.startswith(':'): continue
                if line.startswith('data:'):
                    data.append(line[5:].lstrip())
                    if sum(map(len,data))>1048576: raise ValueError('Oversized SSE frame')
                    continue
                if line or not data: continue
                event='\n'.join(data);data=[]
                if event=='[DONE]':
                    if not finish or not chars: raise ValueError('Incomplete stream')
                    yield StreamEnd(finish)
                    return
                payload=json.loads(event)
                if payload.get('error'): raise ValueError('Upstream error')
                choices=payload.get('choices',[])
                if not choices: continue  # usage-only frame
                choice=choices[0];delta=choice.get('delta') or {}
                if delta.get('tool_calls'): raise ValueError('Tools unsupported in native chat')
                text=delta.get('content') or delta.get('refusal') or ''
                if not isinstance(text,str): raise ValueError('Invalid content delta')
                if finish and text: raise ValueError('Content after finish')
                if text:
                    chars+=len(text)
                    if chars>64000: raise ValueError('Oversized reply')
                    yield text
                if choice.get('finish_reason'):
                    finish=choice['finish_reason']
            raise ValueError('Stream ended without completion marker')
    except httpx.HTTPStatusError as exc:
        raise HTTPException(502,f'模型服务返回 HTTP {exc.response.status_code}，本轮未确认完成。') from exc
    except (httpx.HTTPError,ValueError,KeyError,IndexError,TypeError) as exc:
        raise HTTPException(502,'模型流中断或格式无效，本轮未确认完成。') from exc
    finally:
        with anyio.CancelScope(shield=True):
            await client.aclose()
