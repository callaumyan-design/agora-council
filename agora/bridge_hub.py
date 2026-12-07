"""Async brokers for (1) Local Laptop Subscription Bridge and (2) Interactive Desktop/Web Clipboard Relay."""

from __future__ import annotations

import asyncio
import secrets
import time
import uuid
from typing import Any, Callable, Dict, List, Optional, Tuple


class BridgeTask:
    """A pending CLI subscription call dispatched to the user's connected local bridge worker."""

    def __init__(
        self,
        task_id: str,
        sub_id: str,
        model: str,
        system_prompt: str,
        user_prompt: str,
        on_chunk: Optional[Callable[[str], Any]] = None,
    ) -> None:
        self.task_id = task_id
        self.sub_id = sub_id
        self.model = model
        self.system_prompt = system_prompt
        self.user_prompt = user_prompt
        self.on_chunk = on_chunk
        self.created_at = time.time()
        self.future: asyncio.Future[Tuple[str, Optional[str]]] = asyncio.get_running_loop().create_future()


class LocalBridgeHub:
    """Coordinates outbound HTTP long-polling from `agora_local_bridge.py` running on the user's laptop."""

    def __init__(self, pairing_token: Optional[str] = None) -> None:
        self.pairing_token = pairing_token or f"agb_{secrets.token_urlsafe(16)}"
        self.workers: Dict[str, Dict[str, Any]] = {}
        self._queue: asyncio.Queue[BridgeTask] = asyncio.Queue()
        self._inflight: Dict[str, BridgeTask] = {}

    def verify_token(self, token: str) -> bool:
        return bool(token) and secrets.compare_digest(token.strip(), self.pairing_token)

    def register_heartbeat(self, worker_id: str, hostname: str, capabilities: Dict[str, Any]) -> None:
        self.workers[worker_id] = {
            "worker_id": worker_id,
            "hostname": hostname,
            "capabilities": capabilities,  # e.g. {"chatgpt_sub": {...}, "claude_sub": {...}, "antigravity_sub": {...}}
            "last_seen": time.time(),
        }

    def get_active_workers(self) -> List[Dict[str, Any]]:
        now = time.time()
        alive = [w for w in self.workers.values() if now - w["last_seen"] <= 35.0]
        return alive

    def has_capability(self, sub_id: str) -> bool:
        for w in self.get_active_workers():
            cap = (w.get("capabilities") or {}).get(sub_id)
            if isinstance(cap, dict) and cap.get("installed"):
                return True
        return False

    async def dispatch_to_bridge(
        self,
        sub_id: str,
        model: str,
        system_prompt: str,
        user_prompt: str,
        on_chunk: Optional[Callable[[str], Any]] = None,
        timeout_sec: float = 160.0,
    ) -> Tuple[str, int, Optional[str]]:
        t0 = time.perf_counter()
        task_id = f"bt_{uuid.uuid4().hex[:10]}"
        task = BridgeTask(
            task_id=task_id,
            sub_id=sub_id,
            model=model,
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            on_chunk=on_chunk,
        )
        self._inflight[task_id] = task
        await self._queue.put(task)
        try:
            content, err = await asyncio.wait_for(task.future, timeout=timeout_sec)
            return (content, int((time.perf_counter() - t0) * 1000), err)
        except asyncio.TimeoutError:
            return ("", int((time.perf_counter() - t0) * 1000), "本机桥接器响应超时，请确认本地终端桥接脚本仍在运行。")
        finally:
            self._inflight.pop(task_id, None)

    async def poll_next_task(self, timeout_sec: float = 20.0) -> Optional[Dict[str, Any]]:
        try:
            task = await asyncio.wait_for(self._queue.get(), timeout=timeout_sec)
            if task.future.done():
                return None
            return {
                "task_id": task.task_id,
                "sub_id": task.sub_id,
                "model": task.model,
                "system_prompt": task.system_prompt,
                "user_prompt": task.user_prompt,
            }
        except asyncio.TimeoutError:
            return None

    async def push_chunk(self, task_id: str, delta: str) -> bool:
        task = self._inflight.get(task_id)
        if not task or not delta:
            return False
        if task.on_chunk:
            res = task.on_chunk(delta)
            if asyncio.iscoroutine(res):
                await res
        return True

    def complete_task(self, task_id: str, content: str, error: Optional[str] = None) -> bool:
        task = self._inflight.get(task_id)
        if not task or task.future.done():
            return False
        task.future.set_result((content, error))
        return True


class ManualRelayBroker:
    """Manages interactive human copy-paste relay steps for ChatGPT/Claude/Antigravity web or desktop apps."""

    def __init__(self) -> None:
        self._pending: Dict[str, asyncio.Future[Tuple[str, bool]]] = {}
        self._metadata: Dict[str, Dict[str, Any]] = {}

    def create_relay(
        self,
        phase_label: str,
        seat_id: str,
        seat_name: str,
        target_app: str,
        combined_prompt: str,
    ) -> Dict[str, Any]:
        relay_id = f"rel_{uuid.uuid4().hex[:10]}"
        fut: asyncio.Future[Tuple[str, bool]] = asyncio.get_running_loop().create_future()
        self._pending[relay_id] = fut
        meta = {
            "relay_id": relay_id,
            "phase_label": phase_label,
            "seat_id": seat_id,
            "seat_name": seat_name,
            "target_app": target_app,
            "prompt": combined_prompt,
            "created_at": time.time(),
        }
        self._metadata[relay_id] = meta
        return meta

    async def wait_for_relay(self, relay_id: str, timeout_sec: float = 900.0) -> Tuple[str, bool]:
        """Wait up to 15 minutes for the user to paste back their subscription AI's reply (or click skip)."""
        fut = self._pending.get(relay_id)
        if not fut:
            return ("", True)
        try:
            return await asyncio.wait_for(fut, timeout=timeout_sec)
        except asyncio.TimeoutError:
            return ("", True)
        finally:
            self._pending.pop(relay_id, None)
            self._metadata.pop(relay_id, None)

    def submit_relay(self, relay_id: str, content: str = "", use_demo_fallback: bool = False) -> bool:
        fut = self._pending.get(relay_id)
        if not fut or fut.done():
            return False
        fut.set_result((content.strip(), use_demo_fallback))
        return True
