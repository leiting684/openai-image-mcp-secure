"""Local stdio server for OpenAI image generation and editing."""

import argparse
import logging
from functools import partial, wraps
from inspect import signature
from uuid import UUID, uuid4
import sys
from types import SimpleNamespace
from datetime import datetime

import openai
from mcp.types import ToolAnnotations
from mcp.server.mcpserver import Image, MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from openai_image_mcp import capabilities, images, ledger, models, pricing, settings
from openai_image_mcp.billing import MeteredImages, api_problem
from openai_image_mcp.policy import CLIENTS, Policy, PolicyError, canonical_client, usd
from openai_image_mcp.key import MissingKeyError, resolve_api_key, make_client

# Generation can take up to about two minutes for complex prompts.
OPENAI_TIMEOUT_SECONDS = 300
CLIENT_LABEL = None  # Operator-provided launcher label, not authenticated identity.

# Read once at startup: the apps read tool descriptions when they start the server,
# so changing the mode takes effect after the app restarts.
EXPLICIT = settings.trigger_mode() == "explicit"
if _settings_problem := settings.settings_problem():
    # stderr lands in the app's MCP server log; stdout belongs to the protocol.
    print(f"openai-images: {_settings_problem}", file=sys.stderr)

EXPLICIT_RULE = (
    "Explicit mode is on. Use generate_image or edit_image only when the user explicitly asks for "
    "an image from OpenAI (for example \"OpenAI\", \"GPT Image\", \"ChatGPT image\", \"DALL-E\") or "
    "names this tool. For any other visual, such as a diagram, chart, SVG, icon, artifact, or README "
    "graphic, use your own built-in abilities and don't call these tools. Revising an image these tools "
    "already made in this conversation counts as explicit. If you're unsure, ask the user whether they "
    "want an OpenAI image."
)

class ImageServer(MCPServer):
    async def call_tool(self, name, arguments, context=None):
        # The SDK parses or discards some fields before the tool sees them.
        image_tools = {"generate_image": generate_image, "edit_image": edit_image,
                       "estimate_image_cost": estimate_image_cost}
        if name in image_tools:
            if arguments.keys() - signature(image_tools[name]).parameters.keys():
                raise ToolError("Unrecognized image tool argument.")
            if "n" in arguments and type(arguments["n"]) is not int:
                raise ToolError("n must be a JSON integer.")
        if CLIENT_LABEL == "workbuddy" and name in ("generate_image", "edit_image"):
            from .workbuddy_approval import authorize
            arguments = await authorize(name, arguments)
        return await super().call_tool(name, arguments, context)


server = ImageServer(
    name="openai-images",
    instructions=(
        "Generates and edits images with OpenAI's Image API. Every image is saved to the "
        "user's image folder at full resolution; the chat receives a smaller preview plus the "
        "saved path. Use quality 'low' for quick drafts. Each call costs the user money, so "
        "don't generate more images than asked for.\n\n"
        "Revisions: when the user asks to change an image already made or shared in this "
        "conversation (\"make the cat black\", \"now add sunglasses\"), call edit_image with the "
        "saved path of the most recent version and a prompt that states only the change plus what "
        "must stay the same. Don't call generate_image again, which draws a new, different image. "
        "Each revision is saved as a new numbered version (-v2, -v3, ...); to undo, edit an earlier "
        "version's path. Use generate_image only for a new image or when the user asks to start over.\n\n"
        "By default the newest image model is used; "
        "list_image_models shows what the user's key can use. To change their saved default, the "
        "user runs `uv run manage.py model <id>` themselves."
        + ("\n\n" + EXPLICIT_RULE if EXPLICIT else "")
    ),
)


def _safe(fn):
    @wraps(fn)
    def wrapped(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except (PolicyError, images.ImageRequestError, MissingKeyError) as err:
            raise ToolError(str(err)) from None
    return wrapped


READ_ONLY = ToolAnnotations(read_only_hint=True, destructive_hint=False)
IMAGE_CALL = ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=True)


def _image_tool(fn):
    """Registers an image tool, putting the explicit-mode rule first in its description."""
    description = fn.__doc__ or ""
    if EXPLICIT:
        description = f"{EXPLICIT_RULE}\n\n{description}"
    return server.tool(structured_output=False, description=description, annotations=IMAGE_CALL)(_safe(fn))


resolver = models.ModelResolver()


def _client() -> openai.OpenAI:
    try:
        key = resolve_api_key()
    except MissingKeyError as err:
        raise ToolError(str(err)) from err
    return make_client(key.value, timeout=OPENAI_TIMEOUT_SECONDS, source=CLIENT_LABEL, key_source=key.source)


def _to_content(saved: list[images.SavedImage], model: str, opened: bool) -> list[str | Image]:
    lines = [f"Saved {len(saved)} image(s) with {model}:"]
    for item in saved:
        lines.append(f"- {item.path}")
        lines.append(f"  Open: {item.path.as_uri()}")
    lines.append(f"Folder: {saved[0].path.parent.as_uri()}")
    if opened:
        lines.append("Opened in the user's default image viewer.")
    lines.append(
        "The previews below are downscaled; the files above are full resolution. When you reply, "
        "include each Open link as-is so the user can click it (a terminal can't show the image)."
    )
    content: list[str | Image] = ["\n".join(lines)]
    content += [Image(data=item.preview_jpeg, format="jpeg") for item in saved]
    return content


def _openai_errors(err: Exception) -> ToolError:
    return ToolError(api_problem(err))


def _run_image_call(call, requested_model: str | None, open_after: bool, options: capabilities.ImageOptions,
                    request_id: str | None = None, *, prepare_inputs=None) -> list[str | Image]:
    if request_id is not None:
        try:
            request_id = str(UUID(request_id))
        except ValueError:
            raise ToolError('request_id must be a UUID.') from None
    policy = Policy.load()
    if policy.client_limits and CLIENT_LABEL not in CLIENTS:
        raise PolicyError("Client budgets require a recognized --client launcher label.")
    limits = policy.limits_for(CLIENT_LABEL)
    setting = requested_model if requested_model is not None else models.configured_default()[0]
    options.check(None)
    if options.n > limits.max_images:
        raise PolicyError("Image count exceeds the owner limit.")
    if setting != models.LATEST:
        options.check(setting)
        if setting not in policy.models:
            raise PolicyError("Model is outside the owner allowlist.")
    else:
        eligible = [m for m in policy.models if m in capabilities.MODELS and m in pricing.CATALOG["models"]]
        if not eligible:
            raise PolicyError("No model matches local policy, capabilities and pricing.")
        compatible = []
        for candidate in eligible:
            try:
                options.check(candidate)
            except images.ImageRequestError as err:
                last_error = err
            else:
                compatible.append(candidate)
        if not compatible:
            raise last_error
    if options.references is not None and not policy.allow_unpriced_inputs:
        raise PolicyError("Reference input cost is unknown; owner policy blocks this edit.")
    if setting == models.LATEST and limits.per_call == 0:
        raise PolicyError("Paid calls are disabled. Set a local owner budget.")
    if prepare_inputs is not None:
        call = partial(call, inputs=prepare_inputs())
    client = _client()
    meter = MeteredImages(client, CLIENT_LABEL, request_id)
    try:
        if setting == models.LATEST:
            try:
                candidates = [m for m in resolver.available(client) if m.id in compatible]
                model = models.pick_latest(candidates)
            except openai.APIError:
                model = compatible[0]
            if not model:
                raise PolicyError("No available model matches local policy and pricing.")
        else:
            model = resolver.resolve(client, setting)
        options.check(model)
        saved = call(SimpleNamespace(images=meter), model)
        if meter.request_id:
            meter.saved = True
            ledger.outcome(meter.request_id, delivery="saved")
        if open_after:
            for item in saved:
                images.open_in_viewer(item.path)
        content = _to_content(saved, model, open_after)
        if meter.request_id:
            content[0] += f"\nLocal request ID: {meter.request_id} (see get_usage)."
        return content
    except (images.ImageRequestError, PolicyError) as err:
        if meter.response_received:
            ledger.outcome(meter.request_id, delivery="save_failed", error="Image result unavailable.")
            raise ToolError(f"{err} Check get_usage for {meter.request_id}.") from None
        raise ToolError(str(err)) from None
    except openai.APIError as err:
        raise _openai_errors(err) from None
    except Exception:
        if meter.request_id:
            ledger.outcome(meter.request_id, delivery="saved" if meter.saved else
                           "save_failed" if meter.response_received else "unconfirmed",
                           error="Local processing failed; inspect delivery and charges.")
        raise ToolError(f"Local file, ledger or image processing failed. Request: {meter.request_id or 'not sent'}.") from None
    finally:
        if hasattr(client, "close"):
            client.close()


def _validate_prompt(prompt):
    if not prompt.strip() or len(prompt) > 32000:
        raise ToolError("Use a non-empty prompt of at most 32000 characters.")


@_image_tool
def generate_image(
    prompt: str,
    size: str = "auto",
    quality: images.Quality = "auto",
    background: images.Background = "auto",
    output_format: images.OutputFormat = "png",
    n: int = 1,
    model: str | None = None,
    open_after: bool = False,
    request_id: str | None = None,
) -> list[str | Image]:
    """Generates new images from a text prompt and saves them to the user's image folder.

    For changes to an image that already exists, use edit_image on its saved path instead;
    generating again produces a different image rather than a revision.

    Args:
        request_id: Optional client-generated UUID. Reuse on retry to prevent a second paid request.
        prompt: What to draw. Be specific about subject, style, composition, and any text to render.
        size: "auto", or WIDTHxHEIGHT such as 1024x1024 (square), 1536x1024 (landscape), or
            1024x1536 (portrait). Only the verified 2.x models allow custom dimensions.
        quality: "low" for fast drafts up to "max". "auto" lets the model choose.
        background: "transparent" needs output_format "png" or "webp".
        output_format: File format of the saved image.
        n: Number of images, 1 to 4. Each one is billed.
        model: A model ID for this request only. Leave empty to use the user's default
            (the newest model unless they pinned one). See list_image_models.
        open_after: Open each saved image in the user's default image viewer. Set it when the
            user asks to see or open the result, when the client cannot display inline previews.
    """
    _validate_prompt(prompt)
    return _run_image_call(
        lambda client, chosen: images.generate(
            client,
            prompt,
            size=size,
            quality=quality,
            background=background,
            output_format=output_format,
            n=n,
            model=chosen,
            folder=images.output_dir(),
            now=datetime.now(),
            label="image-" + uuid4().hex[:12],
        ),
        model,
        open_after,
        capabilities.ImageOptions(size, quality, background, output_format, n),
        request_id,
    )


@_image_tool
def edit_image(
    prompt: str,
    image_paths: list[str],
    mask_path: str | None = None,
    size: str = "auto",
    quality: images.Quality = "auto",
    background: images.Background = "auto",
    output_format: images.OutputFormat = "png",
    n: int = 1,
    model: str | None = None,
    open_after: bool = False,
    input_fidelity: images.InputFidelity = "auto",
    request_id: str | None = None,
) -> list[str | Image]:
    """Revises an existing image, or combines several as references, and saves the result.

    This is the tool for follow-up changes ("make it black", "add sunglasses", "remove the
    background"): pass the saved path of the latest version from the previous result. The
    result is saved as the next numbered version, so earlier versions stay available.

    Args:
        request_id: Optional client-generated UUID. Reuse on retry to prevent a second paid request.
        prompt: The change to make, and what must stay the same, for example "Make the cat's
            fur black. Keep the pose, background, and lighting unchanged." For several
            references, describe the new image to build from them.
        image_paths: Full paths to one or more local PNG, JPEG, or WebP files. For a revision,
            the single most recent version.
        mask_path: Optional PNG whose transparent areas mark where to edit the first image.
        size: "auto" or WIDTHxHEIGHT, with the same rules as generate_image.
        quality: "low" for fast drafts up to "max".
        background: "transparent" needs output_format "png" or "webp".
        output_format: File format of the saved image.
        n: Number of results, 1 to 4. Each one is billed.
        model: A model ID for this request only. Leave empty to use the user's default.
        open_after: Open each saved image in the user's default image viewer. Set it when the
            user asks to see or open the result, when the client cannot display inline previews.
        input_fidelity: Use "auto" to omit the API parameter. GPT Image 1.5 accepts low or high,
            1 mini accepts low, and the verified 2.x models require auto here.
    """
    _validate_prompt(prompt)
    return _run_image_call(
        lambda client, chosen, inputs: images.edit_loaded(
            client,
            prompt,
            inputs,
            size=size,
            quality=quality,
            background=background,
            output_format=output_format,
            n=n,
            model=chosen,
            folder=images.output_dir(),
            now=datetime.now(),
            label="image-" + uuid4().hex[:12],
            input_fidelity=input_fidelity,
        ),
        model,
        open_after,
        capabilities.ImageOptions(size, quality, background, output_format, n, len(image_paths), input_fidelity),
        request_id,
        prepare_inputs=lambda: images.load_edit_inputs(image_paths, mask_path),
    )


def _model_overview(client: openai.OpenAI, query: str | None) -> str:
    try:
        available = resolver.available(client, refresh=True)
    except openai.APIError as err:
        raise _openai_errors(err) from None
    setting, source = models.configured_default()
    permitted = set(Policy.load().models).intersection(capabilities.MODELS, pricing.CATALOG["models"])
    latest = models.pick_latest([m for m in available if m.id in permitted])
    in_use = latest if setting == models.LATEST else setting
    matches = models.search(available, query)

    lines = [
        f"Default setting: {setting} (from {source}).",
        f"Model used when none is given: {in_use or 'none permitted'}.",
        f"Newest locally permitted: {latest or 'none found'}.",
        "",
        f"Image models this key can use{f' matching {query!r}' if query else ''}, newest first:",
    ]
    if not matches:
        lines.append("- none")
    for model in matches:
        tags = ["permitted" if model.id in permitted else "blocked by local policy, capabilities or pricing"]
        if model.id == latest:
            tags.append("newest")
        if model.id == in_use:
            tags.append("current default")
        if model.is_snapshot:
            tags.append("fixed snapshot")
        lines.append(f"- {model.id}" + (f" ({', '.join(tags)})" if tags else ""))
    lines.append("")
    lines.append("Prices differ by model; see https://openai.com/api/pricing/ for current rates.")
    return "\n".join(lines)


@server.tool(annotations=READ_ONLY)
@_safe
def list_image_models(query: str | None = None) -> str:
    """Lists the OpenAI image models the user's API key can use, newest first.

    Shows which model is used by default and whether the user pinned one.

    Args:
        query: Optional words to filter by, such as "2.5" or "flare".
    """
    with _client() as client:
        return _model_overview(client, query)


@server.tool(annotations=READ_ONLY)
@_safe
def estimate_image_cost(model: str, size: str = "auto", quality: images.Quality = "auto",
                        n: int = 1, prompt: str = "", reference_count: int = 0) -> dict:
    """Offline USD quote. Include the intended prompt and reference count (including mask).
    An omitted prompt budgets the maximum possible UTF-8 prompt. No files are read."""
    priced_or_verified = model in capabilities.MODELS or model in pricing.CATALOG["models"]
    capabilities.ImageOptions(size, quality, "auto", "png", n).check(model if priced_or_verified else None)
    if len(prompt) > 32000 or not 0 <= reference_count <= 17:
        raise ToolError("Prompt or reference count is out of range.")
    estimate = pricing.quote(model, size, quality, n, len(prompt.encode("utf-8")) if prompt else 128000,
                             reference_count)
    decision = ledger.admit("estimate", model, size, quality, n, estimate, CLIENT_LABEL, dry_run=True)
    return {"confidence": "unknown" if estimate.total is None else "estimated",
            "estimated_usd": usd(estimate.total), "output_estimate_usd": usd(estimate.output),
            "basis": estimate.reason, "price_date": pricing.CATALOG["verified_on"],
            "prompt_basis": "provided UTF-8 bytes" if prompt else "maximum prompt byte allowance",
            "source": pricing.CATALOG["source"], **decision}


@server.tool(annotations=READ_ONLY)
@_safe
def get_usage(request_id: str | None = None, limit: int = 20) -> list[dict]:
    """Read recent request statuses, numeric usage, reservations and delivery, optionally by UUID."""
    return ledger.usage(request_id, limit)


@server.tool(annotations=READ_ONLY)
@_safe
def get_cost_summary() -> list[dict]:
    """Local lifetime costs grouped by exact model and status, in USD."""
    return ledger.summary()


@server.tool(annotations=READ_ONLY)
@_safe
def get_budget_status() -> dict:
    """Read local policy and remaining day/month capacity in UTC; excludes organization credits."""
    policy = Policy.load()
    return {**ledger.budget(CLIENT_LABEL), "output_dir": str(images.output_dir()),
            "allow_all_local_references": policy.allow_all_local_references,
            "additional_read_dirs": [str(p) for p in policy.read_dirs],
            "default_model_setting": models.configured_default()[0]}


def main() -> None:
    global CLIENT_LABEL
    parser = argparse.ArgumentParser()
    parser.add_argument("--client", choices=(*CLIENTS, "amazon-quick"))
    label = parser.parse_args().client
    CLIENT_LABEL = canonical_client(label)
    logging.disable(logging.CRITICAL)  # SDK debug records may contain request options and images.
    server.run("stdio")


if __name__ == "__main__":
    main()
