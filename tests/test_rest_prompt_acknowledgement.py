from __future__ import annotations

import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from eye_care.controller.app_controller import AppController, ControllerState
from eye_care.notify.notification_manager import NOTIFY_RETRY_S, NotificationManager
from eye_care.qt_quick.notify_overlay import QmlNotifyOverlay
from eye_care.utils.time_utils import local_date_today


def _controller(
    *, reminder_minutes: int = 20, work_s: int | None = None, due: bool = True
) -> AppController:
    """Build the smallest controller state needed to exercise reminder decisions."""
    controller = AppController.__new__(AppController)
    controller._lock = threading.RLock()
    controller.cfg = SimpleNamespace(reminder_work_minutes=reminder_minutes)
    controller.state = ControllerState()
    controller._app_paths = {}
    controller._debug_notify = False
    controller._last_idle_s = 0
    controller._last_fg_short = "editor.exe"
    controller._cont_work_s = reminder_minutes * 60 if work_s is None else work_s
    controller._rest_ack_work_s = 0
    controller._rest_cycle = 0
    controller._rest_due = due
    controller._rest_notified = False
    controller._rest_snooze_until = 0.0
    controller._rest_next_prompt_work_s = 0
    controller._rest_prompt_acknowledged = False
    controller._is_resting = False
    controller._rest_block_reason_last = ""

    controller._ensure_app_paths_loaded = lambda timeout=2.0: None
    controller.is_blacklisted = lambda _app: False
    controller.get_rest_start_guard_status = lambda: {
        "start_enabled": True,
        "start_unlock_in_ms": 0,
        "start_block_reason": "",
    }
    controller._emit_event = lambda **_kwargs: None
    controller._compensate_auto_idle_on_exit_rest = lambda: None
    return controller


def _rest_state(controller: AppController) -> dict:
    return controller._get_runtime_extra()["rest"]


class RestPromptAcknowledgementTests(unittest.TestCase):
    def test_first_prompt_is_not_blocked_soon_after_system_boot(self) -> None:
        controller = _controller()
        posted: list[tuple[dict, tuple]] = []
        manager = NotificationManager(
            dispatcher=SimpleNamespace(
                post_notify_show=lambda extra, key: posted.append((extra, key))
            ),
            min_interval_s=60,
        )

        with patch("eye_care.notify.notification_manager.time.monotonic", return_value=1.0):
            manager.on_snapshot(controller._get_runtime_extra())

        self.assertEqual(len(posted), 1)

    def test_dispatcher_receives_the_next_prompt_only_after_a_full_interval(self) -> None:
        controller = _controller()
        posted: list[tuple[dict, tuple]] = []
        dispatcher = SimpleNamespace(
            post_notify_show=lambda extra, key: posted.append((extra, key))
        )
        manager = NotificationManager(dispatcher=dispatcher, min_interval_s=1)

        first_extra = controller._get_runtime_extra()
        manager.on_snapshot(first_extra)
        self.assertEqual(len(posted), 1)

        dispatched_extra, first_key = posted[0]
        controller.dismiss_rest_prompt()
        manager.on_notify_complete(
            first_key, True, dispatched_extra, mark_notified=False
        )

        controller._cont_work_s += 60
        manager.on_snapshot(controller._get_runtime_extra())
        self.assertEqual(len(posted), 1)

        controller._cont_work_s = controller._rest_next_prompt_work_s
        manager._last_show_time = 0.0
        manager.on_snapshot(controller._get_runtime_extra())
        self.assertEqual(len(posted), 2)

    def test_notification_timeout_is_treated_as_dismiss(self) -> None:
        overlay = QmlNotifyOverlay.__new__(QmlNotifyOverlay)
        actions: list[str] = []
        overlay._log = SimpleNamespace(info=lambda *_args: None)
        overlay._handle_action = actions.append

        overlay._on_auto_hide()

        self.assertEqual(actions, ["dismiss"])

    def test_dispatch_exception_retries_after_backoff(self) -> None:
        posted: list[tuple[dict, tuple]] = []

        def dispatch(extra, prompt_key):
            posted.append((extra, prompt_key))
            if len(posted) == 1:
                raise RuntimeError("dispatch failed")

        manager = NotificationManager(dispatcher=SimpleNamespace(post_notify_show=dispatch))
        snapshot = _controller()._get_runtime_extra()
        with patch("eye_care.notify.notification_manager.time.monotonic", return_value=100.0) as now:
            with self.assertLogs("eye_care.notify.notification_manager", level="ERROR"):
                manager.on_snapshot(snapshot)
            now.return_value += NOTIFY_RETRY_S - 1
            manager.on_snapshot(snapshot)
            self.assertEqual(len(posted), 1)
            now.return_value += 1
            manager.on_snapshot(snapshot)

            self.assertEqual(len(posted), 2)
            extra, prompt_key = posted[1]
            self.assertTrue(manager.begin_notify(prompt_key, extra))

    def test_late_delivery_does_not_claim_or_cancel_a_retried_prompt(self) -> None:
        posted: list[tuple[dict, tuple]] = []
        manager = NotificationManager(
            dispatcher=SimpleNamespace(post_notify_show=lambda extra, key: posted.append((extra, key)))
        )
        snapshot = _controller()._get_runtime_extra()
        with patch("eye_care.notify.notification_manager.time.monotonic", return_value=100.0) as now:
            manager.on_snapshot(snapshot)
            now.return_value += 10
            manager.on_snapshot(snapshot)
            self.assertEqual(len(posted), 2)
            old_extra, key = posted[0]
            new_extra, new_key = posted[1]
            self.assertEqual(new_key, key)
            self.assertFalse(manager.begin_notify(key, old_extra))
            manager.on_notify_complete(key, None, old_extra)
            self.assertTrue(manager.begin_notify(key, new_extra))

    def test_presented_prompt_remains_single_until_dismiss_or_cancel(self) -> None:
        posted: list[tuple[dict, tuple]] = []
        manager = NotificationManager(
            dispatcher=SimpleNamespace(post_notify_show=lambda extra, key: posted.append((extra, key)))
        )
        snapshot = _controller()._get_runtime_extra()
        with patch("eye_care.notify.notification_manager.time.monotonic", return_value=100.0) as now:
            manager.on_snapshot(snapshot)
            extra, key = posted[0]
            self.assertTrue(manager.begin_notify(key, extra))
            now.return_value += 60
            manager.on_snapshot(snapshot)
            self.assertEqual(len(posted), 1)
            manager.on_notify_complete(key, None, extra)
            manager.on_snapshot(snapshot)
            self.assertEqual(len(posted), 2)

    def test_failed_presentation_retries_without_consuming_rest(self) -> None:
        controller = _controller()
        posted: list[tuple[dict, tuple]] = []
        manager = NotificationManager(
            dispatcher=SimpleNamespace(post_notify_show=lambda extra, key: posted.append((extra, key))),
            mark_notified=controller.mark_rest_notified,
        )
        with patch("eye_care.notify.notification_manager.time.monotonic", return_value=100.0) as now:
            manager.on_snapshot(controller._get_runtime_extra())
            extra, key = posted[0]
            self.assertTrue(manager.begin_notify(key, extra))
            manager.on_notify_complete(key, None, extra, retry_delay_s=NOTIFY_RETRY_S)
            self.assertTrue(_rest_state(controller)["should_prompt"])
            manager.on_snapshot(controller._get_runtime_extra())
            self.assertEqual(len(posted), 1)
            now.return_value += NOTIFY_RETRY_S
            manager.on_snapshot(controller._get_runtime_extra())
            self.assertEqual(len(posted), 2)

    def test_current_prompt_requires_the_same_eligible_rest_cycle(self) -> None:
        controller = _controller()
        posted: list[tuple[dict, tuple]] = []
        manager = NotificationManager(
            dispatcher=SimpleNamespace(post_notify_show=lambda extra, key: posted.append((extra, key)))
        )
        manager.on_snapshot(controller._get_runtime_extra())
        _, key = posted[0]
        self.assertTrue(manager.is_current_prompt(key, controller._get_runtime_extra()))

        controller.state.session_interactive = False
        self.assertFalse(manager.is_current_prompt(key, controller._get_runtime_extra()))
        controller.state.session_interactive = True
        controller.state.is_dnd = True
        self.assertFalse(manager.is_current_prompt(key, controller._get_runtime_extra()))
        controller.state.is_dnd = False

        controller.rest_complete()
        controller._cont_work_s = controller.cfg.reminder_work_minutes * 60
        self.assertTrue(_rest_state(controller)["should_prompt"])
        self.assertFalse(manager.is_current_prompt(key, controller._get_runtime_extra()))

    def test_presented_countdown_allows_just_a_missing_foreground_sample(self) -> None:
        controller = _controller()
        key = (local_date_today(), 0, 1)
        controller._last_fg_short = ""

        snapshot = controller._get_runtime_extra()
        self.assertEqual(snapshot["rest"]["blocked_reason"], "unknown_foreground")
        self.assertFalse(NotificationManager.is_current_prompt(key, snapshot))
        self.assertTrue(NotificationManager.is_current_prompt(key, snapshot, allow_unknown_foreground=True))

        controller.state.is_dnd = True
        snapshot = controller._get_runtime_extra()
        self.assertFalse(NotificationManager.is_current_prompt(key, snapshot, allow_unknown_foreground=True))

    def test_auto_dismiss_waits_a_full_interval_not_one_minute(self) -> None:
        controller = _controller()
        self.assertTrue(_rest_state(controller)["should_prompt"])

        controller.dismiss_rest_prompt()
        controller._cont_work_s += 60

        rest = _rest_state(controller)
        self.assertTrue(rest["prompt_acknowledged"])
        self.assertFalse(rest["should_prompt"])

        controller._cont_work_s = controller._rest_next_prompt_work_s - 1
        self.assertFalse(_rest_state(controller)["should_prompt"])

        controller._cont_work_s += 1
        rest = _rest_state(controller)
        self.assertFalse(rest["prompt_acknowledged"])
        self.assertTrue(rest["should_prompt"])

    def test_skip_opens_the_next_round_at_the_exact_interval(self) -> None:
        controller = _controller(reminder_minutes=5)
        controller.rest_snooze()
        next_prompt_work_s = controller._rest_next_prompt_work_s

        controller._cont_work_s = next_prompt_work_s - 1
        self.assertFalse(_rest_state(controller)["should_prompt"])

        controller._cont_work_s = next_prompt_work_s
        self.assertTrue(_rest_state(controller)["should_prompt"])

    def test_completed_rest_restarts_the_cycle(self) -> None:
        controller = _controller(reminder_minutes=5)
        controller.rest_snooze()
        controller.rest_complete()
        controller._cont_work_s = 5 * 60

        rest = _rest_state(controller)
        self.assertFalse(rest["prompt_acknowledged"])
        self.assertTrue(rest["should_prompt"])

    def test_leaving_automatic_dnd_does_not_erase_skip(self) -> None:
        controller = _controller()
        controller.dismiss_rest_prompt()
        controller.state.is_dnd = True
        controller.state.dnd_reason = "auto_fullscreen"

        controller._reconcile_auto_dnd(auto_app="", auto_fullscreen=False)

        self.assertTrue(controller._rest_notified)
        self.assertTrue(controller._rest_prompt_acknowledged)
        self.assertEqual(controller._rest_next_prompt_work_s, 40 * 60)
        self.assertFalse(_rest_state(controller)["should_prompt"])

        controller._cont_work_s = controller._rest_next_prompt_work_s
        self.assertTrue(_rest_state(controller)["should_prompt"])

    def test_due_prompt_blocked_by_dnd_is_released_after_dnd(self) -> None:
        controller = _controller()
        controller.state.is_dnd = True
        controller.state.dnd_reason = "auto_fullscreen"
        self.assertFalse(_rest_state(controller)["should_prompt"])

        controller._reconcile_auto_dnd(auto_app="", auto_fullscreen=False)

        self.assertTrue(_rest_state(controller)["should_prompt"])

    def test_shorter_interval_recalculates_from_last_dismissal(self) -> None:
        controller = _controller(work_s=1220)
        controller.dismiss_rest_prompt()

        controller.cfg.reminder_work_minutes = 5
        controller.on_config_updated()

        controller._cont_work_s = 1519
        self.assertFalse(_rest_state(controller)["should_prompt"])
        controller._cont_work_s = 1520
        self.assertTrue(_rest_state(controller)["should_prompt"])

    def test_longer_interval_reapplies_to_a_due_unhandled_repeat(self) -> None:
        controller = _controller(work_s=1200)
        controller.rest_snooze()
        controller._cont_work_s = 2400
        self.assertTrue(_rest_state(controller)["should_prompt"])

        controller.cfg.reminder_work_minutes = 30
        self.assertFalse(_rest_state(controller)["should_prompt"])
        controller.on_config_updated()

        self.assertFalse(_rest_state(controller)["should_prompt"])
        controller._cont_work_s = 3000
        self.assertTrue(_rest_state(controller)["should_prompt"])

    def test_reminder_status_does_not_read_app_paths(self) -> None:
        controller = _controller()
        with patch.object(controller, "_ensure_app_paths_loaded") as ensure:
            self.assertTrue(controller.get_rest_status()["should_prompt"])
            ensure.assert_not_called()


if __name__ == "__main__":
    unittest.main()
