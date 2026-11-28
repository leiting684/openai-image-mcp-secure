"""Guard the two paid SDK methods at dispatch, after local validation and before I/O."""

import re
from dataclasses import dataclass

import openai

from . import ledger, pricing
from .policy import PolicyError


def safe_provider_id(value):
    return value if isinstance(value, str) and re.fullmatch(r"req_[A-Za-z0-9_-]{1,100}", value) else None


def api_problem(err):
    if isinstance(err, openai.APITimeoutError):
        return "OpenAI timed out; processing and charges require verification."
    if isinstance(err, openai.AuthenticationError):
        return "OpenAI rejected the stored API key. Run manage.py key to replace it."
    if isinstance(err, openai.APIStatusError):
        return f"OpenAI returned HTTP {err.status_code}. Check access, request options and platform billing."
    return "OpenAI connection or response failed; verify the request before retrying."


@dataclass
class MeteredImages:
    client: object
    source: str | None
    retry_id: str | None = None
    request_id: str | None = None

    response_received: bool = False
    saved: bool = False

    def send(self, operation, kwargs):
        model = kwargs["model"]
        n, size, quality = kwargs.get("n", 1), kwargs.get("size", "auto"), kwargs.get("quality", "auto")
        estimate = pricing.quote(model, size, quality, n, len(kwargs["prompt"].encode("utf-8")), operation == "edit")
        endpoint = getattr(self.client.images, operation)
        self.request_id = ledger.admit(operation, model, size, quality, n, estimate, self.source, retry_id=self.retry_id,
                                       key_source=getattr(self.client, "image_mcp_key_source", None))
        try:
            response = endpoint(**kwargs, extra_headers={"X-Client-Request-Id": self.request_id})
        except openai.APIError as err:
            reason = api_problem(err)
            ledger.outcome(self.request_id, error=reason, delivery="unconfirmed")
            raise PolicyError(f"{reason} Request {self.request_id} remains reserved.") from None
        self.response_received = True
        usage = getattr(response, "usage", None)
        if hasattr(usage, "model_dump"):
            usage = usage.model_dump(exclude_unset=True)
        cost = pricing.usage_cost(model, usage) if getattr(response, "svg_usage", None) is None else None
        ledger.received(self.request_id, pricing.safe_usage(usage), cost,
                        safe_provider_id(getattr(response, "_request_id", None)))
        return response

    def generate(self, **kwargs):
        return self.send("generate", kwargs)

    def edit(self, **kwargs):
        return self.send("edit", kwargs)
