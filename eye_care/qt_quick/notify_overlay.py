"""QML notify 浮层宿主。

加载 NotifyOverlay.qml，管理定位、淡入淡出、显示确认和自动隐藏。
展示结果和用户操作交给调用方处理。
"""
from __future__ import annotations

import logging
import math
import time
from pathlib import Path
from typing import Callable, Optional

_QML_PATH = Path(__file__).resolve().parent / "qml" / "NotifyOverlay.qml"


class QmlNotifyOverlay:
    """包装 QML notify 浮层窗口。

    参数：
      on_action(name): 通知动作，name ∈ {"rest","snooze","dismiss","auto-rest"}。
      on_presented(): 窗口可绘制且收到非透明帧后回调。
      on_presentation_failed(): 未能绘制，或自动休息倒计时中断时回调。
      win_effects: 可选，提供 enable_acrylic(hwnd, ...)；None 则跳过亚克力（仍可见，只是无毛玻璃）。
      log: 可选 logger。
    """

    WIDTH = 400
    HEIGHT = 160
    MARGIN = 24
    PRESENTATION_TIMEOUT_MS = 3000
    COUNTDOWN_POLL_MS = 50
    MAX_COUNTDOWN_POLL_GAP_S = 2.0

    def __init__(
        self,
        *,
        on_action: Optional[Callable[[str], None]] = None,
        on_presented: Optional[Callable[[], None]] = None,
        on_presentation_failed: Optional[Callable[[], None]] = None,
        win_effects=None,
        log: Optional[logging.Logger] = None,
    ) -> None:
        from PySide6.QtCore import QUrl, QTimer
        from PySide6.QtGui import QGuiApplication
        from PySide6.QtQml import QQmlApplicationEngine

        self._log = log or logging.getLogger(__name__)
        self._on_action = on_action
        self._on_presented = on_presented
        self._on_presentation_failed = on_presentation_failed
        self._win_effects = win_effects
        self._acrylic_hwnd = 0
        self._visibility_generation = 0
        self._frame_connection = None
        self._auto_hide_s = 0
        self._countdown_s = 0
        self._countdown_deadline: float | None = None
        self._last_countdown_poll = 0.0

        self._engine = QQmlApplicationEngine()
        self._engine.load(QUrl.fromLocalFile(str(_QML_PATH)))
        roots = self._engine.rootObjects()
        if not roots:
            raise RuntimeError("加载 NotifyOverlay.qml 失败（rootObjects 为空），检查 QML 语法/QtQuick 是否可用")
        self._win = roots[0]
        self._win.actionTriggered.connect(self._handle_action)

        self._place_on_screen(QGuiApplication.primaryScreen())

        self._hide_timer = QTimer()
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self._on_auto_hide)
        self._presentation_timer = QTimer()
        self._presentation_timer.setSingleShot(True)
        self._presentation_timer.timeout.connect(self._presentation_timed_out)
        self._countdown_timer = QTimer()
        self._countdown_timer.setInterval(self.COUNTDOWN_POLL_MS)
        self._countdown_timer.timeout.connect(self._update_countdown)
        self._win.visibleChanged.connect(self._on_visibility_changed)

    # ---- 对外 API ----
    def show_notify(self, *, message: str, auto_hide_s: int = 20, countdown_s: int = 0) -> None:
        """绘制确认后开始自动隐藏或自动休息倒计时。"""
        from PySide6.QtCore import QTimer, Qt

        self._hide_timer.stop()
        self._stop_countdown()
        self._stop_presentation_wait()
        self._visibility_generation += 1
        generation = self._visibility_generation
        self._auto_hide_s = max(0, min(600, int(20 if auto_hide_s is None else auto_hide_s)))
        self._countdown_s = max(0, int(countdown_s))
        automatic_rest = self._countdown_s > 0
        if self._win.property("automaticRest") != automatic_rest:
            # 两种提醒的窗口标志、磨砂色和原生区域不同。
            self._win.setVisible(False)
            self._win.destroy()
            self._acrylic_hwnd = 0
            self._win.setProperty("acrylicAvailable", False)
            self._win.setProperty("automaticRest", automatic_rest)
        self._win.setProperty("countdownSeconds", self._countdown_s)
        self._win.setProperty("countdownProgress", 1.0)
        try:
            self._place_on_screen(self._target_screen())
        except Exception:
            self._log.debug("qml.notify place_on_screen failed", exc_info=True)
        self._win.setProperty("messageText", str(message or ""))
        self._win.setProperty("cardVisible", False)  # 先归零，保证 Behavior 渐入
        self._set_native_mask(automatic_rest)
        # frameSwapped 可能来自 Qt 渲染线程，切回 GUI 线程再读窗口状态。
        self._frame_connection = self._win.frameSwapped.connect(
            lambda: self._confirm_frame(generation), Qt.ConnectionType.QueuedConnection,
        )
        self._win.setVisible(True)
        self._apply_acrylic(automatic_rest)
        # 窗口显示和第一帧绘制是两步，绘制完成后还会再校正一次层级。
        self._raise_topmost()
        # 下一拍再置 true，触发淡入动画
        QTimer.singleShot(0, lambda: self._show_if_current(generation))
        self._presentation_timer.start(self.PRESENTATION_TIMEOUT_MS)
        self._log.info("qml.notify.show auto_hide_s=%s countdown_s=%s", self._auto_hide_s, self._countdown_s)

    def hide_notify(self, *, reason: str = "dismiss") -> None:
        """渐出后隐藏窗口。"""
        self._hide_timer.stop()
        self._stop_countdown()
        self._stop_presentation_wait()
        self._visibility_generation += 1
        generation = self._visibility_generation
        self._win.setProperty("cardVisible", False)
        from PySide6.QtCore import QTimer
        QTimer.singleShot(230, lambda: self._hide_if_current(generation))
        self._log.info("qml.notify.hide reason=%s", reason)

    @property
    def window(self):
        return self._win

    # ---- 内部 ----
    def _confirm_frame(self, generation: int) -> None:
        if generation != self._visibility_generation or self._frame_connection is None:
            return
        if not (self._win.isExposed() and self._win.property("cardVisible")
                and self._win.property("presentationOpacity") >= 0.9):
            return
        self._stop_presentation_wait()
        self._raise_topmost()
        if self._countdown_s > 0:
            self._last_countdown_poll = time.monotonic()
            self._countdown_deadline = self._last_countdown_poll + self._countdown_s
            self._countdown_timer.start()
        elif self._auto_hide_s > 0:
            self._hide_timer.start(self._auto_hide_s * 1000)
        self._log.info(
            "qml.notify.presented auto_hide_s=%s countdown_s=%s size=%sx%s",
            self._auto_hide_s, self._countdown_s, self._win.width(), self._win.height(),
        )
        if self._on_presented is not None:
            self._on_presented()

    def _presentation_timed_out(self) -> None:
        if self._frame_connection is None:
            return
        self._fail_presentation("presentation-timeout")

    def _fail_presentation(self, reason: str) -> None:
        self._log.warning("qml.notify.presentation_failed reason=%s visible=%s exposed=%s",
                          reason, self._win.isVisible(), self._win.isExposed())
        self.hide_notify(reason=reason)
        if self._on_presentation_failed is not None:
            self._on_presentation_failed()

    def _update_countdown(self) -> None:
        deadline = self._countdown_deadline
        if deadline is None:
            return
        now = time.monotonic()
        if not self._win.isExposed() or now - self._last_countdown_poll > self.MAX_COUNTDOWN_POLL_GAP_S:
            self._fail_presentation("countdown-interrupted")
            return
        self._last_countdown_poll = now
        remaining = max(0.0, deadline - now)
        self._win.setProperty("countdownProgress", remaining / self._countdown_s)
        # 点击在松手时生效。已经按住「跳过本轮」时，先等用户完成这次操作。
        if remaining == 0.0 and not self._win.property("skipPressed"):
            self._handle_action("auto-rest")
            return
        seconds = math.ceil(remaining)
        if self._win.property("countdownSeconds") != seconds:
            self._win.setProperty("countdownSeconds", seconds)
            # 其它置顶窗口可能在倒计时期间被激活。
            self._raise_topmost()

    def _stop_countdown(self) -> None:
        self._countdown_timer.stop()
        self._countdown_deadline = None

    def _on_visibility_changed(self, visible: bool) -> None:
        if not visible and self._countdown_deadline is not None:
            self._fail_presentation("countdown-hidden")

    def _stop_presentation_wait(self) -> None:
        self._presentation_timer.stop()
        if self._frame_connection is not None:
            from PySide6.QtCore import QObject

            QObject.disconnect(self._frame_connection)
            self._frame_connection = None

    def _handle_action(self, name: str) -> None:
        self._hide_timer.stop()
        self._stop_countdown()
        generation = self._visibility_generation
        self._log.info("qml.notify.action name=%s", name)
        if callable(self._on_action):
            try:
                self._on_action(str(name))
            except Exception:
                self._log.exception("qml notify on_action 回调异常 name=%s", name)
        if generation == self._visibility_generation:
            self.hide_notify(reason=str(name))

    def _on_auto_hide(self) -> None:
        self._log.info("qml.notify.auto_hide_fire")
        self._handle_action("dismiss")

    def _show_if_current(self, generation: int) -> None:
        if generation == self._visibility_generation:
            self._win.setProperty("cardVisible", True)

    def _hide_if_current(self, generation: int) -> None:
        if generation == self._visibility_generation:
            self._win.setVisible(False)

    def _place_on_screen(self, screen) -> None:
        if screen is None:
            return
        try:
            self._win.setScreen(screen)
        except Exception:
            self._log.debug("qml.notify setScreen failed", exc_info=True)
        geo = screen.availableGeometry()
        if self._countdown_s > 0:
            size = self._win.property("countdownSize")
            scale = min(1.0, geo.width() / size.width(), geo.height() / size.height())
            width = round(size.width() * scale)
            height = round(size.height() * scale)
            x = (geo.width() - width) // 2
            y = max(0, geo.height() * 33 // 100 - height // 2)
        else:
            width, height = self.WIDTH, self.HEIGHT
            x = max(0, geo.width() - width - self.MARGIN)
            y = max(0, geo.height() - height - self.MARGIN)
        self._win.setGeometry(geo.x() + x, geo.y() + y, width, height)

    @staticmethod
    def _target_screen():
        """优先前台应用所在屏，取不到时回退鼠标屏幕。"""
        from PySide6.QtGui import QGuiApplication, QCursor
        try:
            import ctypes
            from ctypes import wintypes

            class _RECT(ctypes.Structure):
                _fields_ = [
                    ("left", wintypes.LONG), ("top", wintypes.LONG),
                    ("right", wintypes.LONG), ("bottom", wintypes.LONG),
                ]

            class _MONITORINFO(ctypes.Structure):
                _fields_ = [
                    ("cbSize", wintypes.DWORD), ("rcMonitor", _RECT),
                    ("rcWork", _RECT), ("dwFlags", wintypes.DWORD),
                ]

            user32 = ctypes.WinDLL("user32", use_last_error=True)
            get_foreground_window = user32.GetForegroundWindow
            get_foreground_window.argtypes = []
            get_foreground_window.restype = wintypes.HWND
            hwnd = get_foreground_window()
            monitor_from_window = user32.MonitorFromWindow
            monitor_from_window.argtypes = [wintypes.HWND, wintypes.DWORD]
            monitor_from_window.restype = ctypes.c_void_p
            get_monitor_info = user32.GetMonitorInfoW
            get_monitor_info.argtypes = [ctypes.c_void_p, ctypes.POINTER(_MONITORINFO)]
            get_monitor_info.restype = wintypes.BOOL
            monitor = monitor_from_window(hwnd, 2) if hwnd else None
            if monitor:
                info = _MONITORINFO()
                info.cbSize = ctypes.sizeof(info)
                if get_monitor_info(monitor, ctypes.byref(info)):
                    # Qt 在 Windows 上缩放屏幕尺寸，但保留原点。name() 可能是显示器型号。
                    origin = (info.rcMonitor.left, info.rcMonitor.top)
                    for screen in QGuiApplication.screens():
                        geometry = screen.geometry()
                        if (geometry.x(), geometry.y()) == origin:
                            return screen
        except Exception:
            pass
        return QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()

    def _raise_topmost(self) -> None:
        """在 Windows 上把窗口提到 topmost band 顶部。"""
        from PySide6.QtGui import QGuiApplication

        platform = QGuiApplication.platformName()
        if platform != "windows":
            if platform != "offscreen":
                self._win.raise_()
            return
        try:
            import ctypes
            from ctypes import wintypes

            hwnd = int(self._win.winId())
            if not hwnd:
                return
            HWND_TOPMOST = -1
            SWP_NOSIZE = 0x0001
            SWP_NOMOVE = 0x0002
            SWP_NOACTIVATE = 0x0010
            set_window_pos = ctypes.WinDLL("user32", use_last_error=True).SetWindowPos
            set_window_pos.argtypes = [
                wintypes.HWND, wintypes.HWND, wintypes.INT, wintypes.INT,
                wintypes.INT, wintypes.INT, wintypes.UINT,
            ]
            set_window_pos.restype = wintypes.BOOL
            ok = set_window_pos(
                hwnd, HWND_TOPMOST, 0, 0, 0, 0,
                SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE,
            )
            if not ok:
                self._log.warning("qml.notify.raise_topmost_failed winerror=%s", ctypes.get_last_error())
        except Exception:
            self._log.debug("qml.notify.raise_topmost 失败", exc_info=True)

    def _set_native_mask(self, automatic_rest: bool) -> None:
        from PySide6.QtCore import QRectF
        from PySide6.QtGui import QGuiApplication, QPainterPath, QRegion

        if self._win_effects is None or QGuiApplication.platformName() != "windows":
            return
        if not automatic_rest:
            self._win.setMask(QRegion())
            return

        # Windows 窗口级磨砂也需要按预告的可见圆角裁切。
        size = self._win.property("countdownSize")
        width, height = self._win.width(), self._win.height()
        scale = min(1.0, width / size.width(), height / size.height())
        content_width = size.width() * scale
        content_height = size.height() * scale
        rect = QRectF((width - content_width) / 2, (height - content_height) / 2, content_width, content_height)
        radius = self._win.property("countdownRadius") * scale
        outline = QPainterPath()
        outline.addRoundedRect(rect, radius, radius)
        self._win.setMask(QRegion(outline.toFillPolygon().toPolygon()))

    def _apply_acrylic(self, automatic_rest: bool) -> None:
        from PySide6.QtGui import QGuiApplication

        if self._win_effects is None or QGuiApplication.platformName() != "windows":
            return
        try:
            hwnd = int(self._win.winId())
        except Exception:
            hwnd = 0
        if hwnd == self._acrylic_hwnd and hwnd:
            return
        self._win.setProperty("acrylicAvailable", False)
        self._acrylic_hwnd = 0
        if not hwnd:
            return
        try:
            tint = 0xA31E1511 if automatic_rest else 0xBB101826
            where = "qml_auto_rest" if automatic_rest else "qml_notify"
            ok = bool(self._win_effects.enable_acrylic(hwnd, tint_color=tint, blur=True, where=where))
            if ok:
                self._acrylic_hwnd = hwnd
                self._win.setProperty("acrylicAvailable", True)
            self._log.info("qml.notify.acrylic hwnd=%s ok=%s", hwnd, ok)
        except Exception:
            self._log.exception("qml notify acrylic 应用失败 hwnd=%s", hwnd)
