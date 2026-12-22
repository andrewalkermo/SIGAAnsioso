import math
import os
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from .errors import MonitorError


@dataclass(frozen=True)
class Settings:
    base_url: str = "https://sigaa.ufba.br/sigaa"
    username: str = field(default="", repr=False)
    password: str = field(default="", repr=False)
    semester: str = ""
    registration: str = field(default="", repr=False)
    timeout_seconds: float = 45
    request_delay_seconds: float = 0.5
    headless: bool = True
    transport: str = "http"
    grade_source: str = "auto"
    detail_interval_seconds: float = 21600
    bot_token: str = field(default="", repr=False)
    chat_id: str = field(default="", repr=False)
    state_file: Path = Path("data/state.json")
    notify_existing: bool = False

    def validate(self, *, sigaa: bool = True, telegram: bool = True) -> None:
        if self.transport not in {"http", "browser"}:
            raise MonitorError("SIGAA_TRANSPORT deve ser http ou browser.")
        if self.grade_source not in {"auto", "consolidated", "classrooms"}:
            raise MonitorError("SIGAA_GRADE_SOURCE deve ser auto, consolidated ou classrooms.")
        if not math.isfinite(self.detail_interval_seconds) or self.detail_interval_seconds < 60:
            raise MonitorError("SIGAA_DETAIL_INTERVAL_SECONDS deve ser de pelo menos 60 segundos.")
        try:
            url = urlsplit(self.base_url)
            _ = url.port
        except ValueError:
            raise MonitorError("SIGAA_BASE_URL inválida.") from None
        if (
            url.scheme != "https"
            or not url.hostname
            or url.username
            or url.password
            or url.query
            or url.fragment
        ):
            raise MonitorError("SIGAA_BASE_URL deve ser uma URL HTTPS, sem credenciais ou query.")
        if (
            not math.isfinite(self.timeout_seconds)
            or not math.isfinite(self.request_delay_seconds)
            or self.timeout_seconds <= 0
            or self.request_delay_seconds < 0
        ):
            raise MonitorError(
                "Timeout deve ser positivo e intervalo entre consultas não negativo."
            )
        if sigaa and (not self.username or not self.password):
            raise MonitorError("Configure SIGAA_USERNAME e SIGAA_PASSWORD, ou settings.toml.")
        if telegram and (not self.bot_token or not self.chat_id):
            raise MonitorError("Configure TELEGRAM_BOT_TOKEN e TELEGRAM_CHAT_ID, ou settings.toml.")


def _boolean(value: object) -> bool:
    if isinstance(value, bool):
        return value
    if str(value).lower() in {"true", "1", "yes"}:
        return True
    if str(value).lower() in {"false", "0", "no"}:
        return False
    raise ValueError("invalid boolean")


def load_settings(path: Path) -> Settings:
    try:
        data = tomllib.loads(path.read_text()) if path.exists() else {}
        values = {}
        groups = {
            "sigaa": {
                "base_url": str,
                "username": str,
                "password": str,
                "semester": str,
                "registration": str,
                "timeout_seconds": float,
                "request_delay_seconds": float,
                "headless": _boolean,
                "transport": str,
                "grade_source": str,
                "detail_interval_seconds": float,
            },
            "telegram": {"bot_token": str, "chat_id": str},
            "monitor": {"state_file": Path, "notify_existing": _boolean},
        }
        for group, fields in groups.items():
            for key, convert in fields.items():
                env = f"{group}_{key}".upper()
                value = os.environ.get(env) or data.get(group, {}).get(key)
                if value is not None:
                    values[key] = convert(value)
        if "base_url" in values:
            values["base_url"] = values["base_url"].rstrip("/")
        return Settings(**values)
    except (OSError, ValueError, TypeError, AttributeError):
        raise MonitorError(
            "Configuração inválida. Revise o TOML e as variáveis de ambiente."
        ) from None
