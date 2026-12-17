"""Secret redaction for every string that enters a report.

Reports are meant to be pasted into PRs and chats, so evidence is scrubbed of
URL credentials, well-known key formats and the literal value of any
secret-named environment variable. ``find_secrets`` is the validator's check.
"""

from __future__ import annotations

import os
import re
from typing import Mapping, Optional

MASK = "***"
_SECRET_NAME = re.compile(r"(KEY|TOKEN|SECRET|PASSWORD|PASSWD|DATABASE_URL|DSN|CREDENTIAL)", re.I)
_PATTERNS = (
    re.compile(r"(?<=://)[^/\s:@]+:[^/\s@]+(?=@)"),             # scheme://user:pass@host
    re.compile(r"\bsk-(?:ant-|proj-)?[A-Za-z0-9_-]{16,}"),      # OpenAI / Anthropic style
    re.compile(r"\bAIza[0-9A-Za-z_-]{20,}"),                    # Google API keys
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"),                # GitHub tokens
    re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"),              # Slack tokens
    re.compile(r"(?i)(?<=bearer )[A-Za-z0-9._~+/=-]{12,}"),     # bearer credentials
)


# Names that match _SECRET_NAME but hold a location or a config key name, not a secret
# (CLAUDE_SESSION_INGRESS_TOKEN_FILE, GIT_CONFIG_KEY_0). Masking them would mangle paths in
# evidence and could fail validation on ordinary text.
_NOT_SECRET_NAME = re.compile(r"(_FILE|_PATH|_DIR)$|^GIT_CONFIG_KEY_\d+$", re.I)
MIN_SECRET_LENGTH = 8


def _env_secrets(env: Optional[Mapping[str, str]]) -> list[str]:
    env = os.environ if env is None else env
    values = {v for k, v in env.items()
              if _SECRET_NAME.search(k) and not _NOT_SECRET_NAME.search(k) and len(v.strip()) >= MIN_SECRET_LENGTH}
    return sorted(values, key=len, reverse=True)


def redact(text: str, env: Optional[Mapping[str, str]] = None) -> str:
    for value in _env_secrets(env):
        text = text.replace(value, MASK)
    for pattern in _PATTERNS:
        text = pattern.sub(MASK, text)
    return text


def find_secrets(text: str, env: Optional[Mapping[str, str]] = None) -> list[str]:
    """Names of the rules a string still trips; empty means clean."""
    hits = [f"pattern:{i}" for i, p in enumerate(_PATTERNS) if p.search(text)]
    hits += ["env-value" for v in _env_secrets(env) if v in text][:1]
    return hits
