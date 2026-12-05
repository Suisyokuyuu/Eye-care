"""Exercise automatic rest through the notification dispatcher and the real Qt overlays."""
import logging
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SCENARIO = next((arg.split("=", 1)[1] for arg in sys.argv if arg.startswith("--qt-case=")), "")


class AutoRestFlowTests(unittest.TestCase):
    def test_auto_rest_flow(self):
        if not SCENARIO:
            for scenario in ("start", "skip", "switch-mode", "lock", "foreground-gap"):
                with self.subTest(scenario=scenario):
                    result = subprocess.run(
                        [sys.executable, str(Path(__file__).resolve()), f"--qt-case={scenario}"],
                        cwd=ROOT, env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
                        capture_output=True, text=True, encoding="utf-8", timeout=15,
                    )
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return

        from PySide6.QtCore import QTimer
        from PySide6.QtQml import qmlContext
        from PySide6.QtWidgets import QApplication

        from eye_care.config.models import AppConfig
        from eye_care.config.store import load_config, save_config
        from eye_care.controller.app_controller import AppController
        from eye_care.probes.foreground import ForegroundInfo
        from eye_care.qt.runtime_shell import run_qt_shell
        from eye_care.qt_quick.notify_overlay import QmlNotifyOverlay
        from eye_care.qt_quick.rest_overlay import QmlRestOverlay

        app = QApplication([])
        controllers, notifications, rest_overlays = [], [], []
        presentations, failures, outcomes = [], [], []
        session_active = True
        foreground_known = True
        checked_foreground_gap = False
        countdown_s = 3 if SCENARIO == "foreground-gap" else 1

        class ObservedController(AppController):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                controllers.append(self)

            def rest_start(self):
                super().rest_start()
                QTimer.singleShot(0, guard(check_rest_started))

        class ObservedNotification(QmlNotifyOverlay):
            def __init__(self, *, on_presented, **kwargs):
                def presented():
                    on_presented()
                    guard(check_presentation)()

                super().__init__(on_presented=presented, **kwargs)
                notifications.append(self)

            def show_notify(self, *, message, auto_hide_s=20, countdown_s=0):
                self.countdown_s = countdown_s
                super().show_notify(message=message, auto_hide_s=auto_hide_s, countdown_s=countdown_s)

        class ObservedRestOverlay(QmlRestOverlay):
            def __init__(self, **kwargs):
                super().__init__(**kwargs)
                rest_overlays.append(self)

        def guard(callback):
            def run():
                try:
                    callback()
                except Exception as exc:
                    failures.append(repr(exc))
                    app.quit()
            return run

        def check_presentation():
            nonlocal foreground_known
            controller, notification = controllers[0], notifications[0]
            self.assertFalse(controller._is_resting)
            presentations.append(notification.countdown_s)
            if len(presentations) > 1:
                self.assertEqual(SCENARIO, "switch-mode")
                self.assertEqual(presentations, [1, 0])
                outcomes.append("popup")
                app.quit()
                return
            self.assertEqual(notification.countdown_s, countdown_s)
            if SCENARIO == "skip":
                notification.window.actionTriggered.emit("snooze")
                self.assertTrue(controller.get_rest_status()["prompt_acknowledged"])
                QTimer.singleShot(1300, guard(check_canceled))
            elif SCENARIO == "switch-mode":
                root = next(window for window in app.allWindows() if window.title() == "EyE Care")
                settings = qmlContext(root).contextProperty("settingsBridge")
                with patch("eye_care.config.store.save_config", side_effect=OSError("replace failed")):
                    self.assertFalse(settings.apply({"notify_mode": "popup"}))
                self.assertEqual(controller.cfg.notify_mode, "auto_rest")
                self.assertTrue(settings.apply({"notify_mode": "popup"}))
                self.assertEqual(load_config(controller.cfg_path).notify_mode, "popup")
            elif SCENARIO == "lock":
                QTimer.singleShot(750, lock_session)
                QTimer.singleShot(1600, guard(check_canceled))
            elif SCENARIO == "foreground-gap":
                foreground_known = False
                check_foreground_sample()

        def get_foreground():
            return ForegroundInfo(app_short="editor", pid=123) if foreground_known else ForegroundInfo()

        def check_foreground_sample():
            if controllers[0].get_rest_status()["blocked_reason"] == "unknown_foreground":
                # The Qt shell rechecks the active countdown every 500 ms.
                QTimer.singleShot(650, guard(check_foreground_gap))
            else:
                QTimer.singleShot(50, guard(check_foreground_sample))

        def check_foreground_gap():
            nonlocal foreground_known, checked_foreground_gap
            self.assertEqual(controllers[0].get_rest_status()["blocked_reason"], "unknown_foreground")
            self.assertTrue(notifications[0].window.property("cardVisible"))
            self.assertFalse(controllers[0]._is_resting)
            checked_foreground_gap = True
            foreground_known = True

        def lock_session():
            nonlocal session_active
            session_active = False

        def check_canceled():
            self.assertFalse(controllers[0]._is_resting)
            self.assertEqual(rest_overlays, [])
            self.assertFalse(notifications[0].window.isVisible())
            outcomes.append("canceled")
            app.quit()

        def check_rest_started():
            self.assertIn(SCENARIO, ("start", "foreground-gap"))
            self.assertEqual(presentations, [countdown_s])
            if SCENARIO == "foreground-gap":
                self.assertTrue(checked_foreground_gap)
            self.assertTrue(controllers[0]._is_resting)
            self.assertTrue(rest_overlays[0].isVisible())
            outcomes.append("started")
            app.quit()

        QTimer.singleShot(100, guard(lambda: controllers[0].debug_force_rest_due()))
        QTimer.singleShot(7000, app.quit)
        with tempfile.TemporaryDirectory(prefix="eyecare-auto-rest-") as temporary:
            data = Path(temporary)
            save_config(data / "config.json", AppConfig(
                notify_mode="auto_rest", notify_sound_enabled=False, show_onboarding=False,
            ))
            with (
                patch("eye_care.config.models.AUTO_REST_COUNTDOWN_SECONDS", countdown_s),
                patch("eye_care.controller.app_controller.AppController", ObservedController),
                patch("eye_care.controller.app_controller.get_foreground", side_effect=get_foreground),
                patch("eye_care.controller.app_controller.get_idle_seconds_checked", return_value=0),
                patch("eye_care.controller.app_controller.is_foreground_fullscreen", return_value=False),
                patch("eye_care.controller.app_controller.is_user_session_interactive", return_value=True),
                patch("eye_care.probes.session.is_user_session_interactive", side_effect=lambda: session_active),
                patch("eye_care.qt_quick.notify_overlay.QmlNotifyOverlay", ObservedNotification),
                patch("eye_care.qt_quick.rest_overlay.QmlRestOverlay", ObservedRestOverlay),
            ):
                try:
                    run_qt_shell(data, no_single=True)
                finally:
                    logging.shutdown()

        self.assertEqual(failures, [])
        expected = {"start": "started", "foreground-gap": "started", "switch-mode": "popup"}.get(SCENARIO, "canceled")
        self.assertEqual(outcomes, [expected])


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    unittest.main(argv=[sys.argv[0]])
