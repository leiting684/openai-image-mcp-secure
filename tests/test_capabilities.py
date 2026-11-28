import os
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import anyio
import pytest
from mcp.server.mcpserver.exceptions import ToolError

from openai_image_mcp import capabilities as caps
from openai_image_mcp import files, images, ledger, models, pricing, server, settings
from openai_image_mcp.policy import PolicyError, data_dir
from test_budget import MODEL, configure
from test_clients import session
from test_images import NOW, call_edit, fake_response, png_bytes

OLDER = ("gpt-image-1-mini", "gpt-image-1.5")
SECOND = ("gpt-image-2", "gpt-image-2-2026-04-21")
NEWER = (
    "gpt-image-2.5-flare", "gpt-image-2.5-flare-2026-09-08",
    "gpt-image-2.5-sunburst", "gpt-image-2.5-sunburst-2026-09-08",
    "gpt-image-2.6-flare", "gpt-image-2.6-sunburst",
)
ALL = OLDER + SECOND + NEWER
DEFAULT = caps.ImageOptions("auto", "auto", "auto", "png", 1)


def test_verified_catalog_covers_every_priced_model():
    assert set(ALL) == set(caps.MODELS) == set(pricing.CATALOG["models"])


@pytest.mark.parametrize("model", ALL)
@pytest.mark.parametrize("fidelity", ["auto", "low", "high", "medium"])
def test_edit_fidelity_and_exact_payload(tmp_path, monkeypatch, model, fidelity):
    client = Mock()
    client.images.edit.return_value = fake_response(data=png_bytes((8, 8)))
    valid = (fidelity == "auto" or model == "gpt-image-1.5" and fidelity in ("low", "high")
             or model == "gpt-image-1-mini" and fidelity == "low")
    source = tmp_path / "reference.png"
    source.write_bytes(png_bytes((8, 8)))
    def edit():
        return images.edit(client, "edit", [str(source)], mask_path=None, size="auto", quality="auto",
                           background="auto", output_format="png", n=1, model=model, folder=tmp_path / "out",
                           now=NOW, input_fidelity=fidelity)
    if valid:
        assert edit()[0].path.is_file()
        expected = {"prompt": "edit", "model": model, "image": ("reference.png", source.read_bytes(), "image/png")}
        if fidelity != "auto":
            expected["input_fidelity"] = fidelity
        client.images.edit.assert_called_once_with(**expected)
    else:
        monkeypatch.setattr(images, "load_source_image", lambda *a: pytest.fail("read before validation"))
        with pytest.raises(caps.ImageRequestError, match="input_fidelity"):
            edit()
        client.images.edit.assert_not_called()


@pytest.mark.parametrize("model", ALL)
def test_sizes_and_quality_by_model(model):
    for size in ("auto", "1024x1024", "1024x1536", "1536x1024"):
        assert caps.validate_size(size, model) == size
    for size in ("1024x640", "640x1024", "3840x2160", "2160x3840", "1536x512", "512x1536"):
        if model in OLDER:
            with pytest.raises(caps.ImageRequestError):
                caps.validate_size(size, model)
        else:
            assert caps.validate_size(size, model) == size
    for quality in ("auto", "low", "medium", "high", "xhigh", "max", "ultra"):
        opts = replace(DEFAULT, quality=quality)
        if quality == "ultra" or quality in ("xhigh", "max") and model not in NEWER:
            with pytest.raises(caps.ImageRequestError, match="quality"):
                opts.check(model)
        else:
            opts.check(model)


@pytest.mark.parametrize("size", ["1008x640", "3840x2176", "3856x2048", "1552x512", "512x1552",
                                  "1537x1024", "01280x1024", "0x0"])
def test_custom_size_just_outside_boundaries(size):
    with pytest.raises(caps.ImageRequestError):
        caps.validate_size(size, MODEL)


@pytest.mark.parametrize("model", ALL)
def test_common_raster_options(model):
    for fmt in ("png", "jpeg", "webp"):
        for bg in ("auto", "opaque", "transparent"):
            opts = replace(DEFAULT, n=4, references=16, background=bg, output_format=fmt)
            if (fmt, bg) == ("jpeg", "transparent"):
                with pytest.raises(caps.ImageRequestError):
                    opts.check(model)
            else:
                opts.check(model)
    for changes in ({"n": 5}, {"n": True}, {"references": 0}, {"references": 17},
                    {"output_format": "svg"}, {"background": "blue"}, {"input_fidelity": "high"}):
        with pytest.raises(caps.ImageRequestError):
            replace(DEFAULT, **changes).check(model)


@pytest.mark.parametrize(("model", "options"), [
    ("gpt-image-future", {}), ("gpt-image-1-mini", {"size": "3840x2160"}),
    ("gpt-image-1-mini", {"quality": "max"}), (MODEL, {"input_fidelity": "low"}),
    ("latest", {"input_fidelity": "high"}), (MODEL, {"background": "transparent", "output_format": "jpeg"}),
])
def test_incompatible_edit_rejected_before_key_file_lookup_or_hold(model, options, monkeypatch):
    configure(models=[MODEL, "gpt-image-1-mini", "gpt-image-future"], allow_unpriced_inputs=True)
    def forbidden(*a, **kw):
        pytest.fail("unexpected file, credential, catalog or admission access")
    monkeypatch.setattr(server, "_client", forbidden)
    monkeypatch.setattr(images, "load_source_image", forbidden)
    monkeypatch.setattr(ledger, "admit", forbidden)
    with pytest.raises(ToolError):
        server.edit_image("x", ["absent.png"], model=model, **options)
    assert ledger.usage() == []


def test_latest_uses_only_compatible_visible_models(monkeypatch, tmp_path):
    configure(models=[MODEL, "gpt-image-1.5"], allow_unpriced_inputs=True)
    monkeypatch.setattr(server, "_client", lambda: SimpleNamespace())
    monkeypatch.setattr(server.resolver, "available", lambda client: [models.ImageModel(m, 1) for m in (MODEL, "gpt-image-1.5")])
    saved = images.SavedImage(tmp_path / "out.png", b"preview")
    content = server._run_image_call(lambda client, chosen: [saved], "latest", False,
                                     replace(DEFAULT, references=1, input_fidelity="high"))
    assert "with gpt-image-1.5:" in content[0]


def test_invalid_file_rejected_before_latest_discovery(tmp_path, monkeypatch):
    configure(read_dirs=[str(tmp_path)], allow_unpriced_inputs=True)
    monkeypatch.setattr(server, "_client", lambda: pytest.fail("unexpected discovery"))
    with pytest.raises(ToolError, match="isn't a file"):
        server.edit_image("x", [str(tmp_path / "missing.png")], model="latest")
    assert ledger.usage() == []


@pytest.mark.parametrize("options", [{"quality": "max"}, {"size": "1280x1024"}])
def test_quote_and_generate_reject_same_unverified_combination(options, monkeypatch):
    configure()
    monkeypatch.setattr(server, "_client", lambda: pytest.fail("unexpected client"))
    monkeypatch.setattr(ledger, "admit", lambda *a, **kw: pytest.fail("unexpected reservation"))
    for run in (lambda: server.estimate_image_cost("gpt-image-1-mini", **options),
                lambda: server.generate_image("x", model="gpt-image-1-mini", **options)):
        with pytest.raises(ToolError):
            run()


@pytest.mark.parametrize(("size", "mode", "match"), [((8, 16), "RGBA", "dimensions"), ((8, 8), "RGB", "alpha")])
def test_mask_checked_before_dispatch(tmp_path, size, mode, match):
    source, mask = tmp_path / "img.png", tmp_path / "mask.png"
    source.write_bytes(png_bytes((8, 8)))
    mask.write_bytes(png_bytes(size, mode))
    client = Mock()
    with pytest.raises(caps.ImageRequestError, match=match):
        call_edit(tmp_path, [source], mask, client)
    client.images.edit.assert_not_called()


@pytest.mark.parametrize(("formats", "limit"), [(images.MASK_FORMATS, "MAX_MASK_BYTES"),
                                                (images.SOURCE_FORMATS, "MAX_SOURCE_BYTES")])
def test_file_byte_limit_is_exclusive(tmp_path, monkeypatch, formats, limit):
    path = tmp_path / "img.png"
    data = png_bytes((8, 8))
    path.write_bytes(data)
    monkeypatch.setattr(images, limit, len(data) + 1)
    assert images.load_source_image(str(path), formats)[1] == data
    monkeypatch.setattr(images, limit, len(data))
    with pytest.raises(caps.ImageRequestError, match="allowed size"):
        images.load_source_image(str(path), formats)


def test_paid_stdio_tools_reject_unknown_arguments_before_dispatch(tmp_path):
    configure(output_dir=str(tmp_path / "out"), allow_unpriced_inputs=True)
    async def run():
        async with session(tmp_path, "antigravity") as client:
            for name, extra in (("generate_image", {"input_fidelity": "high"}),
                                ("estimate_image_cost", {"background": "transparent"}),
                                ("edit_image", {"image_paths": ["unused.png"], "extra_headers": {"test": "fixture"}})):
                result = await client.call_tool(name, {"model": MODEL, "prompt": "fixture", **extra})
                assert result.is_error and "Unrecognized" in result.content[0].text
            for n in (True, "1", 1.5):
                result = await client.call_tool("generate_image", {"model": MODEL, "prompt": "fixture", "n": n})
                assert result.is_error and "integer" in result.content[0].text
    anyio.run(run)
    assert ledger.usage() == [] and not (tmp_path / "out").exists()


def test_both_default_folders_and_explicit_overrides_leave_original_alone(tmp_path, monkeypatch):
    legacy, current = (data_dir() / name for name in ("Claude Images", "OpenAI Images"))
    assert images.output_dir() == current and not current.exists()
    legacy.mkdir()
    old = legacy / "existing.png"
    data = png_bytes((8, 8))
    old.write_bytes(data)
    timestamp = old.stat().st_mtime_ns
    assert images.output_dir() == legacy and not current.exists()
    current.mkdir()
    assert images.output_dir() == legacy
    settings.save_setting("output_dir", str(tmp_path / "saved"))
    assert images.output_dir() == tmp_path / "saved"
    monkeypatch.setenv("IMAGE_OUTPUT_DIR", str(tmp_path / "env"))
    assert images.output_dir() == tmp_path / "env"
    configure(output_dir=str(tmp_path / "policy"))
    assert images.output_dir() == tmp_path / "policy"
    assert old.read_bytes() == data and old.stat().st_mtime_ns == timestamp
    assert list(legacy.iterdir()) == [old] and list(current.iterdir()) == []


@pytest.mark.skipif(os.name != "nt", reason="Windows path semantics")
def test_windows_path_validation_on_both_python_versions(tmp_path):
    good = tmp_path / "图片 空格" / "ref.png"
    assert files.local_path(good) == good
    for bad in (tmp_path / "NUL.png", tmp_path / "trailing.", tmp_path / "img.png:stream",
                tmp_path / ".." / "img.png", Path("//files.example/share/ref.png")):
        with pytest.raises(PolicyError, match="full local path"):
            files.local_path(bad)
