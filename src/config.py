"""Configuration loading and credential redaction.

Values come from process environment variables, falling back to a local,
Git-ignored ``.env`` file. Secrets are never included in ``repr`` output.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Mapping
from urllib.parse import quote, quote_plus

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ENV_FILE = PROJECT_ROOT / ".env"

# Karachi city centre.
DEFAULT_LAT = 24.8607
DEFAULT_LON = 67.0011

SECRET_VARS = (
    "OPENWEATHER_API_KEY",
    "AQICN_TOKEN",
    "HOPSWORKS_API_KEY",
    "GROQ_API_KEY",
    "OPENAQ_API_KEY",  # optional, supplementary source only
)

_QUERY_SECRET = re.compile(r"(?i)\b(appid|token|api_?key)=[^&\s\"']+")


class ConfigError(ValueError):
    """Raised for configuration values that cannot be used."""


@dataclass(frozen=True)
class Settings:
    openweather_api_key: str | None = field(default=None, repr=False)
    aqicn_token: str | None = field(default=None, repr=False)
    hopsworks_api_key: str | None = field(default=None, repr=False)
    hopsworks_project: str | None = None
    groq_api_key: str | None = field(default=None, repr=False)
    openaq_api_key: str | None = field(default=None, repr=False)
    city_lat: float = DEFAULT_LAT
    city_lon: float = DEFAULT_LON

    def secrets(self) -> tuple[str, ...]:
        values = (
            self.openweather_api_key,
            self.aqicn_token,
            self.hopsworks_api_key,
            self.groq_api_key,
            self.openaq_api_key,
        )
        return tuple(v for v in values if v)


def parse_env_file(path: Path) -> dict[str, str]:
    """Parse simple ``KEY=value`` lines. Missing file yields an empty dict."""
    if not path.is_file():
        return {}
    values: dict[str, str] = {}
    # utf-8-sig: Windows editors and PowerShell 5.1 often write a BOM.
    for raw in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip().removeprefix("export ").strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        elif value.startswith("#"):
            value = ""
        else:
            value = value.split(" #", 1)[0].rstrip()
        values[key] = value
    return values


def _coordinate(raw: str | None, default: float, limit: float, name: str) -> float:
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError:
        raise ConfigError(f"{name} must be a number, e.g. {default}") from None
    if not -limit <= value <= limit:
        raise ConfigError(f"{name} must be between {-limit} and {limit}")
    return value


def load_settings(
    env: Mapping[str, str] | None = None,
    env_file: Path | None = DEFAULT_ENV_FILE,
) -> Settings:
    """Build settings. Non-empty environment variables override ``.env``."""
    merged = parse_env_file(env_file) if env_file else {}
    source = os.environ if env is None else env
    merged.update({k: v for k, v in source.items() if v.strip()})

    def get(name: str) -> str | None:
        return merged.get(name, "").strip() or None

    return Settings(
        openweather_api_key=get("OPENWEATHER_API_KEY"),
        aqicn_token=get("AQICN_TOKEN"),
        hopsworks_api_key=get("HOPSWORKS_API_KEY"),
        hopsworks_project=get("HOPSWORKS_PROJECT"),
        groq_api_key=get("GROQ_API_KEY"),
        openaq_api_key=get("OPENAQ_API_KEY"),
        city_lat=_coordinate(get("CITY_LAT"), DEFAULT_LAT, 90, "CITY_LAT"),
        city_lon=_coordinate(get("CITY_LON"), DEFAULT_LON, 180, "CITY_LON"),
    )


def redact(text: str, secrets: tuple[str, ...] = ()) -> str:
    """Remove known secret values and credential query parameters from text."""
    for secret in secrets:
        for variant in {secret, quote(secret, safe=""), quote_plus(secret)}:
            if variant:
                text = text.replace(variant, "[REDACTED]")
    return _QUERY_SECRET.sub(lambda m: f"{m.group(1)}=[REDACTED]", text)
