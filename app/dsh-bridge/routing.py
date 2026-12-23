"""Keep the companion's original boundary; delegate external work, never execute it."""
from __future__ import annotations

import json
import hmac
import hashlib
import os
from pathlib import Path
import re
import time
import threading
import uuid
from urllib.parse import urlsplit

import httpx

from memory import read_json, write_json

_queue_lock = threading.RLock()
_browser_seen = 0.0
_browser_diagnostics: dict = {}
REPLY_STATES = {"progress", "needs_input", "completed", "failed"}


def watching(task: dict) -> bool:
    return (bool(task.get("reply_token")) and time.time() - task.get("created", 0) < 86400
            and task.get("status") in ("browser_sending", "sent_to_dot", "dot_progress", "dot_needs_input", "delivery_unknown"))


def reply_events(task_dir: Path, after: str = "") -> dict:
    events = []
    with _queue_lock:
        for path in task_dir.glob("*.json"):
            task = read_json(path)
            for event in task.get("events", []):
                if not after or event["cursor"] > after:
                    events.append({key: value for key, value in event.items() if key not in ("fingerprint", "message_id")})
    events.sort(key=lambda event: event["cursor"])
    page = events[:100] if after else events[-100:]
    return {"events": page, "cursor": page[-1]["cursor"] if page else after,
            "hasMore": bool(after and len(events) > len(page))}


def reply_event(task_dir: Path, identifier: str, claim: bool = False) -> dict:
    if not re.fullmatch(r"[a-f0-9]{32}", identifier):
        raise ValueError("Invalid reply event ID")
    with _queue_lock:
        for path in task_dir.glob("*.json"):
            task = read_json(path)
            for event in task.get("events", []):
                if event["id"] != identifier:
                    continue
                if claim:
                    claimed = not event.get("speech_claimed", False)
                    event["speech_claimed"] = True
                    write_json(path, task)
                    return {"claimed": claimed}
                return {key: value for key, value in event.items() if key not in ("fingerprint", "message_id")}
    raise FileNotFoundError("Reply event not found")


def save_event_composition(task_dir: Path, identifier: str, composition: dict):
    with _queue_lock:
        for path in task_dir.glob('*.json'):
            task = read_json(path)
            for event in task.get('events', []):
                if event['id'] == identifier:
                    event['composition'] = composition
                    write_json(path, task)
                    return
    raise FileNotFoundError('Reply event no longer exists')

def settings_path(config_path: Path) -> Path:
    return config_path.with_name("routing.local.json")


def mode_settings(config_path: Path) -> dict:
    try:
        saved = read_json(settings_path(config_path))
        mode = saved.get("mode", "off")
        if mode not in ("off", "force"):
            raise ValueError("Unknown routing mode")
        return {"mode": mode, "valid": True}
    except (OSError, ValueError):
        return {"mode": "off", "valid": False}


def set_mode(mode: str, *, config_path: Path, task_dir: Path) -> dict:
    if mode not in ("off", "force"):
        raise ValueError("Only off and force modes are available")
    with _queue_lock:
        previous = mode_settings(config_path)["mode"]
        cancelled = 0
        inflight = 0
        # Persist off first: if cancelling a corrupt queue fails, sending stays off.
        if mode == "off":
            write_json(settings_path(config_path), {"mode": "off"})
        for path in task_dir.glob("*.json"):
            task = read_json(path)
            if task.get("status") == "queued" and (mode == "off" or previous == "off"):
                task.update(status="cancelled", reply="转发已关闭，未发送的任务已取消。")
                write_json(path, task)
                cancelled += 1
            elif watching(task):
                inflight += 1
        write_json(settings_path(config_path), {"mode": mode})
        return {"mode": mode, "valid": True, "cancelledQueued": cancelled, "inFlight": inflight}


def decide(prompt: str, *, mode: str = "off") -> dict:
    from routing_policy import ManualRoutingPolicy, RoutingRequest, route_request
    result = route_request(RoutingRequest(prompt), ManualRoutingPolicy(mode))
    return {"route": result.route, "reason": result.reason}


def relay_config(path: Path) -> dict:
    config = read_json(path)
    if config.get("mode") == "browser":
        token = str(config.get("browser_token") or "")
        if len(token) < 32:
            raise ValueError("Missing browser bridge token")
        return {"configured": True, "mode": "browser", "token": token,
                "status": "browser_online" if time.time() - _browser_seen < 90 else "browser_offline"}
    url = os.getenv("DOT_BRIDGE_URL") or str(config.get("url") or "")
    if not url:
        return {"configured": False, "status": "not_configured"}
    parsed = urlsplit(url)
    if (parsed.scheme not in ("http", "https") or not parsed.netloc or parsed.username
            or parsed.password or parsed.query or parsed.fragment):
        raise ValueError("Invalid Dot relay URL")
    token_env = str(config.get("token_env") or "DOT_BRIDGE_TOKEN")
    token = os.getenv(token_env, "")
    return {"configured": True, "status": "configured_unverified", "url": url,
            "target": str(config.get("target") or ""), "token": token}


def status(config_path: Path, task_dir: Path) -> dict:
    try:
        config = relay_config(config_path)
        state = config["status"]
    except (OSError, ValueError):
        state = "invalid_config"
    recent = []
    if task_dir.exists():
        for path in sorted(task_dir.glob("*.json"), reverse=True)[:5]:
            try:
                task = read_json(path)
                recent.append({key: task.get(key) for key in ("id", "status", "created", "reason")})
            except (OSError, ValueError):
                continue
    return {"policy": "manual_switch", **mode_settings(config_path), "dot": state, "recentTasks": recent,
            "diagnostics": dict(_browser_diagnostics)}


def browser_action(action: str, data: dict, token: str, *, config_path: Path, task_dir: Path, allow_sending: bool = True) -> dict:
    """Authenticated extension queue. A claimed task is never automatically sent twice."""
    global _browser_seen
    config = relay_config(config_path)
    if config.get("mode") != "browser" or not hmac.compare_digest(token, config["token"]):
        raise PermissionError("Invalid browser bridge token")
    with _queue_lock:
        _browser_seen = time.time()
        version = str(data.get('_client_version', ''))
        if re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
            _browser_diagnostics['version'] = version
        if action == 'pending':
            _browser_diagnostics['workerSeen'] = _browser_seen
        else:
            _browser_diagnostics['pageSeen'] = _browser_seen
            _browser_diagnostics['lastAction'] = action
        if action == 'heartbeat':
            if data.get('stage') in ('ready', 'composer_missing', 'user_draft'):
                _browser_diagnostics['pageState'] = data['stage']
            return {'ok': True}
        if action == "pending":
            pending = False
            watch = False
            for path in task_dir.glob("*.json"):
                task = read_json(path)
                watch = watch or watching(task)
                if task.get("status") != "queued":
                    continue
                if time.time() - task["created"] > 600:
                    task.update(status="expired", reply="待发送任务已过期，没有发送。")
                    write_json(path, task)
                else:
                    pending = allow_sending and mode_settings(config_path)["mode"] == "force"
            return {"pending": pending, "watching": watch}
        if action == "watch":
            tasks = [read_json(path) for path in sorted(task_dir.glob("*.json"), reverse=True)]
            return {"tasks": [{"id": task["id"], "reply_token": task["reply_token"]}
                              for task in tasks if watching(task)][:100]}
        if action == "result":
            identifier = str(data.get("id", ""))
            if not re.fullmatch(r"[0-9]+-[a-f0-9]{8}", identifier):
                raise ValueError("Invalid task ID")
            path = task_dir / (identifier + ".json")
            task = read_json(path)
            nonce = str(data.get("reply_token", ""))
            if not task.get("reply_token") or not hmac.compare_digest(nonce, task["reply_token"]):
                raise ValueError("Reply task correlation mismatch")
            state = data.get("status")
            text = data.get("text")
            message_id = data.get("message_id")
            if (state not in REPLY_STATES or not isinstance(text, str) or not 0 < len(text.strip()) <= 12000
                    or not isinstance(message_id, str) or not 0 < len(message_id) <= 512):
                raise ValueError("Invalid reply envelope")
            text = text.strip()
            fingerprint = hashlib.sha256((state + "\0" + text).encode()).hexdigest()
            events = task.setdefault("events", [])
            if any(event["fingerprint"] == fingerprint or event["message_id"] == message_id for event in events):
                return {"ok": True, "duplicate": True}
            if not watching(task) or len(events) >= 40:
                raise ValueError("Task no longer accepts replies")
            event = {"id": uuid.uuid4().hex, "taskId": identifier, "parentTaskId": task.get("parentTaskId"), "cursor": str(time.time_ns()),
                     "created": time.time(), "status": state, "text": text,
                     "message_id": message_id, "fingerprint": fingerprint, "speech_claimed": False}
            events.append(event)
            task.update(status="dot_" + state, reply=text)
            write_json(path, task)
            return {"ok": True, "eventId": event["id"]}
        if action == "claim":
            if not allow_sending or mode_settings(config_path)["mode"] != "force":
                return {"task": None}
            for path in sorted(task_dir.glob("*.json")):
                task = read_json(path)
                if task.get("status") == "browser_sending":
                    if time.time() - task.get("claimed_at", 0) < 90:
                        return {"task": None}
                    task.update(status="delivery_unknown", reply="浏览器桥接中断，送达状态未知；未自动重发。")
                    write_json(path, task)
                if task.get("status") != "queued":
                    continue
                # Old requests must not unexpectedly execute hours after being spoken.
                if time.time() - task["created"] > 600:
                    task.update(status="expired", reply="待发送任务已过期，没有发送。")
                    write_json(path, task)
                    continue
                task.update(status="browser_sending", claimed_at=time.time())
                write_json(path, task)
                return {"task": {"id": task["id"], "message": task["prompt"], "reply_token": task.get("reply_token", "")}}
            return {"task": None}
        if action == "ack":
            identifier = str(data.get("id", ""))
            if not re.fullmatch(r"[0-9]+-[0-9a-f]{8}", identifier):
                raise ValueError("Invalid task ID")
            path = task_dir / (identifier + ".json")
            task = read_json(path)
            if str(task.get("status", "")).startswith("dot_"):
                return {"ok": True, "status": task["status"]}
            if task.get("status") not in ("browser_sending", "sent_to_dot", "delivery_unknown", "browser_blocked"):
                raise ValueError("Task is not claimed")
            state = data.get("status")
            if state not in ("sent_to_dot", "delivery_unknown", "browser_blocked"):
                raise ValueError("Invalid browser acknowledgement")
            # Never downgrade a confirmed send due to an acknowledgement retry.
            if task["status"] != "sent_to_dot":
                task.update(status=state, reply={
                    "sent_to_dot": "浏览器已确认文字出现在 Dot 对话中；不代表任务完成，结果请在 Dot 查看。",
                    "browser_blocked": "浏览器未发送：页面或输入框不可用，请检查 Dot 页面。",
                    "delivery_unknown": "浏览器无法确认是否发送，没有自动重发。"}[state])
                write_json(path, task)
            return {"ok": True, "status": task["status"]}
        raise ValueError("Unknown browser action")


def delegate(prompt: str, reason: str, *, config_path: Path, task_dir: Path, parent_id: str | None = None) -> dict:
    with _queue_lock:
        if mode_settings(config_path)["mode"] != "force":
            raise PermissionError("Dot forwarding is off")
        return _delegate(prompt, reason, config_path=config_path, task_dir=task_dir, parent_id=parent_id)


def _delegate(prompt: str, reason: str, *, config_path: Path, task_dir: Path, parent_id: str | None = None) -> dict:
    identifier = str(time.time_ns()) + "-" + uuid.uuid4().hex[:8]
    task = {"id": identifier, "created": time.time(), "route": "dot", "reason": reason,
            "prompt": prompt, "status": "created"}
    if parent_id:
        task["parentTaskId"] = parent_id
    path = task_dir / (identifier + ".json")
    write_json(path, task)  # Never send unless the attempt can be durably tracked.
    try:
        config = relay_config(config_path)
        if config.get("mode") == "browser":
            task["reply_token"] = uuid.uuid4().hex
            task["status"] = "queued"
            task["reply"] = "这项请求已进入 Dot 文字桥接队列，尚未确认发送。浏览器桥接开启后会尝试发送，结果请在 Dot 中查看。"
            write_json(path, task)
            return task
        elif not config["configured"]:
            task["status"] = "not_configured"
            task["reply"] = "你明确要求转交 Dot，但转交通道尚未配置，本次没有发送，也没有执行。"
        else:
            headers = {"Content-Type": "application/json", "Idempotency-Key": identifier}
            if config["token"]:
                headers["Authorization"] = "Bearer " + config["token"]
            task["status"] = "sending"
            write_json(path, task)
            with httpx.Client(timeout=30, trust_env=False, follow_redirects=False) as client:
                response = client.post(config["url"], headers=headers, json={
                    "request_id": identifier, "target": config["target"], "message": prompt,
                    "source": "ai-girlfriend-v2", "reason": reason})
                response.raise_for_status()
                result = response.json()
            if (not isinstance(result, dict) or result.get("request_id") != identifier
                    or result.get("status") not in ("accepted", "completed", "failed")):
                raise ValueError("Relay acknowledgement mismatch")
            task["status"] = result["status"]
            if task["status"] == "completed":
                reply = result.get("reply")
                if not isinstance(reply, str) or not reply.strip():
                    raise ValueError("Missing completed response")
                task["reply"] = "Dot 返回：" + reply[:4000]
            elif task["status"] == "accepted":
                task["reply"] = "Dot 通道已确认受理这项任务，但尚未返回完成结果。"
            else:
                task["reply"] = "Dot 通道报告任务失败，未确认完成。请查看任务状态后重试。"
    except httpx.TimeoutException:
        task["status"] = "delivery_unknown"
        task["reply"] = "转交 Dot 时等待超时，是否送达尚未确认。我没有自动重试，以免重复执行。"
    except httpx.HTTPStatusError:
        task["status"] = "relay_error"
        task["reply"] = "Dot 通道返回了错误，未确认任务受理或完成。"
    except (httpx.HTTPError, OSError, ValueError):
        task["status"] = "unconfirmed"
        task["reply"] = "Dot 通道配置、连接或回执异常，未确认任务送达或完成。"
    write_json(path, task)
    return task
