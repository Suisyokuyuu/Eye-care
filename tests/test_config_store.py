from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from eye_care.config.models import AppConfig
from eye_care.config.store import load_config, normalize_config, save_config


class ConfigStoreTests(unittest.TestCase):
    def test_normalize_invalid_fields_independently(self):
        cfg = normalize_config({
            "sample_interval_s": float("inf"),
            "idle_threshold_s": "bad",
            "reminder_work_minutes": "25",
            "reminder_rest_seconds": [],
            "notify_enabled": False,
            "startup_dnd": "false",
            "record_browser_enabled": "false",
            "notify_auto_hide_seconds": "bad",
            "site_independent_hosts": [],
            "site_display_overrides": 81,
            "unknown": "ignored",
        })

        self.assertEqual(cfg.sample_interval_s, 1.0)
        self.assertEqual(cfg.idle_threshold_s, 60)
        self.assertEqual(cfg.reminder_work_minutes, 25)
        self.assertEqual(cfg.reminder_rest_seconds, 20)
        self.assertFalse(cfg.notify_enabled)
        self.assertFalse(cfg.startup_dnd)
        self.assertFalse(cfg.record_browser_enabled)
        self.assertEqual(cfg.notify_auto_hide_seconds, 20)
        self.assertEqual(cfg.site_independent_hosts, [])
        self.assertEqual(cfg.site_display_overrides, {})
        self.assertFalse(hasattr(cfg, "unknown"))

    def test_load_legacy_auto_dnd_list_as_mapping(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text(json.dumps({
                "app_auto_dnd_on_focus": [" editor.exe ", None, ""],
                "reminder_work_minutes": 7,
            }), encoding="utf-8")

            cfg = load_config(path)
            self.assertEqual(cfg.app_auto_dnd_on_focus, {"editor.exe": True})
            self.assertEqual(cfg.reminder_work_minutes, 7)
            save_config(path, cfg)
            self.assertEqual(load_config(path), cfg)

    def test_failed_replace_preserves_persisted_config(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            previous = AppConfig(reminder_work_minutes=12)
            save_config(path, previous)

            with patch("eye_care.portable.os.replace", side_effect=OSError("replace failed")):
                with self.assertRaises(OSError):
                    save_config(path, AppConfig(reminder_work_minutes=30))

            self.assertEqual(load_config(path), previous)
            self.assertEqual(list(Path(directory).iterdir()), [path])

    def test_old_or_invalid_notification_mode_uses_popup(self):
        self.assertEqual(normalize_config({}).notify_mode, "popup")
        for invalid in ("unexpected", None, True):
            with self.subTest(mode=invalid):
                self.assertEqual(normalize_config({"notify_mode": invalid}).notify_mode, "popup")

    def test_automatic_rest_mode_survives_reload(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            save_config(path, AppConfig(notify_mode="auto_rest"))
            self.assertEqual(load_config(path).notify_mode, "auto_rest")
