"""Offline checks for provider validation errors and owner-only reconciliation."""

import json
import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest.mock import Mock
from uuid import uuid4

import httpx2
import openai
import pytest

from openai_image_mcp import ledger, owner_settings, owner_window, reservations
from openai_image_mcp.billing import MeteredImages
from openai_image_mcp.policy import PolicyError, data_dir, money
from test_budget import MODEL, SECRET, configure, reserve


def run_request(status, error, *, extra=None, operation="generate", request_id=None):
    # Go through the pinned SDK so response envelopes are parsed as in production.
    def reply(request):
        return httpx2.Response(status, json={"error": error, **(extra or {})},
                               headers={"x-request-id": "req_validation_1"})

    with openai.OpenAI(api_key="synthetic", max_retries=0,
                       http_client=httpx2.Client(transport=httpx2.MockTransport(reply))) as client:
        images = MeteredImages(client, "antigravity", request_id)
        kwargs = dict(prompt=SECRET, model=MODEL, size="1024x1024", quality="low", n=1)
        if operation == "edit":
            kwargs["image"] = ("input.png", b"mock", "image/png")
        with pytest.raises(PolicyError) as caught:
            images.send(operation, kwargs)
        assert SECRET not in str(caught.value)
        return str(caught.value)


INVALID_SIZE = {"type": "invalid_request_error", "code": "invalid_value",
                "param": "size", "message": SECRET}


@pytest.mark.parametrize("operation", ["generate", "edit"])
def test_parameter_rejection_releases_both_budgets_without_forging_usage(operation):
    configure(allow_unpriced_inputs=True, daily_usd="1",
              client_limits={"antigravity": {"per_call_usd": "0.5", "daily_usd": "0.5"}})
    request_id = str(uuid4())
    message = run_request(400, INVALID_SIZE, operation=operation, request_id=request_id)
    assert "released" in message and request_id in message
    row, = ledger.usage()
    assert row["status"] == "rejected" and row["delivery"] == "rejected"
    assert row["reserved_usd"] == "0.5" and row["held_usd"] == "0"
    assert row["reconciled_usd"] is row["calculated_usd"] is row["usage"] is None
    assert row["provider_id"] == "req_validation_1" and SECRET not in json.dumps(row)
    budget = ledger.budget("antigravity")
    assert budget["daily_available_usd"] == "1" and budget["calls_today"] == 1
    assert budget["client_budget"]["daily_available_usd"] == "0.5"
    assert not ledger.unresolved()
    with pytest.raises(PolicyError, match="already exists"):
        reserve(request_id)
    with pytest.raises(PolicyError):
        ledger.reconcile(request_id, 0)


@pytest.mark.parametrize("status,changes,extra", [
    (400, {"code": None}, {}), (400, {"param": None}, {}),
    (400, {"code": "content_policy_violation"}, {}), (400, {"type": "server_error"}, {}),
    (400, {"param": "unknown_field"}, {}), (400, {"code": ["invalid_value"]}, {}),
    (400, {}, {"usage": {"output_tokens": 1}}), (400, {"usage": {}}, {}),
    (429, {}, {}), (500, {}, {}),
])
def test_ambiguous_errors_stay_reserved(status, changes, extra):
    configure()
    assert "remains reserved" in run_request(status, INVALID_SIZE | changes, extra=extra)
    row, = ledger.usage()
    assert row["status"] == "pending" and row["held_usd"] == "1"
    assert row["delivery"] == "unconfirmed" and SECRET not in json.dumps(row)
    assert row["provider_id"] == "req_validation_1"


def test_review_keeps_active_requests_and_rejects_stale_window():
    configure()
    req = reserve()
    live, = ledger.unresolved()
    with pytest.raises(PolicyError):
        ledger.reconcile(req, 0, expected=live)
    ledger.outcome(req, error="OpenAI returned HTTP 400.", delivery="unconfirmed")
    pending, = ledger.unresolved()
    assert pending["held"] == money("1")
    ledger.received(req, None, None, "req_late")
    with pytest.raises(PolicyError):
        ledger.reconcile(req, 0, expected=pending)
    review, = ledger.unresolved()
    assert review["status"] == "review" and review["held"] == money("1")
    ledger.reconcile(req, money("0.17"), expected=review)
    with pytest.raises(PolicyError):
        ledger.reconcile(req, 0, expected=review)
    assert not ledger.unresolved()
    assert ledger.budget()["daily_used_usd"] == "0.17"


def test_management_does_not_create_a_ledger_or_accept_remote_amounts():
    assert ledger.unresolved() == []
    assert not (data_dir() / "usage.sqlite3").exists()
    for value in ({"open_reservations": 1}, {"open_reservations": True, "usd": "0"},
                  {"request_id": str(uuid4()), "reconciled": "0"}):
        with pytest.raises(PolicyError):
            owner_settings.review_request("antigravity", value)
    assert not (data_dir() / "usage.sqlite3").exists()


@pytest.mark.parametrize("client", ["antigravity", "amazon_quick", "dsh", "workbuddy"])
def test_cards_can_only_open_fixed_local_window(client, monkeypatch):
    start = Mock()
    monkeypatch.setattr(owner_settings.subprocess, "Popen", start)
    assert owner_settings.review_request(client, {"open_reservations": True}) == {"opened": True}
    start.assert_called_once()
    assert start.call_args.args[0][1:] == ["-I", "-B", "-m", "openai_image_mcp.reservations"]
    assert not (data_dir() / "usage.sqlite3").exists()


def test_owner_checks_zero_and_preserves_unconfirmed_history(monkeypatch):
    configure()
    req = reserve()
    ledger.outcome(req, error="OpenAI returned HTTP 400. Check access.", delivery="unconfirmed")
    row, = ledger.unresolved()
    assert reservations.reason(row) == "HTTP 400"
    decision = Mock(side_effect=[False, True])
    monkeypatch.setattr(owner_window, "confirm_text", decision)
    for value in ("", "NaN", "-1", "1e2", "1.0000000001"):
        with pytest.raises(PolicyError):
            reservations.confirm_amount(None, row, value)
    decision.assert_not_called()
    assert not reservations.confirm_amount(None, row, "0")
    assert ledger.unresolved() == [row]
    assert reservations.confirm_amount(None, row, "0.00")
    assert "确认无费用" in decision.call_args.args[4] and req in decision.call_args.args[2]
    item, = ledger.usage()
    assert item["held_usd"] == "0" and item["reconciled_usd"] == "0"
    assert item["error"] == row["error"] and item["reserved_usd"] == "1"
    assert item["status"] == "reconciled" and item["confidence"] == "owner_verified"


def test_simultaneous_review_commits_once():
    configure()
    req = reserve()
    ledger.outcome(req, error="OpenAI timed out", delivery="unconfirmed")
    row, = ledger.unresolved()
    barrier = Barrier(2)

    def apply(amount):
        barrier.wait(timeout=5)
        try:
            ledger.reconcile(req, money(amount), expected=row)
        except PolicyError:
            return None
        return amount

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(apply, ["0.17", "0.28"]))
    assert results.count(None) == 1
    assert ledger.budget()["daily_used_usd"] == next(x for x in results if x)
    assert not ledger.unresolved()


@pytest.mark.skipif(os.environ.get("OPENAI_IMAGE_MCP_OWNER_GUI_TEST") != "1", reason="interactive desktop")
def test_reservation_window_on_temporary_ledger(monkeypatch):
    from tkinter import ttk

    configure()
    req = reserve()
    ledger.outcome(req, error="OpenAI timed out", delivery="unconfirmed")
    reserve()
    original = owner_window._dialog
    errors, confirmations = [], []

    def widgets(top):
        for child in top.winfo_children():
            yield child
            yield from widgets(child)

    def button(top, text):
        return next(w for w in widgets(top) if isinstance(w, ttk.Button) and w.cget("text") == text)

    def exercise(top):
        table = next(w for w in widgets(top) if isinstance(w, ttk.Treeview))
        entry = next(w for w in widgets(top) if isinstance(w, ttk.Entry))
        submit = button(top, "核对这笔…")
        assert len(table.get_children()) == 2
        for item in table.get_children():
            table.selection_set(item)
            top.update()
            active = "可能仍在处理" in table.item(item, "values")
            assert submit.instate(["disabled"]) == active
            if not active:
                entry.insert(0, "0.16")
                submit.invoke()
                assert len(ledger.unresolved()) == 2
                submit.invoke()
                break
        assert len(table.get_children()) == 1
        assert ledger.usage(req)[0]["reconciled_usd"] == "0.16"
        assert ledger.budget()["held_usd"] == "1"
        button(top, "关闭").invoke()

    def open_dialog(title, parent=None):
        top = original(title, parent)

        def act():
            try:
                if parent is None:
                    exercise(top)
                else:
                    confirmations.append(title)
                    button(top, "取消" if len(confirmations) == 1 else "确认入账").invoke()
            except Exception as exc:
                errors.append(exc)
                top.destroy()

        top.after(220, act)
        top.after(10000, top.destroy)
        return top

    monkeypatch.setattr(owner_window, "_dialog", open_dialog)
    monkeypatch.setattr(reservations.messagebox, "showerror", lambda *args, **kwargs: errors.append(args))
    reservations.window()
    assert not errors and len(confirmations) == 2, errors
