from contextlib import AsyncExitStack

import anyio
import pytest

from openai_image_mcp import ledger, pricing, server
from openai_image_mcp.policy import Policy, PolicyError, money
from test_budget import MODEL, configure
from test_clients import session


def hold(label):
    q = pricing.quote(MODEL, "1024x1024", "low", 1, 6, 0)
    return ledger.admit("generate", MODEL, "1024x1024", "low", 1, q, label)


def test_shared_and_client_quotas_charge_one_reservation(monkeypatch):
    configure(daily_usd="1.25", client_limits={"dsh": {"per_call_usd": "0.25", "daily_usd": "0.25"}})
    monkeypatch.setattr(server, "CLIENT_LABEL", "dsh")
    first = hold("dsh")
    assert ledger.usage(first)[0]["reserved_usd"] == "0.25"
    denied = server.estimate_image_cost(MODEL, "1024x1024", "low", prompt="x")
    assert denied["allowed"] is False and "dsh: Daily" in denied["budget_reason"]
    with pytest.raises(PolicyError, match="dsh: Daily"):
        hold("dsh")
    hold("amazon-quick")
    with pytest.raises(PolicyError, match="Daily USD"):
        hold("antigravity")
    status = server.get_budget_status()
    assert status["held_usd"] == "1.25" and status["daily_available_usd"] == "0"
    assert status["client_budget"]["held_usd"] == "0.25"
    assert status["client_budget"]["calls_today"] == 1
    assert ledger.budget("amazon_quick")["client_budget"]["held_usd"] == "1"
    assert len(ledger.usage()) == 2


def test_client_limit_includes_old_label_and_older_holds(monkeypatch):
    configure(daily_usd="10", monthly_usd="20",
              client_limits={"amazon_quick": {"per_call_usd": "0.5", "monthly_usd": "0.5"}})
    req = hold("amazon_quick")
    with ledger.database(True) as db:
        db.execute("UPDATE requests SET client='amazon-quick' WHERE request_id=?", (req,))
    monkeypatch.setattr(ledger, "utc_now", lambda: "2030-05-01T00:00:00+00:00")
    with pytest.raises(PolicyError, match="amazon_quick: Monthly"):
        hold("amazon-quick")
    ledger.reconcile(req, money("0.2"))
    assert hold("amazon_quick") != req
    assert ledger.usage(req)[0]["client"] == "amazon-quick"


@pytest.mark.parametrize("changes, reason", [
    ({"daily_calls": 0}, "Daily call"), ({"max_images": 0}, "Image count"),
    ({"per_call_usd": "0"}, "Per-call"), ({"monthly_usd": "0"}, "Monthly USD"),
])
def test_local_caps_can_disable_only_one_agent(changes, reason):
    configure(client_limits={"antigravity": changes})
    with pytest.raises(PolicyError, match="antigravity: " + reason):
        hold("antigravity")
    assert hold("dsh")


@pytest.mark.parametrize("bad", [{"other": {}}, {"dsh": {"monthly_usd": "NaN"}},
                                 {"dsh": {"max_images": True}}, {"dsh": {"models": []}}])
def test_invalid_client_policy_fails_closed(bad):
    configure(client_limits=bad)
    with pytest.raises(PolicyError):
        Policy.load()


def test_client_overrides_cannot_raise_shared_caps_or_be_bypassed():
    configure(per_call_usd="0.25", client_limits={"dsh": {"per_call_usd": "8", "max_images": 4}})
    limits = Policy.load().limits_for("dsh")
    assert limits.per_call == money(".25") and limits.max_images == 2
    for label in (None, "invented"):
        with pytest.raises(PolicyError, match="recognized --client"):
            hold(label)
    assert not ledger.usage()


def test_competing_stdio_processes_cannot_exceed_one_agent_budget(tmp_path):
    configure(output_dir=str(tmp_path / "out"), client_limits={"dsh": {"daily_calls": 1}})
    outcomes = []
    async def run():
        async with AsyncExitStack() as stack:
            clients = [await stack.enter_async_context(session(tmp_path, "dsh")) for _ in range(2)]
            async def generate(client):
                result = await client.call_tool("generate_image", {"model": MODEL, "size": "1024x1024",
                                                                 "quality": "low", "prompt": "fixture"})
                outcomes.append(result)
            async with anyio.create_task_group() as group:
                for client in clients:
                    group.start_soon(generate, client)
    anyio.run(run)
    assert sorted(bool(r.is_error) for r in outcomes) == [False, True]
    assert "dsh: Daily call" in next(r.content[0].text for r in outcomes if r.is_error)
    assert len(ledger.usage()) == 1
