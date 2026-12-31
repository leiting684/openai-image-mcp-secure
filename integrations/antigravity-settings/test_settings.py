"""Exercise both MCP client handshakes; isolate owner policy writes in a fixture."""

import argparse
import asyncio
from contextlib import asynccontextmanager
from pathlib import Path
import runpy
import sys

from mcp.client.session import ClientSession
from mcp.client.stdio import StdioServerParameters, stdio_client
from mcp.shared.exceptions import MCPError


HERE = Path(__file__).resolve().parent
AG_UI = "com.google.antigravity/ui"
MIME = "text/html;profile=mcp-app"
URI = "ui://openai-image-settings/owner.html"
EXTENSIONS = {"io.modelcontextprotocol/ui": {"mimeTypes": [MIME]}, AG_UI: {"entrypoints": ["global"]}}
SHARED = dict(per_call_usd="0.1", daily_usd="1", monthly_usd="10", daily_calls=4, max_images=1)
FIXTURE = dict(revision="fixture", shared=SHARED, client=dict.fromkeys(SHARED),
               paths=dict(allow_all_local_references=False, read_dirs=[], output_dir=""))


def fixture_server(surface):
    state = runpy.run_path(str(HERE / "server.py"))

    async def dummy_owner(client, action, data=None):
        assert client == ("amazon_quick" if surface.startswith("quick") else surface)
        if action == "read":
            return FIXTURE
        if action == "review" and data == {"open_reservations": True}:
            return {"opened": True}
        assert action == "review" and data == FIXTURE
        return {"saved": False}

    state["build_server"](surface, dummy_owner).run()


@asynccontextmanager
async def client(extensions, live=False, surface="antigravity"):
    args = [str(HERE / "server.py")] if live else [str(Path(__file__).resolve()), "--fixture-server"]
    params = StdioServerParameters(command=sys.executable, args=["-I", "-B", *args, "--surface", surface])
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write, extensions=extensions, read_timeout_seconds=15) as session:
            await session.initialize()
            yield session


async def check(live_read):
    async with client({}) as plain:
        assert not (await plain.list_tools()).tools
        assert not (await plain.list_resources()).resources
        rejected = await plain.call_tool("review_image_settings", {"settings": FIXTURE})
        assert rejected.is_error
        try:
            await plain.read_resource(URI)
        except MCPError:
            pass
        else:
            raise AssertionError("Non-UI client read the widget")

    async with client(EXTENSIONS) as app:
        tools = {t.name: t for t in (await app.list_tools()).tools}
        assert set(tools) == {"open_image_settings", "read_image_settings", "review_image_settings"}
        assert all(t.meta["ui"]["visibility"] == ["app"] for t in tools.values())
        page = tools["open_image_settings"]
        assert page.meta[AG_UI]["entrypoints"][0]["type"] == "global"
        assert page.meta["ui"]["resourceUri"] == URI
        assert not (await app.call_tool(page.name, {})).is_error
        resource = (await app.read_resource(URI)).contents[0]
        assert resource.mime_type == MIME and "ui/notifications/initialized" in resource.text
        view = (await app.call_tool("read_image_settings", {})).structured_content
        assert view == FIXTURE
        response = await app.call_tool("review_image_settings", {"settings": view})
        assert response.structured_content == {"saved": False}
        manager = await app.call_tool("review_image_settings", {"settings": {"open_reservations": True}})
        assert manager.structured_content == {"opened": True}
    print("Passed: plain CLI exclusion, Desktop app metadata, HTML resource, fixture read and cancelled review.")

    if live_read:
        async with client(EXTENSIONS, live=True) as app:
            response = await app.call_tool("read_image_settings", {})
            assert not response.is_error, response.content
            assert set(response.structured_content) == {"revision", "shared", "client", "paths"}
            assert set(response.structured_content["shared"]) == set(SHARED)
        print("Passed: installed owner module read via the real settings bridge (values omitted).")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--fixture-server", action="store_true")
    parser.add_argument("--live-read", action="store_true")
    parser.add_argument("--surface", default="antigravity")
    opts = parser.parse_args()
    if opts.fixture_server:
        fixture_server(opts.surface)
    else:
        asyncio.run(check(opts.live_read))
