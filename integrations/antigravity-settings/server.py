"""Local MCP App transport. The owner process validates and confirms every write."""

import argparse
import asyncio
import json
import os
from pathlib import Path
import subprocess

from mcp.server.apps import Apps, ResourceCsp, client_supports_apps
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.shared.exceptions import MCPError
from mcp.types import CallToolResult, TextContent, ToolAnnotations
from openai_image_mcp.settings import known_folder


HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[1]
PYTHON = PROJECT / ".venv" / "Scripts" / "python.exe"
RESOURCE = "ui://openai-image-settings/owner.html"
AG_UI = "com.google.antigravity/ui"
APP_ONLY = {"ui": {"visibility": ["app"]}}
READ_ONLY = ToolAnnotations(read_only_hint=True, open_world_hint=False)
MAX_BYTES = 64 * 1024


def result(message, data=None):
    return CallToolResult(content=[TextContent(type="text", text=message)], structured_content=data)


async def owner(client, action, data=None):
    payload = json.dumps(data, ensure_ascii=True, allow_nan=False).encode("ascii") if data is not None else b""
    if len(payload) > MAX_BYTES:
        raise ToolError("设置内容过长。")
    env = {k: os.environ[k] for k in ("SYSTEMROOT", "WINDIR", "TEMP", "TMP", "USERPROFILE")
           if k in os.environ}
    env["LOCALAPPDATA"] = str(known_folder("localappdata"))
    proc = await asyncio.create_subprocess_exec(
        str(PYTHON), "-I", "-B", "-m", "openai_image_mcp.owner_settings",
        "--client", client, "--action", action, cwd=PROJECT, env=env,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(payload), 300 if action == "review" else 20)
    except TimeoutError:
        raise ToolError("本机设置确认超时，请重新读取设置。") from None
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    if proc.returncode:
        # owner_settings writes a UTF-8 validation message. Keep tracebacks out of the view.
        error = stderr.decode("utf-8", errors="replace").strip()
        if not error or "\n" in error or len(error) > 500:
            error = "本机设置操作失败。请检查输入并重新读取设置。"
        raise ToolError(error)
    try:
        parsed = json.loads(stdout)
        if not isinstance(parsed, dict):
            raise ValueError
        return parsed
    except ValueError:
        raise ToolError("本机设置返回了无效的数据。") from None


SURFACES = ("antigravity", "quick-preview", "quick", "workbuddy")
FALLBACK = "请从 Windows 开始菜单打开“{label} 图像设置”。"


def build_server(surface, owner_action=owner):
    if surface not in SURFACES:
        raise ValueError("Unknown settings surface")
    inline = surface != "antigravity"
    preview = surface == "quick-preview"
    client = "amazon_quick" if surface.startswith("quick") else surface
    label = {"amazon_quick": "Amazon Quick", "antigravity": "Antigravity", "workbuddy": "WorkBuddy"}[client]
    fallback = FALLBACK.format(label=label)
    apps = Apps()
    html = (HERE / "settings.html").read_text(encoding="utf-8")
    html = html.replace("{{client}}", label).replace("{{mode}}", "preview" if preview else "edit")
    apps.add_html_resource(RESOURCE, html, name="owner-settings", title="OpenAI 图像设置",
                           csp=ResourceCsp(connect_domains=[], resource_domains=[]))

    @apps.tool(resource_uri=RESOURCE, visibility=["model", "app"] if inline else ["app"],
               title="OpenAI 图像设置", annotations=READ_ONLY, structured_output=False if inline else None,
               meta=None if inline else {AG_UI: {"entrypoints": [{"type": "global", "title": "OpenAI 图像设置"}]}})
    def open_image_settings() -> str:
        """打开图像设置卡，查看当前客户端与共享额度、参考图和输出目录。"""
        return "请查看图像设置卡。" if not inline else "请查看图像设置卡。如果没有显示，" + fallback

    async def desktop_only(ctx, next_handler):
        caps = ctx.session.client_capabilities
        extensions = (caps.extensions if caps else None) or {}
        ui = (client_supports_apps(ctx) if inline else
              "io.modelcontextprotocol/ui" in extensions and
              "global" in (extensions.get(AG_UI) or {}).get("entrypoints", ()))
        params = ctx.params or {}
        name = params.get("name")
        if ctx.method == "tools/call":
            args = params.get("arguments", {})
            keys = {"settings"} if name == "review_image_settings" else set()
            if not isinstance(args, dict) or set(args) != keys:
                raise MCPError(code=-32602, message="Unexpected settings tool arguments.")
        if ui:
            return await next_handler(ctx)
        # Some hosts ignore ui.visibility. Protect the app-only tools on the wire as well.
        if ctx.method == "tools/list":
            if inline:
                listed = await next_handler(ctx)
                return {**listed, "tools": [t for t in listed["tools"] if t["name"] == "open_image_settings"]}
            return {"tools": []}
        if ctx.method == "resources/list":
            return {"resources": []}
        if ctx.method == "tools/call":
            if inline and name == "open_image_settings":
                return {"content": [{"type": "text", "text": fallback}]}
            return {"isError": True, "content": [{"type": "text", "text": "此工具仅供设置界面使用。"}]}
        if ctx.method == "resources/read":
            raise MCPError(code=-32602, message="Requires a compatible settings UI.")
        return await next_handler(ctx)

    server = MCPServer("openai-image-settings", extensions=[apps], middleware=[desktop_only], log_level="WARNING")

    @server.tool(meta=APP_ONLY, annotations=READ_ONLY, structured_output=False)
    async def read_image_settings() -> CallToolResult:
        """Read the shared and current client's settings for the settings view."""
        view = await owner_action(client, "read")
        if inline:
            # The view receives result metadata. Keep local paths out of model-facing content.
            return CallToolResult(content=[TextContent(type="text", text="已读取本机设置。")],
                                  meta={"settingsView": view})
        return result("已读取本机设置。", view)

    if not preview:
        @server.tool(meta=APP_ONLY, annotations=ToolAnnotations(read_only_hint=False, open_world_hint=False),
                     structured_output=False)
        async def review_image_settings(settings: dict) -> CallToolResult:
            """Ask the device owner to review and confirm the proposed settings."""
            return result("本机设置审核已结束。", await owner_action(client, "review", settings))
    return server


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--surface", choices=SURFACES, default="antigravity")
    build_server(parser.parse_args().surface).run()
