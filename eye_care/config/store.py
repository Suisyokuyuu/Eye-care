from __future__ import annotations

import json
import math
import re
from dataclasses import asdict, fields
from pathlib import Path

from eye_care.portable import atomic_text

from .models import AppConfig, normalize_notify_mode


def _bounded_int(value: object, default: int, minimum: int, maximum: int | None) -> int:
    try:
        number = max(minimum, int(value))
    except (TypeError, ValueError, OverflowError):
        return default
    return min(maximum, number) if maximum is not None else number


def normalize_config(data: object) -> AppConfig:
    """Validate settings from disk and imports before timing or Qt consumes them."""
    if not isinstance(data, dict):
        return AppConfig()

    defaults = AppConfig()
    known = {field.name for field in fields(AppConfig)}
    cfg = AppConfig(**{key: value for key, value in data.items() if key in known})

    try:
        interval = float(cfg.sample_interval_s)
    except (TypeError, ValueError, OverflowError):
        interval = defaults.sample_interval_s
    if not math.isfinite(interval) or interval <= 0:
        interval = defaults.sample_interval_s
    # The timing loop can attribute no more than five seconds per sample.
    cfg.sample_interval_s = max(0.1, min(5.0, interval))

    for key, minimum, maximum in (
        ("idle_threshold_s", 3, 300),
        ("reminder_work_minutes", 1, None),
        ("reminder_rest_seconds", 1, None),
        ("toast_fade_seconds", 0, None),
        ("notify_auto_hide_seconds", 0, 600),
        ("notion_sync_days", 1, 30),
        ("background_dim", 0, 80),
        ("background_blur", 0, 30),
        ("panel_opacity", 40, 95),
    ):
        setattr(cfg, key, _bounded_int(getattr(cfg, key), getattr(defaults, key), minimum, maximum))

    # JSON booleans must stay booleans. In particular, "false" must not
    # turn on a privacy setting or suppress reminders through startup DND.
    for key in known:
        default = getattr(defaults, key)
        value = getattr(cfg, key)
        if isinstance(default, (bool, str, list, dict)) and not isinstance(value, type(default)):
            setattr(cfg, key, default)

    if cfg.reminder_rest_unit not in ("sec", "min"):
        cfg.reminder_rest_unit = defaults.reminder_rest_unit
    cfg.notify_mode = normalize_notify_mode(cfg.notify_mode)
    if cfg.close_action not in ("ask", "minimize", "quit"):
        cfg.close_action = defaults.close_action
    if not re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", cfg.notion_sync_time):
        cfg.notion_sync_time = defaults.notion_sync_time
    cfg.notion_device_name = cfg.notion_device_name.strip()[:60]

    for key in ("blacklist_apps", "site_independent_hosts"):
        values = getattr(cfg, key)
        setattr(cfg, key, [value.strip() for value in values if isinstance(value, str) and value.strip()])
    for key in ("app_category_overrides", "app_display_overrides", "site_display_overrides"):
        values = getattr(cfg, key)
        setattr(cfg, key, {name: value for name, value in values.items() if isinstance(value, str)})

    auto_dnd = data.get("app_auto_dnd_on_focus")
    if isinstance(auto_dnd, (list, set, tuple)):
        # Older set-like inputs may have been serialized as an array.
        cfg.app_auto_dnd_on_focus = {name.strip(): True for name in auto_dnd if isinstance(name, str) and name.strip()}
    else:
        cfg.app_auto_dnd_on_focus = {
            name: enabled for name, enabled in cfg.app_auto_dnd_on_focus.items() if isinstance(enabled, bool)
        }
    return cfg


def load_config(path: Path) -> AppConfig:
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return AppConfig()
    return normalize_config(data)


def save_config(path: Path, cfg: AppConfig) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_text(path, json.dumps(asdict(cfg), ensure_ascii=False, indent=2))
