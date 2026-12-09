import os
from pathlib import Path
from unittest.mock import Mock

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from openai_image_mcp import admin, files, ledger, server, settings
from openai_image_mcp.policy import PolicyError
from test_budget import MODEL, USAGE, MockEndpoint, configure, install_mock
from test_images import fake_response, png_bytes


@pytest.mark.parametrize("drive_type", [2, 3], ids=["removable", "fixed"])
def test_reference_from_an_unlisted_folder(monkeypatch, tmp_path, drive_type):
    monkeypatch.setattr(files, "_get_drive_type", lambda root: drive_type)
    out = tmp_path / "out"
    source = tmp_path / "桌面 示例.png"
    source.write_bytes(png_bytes())
    configure(output_dir=str(out), allow_unpriced_inputs=True, allow_all_local_references=True)
    response = fake_response()
    response.usage = USAGE
    endpoint = MockEndpoint(response)
    install_mock(monkeypatch, endpoint)

    assert server.get_budget_status()["allow_all_local_references"] is True
    with pytest.raises(ToolError, match="outside the allowed directories"):
        server.edit_image("fixture", [str(source)], mask_path=str(source), model=MODEL)
    assert not endpoint.calls and not ledger.usage()
    server.edit_image("fixture", [str(source)], model=MODEL, size="1024x1024", quality="low")
    assert len(endpoint.calls) == 1 and endpoint.calls[0]["image"][1] == source.read_bytes()
    assert len(list(out.glob("*.png"))) == 1


def test_all_local_references_still_rejects_network_paths(monkeypatch):
    with pytest.raises(PolicyError, match="local"):
        with files.source_file(Path("//round3.invalid/share/image.png"), None):
            pytest.fail("UNC reference accepted")
    monkeypatch.setattr(files, "_get_drive_type", lambda root: 4)
    with pytest.raises(PolicyError, match="network"):
        with files.source_file(Path("Z:/image.png"), None):
            pytest.fail("Mapped reference accepted")


def test_disk_root_is_allowed_as_input_parent_only(tmp_path):
    root = Path(tmp_path.anchor)
    with files.locked_directory(root):
        pass
    with pytest.raises(PolicyError, match="dedicated"):
        with files.locked_directory(root, create=True):
            pytest.fail("Disk root accepted as an output directory")

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows drive types")


def test_fixed_drive_allows_input_and_output(tmp_path, monkeypatch):
    drive_type = Mock(return_value=3)  # DRIVE_FIXED
    monkeypatch.setattr(files, "_get_drive_type", drive_type)
    folder = tmp_path / "图片"
    with files.locked_directory(folder, create=True) as directory_fd:
        files.write_new(folder / "image.png", b"fixture", directory_fd)
    with files.source_file(folder / "image.png", [folder]) as stream:
        assert stream.read() == b"fixture"
    assert drive_type.called
    assert all(call.args == (tmp_path.anchor,) for call in drive_type.call_args_list)


@pytest.mark.parametrize(("drive_type", "message"), [(4, "network"), (1, "missing"), (0, "unknown")])
@pytest.mark.parametrize("direction", ["input", "output"])
def test_unusable_drive_rejected_before_file_io(monkeypatch, drive_type, message, direction):
    import win32file

    folder = Path("Z:/round3-fixture")
    query = Mock(return_value=drive_type)
    monkeypatch.setattr(files, "_get_drive_type", query)
    monkeypatch.setattr(win32file, "CreateFile", lambda *a: pytest.fail("unexpected file open"))
    monkeypatch.setattr(Path, "mkdir", lambda *a, **kw: pytest.fail("unexpected directory creation"))
    with pytest.raises(PolicyError, match=message):
        if direction == "input":
            with files.source_file(folder / "input.png", [folder]):
                pytest.fail("input accepted")
        else:
            with files.locked_directory(folder, create=True):
                pytest.fail("output accepted")
    query.assert_called_once_with(folder.anchor)


@pytest.mark.parametrize("direction", ["input", "output"])
def test_unc_rejected_without_querying_the_network(monkeypatch, direction):
    folder = Path("//round3.invalid/share/images")
    monkeypatch.setattr(files, "_get_drive_type", lambda root: pytest.fail("queried a UNC share"))
    with pytest.raises(PolicyError, match="local"):
        if direction == "input":
            with files.source_file(folder / "image.png", [folder]):
                pytest.fail("UNC input accepted")
        else:
            with files.locked_directory(folder, create=True):
                pytest.fail("UNC output accepted")


@pytest.mark.parametrize("tool", ["generate", "edit"])
def test_mapped_output_never_reserves_or_dispatches(monkeypatch, tmp_path, tool):
    source = tmp_path / "in.png"
    source.write_bytes(png_bytes((8, 8)))
    monkeypatch.setattr(files, "_get_drive_type", lambda root: 4 if root == "Z:\\" else 3)
    monkeypatch.setenv("IMAGE_OUTPUT_DIR", "Z:/fixture")
    configure(read_dirs=[str(tmp_path)], allow_unpriced_inputs=True)
    monkeypatch.setattr(server, "_client", lambda: object())
    monkeypatch.setattr(ledger, "admit", lambda *a, **kw: pytest.fail("reserved on invalid output"))
    with pytest.raises(ToolError, match="network"):
        if tool == "generate":
            server.generate_image("fixture", model=MODEL)
        else:
            server.edit_image("fixture", [str(source)], model=MODEL)
    assert ledger.usage() == []


def test_cli_cannot_probe_or_save_mapped_output(monkeypatch, tmp_path):
    settings.save_setting("output_dir", str(tmp_path))
    before = settings.settings_path().read_bytes()
    monkeypatch.setattr(files, "_get_drive_type", lambda root: 4)
    monkeypatch.setattr(Path, "resolve", lambda *a, **kw: pytest.fail("resolved a remote path"))
    monkeypatch.setattr(Path, "mkdir", lambda *a, **kw: pytest.fail("created a remote directory"))
    assert admin.main(["folder", "Z:/fixture"]) == 1
    assert settings.settings_path().read_bytes() == before
