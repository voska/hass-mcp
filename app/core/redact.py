"""Output redaction for hass-mcp.

Everything a tool or a resource returns goes to a language model, and from there
possibly anywhere. Home Assistant data is full of credentials that the model never
needs: camera access tokens, signed picture URLs, webhook IDs, alarm codes written in
automations, API keys in ``rest_command`` style actions, tokens in log lines.

``redact`` is applied to every tool and resource result (see
``app.core.decorators.async_handler``). It works in two ways:

- by key: a value stored under a key that names a credential (``password``,
  ``access_token``, ``api_key``, ``webhook_id``, ...) is replaced;
- by value: credentials recognisable inside any string (bearer tokens, JWTs,
  ``user:password@`` in URLs, ``?token=`` query parameters, webhook URLs, private key
  blocks, and the server's own configured secrets) are replaced.

It is a safety net, not a proof: a secret stored under an innocent name and with no
recognisable shape passes through.

Settings (environment):

- ``HASS_MCP_REDACT`` (default ``true``): set to ``false`` to disable.
- ``HASS_MCP_REDACT_ALLOW``: comma-separated key names that must not be redacted,
  for example ``webhook_id``.
- ``HASS_MCP_REDACT_LOCATION`` (default ``false``): also hide GPS coordinates.
"""

import logging
import os
import re
from typing import Any

from app import config

REDACTED = "<redacted>"

_TRUE = ("true", "1", "yes", "on")


def _env_flag(name: str, default: str) -> bool:
    return os.environ.get(name, default).strip().lower() in _TRUE


def is_enabled() -> bool:
    """Return True unless redaction was switched off with HASS_MCP_REDACT=false."""
    return _env_flag("HASS_MCP_REDACT", "true")


def _allowed_keys() -> frozenset[str]:
    raw = os.environ.get("HASS_MCP_REDACT_ALLOW", "")
    return frozenset(k.strip().lower() for k in raw.split(",") if k.strip())


# A key is split into words (snake_case, kebab-case, camelCase). Any of these words
# marks the value as a credential.
_SECRET_WORDS = frozenset(
    {
        "password",
        "passwd",
        "pwd",
        "passphrase",
        "passcode",
        "secret",
        "secrets",
        "token",
        "tokens",
        "apikey",
        "credential",
        "credentials",
        "authorization",
        "cookie",
        "psk",
        "pskc",
        "pin",
        "usercode",
        "bearer",
        "jwt",
        "otp",
        "totp",
    }
)

# "<qualifier>_key" names. A bare "key" is too common to treat as a credential
# (translation_key, a key/value pair, ...).
_KEY_QUALIFIERS = frozenset(
    {
        "api",
        "private",
        "network",
        "encryption",
        "access",
        "secret",
        "security",
        "auth",
        "app",
        "client",
        "local",
        "master",
        "session",
        "shared",
        "signing",
        "ssh",
        "legacy",
        "authenticated",
        "unauthenticated",
        "control",
        "bind",
        "link",
        "install",
        "recovery",
        "license",
        "licence",
    }
)

# Whole key names that are credentials although no single word says so.
_SECRET_KEYS = frozenset(
    {
        "webhook_id",
        "cloudhook_url",
        "remote_ui_url",
        "pin_code",
        "user_code",
        "alarm_code",
        "lock_code",
        "stream_source",
        "still_image_url",
        "rtsp_url",
        "refresh_token_id",
        "client_secret",
        "push_token",
        "push_url",
        "auth",
    }
)

# Words that look like credentials but are measurements or labels.
_BENIGN_KEYS = frozenset(
    {
        "token_count",
        "tokens_used",
        "input_tokens",
        "output_tokens",
        "total_tokens",
        "max_tokens",
        "prompt_tokens",
        "completion_tokens",
        "password_required",
        "password_protected",
        "requires_password",
        "protected",
        "pin_required",
        "code_format",
        "code_arm_required",
        "code_disarm_required",
        "requires_code",
    }
)

_LOCATION_KEYS = frozenset(
    {"latitude", "longitude", "gps", "gps_accuracy", "lat", "lon", "lng", "location", "elevation"}
)

_WORD_SPLIT = re.compile(r"[^A-Za-z0-9]+|(?<=[a-z0-9])(?=[A-Z])")


def is_secret_key(key: str) -> bool:
    """Return True when a key names a credential.

    Args:
        key: A dictionary key, in any case style.
    """
    lowered = key.strip().lower()
    if not lowered or lowered in _BENIGN_KEYS or lowered in _allowed_keys():
        return False
    if lowered in _SECRET_KEYS:
        return True
    words = [w.lower() for w in _WORD_SPLIT.split(key) if w]
    if any(w in _SECRET_WORDS for w in words):
        # "has_password", "is_token_valid" style booleans are handled by the value
        # check in _redact_value: booleans are never replaced.
        return True
    return any(
        word in ("key", "keys") and index > 0 and words[index - 1] in _KEY_QUALIFIERS
        for index, word in enumerate(words)
    )


def _is_code_value(value: Any) -> bool:
    """An alarm or lock code: a short run of digits. Error codes are left alone."""
    if isinstance(value, bool):
        return False
    if isinstance(value, int):
        return value >= 1000
    return isinstance(value, str) and value.isdigit() and len(value) >= 3


_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    # Private key blocks.
    (
        re.compile(
            r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.DOTALL
        ),
        REDACTED,
    ),
    # Authorization headers.
    (re.compile(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]{8,}"), rf"\1 {REDACTED}"),
    # JSON Web Tokens (Home Assistant long-lived tokens are JWTs).
    (
        re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}"),
        REDACTED,
    ),
    # user:password@host in URLs.
    (re.compile(r"(?i)\b([a-z][a-z0-9+.-]*://)[^/\s:@\"']*:[^/\s@\"']+@"), rf"\1{REDACTED}@"),
    # Signed or authenticated query parameters.
    (
        re.compile(
            r"(?i)([?&](?:access_token|token|authsig|sig|signature|api_?key|apikey|key|"
            r"password|passwd|pwd|secret|auth|code|session|sessionid)=)[^&\s\"'<>]+"
        ),
        rf"\1{REDACTED}",
    ),
    # Webhook URLs: the ID is the only credential.
    (re.compile(r"(/api/webhook/)[A-Za-z0-9_.~-]{4,}"), rf"\1{REDACTED}"),
    # NAME=value or name: value in free text (logs, YAML, environment dumps).
    (
        re.compile(
            r"(?i)\b([A-Za-z0-9_.-]*(?:password|passwd|passphrase|secret|token|api[_-]?key|"
            r"access[_-]?token|refresh[_-]?token|auth[_-]?token|client[_-]?secret|"
            r"private[_-]?key|webhook[_-]?id)[A-Za-z0-9_.-]*"
            r"[\"']?\s*[=:]\s*[\"']?)(?!<redacted>)[^\s\"',;&}<]{3,}"
        ),
        rf"\1{REDACTED}",
    ),
)


def _own_secrets() -> list[str]:
    """Secrets this server was configured with: they must never appear in an answer."""
    candidates = [
        config.HA_TOKEN,
        config.VM_PASSWORD,
        config.VM_TOKEN,
        os.environ.get("HASS_MCP_OPENAI_API_KEY", ""),
        os.environ.get("HASS_MCP_COHERE_API_KEY", ""),
    ]
    return [c for c in candidates if c and len(c) >= 8]


def redact_text(text: str) -> str:
    """Replace credentials recognisable inside a string.

    Args:
        text: Any text: a value, a log, a rendered template.
    """
    if not text or len(text) < 8:
        return text
    for secret in _own_secrets():
        if secret in text:
            text = text.replace(secret, REDACTED)
    for pattern, replacement in _PATTERNS:
        text = pattern.sub(replacement, text)
    return text


def _redact_value(value: Any, key: str, secret: bool, location: bool) -> Any:
    secret = secret or (
        bool(key) and (is_secret_key(key) or (location and key.lower() in _LOCATION_KEYS))
    )
    if isinstance(value, dict):
        return {k: _redact_value(v, str(k), secret, location) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        items = [_redact_value(item, key, secret, location) for item in value]
        return items if isinstance(value, list) else tuple(items)
    if secret:
        # Booleans and empty values say nothing ("password": false).
        if value is None or isinstance(value, bool) or value == "":
            return value
        return REDACTED
    if key.lower() == "code" and _is_code_value(value):
        return REDACTED
    if isinstance(value, str):
        return redact_text(value)
    return value


def redact(value: Any) -> Any:
    """Return a copy of a tool result with credentials replaced.

    Dictionaries, lists and strings are processed at any depth. Other objects (images,
    numbers) are returned as they are. The input is never modified: results may be
    shared with a cache.

    Args:
        value: A tool or resource result.
    """
    if not is_enabled():
        return value
    return _redact_value(value, "", False, _env_flag("HASS_MCP_REDACT_LOCATION", "false"))


class RedactingFilter(logging.Filter):
    """Logging filter that removes credentials from log records."""

    def filter(self, record: logging.LogRecord) -> bool:
        """Rewrite the record's message; never drops a record."""
        if is_enabled():
            try:
                message = record.getMessage()
                cleaned = redact_text(message)
                if cleaned != message:
                    record.msg, record.args = cleaned, None
            except Exception:  # noqa: S110  # nosec B110 - logging must never fail
                pass
        return True


def install_log_redaction() -> None:
    """Attach the redacting filter to every handler of the root logger."""
    for handler in logging.getLogger().handlers:
        if not any(isinstance(f, RedactingFilter) for f in handler.filters):
            handler.addFilter(RedactingFilter())
