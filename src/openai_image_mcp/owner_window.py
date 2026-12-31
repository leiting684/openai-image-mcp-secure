"""Windows owner editor and confirmation dialogs for local image clients."""

import re
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from . import owner_settings as settings
from .policy import PolicyError

CLIENT_NAMES = {"amazon_quick": "Amazon Quick", "antigravity": "Antigravity", "dsh": "DeepSeek Harness", "workbuddy": "WorkBuddy"}
LABELS = {
    "per_call_usd": "单次金额（USD）", "daily_usd": "每日金额（USD）", "monthly_usd": "每月金额（USD）",
    "daily_calls": "每日调用次数", "max_images": "单次图片张数",
    "allow_all_local_references": "从所有本机盘读取参考图",
    "read_dirs": "批准读取的目录", "output_dir": "输出目录",
}


def _dialog(title, parent=None):
    try:
        dialog = tk.Toplevel(parent) if parent is not None else tk.Tk()
    except tk.TclError as error:
        raise RuntimeError("无法打开本机设置窗口。请在已登录的桌面中运行设置。") from error
    dialog.title(title)
    if parent is not None:
        dialog.transient(parent)
    return dialog


def _show(value):
    if value is None:
        return "继承共享值"
    if type(value) is bool:
        return "允许" if value else "仅批准目录及输出目录"
    if isinstance(value, list):
        return "\n".join("  " + _show(item) for item in value) if value else "未指定目录"
    if value == "":
        return "由图像服务选择输出目录"
    # Make invisible Unicode formatting in a proposed directory visible during review.
    return "".join(c if c.isprintable() else ascii(c)[1:-1] for c in str(value))


def _changes(client, before, after):
    lines = []
    for scope, title in (("shared", "共享"), ("client", CLIENT_NAMES[client]), ("paths", "共享路径")):
        for name, value in after[scope].items():
            old = before[scope][name]
            if old != value:
                lines.extend([f"{title} · {LABELS[name]}", f"当前　{_show(old)}", f"改为　{_show(value)}", ""])
    if before["shared"] != after["shared"]:
        lines.append("共享上限约束所有客户端。每日和每月的共享额度由所有客户端合计使用。")
    if before["client"] != after["client"]:
        lines.append(f"{CLIENT_NAMES[client]} 同时受共享上限和自己的上限约束，空值继承共享上限。")
    if before["paths"] != after["paths"]:
        lines.append("路径设置适用于所有客户端。编辑图像时，选中的参考图会发送给 OpenAI。")
        if (before["paths"]["allow_all_local_references"]
                != after["paths"]["allow_all_local_references"]):
            if after["paths"]["allow_all_local_references"]:
                lines.append("启用后，所有客户端都可以从任一本机盘选择参考图。蒙版仍需来自批准目录或输出目录。")
            else:
                lines.append("关闭后，参考图和蒙版均需来自批准目录或输出目录。")
        if before["paths"]["output_dir"] != after["paths"]["output_dir"]:
            lines.append("新输出目录也允许读取参考图和蒙版。")
    return "\n".join(lines)


def confirm(client, before, after, parent=None):
    return confirm_text(f"核对图像设置 · {CLIENT_NAMES[client]}",
                        "请核对以下更改及影响。确认保存后，下次请求使用新设置。",
                        _changes(client, before, after), "取消", "确认保存", parent)


def confirm_text(title, heading, detail, reject_label, accept_label, parent=None):
    dialog = _dialog(title, parent)
    accepted = False
    def accept():
        nonlocal accepted
        accepted = True
        dialog.destroy()

    panel = ttk.Frame(dialog, padding=16)
    panel.pack(fill="both", expand=True)
    panel.columnconfigure(0, weight=1)
    panel.rowconfigure(1, weight=1)
    ttk.Label(panel, text=heading).grid(
        row=0, column=0, columnspan=2, sticky="w", pady=(0, 10))
    details = tk.Text(panel, width=68, height=17, wrap="word", padx=10, pady=8, font="TkDefaultFont")
    scroll = ttk.Scrollbar(panel, command=details.yview)
    details.configure(yscrollcommand=scroll.set)
    details.insert("1.0", detail)
    details.configure(state="disabled")
    details.grid(row=1, column=0, sticky="nsew")
    scroll.grid(row=1, column=1, sticky="ns")
    buttons = ttk.Frame(panel)
    buttons.grid(row=2, column=0, columnspan=2, sticky="e", pady=(12, 0))
    cancel = ttk.Button(buttons, text=reject_label, command=dialog.destroy)
    cancel.pack(side="left", padx=(0, 8))
    ttk.Button(buttons, text=accept_label, command=accept).pack(side="left")
    dialog.bind("<Escape>", lambda event: dialog.destroy())
    dialog.wait_visibility()
    dialog.grab_set()
    cancel.focus_set()
    dialog.wait_window()
    return accepted


def _count(text):
    if not re.fullmatch("[0-9]{1,6}", text):
        raise PolicyError("次数和张数需要填写非负整数。")
    return int(text)


def window(client):
    from . import reservations

    state = settings.read(client)
    name = CLIENT_NAMES[client]
    dialog = _dialog(f"{name} · OpenAI 图像设置")
    saved = False
    panel = ttk.Frame(dialog, padding=16)
    panel.pack(fill="both", expand=True)
    book = ttk.Notebook(panel)
    book.pack(fill="both", expand=True)
    limits = ttk.Frame(book, padding=16)
    paths = ttk.Frame(book, padding=16)
    book.add(limits, text="额度")
    book.add(paths, text="共享路径")
    for column, title in enumerate(("限制", "所有客户端共享", name)):
        ttk.Label(limits, text=title).grid(row=0, column=column, sticky="w", padx=(0, 10), pady=(0, 8))
    limits.columnconfigure(1, weight=1)
    limits.columnconfigure(2, weight=1)
    entries = {"shared": {}, "client": {}}
    for row, field in enumerate(settings.DEFAULTS, start=1):
        ttk.Label(limits, text=LABELS[field]).grid(row=row, column=0, sticky="w", padx=(0, 12), pady=5)
        for column, scope in enumerate(entries, start=1):
            value = tk.StringVar(master=dialog)
            entries[scope][field] = value
            ttk.Entry(limits, textvariable=value, width=20).grid(
                row=row, column=column, sticky="ew", padx=(0, 8), pady=5)
    ttk.Label(limits, text=f"{name} 一栏留空即继承共享上限。生效上限为 0 时，付费图像请求会被拦截。",
              wraplength=480).grid(row=6, column=0, columnspan=3, sticky="w", pady=(12, 0))
    if client == "workbuddy":
        auto_generate = tk.BooleanVar(master=dialog)

        def change_approval():
            try:
                settings.review(client, {"workbuddy_auto_generate": auto_generate.get()}, dialog)
            except (ValueError, OSError, RuntimeError) as error:
                messagebox.showerror("无法保存", str(error), parent=dialog)
            auto_generate.set(settings.workbuddy_auto_generate())

        ttk.Checkbutton(limits, text="预算内自动生图", variable=auto_generate, command=change_approval).grid(
            row=7, column=0, columnspan=3, sticky="w", pady=(14, 0))
        ttk.Label(limits, text="切换后单独确认并保存。仅适用于 WorkBuddy 纯文字生图，编辑仍逐次询问。",
                  wraplength=480).grid(row=8, column=0, columnspan=3, sticky="w")

    paths.columnconfigure(0, weight=1)
    paths.rowconfigure(2, weight=1)
    all_drives = tk.BooleanVar(master=dialog)
    ttk.Checkbutton(paths, text=LABELS["allow_all_local_references"], variable=all_drives).grid(
        row=0, column=0, columnspan=2, sticky="w", pady=(0, 10))
    ttk.Label(paths, text="批准读取的目录（参考图和蒙版）").grid(row=1, column=0, sticky="w")
    list_frame = ttk.Frame(paths)
    list_frame.grid(row=2, column=0, columnspan=2, sticky="nsew", pady=(4, 0))
    listing = tk.Listbox(list_frame, height=4, exportselection=False, selectmode="extended")
    listing.grid(row=0, column=0, sticky="nsew")
    list_frame.columnconfigure(0, weight=1)
    list_frame.rowconfigure(0, weight=1)
    x_scroll = ttk.Scrollbar(list_frame, orient="horizontal", command=listing.xview)
    y_scroll = ttk.Scrollbar(list_frame, command=listing.yview)
    x_scroll.grid(row=1, column=0, sticky="ew")
    y_scroll.grid(row=0, column=1, sticky="ns")
    listing.configure(xscrollcommand=x_scroll.set, yscrollcommand=y_scroll.set)
    def add():
        folder = filedialog.askdirectory(parent=dialog, mustexist=True, title="选择批准读取的目录")
        if folder and folder not in listing.get(0, "end"):
            listing.insert("end", folder)

    def remove():
        for index in reversed(listing.curselection()):
            listing.delete(index)

    path_buttons = ttk.Frame(paths)
    path_buttons.grid(row=3, column=0, columnspan=2, sticky="w", pady=(4, 10))
    ttk.Button(path_buttons, text="添加目录…", command=add).pack(side="left")
    ttk.Button(path_buttons, text="移除所选", command=remove).pack(side="left", padx=5)
    ttk.Label(paths, text="输出目录（留空使用图像服务的现有设置）").grid(row=4, column=0, columnspan=2, sticky="w")
    output = tk.StringVar(master=dialog)
    ttk.Entry(paths, textvariable=output, width=46).grid(row=5, column=0, sticky="ew", pady=4)
    def pick_output():
        folder = filedialog.askdirectory(parent=dialog, title="选择输出目录")
        if folder:
            output.set(folder)
    ttk.Button(paths, text="选择…", command=pick_output).grid(row=5, column=1, padx=(6, 0))

    def populate():
        if client == "workbuddy":
            auto_generate.set(state.pop("workbuddy_auto_generate"))
        for scope, fields in entries.items():
            for field, var in fields.items():
                raw = state[scope][field]
                var.set("" if raw is None else str(raw))
        all_drives.set(state["paths"]["allow_all_local_references"])
        listing.delete(0, "end")
        for directory in state["paths"]["read_dirs"]:
            listing.insert("end", directory)
        output.set(state["paths"]["output_dir"])

    def reload_settings():
        nonlocal state
        try:
            state = settings.read(client)
            populate()
        except (ValueError, OSError) as error:
            messagebox.showerror("读取失败", str(error), parent=dialog)

    def submit():
        nonlocal saved
        proposal = {"revision": state["revision"], "paths": {
            "allow_all_local_references": all_drives.get(),
            "read_dirs": list(listing.get(0, "end")), "output_dir": output.get()}}
        try:
            for scope, fields in entries.items():
                proposal[scope] = {}
                for field, var in fields.items():
                    value = var.get().strip()
                    if value == "" and scope == "client":
                        value = None
                    elif field not in settings.MONEY_FIELDS:
                        value = _count(value)
                    proposal[scope][field] = value
            if proposal == state:
                messagebox.showinfo("图像设置", "当前设置没有变化。", parent=dialog)
            elif settings.review(client, proposal, dialog):
                saved = True
                dialog.destroy()
        except (ValueError, OSError, RuntimeError) as error:
            messagebox.showerror("无法保存", str(error), parent=dialog)

    populate()
    footer = ttk.Frame(panel)
    footer.pack(fill="x", pady=(12, 0))
    ttk.Button(footer, text="重新读取", command=reload_settings).pack(side="left")
    ttk.Button(footer, text="预占管理", command=lambda: reservations.window(dialog)).pack(side="left", padx=8)
    ttk.Button(footer, text="核对更改…", command=submit).pack(side="right")
    ttk.Button(footer, text="关闭", command=dialog.destroy).pack(side="right", padx=8)
    dialog.mainloop()
    return saved
