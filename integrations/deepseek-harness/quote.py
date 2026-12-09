"""Compute a quote without opening the ledger, images or credentials."""
import json
import sys
from openai_image_mcp import capabilities, pricing
from openai_image_mcp.policy import Policy, data_dir, usd

if not (data_dir() / "policy.json").is_file():
    raise ValueError("Missing policy")
policy = Policy.load()
if sys.argv[1:] == ["--self-test"]:
    probe = pricing.quote("gpt-image-2.6-flare", "1024x1024", "low", 1, 1, 0)
    if not probe.total:
        raise ValueError("Price self-test failed")
    sys.exit(0)

model, size, quality, count, length, background, fmt, refs, fidelity, mask = sys.argv[1:]
n, length, refs = int(count), int(length), int(refs)
limits = policy.limits_for("dsh")
if model not in policy.models or model not in pricing.CATALOG["models"] or n > limits.max_images or not 0 < length <= 128000:
    raise ValueError("No approved estimate")
capabilities.ImageOptions(size, quality, background, fmt, n, refs or None, fidelity).check(model)
quote = pricing.quote(model, size, quality, n, length, refs + int(mask))
if quote.planning is None or quote.planning > limits.per_call:
    raise ValueError("Estimate exceeds the permitted per-call budget")
result = {"total": usd(quote.total)}
if (quote.total is None and refs > 0 and policy.allow_unpriced_inputs
        and quote.planning > 0):
    result["reference_input"] = {
        "text_and_output_usd": usd(quote.planning),
        "reservation_usd": usd(limits.per_call),
    }
print(json.dumps(result))
