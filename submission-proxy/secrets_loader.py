"""Helpers for loading secrets from files (preferred) or env vars (fallback)."""

import os
from typing import Optional


def load_secret(file_env_var: str, fallback_env_var: str = "") -> Optional[str]:
    """Load a secret value, preferring a file path over an env var.

    Args:
        file_env_var: Name of an env var that, if set, points to a file containing the secret.
        fallback_env_var: Name of an env var to fall back to if the file is not available.

    Returns:
        The secret value, or an empty string if neither source produced one.
        Returns ``None`` only if both ``file_env_var`` and ``fallback_env_var`` are empty.
    """
    secret_path = os.environ.get(file_env_var, "")
    if secret_path and os.path.exists(secret_path):
        with open(secret_path, "r", encoding="utf-8") as f:
            return f.read().strip()
    if fallback_env_var:
        return os.environ.get(fallback_env_var, "")
    return None
