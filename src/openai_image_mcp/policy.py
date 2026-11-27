"""Owner-managed local policy. Read once per operation; MCP exposes no setters."""

import json
import os
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path

UNIT = 1_000_000_000  # integer nano-USD in SQLite
MAX_USD = 1_000_000


class PolicyError(ValueError):
    pass


def data_dir() -> Path:
    if os.name == "nt":
        from .settings import known_folder
        base = Path(os.environ.get("LOCALAPPDATA") or known_folder("localappdata"))
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
    if not base.is_absolute():
        raise PolicyError("An absolute local data directory is required.")
    return base / "openai-image-mcp-secure"


def money(value: object) -> int:
    if not isinstance(value, (str, int, Decimal)) or isinstance(value, bool):
        raise PolicyError("USD limits require a decimal string.")
    try:
        amount = Decimal(value)
        if amount.is_finite() and 0 <= amount <= MAX_USD and amount.as_tuple().exponent >= -9:
            return int(amount * UNIT)
    except (InvalidOperation, ValueError):
        pass
    raise PolicyError("Invalid USD amount; use up to nine decimal places.")


def usd(nano: int | None) -> str | None:
    return None if nano is None else format(Decimal(nano) / UNIT, "f")


@dataclass(frozen=True)
class Policy:
    per_call: int = 0
    daily: int = 0
    monthly: int = 0
    daily_calls: int = 0
    max_images: int = 1
    models: tuple[str, ...] = ("gpt-image-2.6-flare",)
    read_dirs: tuple[Path, ...] = ()
    output: Path | None = None
    allow_unpriced_inputs: bool = False

    @classmethod
    def load(cls) -> 'Policy':
        path = data_dir() / "policy.json"
        try:
            values = json.loads(path.read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            return cls()
        except (ValueError, OSError):
            raise PolicyError("Cannot read private policy.json; image requests are blocked.") from None
        expected = {"per_call_usd", "daily_usd", "monthly_usd", "daily_calls", "max_images",
                    "models", "read_dirs", "output_dir", "allow_unpriced_inputs"}
        if not isinstance(values, dict) or values.keys() - expected:
            raise PolicyError("Unknown field or invalid policy.json.")

        def count(name, default, maximum):
            value = values.get(name, default)
            if type(value) is not int or not 0 <= value <= maximum:
                raise PolicyError(f"Invalid {name} limit.")
            return value

        models = values.get("models", list(cls.models))
        roots = values.get("read_dirs", [])
        if not isinstance(models, list) or any(not isinstance(m, str) for m in models):
            raise PolicyError("models must be a list of exact model IDs.")
        if not isinstance(roots, list):
            raise PolicyError("read_dirs must be a list of absolute local directories.")
        allow = values.get("allow_unpriced_inputs", False)
        if type(allow) is not bool:
            raise PolicyError("allow_unpriced_inputs must be a boolean.")
        return cls(money(values.get("per_call_usd", 0)), money(values.get("daily_usd", 0)),
                   money(values.get("monthly_usd", 0)), count("daily_calls", 0, 100000),
                   count("max_images", 1, 4), tuple(models), tuple(directory(p) for p in roots),
                   directory(values["output_dir"]) if "output_dir" in values else None, allow)


def directory(value) -> Path:
    if not isinstance(value, str) or not value:
        raise PolicyError("Use a dedicated absolute local directory.")
    path = Path(value)
    if (not path.is_absolute() or path == Path(path.anchor) or path == Path.home()
            or str(path).startswith(("\\\\", "//")) or ".." in path.parts):
        raise PolicyError("Use a dedicated absolute local directory.")
    return path
