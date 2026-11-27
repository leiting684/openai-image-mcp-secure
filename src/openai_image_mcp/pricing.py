"""Official raster output estimates and usage-based list-price calculations."""

import json
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from fractions import Fraction
from importlib.resources import files
from math import ceil

from .policy import PolicyError, money

CATALOG = json.loads(files(__package__).joinpath("prices.json").read_text("utf-8"),
                     parse_float=Decimal)


def rate(model, item):
    return int(CATALOG["models"][model][item] * 1000)  # nano-USD per token


def output_quote(family, size, quality):
    """Return estimated output nano-USD per image; auto uses a conservative envelope."""
    if family in CATALOG["legacy_output_usd"]:
        table = CATALOG["legacy_output_usd"][family]
        if size != "auto" and size not in CATALOG["sizes"]:
            raise PolicyError("Unsupported size for this model.")
        if quality != "auto" and quality not in table:
            raise PolicyError("Unsupported quality for this model.")
        return max(money(price) for q, row in table.items() for s, price in zip(CATALOG["sizes"], row)
                   if quality in ("auto", q) and size in ("auto", s))
    grid = CATALOG["grids"][family]
    if quality != "auto" and quality not in grid:
        raise PolicyError("Unsupported quality for this model.")
    # For auto size, a square grid and the maximum legal pixel count bound the calculator.
    w, h = (1, 1) if size == "auto" else map(int, size.split("x"))
    pixels = 8_294_400 if size == "auto" else w * h
    def tokens(q, edge):
        short = round(Fraction(edge * min(w, h), max(w, h)))
        base = ceil(Fraction(edge * short * (2_000_000 + pixels), 4_000_000))
        factor = CATALOG["output_multipliers"].get(family, {}).get(q, 1)
        return int((Decimal(base) * factor).to_integral_value(rounding=ROUND_HALF_UP))
    return max(tokens(q, edge) for q, edge in grid.items() if quality in ("auto", q))


@dataclass(frozen=True)
class Quote:
    output: int | None
    planning: int | None
    total: int | None
    reason: str


def quote(model, size, quality, n, prompt_bytes, references):
    entry = CATALOG["models"].get(model)
    if not entry:
        return Quote(None, None, None, "No verified price for this exact model.")
    family = entry["family"]
    output = output_quote(family, size, quality)
    if family in CATALOG["grids"]:
        output *= rate(model, "image_out")
    output *= n
    # One UTF-8 byte per token is a conservative prompt allowance, not measured usage.
    # Budget for repeated input on each image as well.
    planning = output + prompt_bytes * rate(model, "text_in") * n
    if references:
        return Quote(output, planning, None, "Reference and mask input tokens are unknown before the edit.")
    return Quote(output, planning, planning, "Official output calculator/table plus a UTF-8 byte prompt allowance per image. Auto uses the largest applicable output estimate.")


def usage_cost(model, data):
    """Reject unrecognized billing dimensions and inconsistent or coerced counters."""
    if not isinstance(data, dict) or data.keys() - {
        "input_tokens", "output_tokens", "total_tokens", "input_tokens_details", "output_tokens_details"
    }:
        return None
    try:
        inputs = data["input_tokens_details"]
        outputs = data.get("output_tokens_details")
        if outputs is None:
            if CATALOG["models"][model]["text_out"] is not None:
                return None
            outputs = {"text_tokens": 0, "image_tokens": data["output_tokens"]}
        fields = {"text_tokens", "image_tokens"}
        if not all(isinstance(d, dict) and d.keys() == fields for d in (inputs, outputs)):
            return None
        counts = [data["total_tokens"], data["input_tokens"], data["output_tokens"], *inputs.values(), *outputs.values()]
        if any(type(v) is not int or not 0 <= v <= 1_000_000_000 for v in counts):
            return None
        if (sum(inputs.values()) != data["input_tokens"] or sum(outputs.values()) != data["output_tokens"]
                or data["input_tokens"] + data["output_tokens"] != data["total_tokens"] or not data["output_tokens"]):
            return None
        if outputs["text_tokens"] and CATALOG["models"][model]["text_out"] is None:
            return None
        return (inputs["text_tokens"] * rate(model, "text_in") + inputs["image_tokens"] * rate(model, "image_in")
                + outputs["image_tokens"] * rate(model, "image_out")
                + (outputs["text_tokens"] * rate(model, "text_out") if outputs["text_tokens"] else 0))
    except (KeyError, TypeError):
        return None


def safe_usage(data):
    """Keep numeric API usage verbatim. Discard unexpected string payloads and arbitrary keys."""
    fields = {"input_tokens", "output_tokens", "total_tokens", "text_tokens", "image_tokens", "cached_tokens",
              "input_tokens_details", "output_tokens_details", "reasoning_tokens"}
    if not isinstance(data, dict):
        return None
    return {k: safe_usage(v) if isinstance(v, dict) else v if type(v) is int and abs(v) < 2**63 else None
            for k, v in data.items() if k in fields}
