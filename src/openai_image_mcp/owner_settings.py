"""Local owner settings. Only an interactive review can commit a proposal."""

import argparse
import hashlib
import json
import os
import re
import stat
import subprocess
import sys
from copy import deepcopy
from pathlib import Path
from tempfile import NamedTemporaryFile

from . import files, ledger
from .policy import CLIENTS, Policy, PolicyError, data_dir, directory, money, usd

MONEY_FIELDS = ("per_call_usd", "daily_usd", "monthly_usd")
DEFAULTS = {**dict.fromkeys(MONEY_FIELDS, "0"), "daily_calls": 0, "max_images": 1}
PATH_DEFAULTS = {"allow_all_local_references": False, "read_dirs": [], "output_dir": ""}
MAX_PROPOSAL_BYTES = 1024 * 1024
WORKBUDDY_OPTION = "workbuddy-auto-generate.json"


def _unique_keys(pairs):
    result = {}
    for name, value in pairs:
        if name in result:
            raise PolicyError("设置中出现重复字段。")
        result[name] = value
    return result


def _snapshot(root):
    try:
        raw = (root / "policy.json").read_bytes()
    except FileNotFoundError:
        return "missing", {}
    policy = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=_unique_keys)
    Policy.from_dict(policy)
    return hashlib.sha256(raw).hexdigest(), policy


def _limits(raw, defaults):
    result = {name: raw.get(name, defaults.get(name)) for name in DEFAULTS}
    for name in MONEY_FIELDS:
        if result[name] is not None:
            result[name] = usd(money(result[name]))
    return result


def _view(revision, raw, client):
    if client not in CLIENTS:
        raise PolicyError("不支持这个客户端。")
    return {
        "revision": revision,
        "shared": _limits(raw, DEFAULTS),
        "client": _limits(raw.get("client_limits", {}).get(client, {}), {}),
        "paths": {key: raw.get(key, default) for key, default in PATH_DEFAULTS.items()},
    }


def read(client):
    view = _view(*_snapshot(data_dir()), client)
    if client == "workbuddy":
        view["workbuddy_auto_generate"] = workbuddy_auto_generate()
    return view


def workbuddy_auto_generate():
    # A separate owner preference keeps older clients' strict shared policy parser compatible.
    try:
        return (data_dir() / WORKBUDDY_OPTION).read_bytes().strip() == b"true"
    except OSError:
        return False


def _fields(obj, names):
    if type(obj) is not dict or set(obj) != set(names):
        raise PolicyError("设置字段缺失或包含不支持的字段，请刷新设置。")


def _directory(value):
    path = files.local_path(directory(value))
    current = Path(path.anchor)
    for part in path.parts[1:]:
        current /= part
        try:
            info = current.lstat()
        except FileNotFoundError:
            break  # Output directories can be created later by the image service.
        if (not stat.S_ISDIR(info.st_mode)
                or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise PolicyError("请选择本机实际目录，路径中含有文件或目录链接。")


def _validate(view):
    _fields(view, ("revision", "shared", "client", "paths"))
    if type(view["revision"]) is not str:
        raise PolicyError("设置版本无效，请刷新设置。")
    for scope in ("shared", "client"):
        values = view[scope]
        _fields(values, DEFAULTS)
        for name, value in values.items():
            if value is None and scope == "client":
                continue
            if name in MONEY_FIELDS:
                if type(value) is not str or not re.fullmatch(r"[0-9]+(?:\.[0-9]{1,9})?", value):
                    raise PolicyError("金额需要填写非负十进制美元数，最多 9 位小数。")
                money(value)
            elif type(value) is not int:
                raise PolicyError("次数和张数需要填写整数。")
    paths = view["paths"]
    _fields(paths, PATH_DEFAULTS)
    if (type(paths["allow_all_local_references"]) is not bool
            or type(paths["read_dirs"]) is not list or type(paths["output_dir"]) is not str):
        raise PolicyError("目录或参考图访问开关的类型无效。")
    for folder in paths["read_dirs"]:
        _directory(folder)
    if paths["output_dir"]:
        _directory(paths["output_dir"])


def _candidate(raw, before, proposal, client):
    candidate = deepcopy(raw)
    for scope in ("shared", "client", "paths"):
        for name, value in proposal[scope].items():
            if value == before[scope][name]:
                continue
            target = candidate
            if scope == "client":
                target = candidate.setdefault("client_limits", {}).setdefault(client, {})
            if value is None or (name == "output_dir" and value == ""):
                target.pop(name, None)
            else:
                target[name] = value
    overrides = candidate.get("client_limits", {})
    if before["client"] != proposal["client"] and client in overrides and not overrides[client]:
        del overrides[client]
        if not overrides:
            del candidate["client_limits"]
    Policy.from_dict(candidate)
    return candidate


def _atomic_replace(root, candidate, existed, filename="policy.json"):
    target = root / filename
    output = NamedTemporaryFile(dir=root, prefix=".owner-", suffix=".tmp", delete=False)
    temp = Path(output.name)
    try:
        with output:
            output.write((json.dumps(candidate, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
            output.flush()
            os.fsync(output.fileno())
        if os.name == "nt" and existed:
            import pywintypes
            import win32file
            # pywin32 takes the replacement first. ReplaceFile preserves the target DACL.
            try:
                win32file.ReplaceFile(str(temp), str(target), None, 0)
            except pywintypes.error as error:
                raise OSError("Windows 无法替换策略文件，请关闭占用它的程序并重新读取。") from error
        else:
            os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)


def _review_workbuddy_auto_generate(client, enabled, parent):
    from .owner_window import confirm_text

    if client != "workbuddy" or type(enabled) is not bool:
        raise PolicyError("仅 WorkBuddy 的本机设置可以更改此开关。")
    if enabled == workbuddy_auto_generate():
        return False
    detail = ("开启后，WorkBuddy 可在当前共享和专属额度内自动提交付费文字生图请求。"
              if enabled else "关闭后，每次文字生图都会先弹出本机确认窗口。")
    if not confirm_text("WorkBuddy · 预算内自动生图", "单独保存此开关，立即对后续请求生效。",
                        detail + "\n编辑图片仍需逐次确认。", "取消", "确认开启" if enabled else "确认关闭", parent):
        return False
    root = data_dir()
    root.mkdir(parents=True, exist_ok=True)
    with ledger.connection_slot(root):
        _atomic_replace(root, enabled, (root / WORKBUDDY_OPTION).exists(), WORKBUDDY_OPTION)
    return True


def review(client, proposal, parent=None):
    from .owner_window import confirm

    if isinstance(proposal, dict) and set(proposal) == {"workbuddy_auto_generate"}:
        return _review_workbuddy_auto_generate(client, proposal["workbuddy_auto_generate"], parent)
    _validate(proposal)
    root = data_dir()
    revision, raw = _snapshot(root)
    if proposal["revision"] != revision:
        raise PolicyError("设置已被其他窗口修改，请重新读取后再核对。")
    before = _view(revision, raw, client)
    for scope in ("shared", "client"):
        proposal[scope] = _limits(proposal[scope], {})
    candidate = _candidate(raw, before, proposal, client)
    if candidate == raw or not confirm(client, before, proposal, parent):
        return False
    root.mkdir(parents=True, exist_ok=True)
    with ledger.connection_slot(root):
        latest, _ = _snapshot(root)
        if latest != revision:
            raise PolicyError("核对期间设置已被其他窗口修改，请重新读取后再核对。")
        _atomic_replace(root, candidate, existed=revision != "missing")
    return True


def review_request(client, proposal):
    # Only the local window can select a UUID and enter an amount. It may outlive
    # the settings card's RPC timeout while the owner checks the platform bill.
    if isinstance(proposal, dict) and set(proposal) == {"open_reservations"}:
        if proposal["open_reservations"] is not True or client not in CLIENTS:
            raise PolicyError("预占管理请求无效。")
        subprocess.Popen(
            [sys.executable, "-I", "-B", "-m", "openai_image_mcp.reservations"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
        return {"opened": True}
    return {"saved": review(client, proposal)}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--client", choices=CLIENTS, required=True)
    parser.add_argument("--action", choices=("read", "review", "window"), required=True)
    args = parser.parse_args(argv)
    try:
        if args.action == "read":
            result = read(args.client)
        elif args.action == "window":
            from .owner_window import window
            result = {"saved": window(args.client)}
        else:
            encoded = sys.stdin.buffer.read(MAX_PROPOSAL_BYTES + 1)
            if len(encoded) > MAX_PROPOSAL_BYTES:
                raise PolicyError("提交的设置超出大小限制。")
            proposal = json.loads(encoded.decode("utf-8-sig"), object_pairs_hook=_unique_keys)
            result = review_request(args.client, proposal)
        print(json.dumps(result))
        return 0
    except (PolicyError, ValueError, OSError, RuntimeError, ImportError) as error:
        # Host subprocesses read UTF-8 regardless of the local Windows code page.
        sys.stderr.buffer.write((str(error) + "\n").encode("utf-8", errors="replace"))
        return 1


if __name__ == "__main__":
    sys.exit(main())
