"""Windows 前台窗口「全屏」探测。

无原生窗口框架、可见边界覆盖一整块显示器的前台窗口才触发全屏勿扰。
"""

from __future__ import annotations

import os
import ctypes
from ctypes import wintypes

user32 = ctypes.WinDLL("user32", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi")

MONITOR_DEFAULTTONEAREST = 2
GWL_STYLE = -16
WS_VISIBLE = 0x10000000
WS_DLGFRAME = 0x00400000  # WS_CAPTION 包含此位
WS_THICKFRAME = 0x00040000
DWMWA_EXTENDED_FRAME_BOUNDS = 9

# 桌面/Shell 类名：这些窗口天生铺满屏，不能算作「应用全屏」
_SHELL_CLASSES = {
    "Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd", "Button", "SysListView32",
}


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", wintypes.LONG),
        ("top", wintypes.LONG),
        ("right", wintypes.LONG),
        ("bottom", wintypes.LONG),
    ]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("rcMonitor", _RECT),
        ("rcWork", _RECT),
        ("dwFlags", wintypes.DWORD),
    ]


GetForegroundWindow = user32.GetForegroundWindow
GetForegroundWindow.argtypes = []
GetForegroundWindow.restype = wintypes.HWND

GetWindowLongW = user32.GetWindowLongW
GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
GetWindowLongW.restype = wintypes.LONG

DwmGetWindowAttribute = dwmapi.DwmGetWindowAttribute
DwmGetWindowAttribute.argtypes = [
    wintypes.HWND, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
]
DwmGetWindowAttribute.restype = wintypes.LONG

MonitorFromWindow = user32.MonitorFromWindow
MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
MonitorFromWindow.restype = ctypes.c_void_p

GetMonitorInfoW = user32.GetMonitorInfoW
GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.POINTER(_MONITORINFO)]
GetMonitorInfoW.restype = wintypes.BOOL

GetClassNameW = user32.GetClassNameW
GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
GetClassNameW.restype = ctypes.c_int

GetWindowThreadProcessId = user32.GetWindowThreadProcessId
GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
GetWindowThreadProcessId.restype = wintypes.DWORD


def _class_name(hwnd) -> str:
    buf = ctypes.create_unicode_buffer(256)
    n = GetClassNameW(hwnd, buf, 256)
    return buf.value if n else ""


def is_foreground_fullscreen() -> bool:
    """前台窗口是否全屏覆盖其所在显示器。"""
    try:
        hwnd = GetForegroundWindow()
        if not hwnd:
            return False

        class_name = _class_name(hwnd)
        if not class_name or class_name in _SHELL_CLASSES:
            return False

        # 排除本进程自身的窗口（休息全屏遮罩 / 最大化主窗等）
        pid = wintypes.DWORD(0)
        if not GetWindowThreadProcessId(hwnd, ctypes.byref(pid)) or pid.value == os.getpid():
            return False

        # 任务栏自动隐藏时，普通最大化窗口也可能占满显示器。浏览器 F11
        # 会去掉标题栏和调整大小的边框，但可能保留原本的 WS_MAXIMIZE。
        style = GetWindowLongW(hwnd, GWL_STYLE)
        if not (style & WS_VISIBLE) or (style & (WS_DLGFRAME | WS_THICKFRAME)):
            return False

        visible = _RECT()
        if DwmGetWindowAttribute(
            hwnd, DWMWA_EXTENDED_FRAME_BOUNDS, ctypes.byref(visible), ctypes.sizeof(visible)
        ) != 0:
            return False

        mon = MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
        if not mon:
            return False
        mi = _MONITORINFO()
        mi.cbSize = ctypes.sizeof(_MONITORINFO)
        if not GetMonitorInfoW(mon, ctypes.byref(mi)):
            return False

        # 正常入口启用逐显示器 DPI 感知，DWM 可见边界和显示器使用同一组屏幕坐标。
        # 每个边缘最多允许向外 2 像素，避免把跨屏或尺寸过大的窗口当作全屏。
        monitor = mi.rcMonitor
        return (
            0 <= monitor.left - visible.left <= 2
            and 0 <= monitor.top - visible.top <= 2
            and 0 <= visible.right - monitor.right <= 2
            and 0 <= visible.bottom - monitor.bottom <= 2
        )
    except Exception:
        return False
