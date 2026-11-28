from unittest.mock import Mock

import httpx2
import pytest

from openai_image_mcp import admin, key, models, pricing, settings
from test_budget import MODEL, configure

OLD = "gpt-image-1.5"


@pytest.mark.parametrize(("case", "message"), [
    ("allowed", "Default pinned"), ("unknown", "capabilities"), ("unpriced", "price"),
    ("denied", "allowlist"), ("not_visible", "this key can use"), ("catalog_error", "request failed"),
])
def test_cli_model_checks_local_policy_then_visibility(monkeypatch, capsys, case, message):
    target = "gpt-image-future" if case == "unknown" else MODEL
    configure(models=[OLD] if case == "denied" else [OLD, target])
    if case == "unpriced":
        monkeypatch.delitem(pricing.CATALOG["models"], target)
    key.save_api_key("fixture-cli-model")
    settings.save_setting("trigger", "explicit")
    models.save_default(OLD)
    before = settings.settings_path().read_bytes()
    local_denial = case in ("unknown", "unpriced", "denied")
    if local_denial:
        monkeypatch.setattr(key, "resolve_api_key", lambda: pytest.fail("credential accessed before local checks"))

    def catalog(transport, request):
        assert request.method == "GET" and request.url.path == "/v1/models"
        if case == "catalog_error":
            return httpx2.Response(500, json={"error": {"message": "fixture"}})
        visible = [] if case == "not_visible" else [dict(id=target, created=1, owned_by="fixture", object="model")]
        return httpx2.Response(200, json={"object": "list", "data": visible})

    calls = Mock(side_effect=catalog)
    monkeypatch.setattr(httpx2.HTTPTransport, "handle_request", lambda transport, req: calls(transport, req))
    result = admin.main(["model", target])
    assert message in capsys.readouterr().out
    assert calls.call_count == (0 if local_denial else 1)
    if case == "allowed":
        assert result == 0 and models.configured_default()[0] == target
        assert settings.read_settings()["trigger"] == "explicit"
    else:
        assert result == 1 and models.configured_default()[0] == OLD
        assert settings.settings_path().read_bytes() == before


@pytest.mark.parametrize("eligible", [False, True])
def test_cli_latest_uses_local_candidates_without_network(monkeypatch, eligible):
    configure(models=[MODEL] if eligible else ["gpt-image-future"])
    models.save_default(OLD)
    before = settings.settings_path().read_bytes()
    monkeypatch.setattr(key, "resolve_api_key", lambda: pytest.fail("unexpected credential lookup"))
    assert admin.main(["model", "latest"]) == (0 if eligible else 1)
    if eligible:
        assert models.saved_default() == "latest"
    else:
        assert settings.settings_path().read_bytes() == before
