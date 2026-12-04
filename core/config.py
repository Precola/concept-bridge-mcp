"""Environment-backed paths shared by the server and core modules."""

from __future__ import annotations

import os
import platform
from pathlib import Path

from dotenv import dotenv_values, load_dotenv


PROJECT_ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = PROJECT_ROOT / ".env"
load_dotenv(ENV_FILE)
_DOTENV_VALUES = dotenv_values(ENV_FILE)


def _configured_value(*variables: str) -> str | None:
    """Prefer non-empty process environment values, then project .env values."""
    for source in (os.environ, _DOTENV_VALUES):
        for variable in variables:
            value = source.get(variable)
            if value is not None and str(value).strip():
                return str(value).strip()
    return None


def _configured_path(variable: str) -> Path | None:
    value = _configured_value(variable)
    if value is None:
        return None
    path = Path(os.path.expanduser(value))
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    return path.resolve()


def get_wiki_root_raw() -> str | None:
    """Return the configured Wiki value, including legacy variable support."""
    return _configured_value("WIKI_ROOT_DIR", "LOCAL_WIKI_DIR")


def get_wiki_root() -> Path | None:
    """Return the optional wiki path; a missing/non-directory path means no wiki."""
    raw_path = get_wiki_root_raw()
    if raw_path is None:
        return None
    path = Path(os.path.expanduser(raw_path))
    if not path.is_absolute():
        path = PROJECT_ROOT / path
    path = path.resolve()
    return path if path is not None and path.is_dir() else None


def get_output_dir() -> Path:
    """Return OUTPUT_DIR or an OS-specific writable per-user data directory."""
    configured = _configured_path("OUTPUT_DIR")
    if configured is not None:
        return configured
    return _default_output_dir().resolve()


def _default_output_dir(
    system: str | None = None,
    environ: dict[str, str] | None = None,
    home: Path | None = None,
) -> Path:
    """Choose a persistent, user-writable data location without relying on the package cache."""
    system = system or platform.system()
    environ = os.environ if environ is None else environ
    home = Path.home() if home is None else home

    if system == "Windows":
        base = Path(environ.get("LOCALAPPDATA") or home / "AppData" / "Local")
        return base / "ConceptBridge" / "workspace"
    if system == "Darwin":
        return home / "Library" / "Application Support" / "ConceptBridge" / "workspace"
    base = Path(environ.get("XDG_DATA_HOME") or home / ".local" / "share")
    return base / "conceptbridge" / "workspace"
