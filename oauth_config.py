"""Constrain installed-app OAuth configuration to Google's endpoints."""

from __future__ import annotations

from typing import Any

GOOGLE_AUTH_URI = "https://accounts.google.com/o/oauth2/auth"
GOOGLE_TOKEN_URI = "https://oauth2.googleapis.com/token"
YOUTUBE_SETUP_URL = "https://kakapo-agent.github.io/Kakapo/youtube-setup.html"
OAUTH_BROWSER_NOTICE = "YouTube OAuth: "


def canonical_google_client_config(value: Any) -> dict[str, dict[str, Any]]:
    """Return a Desktop client config with fixed Google authorization endpoints."""
    if not isinstance(value, dict) or not isinstance(value.get("installed"), dict):
        raise ValueError("Ожидается конфигурация OAuth-клиента типа Desktop.")
    installed = value["installed"]
    if (not isinstance(installed.get("client_id"), str) or not installed["client_id"]
            or not isinstance(installed.get("client_secret"), str) or not installed["client_secret"]):
        raise ValueError("В OAuth-конфигурации отсутствует client_id или client_secret.")
    result = dict(installed)
    result["auth_uri"] = GOOGLE_AUTH_URI
    result["token_uri"] = GOOGLE_TOKEN_URI
    return {"installed": result}
