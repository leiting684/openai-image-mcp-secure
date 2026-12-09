"""Apply the local owner's WorkBuddy approval preferences before dispatch."""

import json
import os
import subprocess
import sys

import anyio
from mcp.server.mcpserver.exceptions import ToolError

from . import capabilities, ledger, models, pricing
from .policy import Policy, usd
from .owner_settings import workbuddy_auto_generate


async def ask_owner(detail):
    command = [sys.executable, "-I", "-B", "-m", "openai_image_mcp.workbuddy_approval"]
    # run_process terminates the child on cancellation. Only the local dialog can return success.
    try:
        with anyio.fail_after(120):
            result = await anyio.run_process(
                command, input=json.dumps(detail, ensure_ascii=True).encode("ascii"),
                stderr=subprocess.DEVNULL, check=False,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
    except (TimeoutError, OSError):
        return False
    return result.returncode == 0 and result.stdout.strip() == b"allow-once"


async def authorize(name, args):
    policy = Policy.load()
    model = args.get("model") or models.configured_default()[0]
    if model == models.LATEST:
        candidates = [m for m in policy.models if m in capabilities.MODELS and m in pricing.CATALOG["models"]]
        if len(candidates) != 1:
            raise ToolError("请指定要审批的模型。")
        model = candidates[0]
    if not isinstance(model, str) or model not in policy.models or model not in capabilities.MODELS:
        raise ToolError("模型不在本机允许列表。")
    editing = name == "edit_image"
    paths = args.get("image_paths") if editing else []
    mask = args.get("mask_path")
    prompt = args.get("prompt")
    if (not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 32000
            or not isinstance(paths, list) or not all(isinstance(p, str) and p for p in paths)
            or (mask is not None and not isinstance(mask, str))):
        raise ToolError("无法核对本次调用的提示词或参考图。")
    size, quality, n = args.get("size", "auto"), args.get("quality", "auto"), args.get("n", 1)
    options = capabilities.ImageOptions(size, quality, args.get("background", "auto"),
                                        args.get("output_format", "png"), n,
                                        len(paths) if editing else None, args.get("input_fidelity", "auto"))
    options.check(model)
    quote = pricing.quote(model, size, quality, n, len(prompt.encode("utf-8")), editing)
    budget = ledger.admit("edit" if editing else "generate", model, size, quality, n, quote,
                          "workbuddy", dry_run=True)
    if not budget["allowed"]:
        raise ToolError(budget["budget_reason"])
    if name == "generate_image" and quote.total is not None and workbuddy_auto_generate():
        return {**args, "model": model}
    estimate = (f"预计 ${usd(quote.total)}" if quote.total is not None else
                f"文字和输出预计 ${usd(quote.planning)}，参考图输入金额待结算")
    lines = [f"{'编辑' if editing else '生成'} · {model} · {size} · {quality} · {n} 张",
             estimate, f"本次预留 ${budget['reservation_usd']}"]
    def literal(text):
        quoted = json.dumps(text, ensure_ascii=False)
        return "".join(c if c.isprintable() else ascii(c)[1:-1] for c in quoted)

    lines += [f"参考图 {literal(p)}" for p in paths]
    if mask:
        lines.append(f"蒙版 {literal(mask)}")
    lines.extend(["", "提示词", literal(prompt)])
    if not await ask_owner("\n".join(lines)):
        raise ToolError("本次付费调用未获授权。")
    # Pin the exact model displayed, including when the caller asked for 'latest'.
    return {**args, "model": model}


if __name__ == "__main__":
    from .owner_window import confirm_text

    detail = json.load(sys.stdin)
    if confirm_text("WorkBuddy · 付费图像调用", "批准后将发送这一次 OpenAI 图片请求。",
                    detail, "拒绝", "仅允许这一次"):
        print("allow-once")
