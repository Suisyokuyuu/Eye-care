from __future__ import annotations
from dataclasses import dataclass, field
from typing import Dict, List

AUTO_REST_COUNTDOWN_SECONDS = 10


@dataclass
class AppConfig:
    sample_interval_s: float = 1.0
    idle_threshold_s: int = 60
    reminder_work_minutes: int = 20
    # 休息时长（秒），与输入时选择的显示单位无关。
    reminder_rest_seconds: int = 20
    # 休息时长单位，仅用于 UI 展示与输入："sec" | "min"
    reminder_rest_unit: str = "sec"
    theme_name: str = "solid_dark"
    # Local wallpaper, relative to user_data. Never exported to Notion.
    background_image: str = ""
    background_dim: int = 35
    background_blur: int = 0
    panel_opacity: int = 68

    # ---- UI/behavior (persisted) ----
    # 是否启动时默认进入勿扰模式（仅影响下次启动）
    startup_dnd: bool = False
    # 启动时是否显示主界面（否则启动到托盘，仅影响下次启动）
    startup_show_main: bool = True
    # 开机是否自启动（Windows：写入当前用户 Run 注册表或启动文件夹）
    startup_launch_at_login: bool = False

    # 提醒弹窗（RestPrompt）自动渐隐时间（秒）。
    # 0 = 始终显示；>0 = 显示 N 秒后开始渐隐并自动隐藏。
    toast_fade_seconds: int = 0

    # 通知（Notify）自动隐藏时长（秒）。口径：仅在设置页点击【应用】后生效。
    notify_auto_hide_seconds: int = 20

    # 休息倒计时结束时是否播放提示音（仅完成时播放，跳过不播放）
    rest_end_sound_enabled: bool = True

    # 启用休息提醒功能总开关
    notify_enabled: bool = True
    # 到达间隔时弹窗提醒，或先倒计时再自动开始休息。
    notify_mode: str = "popup"

    # 弹窗提醒或自动休息预告显示时是否播放提示音。
    notify_sound_enabled: bool = True

    # 诊断模式：启用硬日志、截图、watchdog、debug console。默认 False。
    debug_enabled: bool = False

    # ---- M4 应用设置（持久化） ----
    # 单应用分类覆盖（app_short -> category 名）
    app_category_overrides: Dict[str, str] = field(default_factory=dict)
    # 单应用显示名别名（app_short -> 显示名）
    app_display_overrides: Dict[str, str] = field(default_factory=dict)
    # 该 app 为前台时自动勿扰（app_short -> True）
    app_auto_dnd_on_focus: Dict[str, bool] = field(default_factory=dict)
    # 前台应用进入全屏（游戏/全屏视频）时自动进勿扰，退出全屏恢复。默认开启。
    fullscreen_dnd: bool = True
    # 排除计时的黑名单（app_short 列表，不记录、不触发休息）
    blacklist_apps: List[str] = field(default_factory=list)

    # 关闭主窗口时的行为："ask"（询问）| "minimize"（最小化到托盘）| "quit"（退出）
    close_action: str = "ask"

    # 启动引导：True=启动时显示引导；首次完成/跳过后自动置 False
    show_onboarding: bool = True

    # 是否记录浏览器 domain 统计。隐私考虑默认关闭；开启后才记录浏览器域名
    # （如 baidu.com，不含完整网址/页面标题）并在左栏显示「浏览器」页签。
    record_browser_enabled: bool = False

    # 站点「独立统计名单」：名单里的子站点不并入主域名（展示层归并规则，见 utils/site_rules）。
    # 预置 Google 三件套；更深子域按最长后缀匹配归属（foo.mail.google.com → mail.google.com）。
    site_independent_hosts: List[str] = field(
        default_factory=lambda: ["drive.google.com", "photos.google.com", "mail.google.com"]
    )
    # 站点显示名别名（key = site_key，如 mail.google.com → "Gmail"）；留空=显示域名。
    site_display_overrides: Dict[str, str] = field(default_factory=dict)

    # AI export / Notion. Secrets are encrypted separately, never in config.
    notion_parent_page: str = ""
    notion_dashboard_page: str = ""
    notion_device_name: str = ""
    notion_sync_days: int = 7
    notion_include_sites: bool = False
    notion_sync_on_startup: bool = False
    notion_sync_daily: bool = False
    notion_sync_time: str = "23:00"


def normalize_notify_mode(value: object) -> str:
    return "auto_rest" if value == "auto_rest" else "popup"


def rest_duration_seconds(cfg: AppConfig | None) -> int:
    """Return the configured rest duration in seconds for timers and display."""
    try:
        return max(5, int(getattr(cfg, "reminder_rest_seconds", 20) or 20))
    except (TypeError, ValueError, OverflowError):
        return 20
