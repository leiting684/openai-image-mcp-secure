"""Verified direct Images API raster parameters. See docs/MODELS.md."""

import re
from dataclasses import dataclass
from typing import Literal

Quality = Literal["auto", "low", "medium", "high", "xhigh", "max"]
Background = Literal["auto", "transparent", "opaque"]
InputFidelity = Literal["auto", "low", "high"]
OutputFormat = Literal["png", "jpeg", "webp"]

MAX_IMAGES_PER_CALL = 4
MAX_REFERENCES = 16
STANDARD_SIZES = ("auto", "1024x1024", "1536x1024", "1024x1536")
BASE_QUALITIES = ("auto", "low", "medium", "high")
EXTENDED_QUALITIES = (*BASE_QUALITIES, "xhigh", "max")


class ImageRequestError(ValueError):
    """An invalid local image request."""


@dataclass(frozen=True)
class Capabilities:
    custom_sizes: bool
    qualities: tuple[str, ...]
    explicit_fidelity: tuple[str, ...] = ()


CUSTOM = Capabilities(True, BASE_QUALITIES)
EXTENDED = Capabilities(True, EXTENDED_QUALITIES)
MODELS = {
    "gpt-image-1-mini": Capabilities(False, BASE_QUALITIES, ("low",)),
    "gpt-image-1.5": Capabilities(False, BASE_QUALITIES, ("low", "high")),
    "gpt-image-2": CUSTOM,
    "gpt-image-2-2026-04-21": CUSTOM,
    "gpt-image-2.5-flare": EXTENDED,
    "gpt-image-2.5-flare-2026-09-08": EXTENDED,
    "gpt-image-2.5-sunburst": EXTENDED,
    "gpt-image-2.5-sunburst-2026-09-08": EXTENDED,
    "gpt-image-2.6-flare": EXTENDED,
    "gpt-image-2.6-sunburst": EXTENDED,
}


def profile(model: str) -> Capabilities:
    if model not in MODELS:
        raise ImageRequestError("No verified image capabilities for this exact model.")
    return MODELS[model]


def validate_size(size: str, model: str | None = None) -> str:
    caps = profile(model) if model is not None else EXTENDED
    if size in STANDARD_SIZES:
        return size
    if not caps.custom_sizes:
        raise ImageRequestError("This model supports auto, 1024x1024, 1536x1024 and 1024x1536.")
    match = re.fullmatch(r"([1-9][0-9]{0,3})x([1-9][0-9]{0,3})", size)
    if not match:
        raise ImageRequestError("Size must be 'auto' or WIDTHxHEIGHT.")
    width, height = map(int, match.groups())
    if width % 16 or height % 16:
        raise ImageRequestError("Width and height must be multiples of 16.")
    if max(width, height) > 3840:
        raise ImageRequestError("No edge may exceed 3840 pixels.")
    if max(width, height) > 3 * min(width, height):
        raise ImageRequestError("The aspect ratio must be between 1:3 and 3:1.")
    if not 655_360 <= width * height <= 8_294_400:
        raise ImageRequestError("The total pixels must be between 655,360 and 8,294,400.")
    return size


def validate_options(n: int, background: str, output_format: str) -> None:
    if type(n) is not int or not 1 <= n <= MAX_IMAGES_PER_CALL:
        raise ImageRequestError(f"n must be between 1 and {MAX_IMAGES_PER_CALL}.")
    if background not in ("auto", "opaque", "transparent"):
        raise ImageRequestError("Unsupported background.")
    if output_format not in ("png", "jpeg", "webp"):
        raise ImageRequestError("Choose png, jpeg or webp.")
    if background == "transparent" and output_format == "jpeg":
        raise ImageRequestError("A transparent background needs png or webp.")


@dataclass(frozen=True)
class ImageOptions:
    size: str
    quality: str
    background: str
    output_format: str
    n: int
    references: int | None = None  # None denotes generation
    input_fidelity: str = "auto"

    def check(self, model: str | None) -> None:
        validate_size(self.size, model)
        validate_options(self.n, self.background, self.output_format)
        caps = profile(model) if model is not None else EXTENDED
        if self.quality not in caps.qualities:
            raise ImageRequestError("Unsupported quality for this model.")
        if self.references is not None and not 1 <= self.references <= MAX_REFERENCES:
            raise ImageRequestError("Give between 1 and 16 reference image paths.")
        if self.input_fidelity != "auto":
            allowed = caps.explicit_fidelity if model is not None else ("low", "high")
            if self.references is None or self.input_fidelity not in allowed:
                raise ImageRequestError("Unsupported input_fidelity for this image request.")
