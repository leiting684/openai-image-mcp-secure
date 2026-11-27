import json
import os
import subprocess
import sys
from datetime import datetime
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from uuid import uuid4

import httpx2
import openai
import pytest
from mcp.server.mcpserver.exceptions import ToolError

from openai_image_mcp import images, key, ledger, pricing, server
from openai_image_mcp.policy import Policy, PolicyError, data_dir, money
from test_images import fake_response, png_bytes

MODEL = "gpt-image-2.6-flare"
SECRET = "a-private-synthetic-sentinel"
USAGE = {"input_tokens": 11, "input_tokens_details": {"image_tokens": 7, "text_tokens": 4},
         "output_tokens": 20, "total_tokens": 31}


def configure(**changes):
    policy = {"models": [MODEL, "gpt-image-1-mini"], "per_call_usd": "1", "daily_usd": "2",
              "monthly_usd": "5", "daily_calls": 10, "max_images": 2}
    policy.update(changes)
    (data_dir() / "policy.json").write_text(json.dumps(policy), "utf-8")


def reserve(retry_id=None):
    estimate = pricing.quote(MODEL, "1024x1024", "low", 1, 4, 0)
    return ledger.admit("generate", MODEL, "1024x1024", "low", 1, estimate, None, retry_id=retry_id)


@pytest.mark.parametrize(("model", "expected"), [(MODEL, 676000), ("gpt-image-1-mini", 185500)])
def test_real_usage_categories_and_distinct_rates(model, expected):
    assert pricing.usage_cost(model, USAGE) == expected


@pytest.mark.parametrize("change", [
    {"total_tokens": 32}, {"output_tokens": True}, {"input_tokens": -1},
    {"input_tokens_details": []}, {"future_fee": 1}, {"output_tokens": "20"},
    {"output_tokens_details": {"text_tokens": 1, "image_tokens": 19}},
    {"input_tokens_details": {"text_tokens": 4, "image_tokens": 7, "cached_tokens": 2}},
])
def test_unpriced_or_malformed_usage_is_unknown(change):
    assert pricing.usage_cost(MODEL, USAGE | change) is None


def test_documented_text_output_uses_its_own_rate():
    usage = USAGE | {"output_tokens_details": {"text_tokens": 2, "image_tokens": 18}}
    assert pricing.usage_cost("gpt-image-1.5", usage) == 672000


def test_calculator_and_estimate_tool():
    configure()
    result = server.estimate_image_cost(MODEL, "1024x1024", "low", 2, "A猫")
    assert result["output_estimate_usd"] == "0.04938"
    assert result["estimated_usd"] == "0.04942" and result["allowed"]
    assert result["confidence"] == "estimated" and not ledger.usage()
    edit = server.estimate_image_cost(MODEL, "1024x1024", "low", 1, "a", 1)
    assert edit["confidence"] == "unknown" and edit["estimated_usd"] is None and not edit["allowed"]
    assert not server.estimate_image_cost("unpriced", prompt="a")["allowed"]


@pytest.mark.parametrize(("changes", "message"), [
    ({"per_call_usd": "0.001"}, "Per-call"), ({"daily_usd": "0.5"}, "Daily USD"),
    ({"monthly_usd": "0.5"}, "Monthly USD"), ({"daily_calls": 0}, "Daily call"),
    ({"max_images": 0}, "Image count"), ({"models": ["different"]}, "allowlist"),
])
def test_admission_denies_before_dispatch(changes, message):
    configure(**changes)
    with pytest.raises(PolicyError, match=message):
        reserve()
    assert not ledger.usage()


def test_atomic_reservation_replay_rollover_and_reconciliation(monkeypatch):
    configure(daily_usd="1")
    request_id = reserve(str(uuid4()))
    with pytest.raises(PolicyError, match="already exists"):
        reserve(request_id)
    monkeypatch.setattr(ledger, "utc_now", lambda: "2028-01-01T00:00:00+00:00")
    with pytest.raises(PolicyError, match="Daily USD"):
        reserve()
    ledger.reconcile(request_id, money("0.02"))
    with pytest.raises(PolicyError):
        ledger.reconcile(request_id, 0)
    assert ledger.budget()["daily_available_usd"] == "1"
    assert ledger.usage()[0]["reconciled_usd"] == "0.02"
    assert reserve() != request_id


@pytest.mark.parametrize("value", ["-0.1", "NaN", "Infinity", "0.0000000001", True, 0.25])
def test_invalid_budget_values(value):
    configure(daily_usd=value)
    with pytest.raises(PolicyError):
        Policy.load()


def test_broken_policy_fails_closed():
    (data_dir() / "policy.json").write_text("{", "utf-8")
    with pytest.raises(PolicyError):
        reserve()


def test_overrun_records_full_charge_and_stops_future_dispatch():
    configure()
    request = reserve()
    ledger.received(request, USAGE, money("1.10"), None)
    assert ledger.usage(request)[0]["calculated_usd"] == "1.1"
    with pytest.raises(PolicyError, match="reconciliation"):
        reserve()
    ledger.reconcile(request, money("1.1"))
    assert ledger.budget()["unresolved_overruns"] == 0


class MockEndpoint:
    def __init__(self, outcome):
        self.calls = []
        self.outcome = outcome

    def generate(self, **kwargs):
        self.calls.append(kwargs)
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome

    edit = generate


def install_mock(monkeypatch, endpoint):
    monkeypatch.setattr(server, "_client", lambda: SimpleNamespace(images=endpoint))


@pytest.mark.parametrize("model", [MODEL, "gpt-image-1-mini"])
def test_generate_and_edit_flow(monkeypatch, tmp_path, model):
    configure(output_dir=str(tmp_path / "out"), allow_unpriced_inputs=True)
    response = fake_response()
    response.usage = USAGE
    response._request_id = "req_test_123"
    endpoint = MockEndpoint(response)
    install_mock(monkeypatch, endpoint)
    request = str(uuid4())
    result = server.generate_image(SECRET, "1024x1024", "low", model=model, request_id=request)
    assert request in result[0] and len(result) == 2 and SECRET not in result[0]
    source = next((tmp_path / "out").glob("*.png"))
    edit = server.edit_image("change color", [str(source)], mask_path=str(source), size="1536x1024",
                             quality="medium", model=model)
    assert "-v2.png" in edit[0] and len(endpoint.calls) == 2
    assert endpoint.calls[1]["image"][1] == source.read_bytes()
    assert "mask" in endpoint.calls[1]
    assert endpoint.calls[0]["extra_headers"]["X-Client-Request-Id"] == request
    with pytest.raises(ToolError, match="already exists"):
        server.generate_image(SECRET, model=model, request_id=request)
    row = ledger.usage(request)[0]
    assert row["usage"] == USAGE and row["confidence"] == "usage_based"
    assert row["estimate_usd"] != row["calculated_usd"] and row["held_usd"] == "0"
    assert row["provider_id"] == "req_test_123" and row["delivery"] == "saved"
    assert SECRET not in json.dumps(ledger.usage())


@pytest.mark.parametrize("usage", [None, {"input_tokens": SECRET}, {"total_tokens": -1}])
def test_missing_usage_preserves_image_and_hold(monkeypatch, tmp_path, usage):
    configure(output_dir=str(tmp_path / "out"))
    response = fake_response()
    response.usage = usage
    install_mock(monkeypatch, MockEndpoint(response))
    assert len(server.generate_image("sample", model=MODEL)) == 2
    row = ledger.usage()[0]
    assert row["status"] == "review" and row["held_usd"] == "1" and row["calculated_usd"] is None
    assert row["confidence"] == "estimated" and SECRET not in json.dumps(row)


def test_failed_save_keeps_usage(monkeypatch, tmp_path):
    configure(output_dir=str(tmp_path / "out"))
    response = fake_response(data=b"invalid")
    response.usage = USAGE
    install_mock(monkeypatch, MockEndpoint(response))
    with pytest.raises(ToolError):
        server.generate_image("sample", model=MODEL)
    assert ledger.usage()[0]["calculated_usd"] == "0.000676"
    assert ledger.usage()[0]["delivery"] != "saved"


@pytest.mark.parametrize("kind", ["timeout", "auth", "invalid"])
def test_remote_error_never_leaks_or_releases(monkeypatch, caplog, kind):
    configure()
    req = httpx2.Request("POST", "https://api.openai.com/v1/images/generations")
    if kind == "timeout":
        error = openai.APITimeoutError(request=req)
    else:
        cls, status = (openai.AuthenticationError, 401) if kind == "auth" else (openai.BadRequestError, 400)
        error = cls(SECRET, response=httpx2.Response(status, request=req), body={"message": SECRET})
    endpoint = MockEndpoint(error)
    install_mock(monkeypatch, endpoint)
    with pytest.raises(ToolError) as failure:
        server.generate_image(SECRET, model=MODEL)
    row = ledger.usage()[0]
    assert row["status"] == "pending" and row["held_usd"] == "1" and len(endpoint.calls) == 1
    assert SECRET not in str(failure.value) + caplog.text + json.dumps(row)


def test_source_and_mask_must_be_inside_roots(monkeypatch, tmp_path):
    approved = tmp_path / "allowed"
    approved.mkdir()
    configure(output_dir=str(approved), allow_unpriced_inputs=True)
    source = approved / "source.png"
    source.write_bytes(png_bytes())
    other = tmp_path / "outside.png"
    other.write_bytes(source.read_bytes())
    endpoint = MockEndpoint(None)
    install_mock(monkeypatch, endpoint)
    for path, mask in [(other, None), (approved / ".." / other.name, None), (source, other)]:
        with pytest.raises(ToolError):
            server.edit_image("recolor", [str(path)], mask_path=str(mask) if mask else None, model=MODEL)
    assert not endpoint.calls and not ledger.usage()


def test_linked_directories_are_denied_for_input_and_output(tmp_path):
    approved, other = tmp_path / "approved", tmp_path / "other"
    approved.mkdir()
    other.mkdir()
    link = approved / "linked"
    if os.name == "nt":
        # A real Windows junction can be created without symbolic-link privileges.
        import _winapi
        _winapi.CreateJunction(str(other), str(link))
    else:
        link.symlink_to(other, target_is_directory=True)
    (other / "source.png").write_bytes(png_bytes())
    configure(read_dirs=[str(approved)], output_dir=str(link))
    with pytest.raises(images.ImageRequestError):
        images.load_source_image(str(link / "source.png"), images.SOURCE_FORMATS)
    with pytest.raises((PolicyError, OSError)):
        images.save_results(fake_response(), "image", "png", link, datetime.now())
    assert list(other.iterdir()) == [other / "source.png"]


def test_hard_link_and_disk_root_are_denied(tmp_path):
    allowed = tmp_path / "allowed"
    allowed.mkdir()
    source = tmp_path / "source.png"
    source.write_bytes(png_bytes())
    alias = allowed / "source.png"
    alias.hardlink_to(source)
    configure(read_dirs=[str(allowed)])
    with pytest.raises(images.ImageRequestError):
        images.load_source_image(str(alias), images.SOURCE_FORMATS)
    configure(read_dirs=[tmp_path.anchor])
    with pytest.raises(PolicyError):
        Policy.load()


def test_keys_use_fixed_https_without_redirects_retries_or_custom_headers(monkeypatch):
    with key.make_client("test-placeholder") as client:
        assert client.max_retries == 0
        assert not client._client.follow_redirects and not client._client.trust_env
    monkeypatch.setenv("OPENAI_CUSTOM_HEADERS", SECRET)
    with pytest.raises(key.MissingKeyError) as error:
        key.make_client("test-placeholder")
    assert SECRET not in str(error.value)


def test_process_crash_after_admission_survives_restart():
    configure(daily_usd="1")
    code = ("import os; from openai_image_mcp import ledger,pricing; "
            f"m={MODEL!r}; q=pricing.quote(m,'1024x1024','low',1,1,0); "
            "ledger.admit('generate',m,'1024x1024','low',1,q,None); os._exit(42)")
    result = subprocess.run([sys.executable, "-c", code], timeout=20)
    assert result.returncode == 42
    with pytest.raises(PolicyError, match="Daily USD"):
        reserve()
    assert ledger.usage()[0]["status"] == "pending"
    with ledger.database() as db:
        assert db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"


def test_parallel_file_saves_do_not_overwrite(tmp_path):
    now = datetime.now()
    def write(i):
        data = png_bytes((30 + i, 30 + i))
        path = images.save_results(fake_response(data=data), "shared", "png", tmp_path, now)[0].path
        return path, data
    with ThreadPoolExecutor(4) as pool:
        results = list(pool.map(write, range(8)))
    assert len({p for p, _ in results}) == 8
    assert all(p.read_bytes() == data for p, data in results)


def test_real_sdk_model_list_is_audited_and_policy_filtered(monkeypatch):
    configure()
    def respond(self, request):
        assert request.url.host == "api.openai.com" and request.method == "GET"
        return httpx2.Response(200, json={"object": "list", "data": [
            {"id": MODEL, "created": 1, "object": "model", "owned_by": "openai"},
            {"id": "gpt-image-fixture", "created": 2, "object": "model", "owned_by": "fixture"}]})
    monkeypatch.setattr(httpx2.HTTPTransport, "handle_request", respond)
    monkeypatch.setattr(server, "_client", lambda: key.make_client("fixture"))
    result = server.list_image_models()
    assert "blocked by local policy" in result and f"Model used when none is given: {MODEL}" in result
    assert ledger.usage()[0]["status"] == "lookup_ok"
    assert ledger.budget()["calls_today"] == 0


def test_missing_output_breakdown_for_mixed_price_model_requires_review():
    assert pricing.usage_cost("gpt-image-1.5", USAGE) is None


def test_failure_before_send_leaves_budget_available(monkeypatch, tmp_path):
    configure(read_dirs=[str(tmp_path)], allow_unpriced_inputs=True)
    endpoint = MockEndpoint(None)
    install_mock(monkeypatch, endpoint)
    with pytest.raises(ToolError):
        server.edit_image("x", [str(tmp_path / "missing.png")], model=MODEL)
    assert not endpoint.calls and ledger.budget()["held_usd"] == "0"


def test_legacy_calculator_matches_official_output_table():
    q = pricing.quote("gpt-image-1-mini", "1024x1536", "high", 2, 4, 0)
    assert q.output == money("0.104")
    assert q.total == money("0.104016")


def test_monthly_spend_persists_across_days(monkeypatch):
    configure(daily_usd="1", monthly_usd="1")
    monkeypatch.setattr(ledger, "utc_now", lambda: "2027-01-15T10:00:00+00:00")
    ledger.received(reserve(), USAGE, money("0.01"), None)
    monkeypatch.setattr(ledger, "utc_now", lambda: "2027-01-16T10:00:00+00:00")
    with pytest.raises(PolicyError, match="Monthly USD"):
        reserve()
    monkeypatch.setattr(ledger, "utc_now", lambda: "2027-02-01T10:00:00+00:00")
    assert reserve()


def test_sdk_edit_posts_checked_multipart_and_settles_response(monkeypatch, tmp_path):
    configure(output_dir=str(tmp_path / "out"), read_dirs=[str(tmp_path)], allow_unpriced_inputs=True)
    source = tmp_path / "reference.png"
    source.write_bytes(png_bytes((24, 24)))
    calls = []
    def respond(self, request):
        assert request.url.path == "/v1/images/edits"
        calls.append(request.read())
        assert source.read_bytes() in calls[-1] and b'name="mask"' in calls[-1]
        return httpx2.Response(200, json={"created": 1, "usage": USAGE,
            "data": [{"b64_json": fake_response().data[0].b64_json}]})
    monkeypatch.setattr(httpx2.HTTPTransport, "handle_request", respond)
    monkeypatch.setattr(server, "_client", lambda: key.make_client("fixture"))
    result = server.edit_image("recolor", [str(source)], mask_path=str(source), model=MODEL,
                               size="1024x1024", quality="medium")
    assert len(result) == 2 and len(calls) == 1
    assert ledger.usage()[0]["calculated_usd"] == "0.000676"
