"""
通知调度器：去重、冷却、通道选择。将展示请求投递到 GUI dispatcher。
后台线程不入队以外操作；展示由 GUI 线程执行。
"""
from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from typing import Callable, Optional

from ..utils.time_utils import local_date_today

log = logging.getLogger(__name__)

MIN_INTERVAL_S = 60
NOTIFY_RETRY_S = 5.0
_DISPATCH_LEASE_S = 5.0
_MAX_PROMPT_KEYS = 128


@dataclass
class _PendingPrompt:
    key: tuple[str, int, int]
    extra: dict
    dispatch_deadline: float | None


class NotificationManager:
    """去重 + 冷却。展示请求投递到 dispatcher，GUI 线程执行后回调 on_notify_complete。"""

    _instance: Optional["NotificationManager"] = None

    def __init__(
        self,
        dispatcher,  # GuiDispatcher
        show_toast_fallback: Optional[Callable[[dict], None]] = None,
        min_interval_s: int = MIN_INTERVAL_S,
        mark_notified: Optional[Callable[[], None]] = None,
    ):
        self._dispatcher = dispatcher
        self._show_toast = show_toast_fallback
        self._min_interval_s = max(1, int(min_interval_s))
        self._last_show_time: float = 0.0
        # prompt_key = (local_date, rest_cycle, work_bucket)
        self._shown_prompt_keys: set[tuple] = set()
        self._pending_prompt: _PendingPrompt | None = None
        self._retry_after = 0.0
        self._mark_notified = mark_notified
        self._pending_lock = threading.Lock()

    @classmethod
    def get_instance(
        cls,
        dispatcher=None,
        show_toast_fallback: Optional[Callable[[dict], None]] = None,
        min_interval_s: int = MIN_INTERVAL_S,
        mark_notified: Optional[Callable[[], None]] = None,
    ) -> "NotificationManager":
        if cls._instance is None:
            if dispatcher is None:
                raise ValueError("NotificationManager.get_instance() requires dispatcher on first call")
            cls._instance = cls(
                dispatcher=dispatcher,
                show_toast_fallback=show_toast_fallback,
                min_interval_s=min_interval_s,
                mark_notified=mark_notified,
            )
        return cls._instance

    @classmethod
    def reset_instance(cls) -> None:
        cls._instance = None

    def on_snapshot(self, snapshot_extra: dict) -> None:
        rest = snapshot_extra.get("rest") or {}
        if not rest.get("should_prompt"):
            return

        work_s = int(rest.get("work_s") or 0)
        threshold_s = max(1, int(rest.get("threshold_s") or 60))
        work_bucket = work_s // threshold_s
        # 休息轮次：连续用眼每被清零一次就 +1。带上它后，计时重置后重新爬过同一个 bucket
        # 不会再被当成重复吞掉（修复"通知第一次弹、后面不弹"）。
        cycle = int(rest.get("cycle") or 0)
        local_date = local_date_today()
        prompt_key = (local_date, cycle, work_bucket)
        now = time.monotonic()

        with self._pending_lock:
            pending = self._pending_prompt
            if pending is not None and pending.dispatch_deadline is not None and now >= pending.dispatch_deadline:
                self._pending_prompt = None
            if self._pending_prompt is not None or now < self._retry_after:
                return
            if prompt_key in self._shown_prompt_keys:
                return
            # 系统启动不足冷却时长时，仍允许第一次显示。
            if self._last_show_time > 0.0 and now - self._last_show_time < self._min_interval_s:
                return
            # 重试可能是同一轮、同一个 key。每次复制 payload，迟到回调只能处理自己那一次投递。
            extra = dict(snapshot_extra)
            self._pending_prompt = _PendingPrompt(prompt_key, extra, now + _DISPATCH_LEASE_S)

        try:
            self._dispatcher.post_notify_show(extra, prompt_key)
        except Exception:
            self.on_notify_complete(prompt_key, None, extra, retry_delay_s=NOTIFY_RETRY_S)
            log.exception("rest notification dispatch failed prompt_key=%s", prompt_key)

    @staticmethod
    def is_current_prompt(
        prompt_key: tuple[str, int, int],
        current_extra: dict,
        *,
        allow_unknown_foreground: bool = False,
    ) -> bool:
        rest = current_extra.get("rest") or {}
        eligible = rest.get("should_prompt") or (
            allow_unknown_foreground and rest.get("blocked_reason") == "unknown_foreground"
        )
        return (
            bool(eligible)
            and int(rest.get("cycle") or 0) == prompt_key[1]
            and local_date_today() == prompt_key[0]
        )

    def begin_notify(self, prompt_key: tuple[str, int, int], extra: dict) -> bool:
        """认领当前投递。显示后由关闭、自动隐藏或取消来释放该提醒。"""
        with self._pending_lock:
            pending = self._pending_prompt
            if pending is None or pending.key != prompt_key or pending.extra is not extra:
                return False
            if pending.dispatch_deadline is None:
                return False
            if time.monotonic() >= pending.dispatch_deadline:
                self._pending_prompt = None
                return False
            pending.dispatch_deadline = None
            return True

    def on_notify_complete(
        self,
        prompt_key: tuple[str, int, int],
        result: Optional[bool],
        extra: dict,
        *,
        mark_notified: bool = True,
        retry_delay_s: float = 0.0,
    ) -> None:
        with self._pending_lock:
            pending = self._pending_prompt
            if pending is None or pending.key != prompt_key or pending.extra is not extra:
                return
            try:
                if result is False:
                    retry_delay_s = NOTIFY_RETRY_S
                    if self._show_toast is not None:
                        self._show_toast(extra)
                        result = True
                if result is not True:
                    return
                # Controller 已处理 snooze/dismiss 时，由连续用眼时长决定下次提醒。
                if mark_notified:
                    if callable(self._mark_notified):
                        self._mark_notified()
                    self._shown_prompt_keys.add(prompt_key)
                    self._prune_shown_keys()
                self._last_show_time = time.monotonic()
            except Exception:
                retry_delay_s = NOTIFY_RETRY_S
                log.exception("rest notification completion failed prompt_key=%s", prompt_key)
            finally:
                self._pending_prompt = None
                self._retry_after = time.monotonic() + retry_delay_s if retry_delay_s > 0 else 0.0

    def _prune_shown_keys(self) -> None:
        if len(self._shown_prompt_keys) <= _MAX_PROMPT_KEYS:
            return
        today = local_date_today()
        keep = {k for k in self._shown_prompt_keys if k[0] >= today}
        if len(keep) < len(self._shown_prompt_keys):
            self._shown_prompt_keys = keep
        if len(self._shown_prompt_keys) > _MAX_PROMPT_KEYS:
            self._shown_prompt_keys = set(list(self._shown_prompt_keys)[-_MAX_PROMPT_KEYS:])

    def reset_runtime_state(self) -> None:
        """通知功能关闭时释放待处理请求并清除本进程的通知冷却。"""
        with self._pending_lock:
            self._pending_prompt = None
            self._retry_after = 0.0
            self._last_show_time = 0.0
            self._shown_prompt_keys.clear()
        log.debug("NotificationManager runtime state reset")
