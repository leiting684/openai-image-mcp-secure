"""Owner preferences for model, image folder and trigger mode."""

import json
import os
from pathlib import Path
from typing import Any


def settings_path() -> Path:
    if configured := os.environ.get("OPENAI_IMAGE_MCP_SETTINGS"):
        return Path(configured)
    from .policy import data_dir
    return data_dir() / "settings.json"


def read_settings() -> dict[str, Any]:
    try:
        data = json.loads(settings_path().read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def settings_problem() -> str | None:
    """Says why the settings file can't be used, if it exists but is damaged."""
    path = settings_path()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, json.JSONDecodeError) as err:
        return f"{path} can't be read ({err}); using defaults until it's fixed or deleted."
    if not isinstance(data, dict):
        return f"{path} isn't a settings object; using defaults until it's fixed or deleted."
    return None


def _write(settings: dict[str, Any]) -> None:
    path = settings_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8")


def save_setting(name: str, value: Any) -> None:
    settings = read_settings()
    settings[name] = value
    _write(settings)


def clear_setting(name: str) -> None:
    settings = read_settings()
    if settings.pop(name, None) is not None:
        _write(settings)


def known_folder(name: str) -> Path:
    """The user's real Desktop or Pictures folder, even when Windows has moved it (for
    example, into OneDrive)."""
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes

        csidl = {"desktop": 0x0010, "pictures": 0x0027, "localappdata": 0x001c}[name]  # CSIDL_DESKTOPDIRECTORY, CSIDL_MYPICTURES
        buffer = ctypes.create_unicode_buffer(wintypes.MAX_PATH)
        if ctypes.windll.shell32.SHGetFolderPathW(None, csidl, None, 0, buffer) == 0 and buffer.value:
            return Path(buffer.value)
    return Path.home() / {"desktop": "Desktop", "pictures": "Pictures", "localappdata": "AppData/Local"}[name]


TRIGGER_MODES = ("implicit", "explicit")


def trigger_mode() -> str:
    """"implicit" (the client uses the tool whenever an image would help) or "explicit"
    (only when the user asks for an OpenAI image by name)."""
    mode = read_settings().get("trigger")
    return mode if mode in TRIGGER_MODES else "implicit"
