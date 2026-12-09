"""Calls OpenAI's Image API, saves the results, and builds chat previews."""

import base64
import io
import os
import re
import subprocess
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from PIL import Image as PILImage

from openai_image_mcp import files, settings
from .policy import Policy, PolicyError, data_dir

from .capabilities import (Background, ImageOptions, ImageRequestError, InputFidelity, OutputFormat,
                           Quality, validate_options, validate_size)

OUTPUT_SUBFOLDER = "OpenAI Images"
LEGACY_OUTPUT_SUBFOLDER = "Claude Images"
PREVIEW_MAX_EDGE = 768
PREVIEW_JPEG_QUALITY = 80

# What edit_image may upload. Pillow format name -> (file extensions, MIME type).
SOURCE_FORMATS = {
    "PNG": ((".png",), "image/png"),
    "JPEG": ((".jpg", ".jpeg"), "image/jpeg"),
    "WEBP": ((".webp",), "image/webp"),
}
MASK_FORMATS = {"PNG": SOURCE_FORMATS["PNG"]}
MAX_SOURCE_BYTES = 50_000_000
MAX_MASK_BYTES = 4_000_000


def load_source_image(raw_path: str, formats: dict[str, tuple[tuple[str, ...], str]]) -> tuple[str, bytes, str]:
    """Reads a local file for upload, but only if it really is an allowed image.

    edit_image uploads files to OpenAI, so a path that a client passes in
    (a key file, a document) must never leave the machine. The extension, the
    size, and the decoded content all have to agree that it's an image, and the
    bytes that were checked are the bytes that get sent.

    Returns:
        A (filename, bytes, MIME type) tuple, the form the OpenAI SDK uploads.
    """
    limit = MAX_MASK_BYTES if formats is MASK_FORMATS else MAX_SOURCE_BYTES
    allowed = ", ".join(ext for exts, _ in formats.values() for ext in exts)
    path = Path(raw_path)
    policy = Policy.load()
    roots = None if policy.allow_all_local_references and formats is SOURCE_FORMATS else (
        *policy.read_dirs, policy.output or output_dir())
    try:
        with files.source_file(path, roots) as stream:
            if path.suffix.lower() not in {ext for exts, _ in formats.values() for ext in exts}:
                raise ImageRequestError(f"File isn't an allowed image type ({allowed}).")
            if os.fstat(stream.fileno()).st_size >= limit:
                raise ImageRequestError("File is larger than the allowed size.")
            data = stream.read(limit)
            if len(data) >= limit:
                raise ImageRequestError("File is larger than the allowed size.")
    except PolicyError as err:
        raise ImageRequestError(str(err)) from None
    except OSError:
        raise ImageRequestError("The supplied path isn't a file or is inaccessible.") from None
    try:
        with PILImage.open(io.BytesIO(data)) as probe:
            detected = probe.format
            probe.verify()
    except Exception as err:  # noqa: BLE001 - any decode failure means "not an image"
        raise ImageRequestError(f"File isn't a readable image.") from err
    if detected not in formats or path.suffix.lower() not in formats[detected][0]:
        raise ImageRequestError(f"File isn't an allowed image type ({allowed}).")
    return path.name, data, formats[detected][1]


@dataclass(frozen=True)
class SavedImage:
    path: Path
    preview_jpeg: bytes


def default_output_dir() -> Path:
    root = data_dir()
    legacy = files.local_path(root / LEGACY_OUTPUT_SUBFOLDER)
    return legacy if legacy.is_dir() else root / OUTPUT_SUBFOLDER


def configured_output_dir() -> tuple[Path, str]:
    """Returns (folder, where the choice came from), highest priority first:
    the IMAGE_OUTPUT_DIR environment variable, the saved setting, then the default."""
    for value, source in (
        (os.environ.get("IMAGE_OUTPUT_DIR"), "the IMAGE_OUTPUT_DIR environment variable"),
        (settings.read_settings().get("output_dir"), "your saved setting"),
    ):
        if not value:
            continue
        # Only a full folder path counts; anything else (a relative path, or a value that
        # isn't text in a hand-edited settings file) falls back rather than guessing.
        folder = Path(value).expanduser() if isinstance(value, str) else None
        if folder is not None and folder.is_absolute():
            return folder, source
        return default_output_dir(), f"the built-in default, because {source} isn't a full folder path"
    return default_output_dir(), "the built-in default"


def output_dir() -> Path:
    """The folder images are saved to. Read on every request, so a change applies at once."""
    return Policy.load().output or configured_output_dir()[0]


def request_options(model: str, size: str, quality: str, background: str, output_format: str, n: int) -> dict[str, Any]:
    """Builds the Image API arguments, sending only the options that differ from OpenAI's defaults.

    Leaving defaults out keeps older or cheaper models working when they don't
    support a newer option. DALL-E models return a URL unless asked for base64.
    """
    options: dict[str, Any] = {"model": model}
    if size != "auto":
        options["size"] = size
    if quality != "auto":
        options["quality"] = quality
    if background != "auto":
        options["background"] = background
    if output_format != "png":
        options["output_format"] = output_format
    if n != 1:
        options["n"] = n
    if model.startswith("dall-e"):
        options["response_format"] = "b64_json"
    return options


def slugify(prompt: str, max_words: int = 6) -> str:
    words = re.findall(r"[a-z0-9]+", prompt.lower())[:max_words]
    return "-".join(words)[:80] or "image"


_SAVED_NAME = re.compile(r"^\d{4}-\d{2}-\d{2}_\d{6}_(?P<base>.+?)(?:-v(?P<version>\d+))?$")


def revision_label(source_name: str) -> str:
    """Names an edit after the image it revises, numbering versions.

    An image this server saved as `<date>_<time>_a-cat.png` is version 1, so its
    edit becomes `a-cat-v2`, the edit of that becomes `a-cat-v3`, and so on. An
    image from anywhere else becomes `<its name>-edit`.
    """
    stem = Path(source_name).stem
    match = _SAVED_NAME.match(stem)
    if match:
        # The base comes from a file name, so reduce it to the same safe characters a
        # prompt slug uses, and keep both it and the counter to a sensible length.
        base = re.sub(r"[^a-z0-9]+", "-", match["base"].lower()).strip("-")[:80] or "image"
        version = min(int(match["version"] or 1), 9998)
        return f"{base}-v{version + 1}"
    return f"{slugify(stem)}-edit"


def unique_paths(folder: Path, label: str, extension: str, count: int, now: datetime) -> list[Path]:
    """Builds `<date>_<time>_<label>[-k].<ext>` paths that don't overwrite existing files."""
    stem = f"{now:%Y-%m-%d_%H%M%S}_{label}"
    paths: list[Path] = []
    suffix = 0
    while len(paths) < count:
        label = stem if count == 1 and suffix == 0 else f"{stem}-{suffix + 1}"
        candidate = folder / f"{label}.{extension}"
        if not os.path.lexists(candidate) and candidate not in paths:
            paths.append(candidate)
        suffix += 1
    return paths


def open_in_viewer(path: Path) -> None:
    """Opens a file this server just saved in the system's default image viewer.

    Only ever called with paths save_results wrote, never with a path from the
    tool's arguments, so it can't be used to launch anything else.
    """
    if os.name == "nt":
        os.startfile(path)  # noqa: S606 - our own freshly written image file
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])


def make_preview(image_bytes: bytes) -> bytes:
    """Downscales an image to a JPEG preview, flattening transparency onto white."""
    with PILImage.open(io.BytesIO(image_bytes)) as img:
        img.thumbnail((PREVIEW_MAX_EDGE, PREVIEW_MAX_EDGE))
        if img.mode in ("RGBA", "LA", "P"):
            rgba = img.convert("RGBA")
            flat = PILImage.new("RGB", rgba.size, "white")
            flat.paste(rgba, mask=rgba.getchannel("A"))
            img = flat
        elif img.mode != "RGB":
            img = img.convert("RGB")
        out = io.BytesIO()
        img.save(out, format="JPEG", quality=PREVIEW_JPEG_QUALITY)
        return out.getvalue()


def save_results(response: Any, label: str, output_format: str, folder: Path, now: datetime) -> list[SavedImage]:
    """Writes each base64 image in an Images API response to disk."""
    payloads = [item.b64_json for item in (response.data or []) if getattr(item, "b64_json", None)]
    if not payloads:
        raise ImageRequestError("OpenAI returned no image data.")
    extension = "jpg" if output_format == "jpeg" else output_format
    if extension not in {"png", "jpg", "webp"}:
        raise ImageRequestError("Unsupported output format.")
    saved = []
    with files.locked_directory(folder, create=True) as directory_fd:
        paths = unique_paths(folder, label, extension, len(payloads), now)
        for path, payload in zip(paths, payloads):
            image_bytes = base64.b64decode(payload, validate=True)
            preview = make_preview(image_bytes)
            while True:
                try:
                    files.write_new(path, image_bytes, directory_fd)
                    break
                except FileExistsError:
                    path = unique_paths(folder, label, extension, 1, now)[0]
            saved.append(SavedImage(path=path, preview_jpeg=preview))
    return saved


def generate(
    client: Any,
    prompt: str,
    *,
    size: str,
    quality: str,
    background: str,
    output_format: str,
    n: int,
    model: str,
    folder: Path,
    now: datetime,
    label: str | None = None,
) -> list[SavedImage]:
    ImageOptions(size, quality, background, output_format, n).check(model)
    files.local_path(folder)
    response = client.images.generate(
        prompt=prompt, **request_options(model, size, quality, background, output_format, n)
    )
    return save_results(response, label or slugify(prompt), output_format, folder, now)


def edit(
    client: Any,
    prompt: str,
    image_paths: Sequence[str],
    *,
    mask_path: str | None,
    size: str,
    quality: str,
    background: str,
    output_format: str,
    n: int,
    model: str,
    folder: Path,
    now: datetime,
    input_fidelity: str = "auto",
    label: str | None = None,
) -> list[SavedImage]:
    ImageOptions(size, quality, background, output_format, n, len(image_paths), input_fidelity).check(model)
    return edit_loaded(client, prompt, load_edit_inputs(image_paths, mask_path), size=size, quality=quality,
                       background=background, output_format=output_format, n=n, model=model,
                       folder=folder, now=now, input_fidelity=input_fidelity, label=label)


def load_edit_inputs(image_paths, mask_path):
    sources = []
    total_bytes = 0
    for path in image_paths:
        source = load_source_image(path, SOURCE_FORMATS)
        total_bytes += len(source[1])
        if total_bytes > 100 * 1024 * 1024:
            raise ImageRequestError("Reference images exceed the combined 100 MiB limit.")
        sources.append(source)
    mask = load_source_image(mask_path, MASK_FORMATS) if mask_path is not None else None
    if mask:
        with PILImage.open(io.BytesIO(sources[0][1])) as first, PILImage.open(io.BytesIO(mask[1])) as overlay:
            if first.size != overlay.size:
                raise ImageRequestError("Mask dimensions must match the first image.")
            if not overlay.has_transparency_data:
                raise ImageRequestError("Use a PNG mask with an alpha channel.")
    return sources, mask


def edit_loaded(client, prompt, inputs, *, size, quality, background, output_format, n, model,
                folder, now, input_fidelity, label):
    """Send the same checked bytes that were read before model discovery."""
    files.local_path(folder)
    sources, mask = inputs
    kwargs: dict[str, Any] = {
        "prompt": prompt,
        "image": sources if len(sources) > 1 else sources[0],
        **request_options(model, size, quality, background, output_format, n),
    }
    if mask:
        kwargs["mask"] = mask
    if input_fidelity != "auto":
        kwargs["input_fidelity"] = input_fidelity
    response = client.images.edit(**kwargs)
    # One source image is a revision, named after it; several are a new composition.
    label = revision_label(sources[0][0]) if len(sources) == 1 else (label or slugify(prompt))
    return save_results(response, label, output_format, folder, now)
