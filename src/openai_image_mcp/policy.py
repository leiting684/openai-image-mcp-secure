"""Owner-managed local policy. Read once per operation; MCP exposes no setters."""

import json
import os
from dataclasses import asdict, dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path

UNIT = 1_000_000_000  # integer nano-USD in SQLite
MAX_USD = 1_000_000
CLIENTS = ("antigravity", "amazon_quick", "dsh", "workbuddy")
LIMIT_FIELDS = {"per_call_usd": "per_call", "daily_usd": "daily", "monthly_usd": "monthly",
                "daily_calls": "daily_calls", "max_images": "max_images"}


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


def canonical_client(label):
    return "amazon_quick" if label == "amazon-quick" else label


@dataclass(frozen=True)
class BudgetLimits:
    per_call: int = 0
    daily: int = 0
    monthly: int = 0
    daily_calls: int = 0
    max_images: int = 1

    @classmethod
    def parse(cls, values, ceiling=None):
        limits = {}
        for key, attr in LIMIT_FIELDS.items():
            if key not in values:
                if ceiling is not None:
                    limits[attr] = getattr(ceiling, attr)
                continue
            value = values[key]
            if key.endswith("_usd"):
                value = money(value)
            else:
                maximum = 4 if key == "max_images" else 100000
                if type(value) is not int or not 0 <= value <= maximum:
                    raise PolicyError(f"Invalid {key} limit.")
            limits[attr] = value if ceiling is None else min(value, getattr(ceiling, attr))
        return cls(**limits)


@dataclass(frozen=True)
class Policy(BudgetLimits):
    models: tuple[str, ...] = ("gpt-image-2.6-flare",)
    read_dirs: tuple[Path, ...] = ()
    output: Path | None = None
    allow_unpriced_inputs: bool = False
    allow_all_local_references: bool = False
    client_limits: dict[str, BudgetLimits] = field(default_factory=dict)

    def limits_for(self, client):
        return self.client_limits.get(canonical_client(client), self)

    @classmethod
    def load(cls) -> 'Policy':
        path = data_dir() / "policy.json"
        try:
            values = json.loads(path.read_text(encoding="utf-8-sig"))
        except FileNotFoundError:
            return cls()
        except (ValueError, OSError):
            raise PolicyError("Cannot read private policy.json; image requests are blocked.") from None
        return cls.from_dict(values)

    @classmethod
    def from_dict(cls, values) -> 'Policy':
        expected = {*LIMIT_FIELDS, "client_limits",
                    "models", "read_dirs", "output_dir", "allow_unpriced_inputs", "allow_all_local_references"}
        if not isinstance(values, dict) or values.keys() - expected:
            raise PolicyError("Unknown field or invalid policy.json.")

        shared = BudgetLimits.parse(values)
        groups = values.get("client_limits", {})
        if not isinstance(groups, dict) or groups.keys() - set(CLIENTS):
            raise PolicyError("Unknown client or invalid client_limits.")
        clients = {}
        for client, overrides in groups.items():
            if not isinstance(overrides, dict) or overrides.keys() - LIMIT_FIELDS.keys():
                raise PolicyError(f"Invalid budget fields for {client}.")
            if overrides:
                clients[client] = BudgetLimits.parse(overrides, ceiling=shared)

        def flag(name):
            value = values.get(name, False)
            if type(value) is not bool:
                raise PolicyError(f"{name} must be a boolean.")
            return value

        models = values.get("models", list(cls.models))
        roots = values.get("read_dirs", [])
        if not isinstance(models, list) or any(not isinstance(m, str) for m in models):
            raise PolicyError("models must be a list of exact model IDs.")
        if not isinstance(roots, list):
            raise PolicyError("read_dirs must be a list of absolute local directories.")
        all_references = flag("allow_all_local_references")
        if all_references and os.name != "nt":
            raise PolicyError("Reading references across all local drives requires Windows drive type checks.")
        return cls(**asdict(shared), models=tuple(models), read_dirs=tuple(directory(p) for p in roots),
                   output=directory(values["output_dir"]) if "output_dir" in values else None,
                   allow_unpriced_inputs=flag("allow_unpriced_inputs"),
                   allow_all_local_references=all_references, client_limits=clients)


def directory(value) -> Path:
    if not isinstance(value, str) or not value:
        raise PolicyError("Use a dedicated absolute local directory.")
    path = Path(value)
    if (not path.is_absolute() or path == Path(path.anchor) or path == Path.home()
            or str(path).startswith(("\\\\", "//")) or ".." in path.parts):
        raise PolicyError("Use a dedicated absolute local directory.")
    return path
