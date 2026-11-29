from __future__ import annotations

import ctypes
import sys
import unittest
from ctypes import wintypes
from unittest.mock import patch

if sys.platform == "win32":
    from eye_care.probes import win_fullscreen, win_session


@unittest.skipUnless(sys.platform == "win32", "Windows probe bindings")
class WindowsSessionProbeTests(unittest.TestCase):
    def _sample(
        self, *, state=0, flags=1, level=1, query_ok=True, full_buffer=True, desktop_input=True,
    ) -> bool:
        info = win_session._WTSINFOEX()
        info.Level = level
        info.Data.SessionState = state
        info.Data.SessionFlags = flags

        def query(_server, _session, _info_class, buffer, size):
            ctypes.cast(buffer, ctypes.POINTER(wintypes.LPVOID))[0] = ctypes.addressof(info)
            ctypes.cast(size, ctypes.POINTER(wintypes.DWORD))[0] = ctypes.sizeof(info) if full_buffer else 4
            return query_ok

        def desktop_info(_handle, index, value, _size, _needed):
            self.assertEqual(index, win_session.UOI_IO)
            ctypes.cast(value, ctypes.POINTER(wintypes.BOOL))[0] = desktop_input
            return True

        with (
            patch.object(win_session, "WTSQuerySessionInformationW", side_effect=query),
            patch.object(win_session, "WTSFreeMemory") as free,
            patch.object(win_session, "GetThreadDesktop", return_value=10),
            patch.object(win_session, "GetUserObjectInformationW", side_effect=desktop_info),
        ):
            interactive = win_session.is_user_session_interactive_win()
            free.assert_called_once()
            return interactive

    def test_only_active_unlocked_session_with_input_desktop_is_interactive(self) -> None:
        self.assertTrue(self._sample())
        self.assertFalse(self._sample(flags=0))  # Locked
        self.assertFalse(self._sample(state=4))  # RDP disconnected
        self.assertFalse(self._sample(desktop_input=False))

    def test_unsupported_session_info_is_not_interactive(self) -> None:
        self.assertFalse(self._sample(flags=-1))
        self.assertFalse(self._sample(level=2))
        self.assertFalse(self._sample(query_ok=False))
        self.assertFalse(self._sample(full_buffer=False))

    def test_desktop_probe_failure_is_not_interactive(self) -> None:
        with (
            patch.object(win_session, "_current_wts_session_unlocked", return_value=True),
            patch.object(win_session, "GetThreadDesktop", return_value=10),
            patch.object(win_session, "GetUserObjectInformationW", return_value=False),
        ):
            self.assertFalse(win_session.is_user_session_interactive_win())


@unittest.skipUnless(sys.platform == "win32", "Windows probe bindings")
class WindowsFullscreenProbeTests(unittest.TestCase):
    def _sample(
        self, *, style=0x90000000, bounds=(0, 0, 1920, 1080),
        monitor_bounds=(0, 0, 1920, 1080), class_name="Player",
        own_window=False, bounds_result=0,
    ) -> bool:
        def window_pid(_handle, pid):
            own_pid = win_fullscreen.os.getpid()
            ctypes.cast(pid, ctypes.POINTER(wintypes.DWORD))[0] = own_pid if own_window else own_pid + 1
            return 123

        def visible_bounds(_handle, _attribute, rect, _size):
            ctypes.cast(rect, ctypes.POINTER(win_fullscreen._RECT))[0] = win_fullscreen._RECT(*bounds)
            return bounds_result

        def monitor_info(handle, info):
            self.assertEqual(handle, 2)
            ctypes.cast(info, ctypes.POINTER(win_fullscreen._MONITORINFO)).contents.rcMonitor = (
                win_fullscreen._RECT(*monitor_bounds)
            )
            return True

        with (
            patch.object(win_fullscreen, "GetForegroundWindow", return_value=1),
            patch.object(win_fullscreen, "_class_name", return_value=class_name),
            patch.object(win_fullscreen, "GetWindowThreadProcessId", side_effect=window_pid),
            patch.object(win_fullscreen, "GetWindowLongW", return_value=style),
            patch.object(win_fullscreen, "DwmGetWindowAttribute", side_effect=visible_bounds),
            patch.object(win_fullscreen, "MonitorFromWindow", return_value=2),
            patch.object(win_fullscreen, "GetMonitorInfoW", side_effect=monitor_info),
        ):
            return win_fullscreen.is_foreground_fullscreen()

    def test_native_frame_rejects_maximized_window_even_on_full_work_area(self) -> None:
        self.assertFalse(self._sample(style=0x11C40000))
        self.assertFalse(self._sample(style=0x11040000))  # Custom title bar, native resize frame.

    def test_fullscreen_browser_can_keep_its_maximized_flag(self) -> None:
        self.assertTrue(self._sample(style=0x11000000, class_name="Chrome_WidgetWin_1"))

    def test_borderless_window_on_monitor_left_of_primary(self) -> None:
        monitor = (-2560, 0, 0, 1440)
        self.assertTrue(self._sample(bounds=monitor, monitor_bounds=monitor))

    def test_window_must_cover_one_monitor_with_only_small_overhang(self) -> None:
        self.assertTrue(self._sample(bounds=(-2, 0, 1920, 1080)))
        self.assertFalse(self._sample(bounds=(0, 0, 1920, 1032)))
        self.assertFalse(self._sample(bounds=(-1920, 0, 1920, 1080)))

    def test_shell_own_windows_and_failed_geometry_are_excluded(self) -> None:
        self.assertFalse(self._sample(class_name="Shell_SecondaryTrayWnd"))
        self.assertFalse(self._sample(own_window=True))
        self.assertFalse(self._sample(bounds_result=-1))
