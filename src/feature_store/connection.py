"""Hopsworks connection with TLS verification forced on.

The SDK's login() defaults to hostname_verification=False, which sends
requests with verify=False, and the HOPSWORKS_HOSTNAME_VERIFICATION variable
overrides the argument. Both are set to true here, so the API key is never
sent over an unverified connection.

The SDK is imported lazily: the rest of the project runs without it.
"""

from __future__ import annotations

import importlib
import os
from dataclasses import dataclass
from typing import Any

from src.config import Settings, redact


class HopsworksError(Exception):
    """Connection problem. Messages never contain credentials."""


class NotConfigured(HopsworksError):
    pass


class SdkMissing(HopsworksError):
    pass


@dataclass
class Check:
    name: str
    status: str  # OK, FAIL, SKIPPED
    detail: str


def require_configuration(settings: Settings) -> None:
    # Without both, the SDK would prompt interactively for a key or project.
    missing = [
        name
        for name, value in (
            ("HOPSWORKS_API_KEY", settings.hopsworks_api_key),
            ("HOPSWORKS_PROJECT", settings.hopsworks_project),
        )
        if not value
    ]
    if missing:
        raise NotConfigured("not set: " + ", ".join(missing))


def load_sdk() -> Any:
    try:
        return importlib.import_module("hopsworks")
    except ImportError:
        raise SdkMissing("the hopsworks package is not installed") from None


def _clean(exc: BaseException, settings: Settings) -> str:
    text = f"{type(exc).__name__}: {exc}"
    return redact(text, settings.secrets())[:300]


def connect(settings: Settings, sdk: Any = None) -> Any:
    """Log in to an existing project and return the SDK project object."""
    require_configuration(settings)
    sdk = sdk or load_sdk()
    os.environ["HOPSWORKS_HOSTNAME_VERIFICATION"] = "true"
    disable = getattr(sdk, "disable_usage_logging", None)
    if disable:
        disable()
    try:
        return sdk.login(
            project=settings.hopsworks_project,
            api_key_value=settings.hopsworks_api_key,
            hostname_verification=True,
            trust_store_path=os.environ.get("CA_BUNDLE_FILE") or None,
            engine="python",
        )
    except Exception as exc:  # SDK raises many types
        raise HopsworksError(_clean(exc, settings)) from None


def diagnose(settings: Settings, sdk: Any = None) -> list[Check]:
    """Read-only checks. Creates nothing remotely."""
    try:
        require_configuration(settings)
        sdk = sdk or load_sdk()
        project = connect(settings, sdk)
    except (NotConfigured, SdkMissing) as exc:
        return [Check("authentication", "SKIPPED", str(exc))]
    except HopsworksError as exc:
        return [Check("authentication", "FAIL", str(exc))]

    checks = [
        Check("authentication", "OK", "API key accepted over verified TLS"),
        Check("project_access", "OK", str(getattr(project, "name", "unknown"))),
    ]
    for name, method in (
        ("feature_store", "get_feature_store"),
        ("model_registry", "get_model_registry"),
    ):
        try:
            handle = getattr(project, method)()
            checks.append(Check(name, "OK", f"handle obtained ({type(handle).__name__})"))
        except Exception as exc:
            checks.append(Check(name, "FAIL", _clean(exc, settings)))
    checks.append(
        Check("quotas", "SKIPPED", "no quota call in the SDK; check the web UI")
    )
    return checks
