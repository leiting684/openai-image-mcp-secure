import json
from email import policy
from email.parser import BytesParser
from uuid import uuid4

import httpx2
import pytest
from mcp.server.mcpserver.exceptions import ToolError
from PIL import Image

from openai_image_mcp import key, ledger, server
from test_budget import MODEL, USAGE, configure
from test_images import fake_response, png_bytes


def test_sdk_generation_and_masked_edit_over_httpx2(monkeypatch, tmp_path):
    out = tmp_path / "out"
    configure(output_dir=str(out), read_dirs=[str(tmp_path)], allow_unpriced_inputs=True)
    key.save_api_key("fixture-sdk-transport")
    raster = png_bytes((16, 16))
    mask = tmp_path / "mask.png"
    Image.new("RGBA", (16, 16), (0, 0, 0, 0)).save(mask)
    generation, edit = str(uuid4()), str(uuid4())
    calls = []

    def respond(transport, request):
        calls.append(request.url.path)
        assert request.method == "POST"
        if request.url.path == "/v1/images/generations":
            assert request.headers["x-client-request-id"] == generation
            assert json.loads(request.read()) == {"model": MODEL, "prompt": "generate",
                                                  "quality": "low", "size": "1024x1024"}
        else:
            assert request.url.path == "/v1/images/edits"
            assert request.headers["x-client-request-id"] == edit
            header = ("Content-Type: " + request.headers["content-type"] + "\r\n\r\n").encode("ascii")
            form = BytesParser(policy=policy.default).parsebytes(header + request.read())
            parts = {p.get_param("name", header="content-disposition"): p for p in form.iter_parts()}
            assert set(parts) == {"model", "image", "mask", "prompt", "quality", "size"}
            assert parts["image"].get_content_type() == parts["mask"].get_content_type() == "image/png"
            assert parts["image"].get_payload(decode=True) == raster
            assert parts["mask"].get_filename() == "mask.png" and parts["mask"].get_payload(decode=True) == mask.read_bytes()
        return httpx2.Response(200, headers={"x-request-id": "req_sdk_fixture"}, json={
            "created": 1, "usage": USAGE, "data": [{"b64_json": fake_response(data=raster).data[0].b64_json}]})

    monkeypatch.setattr(httpx2.HTTPTransport, "handle_request", respond)
    server.generate_image("generate", model=MODEL, size="1024x1024", quality="low", request_id=generation)
    source, = out.glob("*.png")
    server.edit_image("edit", [str(source)], mask_path=str(mask), model=MODEL, size="1024x1024",
                      quality="low", request_id=edit)
    assert calls == ["/v1/images/generations", "/v1/images/edits"]
    assert len(list(out.glob("*.png"))) == 2
    for request_id in (generation, edit):
        row, = ledger.usage(request_id)
        assert row["usage"] == USAGE and row["provider_id"] == "req_sdk_fixture"
        assert row["status"] == "settled" and row["calculated_usd"] == "0.000676" and row["held_usd"] == "0"


def test_sdk_retryable_error_is_sent_once_and_redacted(monkeypatch, tmp_path, caplog):
    configure(output_dir=str(tmp_path / "out"))
    marker = "synthetic-sdk-error-secret"
    key.save_api_key(marker)
    attempts = []
    def limit(transport, request):
        attempts.append(request.url.path)
        return httpx2.Response(429, headers={"retry-after": "0"}, json={"error": {"message": marker}})
    monkeypatch.setattr(httpx2.HTTPTransport, "handle_request", limit)
    with pytest.raises(ToolError, match="HTTP 429") as failure:
        server.generate_image("fixture", model=MODEL, size="1024x1024", quality="low")
    assert attempts == ["/v1/images/generations"]
    row, = ledger.usage()
    assert row["status"] == "pending" and row["held_usd"] == "1" and row["delivery"] == "unconfirmed"
    assert marker not in str(failure.value) + json.dumps(row) + caplog.text
