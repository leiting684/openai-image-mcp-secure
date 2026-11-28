import json
import os
import sys
import subprocess
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path

import anyio
import pytest
from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.shared.exceptions import MCPError
from uuid import uuid4

from openai_image_mcp import ledger
from test_budget import MODEL, configure
from test_server import server_env

ROOT = Path(__file__).resolve().parents[1]


@asynccontextmanager
async def session(tmp_path, label, *, fixture=True, stderr=None, **env):
    if label in ("antigravity", "amazon-quick"):
        template = json.loads((ROOT / "examples" / (label + ".json")).read_text("utf-8"))
        launch_args = template["mcpServers"]["openai-images"]["args"]
    else:
        launch_args = ["--client", label] if label else []
    executable = Path(sys.executable).with_name("openai-image-mcp.exe" if os.name == "nt" else "openai-image-mcp")
    command = sys.executable if fixture else str(executable)
    args = ([str(ROOT / "tests" / "stdio_fixture.py")] if fixture else []) + launch_args
    params = StdioServerParameters(command=command, args=args, env=server_env(tmp_path, **env), cwd=str(tmp_path))
    async with stdio_client(params, errlog=stderr or sys.stderr) as (read, write):
        async with ClientSession(read, write) as client:
            await client.initialize()
            yield client


def test_two_simultaneous_stdio_clients_share_one_budget(tmp_path):
    configure(output_dir=str(tmp_path / "out"), daily_usd="1")
    async def run():
        async with AsyncExitStack() as stack:
            clients = [await stack.enter_async_context(session(tmp_path, label)) for label in ("antigravity", "amazon-quick")]
            results = []
            async def generate(client):
                result = await client.call_tool("generate_image", {"prompt": "sample", "model": MODEL, "quality": "low",
                                                                   "size": "1024x1024"})
                results.append(result)
            async with anyio.create_task_group() as tg:
                for client in clients:
                    tg.start_soon(generate, client)
            assert any(c.type == "image" for r in results for c in r.content)
            assert sorted(bool(r.is_error) for r in results) == [False, True]
            assert "Daily USD" in next(r for r in results if r.is_error).content[0].text
            for client in clients:
                result = await client.call_tool("get_usage", {})
                assert "req_mock_stdio" in result.content[0].text
    anyio.run(run)
    rows = ledger.usage()
    assert len(rows) == 1 and rows[0]["client"] in ("antigravity", "amazon_quick")
    assert rows[0]["calculated_usd"] == "0.000305" and rows[0]["delivery"] == "saved"


@pytest.mark.parametrize(("label", "expected"), [
    ("antigravity", "antigravity"), ("amazon-quick", "amazon_quick"),
    ("amazon_quick", "amazon_quick"), ("dsh", "dsh"), (None, None),
])
def test_attribution_from_launcher_only(tmp_path, label, expected):
    configure(output_dir=str(tmp_path / "out"))
    request_id = str(uuid4())
    args = {"prompt": "fixture", "model": MODEL, "request_id": request_id}

    async def run():
        async with session(tmp_path, label) as client:
            forged = await client.call_tool("generate_image", {**args, "client": "dsh"})
            assert forged.is_error and not ledger.usage()
            success = await client.call_tool("generate_image", args)
            assert not success.is_error
        async with session(tmp_path, "dsh") as reconnected:
            replay = await reconnected.call_tool("generate_image", args)
            assert replay.is_error and "already exists" in replay.content[0].text

    anyio.run(run)
    rows = ledger.usage()
    assert [(r["request_id"], r["client"]) for r in rows] == [(request_id, expected)]


def test_invalid_launcher_identity_fails_before_stdio(tmp_path):
    proc = subprocess.run([sys.executable, "-m", "openai_image_mcp.server", "--client", "unknown"],
                          cwd=tmp_path, capture_output=True, stdin=subprocess.DEVNULL, timeout=20)
    assert proc.returncode == 2 and b"invalid choice" in proc.stderr and not proc.stdout


def test_short_client_deadline_and_reconnect_do_not_resend(tmp_path):
    configure(output_dir=str(tmp_path / "out"))
    req_id = str(uuid4())
    async def run():
        args = {"prompt": "sample", "model": MODEL, "request_id": req_id}
        async with session(tmp_path, "amazon-quick") as client:
            try:
                await client.call_tool("generate_image", args, read_timeout_seconds=0.15)
            except (MCPError, TimeoutError):
                pass
            else:
                raise AssertionError("Expected the short test client deadline to expire")
            await anyio.sleep(1)
        async with session(tmp_path, "antigravity") as client:
            denied = await client.call_tool("generate_image", args)
            assert denied.is_error and "already exists" in denied.content[0].text
    anyio.run(run)
    assert len(ledger.usage()) == 1


def test_both_templates_launch_production_entry_point_offline(tmp_path):
    async def run():
        for label in ("antigravity", "amazon-quick"):
            async with session(tmp_path, label, fixture=False) as client:
                assert len((await client.list_tools()).tools) == 7
                result = await client.call_tool("get_budget_status", {})
                assert not result.is_error and "per_call_usd" in result.content[0].text
                bad = await client.call_tool("edit_image", {"prompt": "x", "image_paths": [], "n": -1,
                                                            "confirm": True, "read_dirs": [str(tmp_path)]})
                assert bad.is_error
    anyio.run(run)
    assert not ledger.usage()

def test_debug_mode_does_not_expose_sdk_key_or_upstream_error(tmp_path):
    configure()
    async def run():
        with (tmp_path / "stderr.log").open("w", encoding="utf-8") as log:
            async with session(tmp_path, "amazon-quick", stderr=log, OPENAI_LOG="debug", FIXTURE_DENY="1") as client:
                result = await client.call_tool("generate_image", {"prompt": "private prompt marker", "model": MODEL})
                assert result.is_error and "rejected" in result.content[0].text
                return result.content[0].text
    result = anyio.run(run)
    output = result + (tmp_path / "stderr.log").read_text("utf-8") + json.dumps(ledger.usage())
    assert "sk-synthetic-redaction-marker" not in output and "private prompt marker" not in output

def test_tool_arguments_cannot_authorize_a_paid_call(tmp_path):
    configure(per_call_usd="0")
    async def run():
        async with session(tmp_path, "antigravity") as client:
            result = await client.call_tool("generate_image", {"prompt": "sample", "model": MODEL,
                "confirm": True, "per_call_usd": "100", "monthly_usd": "100", "allow_unpriced_inputs": True})
            assert result.is_error
    anyio.run(run)
    assert not ledger.usage() and ledger.budget()["per_call_usd"] == "0"
