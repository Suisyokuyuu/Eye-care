from __future__ import annotations

import os
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]


class NotifyOverlayPresentationTests(unittest.TestCase):
    def test_notification_timers_require_a_presented_frame(self):
        if "--qt-case" not in sys.argv:
            result = subprocess.run(
                [sys.executable, str(Path(__file__).resolve()), "--qt-case"],
                cwd=ROOT, capture_output=True, text=True, timeout=15,
                env={**os.environ, "QT_QPA_PLATFORM": "offscreen", "QT_QUICK_BACKEND": "software"},
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return

        from PySide6.QtGui import QGuiApplication
        from PySide6.QtQuick import QQuickItem
        from PySide6.QtTest import QTest
        from eye_care.qt_quick.notify_overlay import QmlNotifyOverlay

        app = QGuiApplication([])
        events: list[tuple[str, float]] = []

        def record(name: str) -> None:
            events.append((name, time.monotonic()))

        def wait_for_event_count(count: int) -> None:
            deadline = time.monotonic() + 4.0
            while len(events) < count and time.monotonic() < deadline:
                QTest.qWait(10)
            self.assertEqual(len(events), count, events)

        overlay = QmlNotifyOverlay(
            on_action=record,
            on_presented=lambda: record("presented"),
            on_presentation_failed=lambda: record("failed"),
        )

        overlay.show_notify(message="First prompt", auto_hide_s=1)
        first_generation = overlay._visibility_generation
        overlay.hide_notify(reason="superseded")
        overlay.show_notify(message="Replacement prompt", auto_hide_s=1)
        overlay._confirm_frame(first_generation)
        self.assertEqual(events, [])
        self.assertFalse(overlay._hide_timer.isActive())
        wait_for_event_count(2)
        self.assertEqual([name for name, _ in events], ["presented", "dismiss"])
        self.assertGreaterEqual(events[1][1] - events[0][1], 0.9)

        overlay.PRESENTATION_TIMEOUT_MS = 100
        with patch.object(overlay, "_confirm_frame"):
            overlay.show_notify(message="No frame confirmed", auto_hide_s=1)
            self.assertTrue(overlay.window.isVisible())
            wait_for_event_count(3)
            self.assertEqual(events[-1][0], "failed")
            self.assertFalse(overlay._hide_timer.isActive())

        overlay.PRESENTATION_TIMEOUT_MS = 3000
        overlay.show_notify(message="Automatic rest", auto_hide_s=5, countdown_s=1)
        self.assertFalse(overlay._countdown_timer.isActive())
        wait_for_event_count(4)
        self.assertTrue(overlay.window.property("automaticRest"))
        self.assertEqual(overlay.window.property("countdownSeconds"), 1)
        self.assertEqual(overlay.window.property("countdownProgress"), 1.0)
        self.assertEqual(overlay.window.height(), overlay.window.property("countdownSize").height())
        self.assertFalse(overlay._hide_timer.isActive())
        QTest.qWait(250)
        self.assertLess(overlay.window.property("countdownProgress"), 1.0)
        wait_for_event_count(5)
        self.assertEqual([name for name, _ in events[-2:]], ["presented", "auto-rest"])
        self.assertGreaterEqual(events[-1][1] - events[-2][1], 0.99)

        overlay.show_notify(message="Hide during countdown", countdown_s=1)
        wait_for_event_count(6)
        overlay.window.hide()
        self.assertEqual(events[-1][0], "failed")
        self.assertFalse(overlay._countdown_timer.isActive())

        overlay.show_notify(message="Skip automatic rest", countdown_s=1)
        overlay.window.resize(240, 52)
        wait_for_event_count(8)
        from PySide6.QtCore import QPoint, Qt

        title = next(
            item for item in overlay.window.findChildren(QQuickItem)
            if item.property("text") == "即将自动休息"
        )
        self.assertGreaterEqual(title.width(), title.implicitWidth())
        skip_button = QPoint(overlay.window.width() - 40, overlay.window.height() // 2)
        QTest.mousePress(overlay.window, Qt.MouseButton.LeftButton, pos=skip_button)
        self.assertTrue(overlay.window.property("skipPressed"))
        QTest.qWait(1150)
        self.assertEqual(len(events), 8)
        self.assertEqual(overlay.window.property("countdownSeconds"), 0)
        QTest.mouseRelease(overlay.window, Qt.MouseButton.LeftButton, pos=skip_button)
        self.assertEqual(events[-1][0], "snooze")
        self.assertFalse(overlay._countdown_timer.isActive())

        overlay.show_notify(message="Back to regular popup", auto_hide_s=0)
        wait_for_event_count(10)
        self.assertFalse(overlay.window.property("automaticRest"))
        self.assertEqual(overlay.window.height(), overlay.HEIGHT)
        overlay.window.close()
        app.processEvents()


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT))
    unittest.main(argv=[sys.argv[0]])
