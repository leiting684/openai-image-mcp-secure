"""Test-only launcher using the installed OpenAI SDK with an in-memory HTTP transport."""

import base64
import io
import os
import time

import httpx2
import openai
from PIL import Image

from openai_image_mcp import server


def respond(request):
    if request.url.path != "/v1/images/generations":
        raise AssertionError("Unexpected endpoint")
    if os.environ.get("FIXTURE_DENY"):
        return httpx2.Response(401, json={"error": {"message": "sk-synthetic-redaction-marker"}})
    time.sleep(0.8)
    data = io.BytesIO()
    Image.new("RGB", (16, 16)).save(data, "PNG")
    return httpx2.Response(200, json={"created": 1, "data": [{"b64_json": base64.b64encode(data.getvalue()).decode()}],
        "usage": {"input_tokens": 1, "input_tokens_details": {"image_tokens": 0, "text_tokens": 1},
                  "output_tokens": 10, "total_tokens": 11}}, headers={"x-request-id": "req_mock_stdio"})


def client():
    return openai.OpenAI(api_key="sk-synthetic-redaction-marker", base_url="https://api.openai.com/v1", max_retries=0,
                         http_client=httpx2.Client(transport=httpx2.MockTransport(respond)))


if __name__ == "__main__":
    server._client = client
    server.main()
