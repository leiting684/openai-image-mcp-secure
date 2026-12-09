import json
import os
import subprocess
import sys
from copy import deepcopy
from unittest.mock import Mock

import pytest

from openai_image_mcp import owner_settings as owner, owner_window
from openai_image_mcp.policy import PolicyError, data_dir

CLIENT = "amazon_quick"


def test_workbuddy_approval_preference_requires_owner_and_uses_private_file(monkeypatch):
    root = data_dir()
    original = (root / "policy.json").read_bytes()
    option = root / owner.WORKBUDDY_OPTION
    field = "workbuddy_auto_generate"
    decision = Mock(return_value=False)
    monkeypatch.setattr(owner_window, "confirm_text", decision)
    assert owner.read("workbuddy")[field] is False
    assert field not in owner.read(CLIENT)
    for other in ("amazon_quick", "antigravity", "dsh"):
        with pytest.raises(PolicyError):
            owner.review(other, {field: True})
    with pytest.raises(PolicyError):
        owner.review("workbuddy", {field: "true"})
    decision.assert_not_called()
    assert not owner.review("workbuddy", {field: True})
    assert not option.exists()
    decision.return_value = True
    assert owner.review("workbuddy", {field: True})
    assert owner.read("workbuddy")[field] is True
    assert owner.review("workbuddy", {field: False})
    assert owner.read("workbuddy")[field] is False
    option.write_bytes(b'{"enabled":true}')
    assert not owner.workbuddy_auto_generate()
    assert (root / "policy.json").read_bytes() == original and not (root / "usage.sqlite3").exists()


def test_missing_policy_reads_defaults_without_creating_state(monkeypatch, tmp_path):
    root = tmp_path / "new-user"
    monkeypatch.setattr(owner, "data_dir", lambda: root)
    original = owner.read(CLIENT)
    assert original["shared"] == {"per_call_usd": "0", "daily_usd": "0", "monthly_usd": "0",
                                  "daily_calls": 0, "max_images": 1}
    assert original["client"] == dict.fromkeys(original["shared"])
    confirm = Mock(return_value=False)
    monkeypatch.setattr(owner_window, "confirm", confirm)
    assert owner.review(CLIENT, deepcopy(original)) is False
    confirm.assert_not_called()
    original["client"]["daily_calls"] = 0
    assert owner.review(CLIENT, original) is False
    confirm.assert_called_once()
    assert not root.exists()
    confirm.return_value = True
    assert owner.review(CLIENT, original) is True
    assert json.loads((root / "policy.json").read_bytes()) == {"client_limits": {CLIENT: {"daily_calls": 0}}}
    assert not (root / "usage.sqlite3").exists()


def test_save_preserves_other_clients_and_fields_and_doesnt_expand_default(tmp_path, monkeypatch):
    raw = {"models": ["custom-model"], "allow_unpriced_inputs": True,
           "per_call_usd": "0.0000", "client_limits": {"dsh": {"daily_usd": "1.00"}, CLIENT: {"daily_calls": 3}}}
    path = data_dir() / "policy.json"
    path.write_text(json.dumps(raw), "utf-8")
    edit = owner.read(CLIENT)
    edit["client"]["daily_calls"] = None
    edit["paths"]["read_dirs"] = [str(tmp_path / "参考图")]
    edit["paths"]["output_dir"] = str(tmp_path / "新输出")
    monkeypatch.setattr(owner_window, "confirm", lambda *args: True)
    assert owner.review(CLIENT, edit)
    del raw["client_limits"][CLIENT]
    raw.update(read_dirs=edit["paths"]["read_dirs"], output_dir=edit["paths"]["output_dir"])
    assert json.loads(path.read_bytes()) == raw
    assert not (tmp_path / "新输出").exists()
    assert not (path.parent / "usage.sqlite3").exists()
    assert not list(path.parent.glob(".owner-*.tmp"))


@pytest.mark.parametrize(("scope", "name", "value"), [
    ("shared", "daily_usd", 2), ("client", "daily_usd", "NaN"), ("client", "monthly_usd", "2e3"),
    ("client", "per_call_usd", "0.1234567891"), ("shared", "daily_usd", "1000001"),
    ("shared", "daily_calls", False), ("client", "max_images", 5), ("shared", "extra", 1),
    ("paths", "read_dirs", ["relative"]), ("paths", "allow_all_local_references", 1),
    ("paths", "read_dirs", [42]), ("paths", "output_dir", "//example.invalid/share/output"),
    ("paths", "models", ["outside-scope"]),
])
def test_invalid_proposal_never_reaches_review(scope, name, value, monkeypatch):
    confirm = Mock()
    monkeypatch.setattr(owner_window, "confirm", confirm)
    path = data_dir() / "policy.json"
    original = path.read_bytes()
    edit = owner.read(CLIENT)
    edit[scope][name] = value
    with pytest.raises(PolicyError):
        owner.review(CLIENT, edit)
    confirm.assert_not_called()
    assert path.read_bytes() == original


def test_file_component_in_proposed_directory_is_rejected(tmp_path, monkeypatch):
    (tmp_path / "file").write_bytes(b"fixture")
    monkeypatch.setattr(owner_window, "confirm", Mock(side_effect=AssertionError))
    edit = owner.read(CLIENT)
    edit["paths"]["output_dir"] = str(tmp_path / "file" / "output")
    with pytest.raises(PolicyError):
        owner.review(CLIENT, edit)


def test_concurrent_owner_can_finish_while_first_review_is_open(monkeypatch):
    quick = owner.read(CLIENT)
    dsh = owner.read("dsh")
    quick["client"]["daily_calls"] = 3
    dsh["client"]["daily_calls"] = 7

    def confirm(client, *args):
        if client == CLIENT:
            assert owner.review("dsh", dsh)
        return True

    monkeypatch.setattr(owner_window, "confirm", confirm)
    with pytest.raises(PolicyError, match="核对期间"):
        owner.review(CLIENT, quick)
    assert owner.read("dsh")["client"]["daily_calls"] == 7
    assert owner.read(CLIENT)["client"]["daily_calls"] is None
    monkeypatch.setattr(owner_window, "confirm", Mock(side_effect=AssertionError))
    with pytest.raises(PolicyError, match="重新读取"):
        owner.review(CLIENT, quick)


def test_failed_replace_preserves_old_file_and_cleans_temp(monkeypatch):
    path = data_dir() / "policy.json"
    original = path.read_bytes()
    edit = owner.read(CLIENT)
    edit["shared"]["daily_calls"] = 2
    monkeypatch.setattr(owner_window, "confirm", Mock(return_value=True))
    if os.name == "nt":
        import pywintypes
        import win32file
        monkeypatch.setattr(win32file, "ReplaceFile", Mock(side_effect=pywintypes.error(5, "ReplaceFile", "denied")))
    else:
        monkeypatch.setattr(os, "replace", Mock(side_effect=PermissionError))
    with pytest.raises(OSError):
        owner.review(CLIENT, edit)
    assert path.read_bytes() == original
    assert not list(path.parent.glob(".owner-*.tmp"))


def test_installed_isolated_protocol_reads_unicode_and_rejects_duplicates(tmp_path):
    args = [sys.executable, "-I", "-B", "-m", "openai_image_mcp.owner_settings", "--client", CLIENT, "--action"]
    original = owner.read(CLIENT)
    result = subprocess.run([*args, "read"], capture_output=True, check=True, cwd=tmp_path)
    assert json.loads(result.stdout) == original
    result = subprocess.run([*args, "review"], capture_output=True, input=json.dumps(original).encode(), cwd=tmp_path)
    assert result.returncode == 0 and json.loads(result.stdout) == {"saved": False}
    invalid = b'{"revision":"bad","revision":"second"}'
    result = subprocess.run([*args, "review"], capture_output=True, input=invalid, cwd=tmp_path)
    assert result.returncode != 0 and "重复" in result.stderr.decode("utf-8")
    result = subprocess.run([*args, "write"], capture_output=True, cwd=tmp_path)
    assert result.returncode != 0


def test_review_text_identifies_shared_paths_and_client_and_bidi_characters(tmp_path):
    original = owner.read(CLIENT)
    edit = deepcopy(original)
    edit["shared"]["daily_usd"] = "3"
    edit["client"]["daily_calls"] = 0
    edit["paths"]["allow_all_local_references"] = True
    edit["paths"]["output_dir"] = str(tmp_path / "test\u202e")
    diff = owner_window._changes(CLIENT, original, edit)
    assert "共享 · 每日金额" in diff and "Amazon Quick · 每日调用次数" in diff
    assert "继承共享值" in diff and "任一本机盘" in diff and "新输出目录" in diff
    assert "\u202e" not in diff and r"\u202e" in diff


@pytest.mark.skipif(os.environ.get("OPENAI_IMAGE_MCP_OWNER_GUI_TEST") != "1", reason="interactive desktop")
@pytest.mark.parametrize("client", [CLIENT, "workbuddy"])
def test_windows_editor_buttons_review_cancel_then_save_to_test_policy(monkeypatch, tmp_path, client):
    """Run explicitly on a desktop. Exercise real widgets against an isolated policy."""
    from tkinter import ttk

    root = tmp_path / "owner-gui"
    monkeypatch.setattr(owner, "data_dir", lambda: root)
    original_dialog = owner_window._dialog
    reviews, errors = [], []

    def widgets(top):
        for child in top.winfo_children():
            yield child
            yield from widgets(child)

    def button(top, text):
        return next(w for w in widgets(top) if isinstance(w, ttk.Button) and w.cget("text") == text)

    def editor(top):
        notebook = next(w for w in widgets(top) if isinstance(w, ttk.Notebook))
        limits, paths = [top.nametowidget(tab) for tab in notebook.tabs()]
        assert [notebook.tab(i, "text") for i in range(2)] == ["额度", "共享路径"]
        entries = [w for w in limits.winfo_children() if isinstance(w, ttk.Entry)]
        assert len(entries) == 10
        count = next(w for w in entries if w.grid_info()["row"] == 4 and w.grid_info()["column"] == 2)
        count.insert(0, "3")
        switches = [w for w in widgets(limits) if isinstance(w, ttk.Checkbutton)]
        if client == "workbuddy":
            switch, = switches
            assert switch.cget("text") == "预算内自动生图" and not switch.instate(["selected"])
            switch.invoke()
            assert not switch.instate(["selected"]) and not root.exists()
        else:
            assert not switches
        notebook.select(paths)
        top.update_idletasks()
        assert next(w for w in widgets(paths) if isinstance(w, ttk.Checkbutton)).winfo_ismapped()
        button(top, "核对更改…").invoke()
        assert not root.exists()
        button(top, "核对更改…").invoke()

    def check_review(top):
        if top.title() == "WorkBuddy · 预算内自动生图":
            button(top, "取消").invoke()
            return
        summary = next(w for w in widgets(top) if isinstance(w, owner_window.tk.Text))
        reviews.append(summary.get("1.0", "end"))
        button(top, "取消" if len(reviews) == 1 else "确认保存").invoke()

    def open_dialog(title, parent=None):
        top = original_dialog(title, parent)
        def checked_callback():
            try:
                (editor if parent is None else check_review)(top)
            except Exception as error:
                errors.append(error)
                top.destroy()
        top.after(300, checked_callback)
        top.after(10000, top.destroy)
        return top

    monkeypatch.setattr(owner_window, "_dialog", open_dialog)
    result = owner_window.window(client)
    assert not errors, errors
    label = {"amazon_quick": "Amazon Quick", "workbuddy": "WorkBuddy"}[client]
    assert result and len(reviews) == 2 and all(f"{label} · 每日调用次数" in text for text in reviews)
    assert json.loads((root / "policy.json").read_bytes()) == {"client_limits": {client: {"daily_calls": 3}}}
    assert not (root / "usage.sqlite3").exists()
