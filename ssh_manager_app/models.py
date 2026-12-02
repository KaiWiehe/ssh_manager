from __future__ import annotations

from dataclasses import asdict, dataclass, field

from .constants import DEFAULT_USER, QUICK_USERS
from .shortcuts import default_shortcuts


def color_tag(hex_color: str) -> str:
    return f"color_{hex_color.lstrip('#')}"


@dataclass
class Session:
    key: str
    display_name: str
    folder_path: list[str]
    hostname: str
    username: str = ""
    port: int = 22
    source: str = "winscp"
    legacy_key: str = ""
    ssh_user_override: str = ""
    ssh_fixed_endpoint: bool = False

    @property
    def folder_key(self) -> str:
        return "/".join(self.folder_path)

    @property
    def is_app_session(self) -> bool:
        return self.source == "app"

    @property
    def is_ssh_config_session(self) -> bool:
        return self.source in ("ssh_config", "ssh_alias")

    @property
    def is_ssh_alias_copy(self) -> bool:
        return self.source == "ssh_alias"


@dataclass
class ToolbarSettings:
    extra_actions: list[str] = field(default_factory=list)
    show_select_all: bool = True
    show_deselect_all: bool = True
    show_expand_all: bool = True
    show_collapse_all: bool = True
    show_add_connection: bool = True
    show_reload: bool = True
    show_open_tunnel: bool = True
    show_run_remote_command: bool = True
    show_deploy_certificate_files: bool = True
    show_replace_certificates: bool = True
    show_check_hosts: bool = True
    show_restart_servers: bool = True
    show_username_column: bool = True
    show_hostname_column: bool = True
    show_port_column: bool = True
    show_notes_column: bool = True
    column_order: list[str] = field(default_factory=lambda: ["username", "hostname", "port", "notes"])


@dataclass
class WindowsTerminalSettings:
    profile_name: str = "Git Bash"
    use_tab_color: bool = True
    title_mode: str = "default"
    ssh_open_mode: str = "windows_terminal"


@dataclass
class WinSCPSettings:
    open_mode: str = "tabs"


@dataclass
class SourceVisibilitySettings:
    show_winscp: bool = True
    show_ssh_config: bool = True
    show_filezilla_config: bool = False
    show_app_connections: bool = True
    show_favorites: bool = True
    show_recent: bool = True


@dataclass
class ImportSettings:
    winscp_include_username: bool = True
    filezilla_include_username: bool = True


@dataclass
class AppearanceSettings:
    theme: str = "default"
    accent_color: str = "#5b78a6"
    ui_font_family: str = "Segoe UI"
    ui_font_size: int = 10
    tree_font_family: str = "Segoe UI"
    tree_font_size: int = 10
    tree_row_height: int = 28


def _default_tunnel_presets():
    from .tool_presets import DEFAULT_TUNNELS
    return [dict(row) for row in DEFAULT_TUNNELS]


@dataclass
class AppSettings:
    tunnel_presets: list[dict] = field(default_factory=_default_tunnel_presets)
    service_presets: list[str] = field(default_factory=lambda: ["nginx.service", "wildfly.service", "postgresql.service", "ssh.service"])
    quick_users: list[str] = field(default_factory=lambda: list(QUICK_USERS))
    default_user: str = DEFAULT_USER
    toolbar: ToolbarSettings = field(default_factory=ToolbarSettings)
    host_check_timeout_seconds: int = 3
    startup_expand_mode: str = "remember"
    windows_terminal: WindowsTerminalSettings = field(default_factory=WindowsTerminalSettings)
    winscp: WinSCPSettings = field(default_factory=WinSCPSettings)
    source_visibility: SourceVisibilitySettings = field(default_factory=SourceVisibilitySettings)
    import_settings: ImportSettings = field(default_factory=ImportSettings)
    appearance: AppearanceSettings = field(default_factory=AppearanceSettings)
    keyboard_shortcuts: dict = field(default_factory=default_shortcuts)


def default_settings() -> AppSettings:
    return AppSettings()


def settings_to_dict(settings: AppSettings) -> dict:
    return asdict(settings)
