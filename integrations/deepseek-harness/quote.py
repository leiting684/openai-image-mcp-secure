"""Compute a quote without opening the ledger, images or credentials."""
import json
import sys
from openai_image_mcp import capabilities, pricing
from openai_image_mcp.policy import Policy, data_dir, usd

model, size, quality, count, length, background, fmt, refs, fidelity, mask = sys.argv[1:]
n, length, refs = int(count), int(length), int(refs)
if not (data_dir() / "policy.json").is_file():
    raise ValueError("Missing policy")
policy = Policy.load()
if model not in policy.models or model not in pricing.CATALOG["models"] or n > policy.max_images or not 0 < length <= 128000:
    raise ValueError("No approved estimate")
capabilities.ImageOptions(size, quality, background, fmt, n, refs or None, fidelity).check(model)
quote = pricing.quote(model, size, quality, n, length, refs + int(mask))
print(json.dumps({"total": usd(quote.total)}))
