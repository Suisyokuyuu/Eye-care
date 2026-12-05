from __future__ import annotations

import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from eye_care.controller.app_controller import AppController, ControllerState
from eye_care.qt_quick.rest_overlay import QmlRestOverlay


class _OneTickStop:
    def __init__(self) -> None:
        self._checks = 0

    def is_set(self) -> bool:
        self._checks += 1
        return self._checks > 1


class _Watcher:
    def __init__(self) -> None:
        self.active: list[bool] = []

    def set_active(self, value: bool) -> None:
        self.active.append(bool(value))


class _Repo:
    def __init__(self) -> None:
        self.usage = []

    def add_usage(self, delta) -> None:
        self.usage.append(delta)

    def flush(self) -> None:
        pass


def _controller(*, work_s: int = 0) -> AppController:
    c = AppController.__new__(AppController)
    c.cfg = SimpleNamespace(
        sample_interval_s=1.0,
        idle_threshold_s=60,
        reminder_rest_seconds=20,
        reminder_work_minutes=1,
        app_auto_dnd_on_focus={"game": True},
        fullscreen_dnd=True,
        record_browser_enabled=False,
    )
    c.state = ControllerState()
    c._lock = threading.RLock()
    c._tick_mono_last = 1000.0
    c._tick_accum = 0.0
    c._last_tick_countable = True
    c._last_flush = c._tick_mono_last
    c._last_checkpoint = c._tick_mono_last
    c._last_app_paths_persist = c._tick_mono_last
    c._checkpoint_inflight = False
    c._checkpoint_lock = threading.Lock()

    c._last_idle_s = 0
    c._last_fg_short = ""
    c._app_paths = {}
    c._session_inactive_since_mono = 0.0
    c._auto_idle_entered_at = 0.0
    c._auto_idle_min_duration = 0.0
    c._fs_true_streak = 0
    c._fs_false_streak = 0
    c._fs_stable = False

    c._cont_work_s = work_s
    c._rest_ack_work_s = 0
    c._rest_cycle = 0
    c._rest_due = False
    c._rest_notified = False
    c._rest_snooze_until = 0.0
    c._rest_next_prompt_work_s = 0
    c._rest_prompt_acknowledged = False
    c._is_resting = False
    c._rested_settled = False
    c._rest_block_reason_last = ""

    c._debug_notify = False
    c._debug_last_log_ts = 0.0
    c._auto_settle_diag_ts = 0.0
    c._browser_watcher = _Watcher()
    c.repo = _Repo()

    c._emit_event = lambda **_kwargs: None
    c._maybe_record_domain = lambda *_args: None
    c._cleanup_app_paths_runtime = lambda: 0
    c._persist_app_paths = lambda: None
    c._compensate_auto_idle_on_exit_rest = lambda: None
    c._ensure_app_paths_loaded = lambda timeout=2.0: None
    c.get_rest_start_guard_status = lambda: {
        "start_enabled": True,
        "start_unlock_in_ms": 0,
        "start_block_reason": "",
    }
    c.is_blacklisted = lambda _app: False
    return c


def _run_tick(
    c: AppController,
    *,
    interactive: bool = True,
    idle: int | None = 0,
    app: str = "editor",
    fullscreen: bool = False,
    elapsed: float = 1.1,
) -> None:
    c._stop = _OneTickStop()
    fg = SimpleNamespace(app_short=app, exe_path=f"C:/{app}.exe")
    now = c._tick_mono_last + elapsed
    with (
        patch("eye_care.controller.app_controller.is_user_session_interactive", return_value=interactive),
        patch("eye_care.controller.app_controller.get_idle_seconds_checked", return_value=idle),
        patch("eye_care.controller.app_controller.get_foreground", return_value=fg),
        patch("eye_care.controller.app_controller.is_foreground_fullscreen", return_value=fullscreen),
        patch("eye_care.controller.app_controller.time.monotonic", return_value=now),
        patch("eye_care.controller.app_controller.time.sleep", return_value=None),
    ):
        c._tick_loop()


class TimingStateTests(unittest.TestCase):
    def test_rest_countdown_does_not_drop_a_second_immediately(self) -> None:
        self.assertEqual(QmlRestOverlay._fmt(19.01), "00:20")
        self.assertEqual(QmlRestOverlay._fmt(19.0), "00:19")
        self.assertEqual(QmlRestOverlay._fmt(-0.01), "00:00")

    def test_auto_dnd_app_still_pauses_at_idle_threshold(self) -> None:
        c = _controller(work_s=58)
        c.cfg.reminder_rest_seconds = 120

        _run_tick(c, idle=59, app="game")
        _run_tick(c, idle=60, app="game")

        self.assertTrue(c.state.is_dnd)
        self.assertEqual(c.state.dnd_reason, "auto_app")
        self.assertTrue(c.state.auto_idle)
        self.assertEqual(c._cont_work_s, 59)
        self.assertEqual([d.app_short for d in c.repo.usage], ["game"])

    def test_active_to_idle_settles_after_the_configured_interval(self) -> None:
        c = _controller(work_s=30)
        _run_tick(c, idle=59)
        _run_tick(c, idle=60)

        self.assertTrue(c.state.auto_idle)
        self.assertEqual(c._cont_work_s, 0)
        self.assertEqual(c._rest_cycle, 1)
        self.assertEqual(len(c.repo.usage), 1)

    def test_passive_idle_cannot_complete_a_rest_that_was_just_started(self) -> None:
        c = _controller(work_s=30)
        settle_passive_rest = c._settle_passive_rest

        def start_rest_before_settling() -> None:
            c.rest_start()
            settle_passive_rest()

        with patch.object(c, "_settle_passive_rest", side_effect=start_rest_before_settling):
            _run_tick(c, idle=60)

        self.assertTrue(c._is_resting)
        self.assertEqual(c._cont_work_s, 30)
        self.assertEqual(c._rest_cycle, 0)

    def test_manual_rest_skipped_before_due_waits_a_full_interval(self) -> None:
        c = _controller(work_s=59)
        c.rest_start()
        c.rest_snooze()
        _run_tick(c)
        _run_tick(c)

        self.assertEqual(c._cont_work_s, 60)
        self.assertFalse(c.get_rest_status()["should_prompt"])
        c._cont_work_s = 118
        _run_tick(c)
        self.assertTrue(c.get_rest_status()["should_prompt"])

    def test_rest_duration_is_stored_in_seconds_with_minute_display_unit(self) -> None:
        c = _controller(work_s=30)
        c.cfg.reminder_rest_seconds = 300
        c.cfg.reminder_rest_unit = "min"

        _run_tick(c, idle=299)
        self.assertEqual(c._cont_work_s, 30)
        _run_tick(c, idle=300)
        self.assertEqual(c._cont_work_s, 0)

    def test_due_game_prompt_is_released_when_auto_dnd_ends(self) -> None:
        c = _controller(work_s=59)
        _run_tick(c, app="game")
        self.assertTrue(c._rest_due)
        self.assertFalse(c._get_runtime_extra()["rest"]["should_prompt"])

        _run_tick(c)

        self.assertFalse(c.state.is_dnd)
        self.assertFalse(c.state.auto_idle)
        self.assertTrue(c._get_runtime_extra()["rest"]["should_prompt"])

    def test_fullscreen_dnd_pauses_at_idle_and_releases_prompt_on_return(self) -> None:
        c = _controller(work_s=58)
        c.cfg.reminder_rest_seconds = 120
        _run_tick(c, app="player", fullscreen=True)
        self.assertFalse(c.state.is_dnd)
        _run_tick(c, app="player", fullscreen=True)

        self.assertTrue(c.state.is_dnd)
        self.assertEqual(c.state.dnd_reason, "auto_fullscreen")
        self.assertTrue(c._rest_due)
        self.assertEqual([d.app_short for d in c.repo.usage], ["player", "player"])
        self.assertFalse(c._get_runtime_extra()["rest"]["should_prompt"])

        _run_tick(c, idle=60, app="player", fullscreen=True)
        self.assertTrue(c.state.auto_idle)
        self.assertTrue(c.state.is_dnd)
        self.assertEqual(c._cont_work_s, 60)
        self.assertEqual(len(c.repo.usage), 2)

        for _ in range(3):
            _run_tick(c, idle=61)
            self.assertTrue(c.state.is_dnd)
        _run_tick(c, idle=62)

        self.assertFalse(c.state.is_dnd)
        self.assertTrue(c.state.auto_idle)
        self.assertFalse(c._get_runtime_extra()["rest"]["should_prompt"])
        _run_tick(c)
        self.assertFalse(c.state.auto_idle)
        self.assertTrue(c._get_runtime_extra()["rest"]["should_prompt"])

    def test_disabling_fullscreen_dnd_discards_the_debounce_state(self) -> None:
        c = _controller()
        _run_tick(c, fullscreen=True)
        _run_tick(c, fullscreen=True)
        self.assertTrue(c.state.is_dnd)

        c.cfg.fullscreen_dnd = False
        _run_tick(c, fullscreen=True)
        self.assertFalse(c.state.is_dnd)

        c.cfg.fullscreen_dnd = True
        _run_tick(c, fullscreen=True)
        self.assertFalse(c.state.is_dnd)

    def test_remote_disconnect_stops_usage_immediately(self) -> None:
        c = _controller(work_s=30)
        c._session_inactive_since_mono = c._tick_mono_last - 10

        _run_tick(c, interactive=False, idle=0, app="game")

        self.assertFalse(c.state.session_interactive)
        self.assertTrue(c.state.auto_idle)
        self.assertEqual(c._cont_work_s, 30)
        self.assertEqual(c.repo.usage, [])

    def test_idle_probe_failure_is_not_treated_as_recent_input(self) -> None:
        c = _controller(work_s=30)

        _run_tick(c, interactive=True, idle=None, app="editor")

        self.assertTrue(c.state.auto_idle)
        self.assertEqual(c._cont_work_s, 30)
        self.assertEqual(c.repo.usage, [])

    def test_remote_disconnect_long_enough_completes_rest(self) -> None:
        c = _controller(work_s=59)
        c._rest_due = True
        c._session_inactive_since_mono = c._tick_mono_last - 61

        _run_tick(c, interactive=False, idle=0, app="game")

        self.assertEqual(c._cont_work_s, 0)
        self.assertFalse(c._rest_due)
        self.assertEqual(c._rest_cycle, 1)
        self.assertEqual(c.repo.usage, [])

    def test_suspend_sized_unobserved_gap_is_not_attributed_as_usage(self) -> None:
        c = _controller(work_s=59)
        c._rest_due = True
        _run_tick(c, elapsed=61)

        self.assertEqual(c._cont_work_s, 0)
        self.assertFalse(c._rest_due)
        self.assertEqual(c.repo.usage, [])

    def test_unlock_does_not_add_time_from_the_locked_interval(self) -> None:
        c = _controller(work_s=30)
        _run_tick(c, elapsed=0.75)
        _run_tick(c, interactive=False, app="lockapp")
        _run_tick(c, elapsed=4.08)

        self.assertTrue(c.state.session_interactive)
        self.assertFalse(c.state.auto_idle)
        self.assertEqual(c._cont_work_s, 30)
        self.assertEqual(c.repo.usage, [])

        _run_tick(c, elapsed=1.0)
        self.assertEqual(c._cont_work_s, 31)
        self.assertEqual([d.seconds for d in c.repo.usage], [1])

    def test_short_recovery_interval_after_idle_is_not_counted(self) -> None:
        c = _controller()
        _run_tick(c, idle=60)
        _run_tick(c, elapsed=1.5)
        self.assertEqual(c.repo.usage, [])
        _run_tick(c, elapsed=1.0)
        self.assertEqual([d.seconds for d in c.repo.usage], [1])

    def test_fractional_ticks_do_not_count_seconds_twice(self) -> None:
        c = _controller()
        _run_tick(c, elapsed=0.95)
        _run_tick(c, elapsed=1.10)

        self.assertEqual(c._cont_work_s, 2)
        self.assertEqual([d.seconds for d in c.repo.usage], [2])

    def test_short_unobserved_gap_is_not_attributed_or_counted_as_rest(self) -> None:
        c = _controller(work_s=30)
        _run_tick(c, elapsed=4.0)
        self.assertEqual(c._cont_work_s, 30)
        self.assertEqual(c.repo.usage, [])

    def test_manual_dnd_retains_its_mode_during_idle_and_lock(self) -> None:
        c = _controller(work_s=30)
        c.set_run_mode("dnd")
        _run_tick(c, idle=60, fullscreen=True)
        self.assertTrue(c.state.auto_idle)
        self.assertEqual(c._cont_work_s, 30)
        _run_tick(c, interactive=False)
        self.assertEqual(c.state.dnd_reason, "manual")
        self.assertEqual(c.repo.usage, [])

    def test_auto_idle_never_releases_a_due_prompt(self) -> None:
        c = _controller(work_s=60)
        c._rest_due = True
        c.state.auto_idle = True

        self.assertFalse(c._get_runtime_extra()["rest"]["should_prompt"])

    def test_noninteractive_session_never_releases_a_due_prompt(self) -> None:
        c = _controller(work_s=60)
        c._rest_due = True
        c.state.session_interactive = False

        self.assertFalse(c._get_runtime_extra()["rest"]["should_prompt"])


if __name__ == "__main__":
    unittest.main()
