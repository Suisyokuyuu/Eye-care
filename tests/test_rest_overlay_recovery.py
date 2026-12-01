"""Exercise reminder delivery and rest-window recovery through the Qt shell."""
import logging
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]


class RestOverlayRecoveryTests(unittest.TestCase):
    def test_failed_rest_overlay_keeps_reminder_eligible(self):
        if "--qt-case" not in sys.argv:
            result = subprocess.run(
                [sys.executable, str(Path(__file__).resolve()), "--qt-case"],
                cwd=ROOT, env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
                capture_output=True, text=True, encoding="utf-8", timeout=15,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return

        from PySide6.QtCore import QMetaObject, QTimer
        from PySide6.QtWidgets import QApplication

        from eye_care.config.models import AppConfig
        from eye_care.config.store import save_config
        from eye_care.controller.app_controller import AppController
        from eye_care.probes.foreground import ForegroundInfo
        from eye_care.qt.runtime_shell import run_qt_shell
        from eye_care.qt_quick.notify_overlay import QmlNotifyOverlay
        from eye_care.qt_quick.rest_overlay import QmlRestOverlay

        app = QApplication([])
        controllers = []
        overlays = []
        failures = []
        completed = []

        class ObservedController(AppController):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                controllers.append(self)

        class FailingOnceOverlay(QmlRestOverlay):
            def show_overlay(self, *, duration_s):
                if not overlays:
                    overlays.append(self)
                    raise RuntimeError("simulated rest-window failure")
                super().show_overlay(duration_s=duration_s)

        class ObservedNotification(QmlNotifyOverlay):
            def __init__(self, *, on_presented, **kwargs):
                def presented():
                    on_presented()
                    guard(lambda: start_from_notification(self))()
                super().__init__(on_presented=presented, **kwargs)

        def guard(callback):
            def run():
                try:
                    callback()
                except Exception as exc:
                    failures.append(repr(exc))
                    app.quit()
            return run

        def fail_to_start():
            controller = controllers[0]
            root = next(window for window in app.allWindows() if window.title() == "EyE Care")
            self.assertTrue(QMetaObject.invokeMethod(root, "fireRest"))
            self.assertFalse(controller._is_resting)
            controller.debug_force_rest_due()

        def start_from_notification(notification):
            notification.window.actionTriggered.emit("rest")
            self.assertTrue(controllers[0]._is_resting)
            self.assertTrue(overlays[0].isVisible())
            QTimer.singleShot(500, guard(finish))

        def finish():
            self.assertTrue(overlays[0].isVisible())
            overlays[0].window.actionTriggered.emit("snooze")
            self.assertFalse(controllers[0]._is_resting)
            completed.append(True)
            app.quit()

        QTimer.singleShot(100, guard(fail_to_start))
        QTimer.singleShot(7000, app.quit)
        with tempfile.TemporaryDirectory(prefix="eyecare-rest-") as temporary:
            data = Path(temporary)
            save_config(data / "config.json", AppConfig(notify_sound_enabled=False, show_onboarding=False))
            with (
                patch("eye_care.controller.app_controller.AppController", ObservedController),
                patch("eye_care.controller.app_controller.get_foreground", return_value=ForegroundInfo(app_short="editor", pid=123)),
                patch("eye_care.controller.app_controller.get_idle_seconds_checked", return_value=0),
                patch("eye_care.controller.app_controller.is_foreground_fullscreen", return_value=False),
                patch("eye_care.controller.app_controller.is_user_session_interactive", return_value=True),
                patch("eye_care.probes.session.is_user_session_interactive", return_value=True),
                patch("eye_care.qt_quick.notify_overlay.QmlNotifyOverlay", ObservedNotification),
                patch("eye_care.qt_quick.rest_overlay.QmlRestOverlay", FailingOnceOverlay),
            ):
                try:
                    run_qt_shell(data, no_single=True)
                finally:
                    logging.shutdown()

        self.assertEqual(failures, [])
        self.assertEqual(completed, [True])


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    unittest.main(argv=[sys.argv[0]])
