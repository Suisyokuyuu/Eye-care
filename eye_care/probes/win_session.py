"""Windows 用户会话/输入桌面可用性探针。

同时检查：
- 当前进程所在 WTS 会话已连接且已解锁。
- 本线程所在的桌面正在接收输入。切到安全桌面时停止计时。
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from threading import get_native_id


WTS_CURRENT_SERVER_HANDLE = wintypes.HANDLE(0)
WTS_CURRENT_SESSION = 0xFFFFFFFF
WTS_SESSION_INFO_EX = 25
WTS_ACTIVE = 0
WTS_SESSIONSTATE_UNLOCK = 1
UOI_IO = 6

user32 = ctypes.WinDLL("user32", use_last_error=True)
wtsapi32 = ctypes.WinDLL("wtsapi32", use_last_error=True)


class _WTSINFOEX_LEVEL1(ctypes.Structure):
    _fields_ = [
        ("SessionId", wintypes.ULONG),
        ("SessionState", ctypes.c_int),
        ("SessionFlags", wintypes.LONG),
        ("WinStationName", wintypes.WCHAR * 33),
        ("UserName", wintypes.WCHAR * 21),
        ("DomainName", wintypes.WCHAR * 18),
        ("LogonTime", ctypes.c_longlong),
        ("ConnectTime", ctypes.c_longlong),
        ("DisconnectTime", ctypes.c_longlong),
        ("LastInputTime", ctypes.c_longlong),
        ("CurrentTime", ctypes.c_longlong),
        ("IncomingBytes", wintypes.DWORD),
        ("OutgoingBytes", wintypes.DWORD),
        ("IncomingFrames", wintypes.DWORD),
        ("OutgoingFrames", wintypes.DWORD),
        ("IncomingCompressedBytes", wintypes.DWORD),
        ("OutgoingCompressedBytes", wintypes.DWORD),
    ]


class _WTSINFOEX(ctypes.Structure):
    # WTSINFOEX_LEVEL_W 目前只有 Level1 这一个成员，布局和对齐与它相同。
    _fields_ = [("Level", wintypes.DWORD), ("Data", _WTSINFOEX_LEVEL1)]


WTSQuerySessionInformationW = wtsapi32.WTSQuerySessionInformationW
WTSQuerySessionInformationW.argtypes = [
    wintypes.HANDLE,
    wintypes.DWORD,
    ctypes.c_int,
    ctypes.POINTER(wintypes.LPVOID),
    ctypes.POINTER(wintypes.DWORD),
]
WTSQuerySessionInformationW.restype = wintypes.BOOL

WTSFreeMemory = wtsapi32.WTSFreeMemory
WTSFreeMemory.argtypes = [wintypes.LPVOID]
WTSFreeMemory.restype = None

GetThreadDesktop = user32.GetThreadDesktop
GetThreadDesktop.argtypes = [wintypes.DWORD]
GetThreadDesktop.restype = wintypes.HANDLE

GetUserObjectInformationW = user32.GetUserObjectInformationW
GetUserObjectInformationW.argtypes = [
    wintypes.HANDLE,
    ctypes.c_int,
    wintypes.LPVOID,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
]
GetUserObjectInformationW.restype = wintypes.BOOL


def _current_wts_session_unlocked() -> bool:
    buffer = wintypes.LPVOID()
    size = wintypes.DWORD()
    try:
        ok = WTSQuerySessionInformationW(
            WTS_CURRENT_SERVER_HANDLE,
            WTS_CURRENT_SESSION,
            WTS_SESSION_INFO_EX,
            ctypes.byref(buffer),
            ctypes.byref(size),
        )
        if not ok or not buffer or size.value < ctypes.sizeof(_WTSINFOEX):
            return False
        info = ctypes.cast(buffer, ctypes.POINTER(_WTSINFOEX)).contents
        return (
            info.Level == 1
            and info.Data.SessionState == WTS_ACTIVE
            and info.Data.SessionFlags == WTS_SESSIONSTATE_UNLOCK
        )
    finally:
        if buffer:
            WTSFreeMemory(buffer)


def _input_desktop_available() -> bool:
    desktop = GetThreadDesktop(get_native_id())
    if not desktop:
        return False
    receives_input = wintypes.BOOL()
    ok = GetUserObjectInformationW(
        desktop,
        UOI_IO,
        ctypes.byref(receives_input),
        ctypes.sizeof(receives_input),
        None,
    )
    return bool(ok and receives_input.value)


def is_user_session_interactive_win() -> bool:
    try:
        return _current_wts_session_unlocked() and _input_desktop_available()
    except Exception:
        return False
