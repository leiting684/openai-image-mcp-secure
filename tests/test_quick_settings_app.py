"""Exercise the Quick chat card over stdio, without starting a provider or using credentials."""

import asyncio
from pathlib import Path
import runpy

from mcp.shared.exceptions import MCPError
import pytest


BRIDGE = Path(__file__).resolve().parents[1] / "integrations" / "antigravity-settings"
helpers = runpy.run_path(str(BRIDGE / "test_settings.py"))
client = helpers["client"]
FIXTURE = helpers["FIXTURE"]
URI = helpers["URI"]
MIME = helpers["MIME"]
APPS = {"io.modelcontextprotocol/ui": {"mimeTypes": [MIME]}}


@pytest.mark.parametrize("surface", ["quick-preview", "quick", "workbuddy"])
def test_inline_card(surface):
    async def check():
        async with client(APPS, surface=surface) as session:
            tools = {tool.name: tool for tool in (await session.list_tools()).tools}
            expected = {"open_image_settings", "read_image_settings"}
            if surface != "quick-preview":
                expected.add("review_image_settings")
            assert set(tools) == expected
            assert tools["open_image_settings"].meta["ui"] == {
                "resourceUri": URI, "visibility": ["model", "app"],
            }
            assert all(tools[name].meta["ui"]["visibility"] == ["app"]
                       for name in expected - {"open_image_settings"})
            opened = await session.call_tool("open_image_settings", {})
            assert not opened.is_error and not opened.structured_content
            body = (await session.read_resource(URI)).contents[0]
            label = "WorkBuddy" if surface == "workbuddy" else "Amazon Quick"
            assert body.mime_type == MIME and label in body.text and "{{client}}" not in body.text
            assert ('data-mode="preview"' if surface == "quick-preview" else 'data-mode="edit"') in body.text
            view = await session.call_tool("read_image_settings", {})
            assert not view.is_error and not view.structured_content
            assert view.meta["settingsView"] == FIXTURE
            assert view.content[0].text == "已读取本机设置。"
            with pytest.raises(MCPError):
                await session.call_tool("read_image_settings", {"client": "dsh"})
            if surface != "quick-preview":
                manager = await session.call_tool("review_image_settings", {"settings": {"open_reservations": True}})
                assert not manager.is_error and manager.structured_content == {"opened": True}
                refused = await session.call_tool("review_image_settings", {"settings": FIXTURE})
                assert not refused.is_error and refused.structured_content == {"saved": False}
            else:
                # A direct named call cannot opt a preview server into writes.
                try:
                    refused = await session.call_tool("review_image_settings", {"settings": FIXTURE})
                except MCPError:
                    pass
                else:
                    assert refused.is_error
    asyncio.run(check())


@pytest.mark.parametrize("extensions", [{}, {"io.modelcontextprotocol/ui": {"mimeTypes": ["text/plain"]}}])
def test_text_only_client_gets_local_fallback(extensions):
    async def check():
        async with client(extensions, surface="quick") as session:
            assert [t.name for t in (await session.list_tools()).tools] == ["open_image_settings"]
            opened = await session.call_tool("open_image_settings", {})
            assert "开始菜单" in opened.content[0].text and not opened.meta and not opened.structured_content
            assert not (await session.list_resources()).resources
            with pytest.raises(MCPError):
                await session.read_resource(URI)
            assert (await session.call_tool("read_image_settings", {})).is_error
            assert (await session.call_tool("review_image_settings", {"settings": FIXTURE})).is_error
    asyncio.run(check())
