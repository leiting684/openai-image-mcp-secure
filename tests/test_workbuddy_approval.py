import asyncio
from unittest.mock import AsyncMock, Mock

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from openai_image_mcp import ledger, owner_settings, owner_window, server, workbuddy_approval
from stdio_fixture import client as offline_client
from test_budget import MODEL, configure


@pytest.mark.parametrize("name,extra", [
    ("generate_image", {}), ("edit_image", {"image_paths": ["sample.png"]}),
])
def test_denial_precedes_key_lookup_and_reservation(monkeypatch, name, extra):
    configure(models=[MODEL], allow_unpriced_inputs=True)
    monkeypatch.setattr(server, "CLIENT_LABEL", "workbuddy")
    client = Mock(side_effect=AssertionError("provider reached"))
    decision = AsyncMock(return_value=False)
    monkeypatch.setattr(server, "_client", client)
    monkeypatch.setattr(workbuddy_approval, "ask_owner", decision)
    args = {"prompt": "mock", "size": "1024x1024", "quality": "low", **extra}
    with pytest.raises(ToolError, match="未获授权"):
        asyncio.run(server.server.call_tool(name, args))
    decision.assert_awaited_once()
    assert MODEL in decision.await_args.args[0]
    assert ("参考图输入金额待结算" in decision.await_args.args[0]) == bool(extra)
    with pytest.raises(ToolError, match="Unrecognized"):
        asyncio.run(server.server.call_tool(name, {**args, "confirm": True}))
    client.assert_not_called()
    assert ledger.usage() == []


def test_one_approval_one_image_and_shared_ledger(monkeypatch, tmp_path):
    configure(models=[MODEL], output_dir=str(tmp_path / "out"),
              client_limits={"workbuddy": {"daily_calls": 2}})
    monkeypatch.setattr(server, "CLIENT_LABEL", "workbuddy")
    monkeypatch.setattr(server, "_client", offline_client)
    decision = AsyncMock(side_effect=[True, False])
    monkeypatch.setattr(workbuddy_approval, "ask_owner", decision)
    args = {"prompt": "mock", "size": "1024x1024", "quality": "low"}
    asyncio.run(server.server.call_tool("generate_image", args))
    with pytest.raises(ToolError, match="未获授权"):
        asyncio.run(server.server.call_tool("generate_image", args))
    row, = ledger.usage()
    assert row["client"] == "workbuddy" and row["status"] == "settled"
    assert row["provider_id"] == "req_mock_stdio" and decision.await_count == 2
    assert ledger.budget("dsh")["calls_today"] == 1
    assert ledger.budget("workbuddy")["client_budget"]["calls_today"] == 1


@pytest.mark.parametrize("scope", ["shared", "client"])
def test_auto_generate_keeps_both_budgets_and_edit_approval(monkeypatch, tmp_path, scope):
    configure(models=[MODEL], output_dir=str(tmp_path / "out"), allow_unpriced_inputs=True,
              daily_calls=1 if scope == "shared" else 5,
              client_limits={"workbuddy": {"daily_calls": 1 if scope == "client" else 5}})
    monkeypatch.setattr(server, "CLIENT_LABEL", "workbuddy")
    monkeypatch.setattr(owner_window, "confirm_text", Mock(return_value=True))
    assert owner_settings.review("workbuddy", {"workbuddy_auto_generate": True})
    provider = Mock(side_effect=offline_client)
    decision = AsyncMock(return_value=False)
    monkeypatch.setattr(server, "_client", provider)
    monkeypatch.setattr(workbuddy_approval, "ask_owner", decision)
    args = {"prompt": "mock", "size": "1024x1024", "quality": "low", "model": MODEL}
    with pytest.raises(ToolError, match="未获授权"):
        asyncio.run(server.server.call_tool("edit_image", {**args, "image_paths": ["sample.png"]}))
    with pytest.raises(ToolError, match="Unrecognized"):
        asyncio.run(server.server.call_tool("generate_image", {**args, "image_paths": ["sample.png"]}))
    decision.assert_awaited_once()
    provider.assert_not_called()
    asyncio.run(server.server.call_tool("generate_image", args))
    with pytest.raises(ToolError, match="call limit"):
        asyncio.run(server.server.call_tool("generate_image", args))
    decision.assert_awaited_once()
    provider.assert_called_once()
    row, = ledger.usage()
    assert row["client"] == "workbuddy" and row["status"] == "settled"
