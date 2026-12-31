"""Shared, local-only review of image budget reservations."""

import re
import sqlite3
import tkinter as tk
from datetime import datetime
from tkinter import messagebox, ttk

from . import ledger, owner_window
from .policy import PolicyError, canonical_client, money, usd


def reason(row):
    if row["status"] == "overrun":
        return "费用超过预占"
    if row["status"] == "review":
        return "用量待核验"
    if not ledger.can_review(row):
        return "可能仍在处理"
    error = row["error"] or ""
    if "timed out" in error:
        return "请求超时"
    if "connection" in error:
        return "连接或响应异常"
    status = re.search(r"HTTP [0-9]{3}\b", error)
    return status.group() if status else "交付待核验"


def fields(row):
    client = owner_window.CLIENT_NAMES.get(canonical_client(row["client"]), "未标记")
    operation = {"edit": "编辑", "generate": "生图"}.get(row["operation"], "其他")
    local_time = datetime.fromisoformat(row["created"]).astimezone().strftime("%Y-%m-%d %H:%M:%S")
    return local_time, client, operation, reason(row), "$" + usd(row["held"])


def details(row):
    when, client, operation, problem, held = fields(row)
    calculated = "" if row["calculated"] is None else f"  ·  用量折算 ${usd(row['calculated'])}"
    return "\n".join([
        f"{when}  ·  {client}  ·  {operation}  ·  {problem}  ·  预占 {held}",
        f"{row['model']}  ·  {row['size']}  ·  {row['quality']}  ·  {row['n']} 张{calculated}",
        f"请求 UUID    {row['request_id']}",
        f"OpenAI 请求 ID    {row['provider_id'] or '未取得'}",
    ])


def confirm_amount(parent, row, text):
    if not ledger.can_review(row):
        raise PolicyError("该请求可能仍在执行，请等待结果。")
    text = text.strip()
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]{1,9})?", text):
        raise PolicyError("请填写已核实的美元金额，最多 9 位小数。")
    amount = money(text)
    action = "确认无费用并释放" if amount == 0 else "确认入账"
    summary = (details(row) + f"\n\n本次核实金额  ${usd(amount)}\n"
               f"解除预占  ${usd(row['held'])}\n按原请求日期入账，保留原始记录。每笔只能核对一次。")
    if not owner_window.confirm_text("核对这笔请求", "请确认请求已经结束，金额已与平台记录核对。",
                                     summary, "取消", action, parent):
        return False
    ledger.reconcile(row["request_id"], amount, expected=row)
    return True


def window(parent=None):
    dialog = owner_window._dialog("OpenAI 图像 · 预占管理", parent)
    panel = ttk.Frame(dialog, padding=16)
    panel.pack(fill="both", expand=True)
    panel.columnconfigure(0, weight=1)
    panel.rowconfigure(1, weight=1)
    heading = ttk.Label(panel, font=("Microsoft YaHei UI", 12, "bold"))
    heading.grid(row=0, column=0, sticky="w", pady=(0, 10))
    columns = [("本机时间", 175), ("客户端", 156), ("操作", 68), ("待核验原因", 150), ("预占金额", 103)]
    table = ttk.Treeview(panel, columns=[c for c, _ in columns], show="headings",
                         selectmode="browse", height=10)
    for name, width in columns:
        table.heading(name, text=name, anchor="w")
        table.column(name, width=width, minwidth=60)
    table.grid(row=1, column=0, sticky="nsew")
    scroll = ttk.Scrollbar(panel, command=table.yview)
    scroll.grid(row=1, column=1, sticky="ns")
    table.configure(yscrollcommand=scroll.set)
    detail = tk.Text(panel, height=5, width=62, font="TkDefaultFont", wrap="word",
                     relief="flat", padx=8, pady=6, state="disabled")
    detail.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(10, 4))
    hint = ttk.Label(panel)
    hint.grid(row=3, column=0, sticky="w", pady=(4, 10))
    footer = ttk.Frame(panel)
    footer.grid(row=4, column=0, columnspan=2, sticky="ew")
    ttk.Label(footer, text="核实金额（USD）").pack(side="left")
    amount = tk.StringVar(master=dialog)
    entry = ttk.Entry(footer, textvariable=amount, width=14)
    entry.pack(side="left", padx=(4, 10))
    records = {}

    def selected_row():
        items = table.selection()
        return records.get(items[0]) if items else None

    def selection(event=None):
        amount.set("")
        row = selected_row()
        enabled = row is not None and ledger.can_review(row)
        entry.configure(state="normal" if enabled else "disabled")
        submit.configure(state="normal" if enabled else "disabled")
        detail.configure(state="normal")
        detail.delete("1.0", "end")
        detail.insert("1.0", details(row) if row else "选择一条记录，在此查看并复制请求编号。")
        detail.configure(state="disabled")
        if row and not enabled:
            hint.configure(text="尚未收到结束信号。请先确认进程状态，在途请求不能在这里核销。")
        else:
            hint.configure(text="请先核对平台账单。只有已确认无费用时才填写 0。")

    def refresh():
        records.clear()
        table.delete(*table.get_children())
        selection()
        try:
            rows = ledger.unresolved()
            for row in rows:
                item = table.insert("", "end", values=fields(row))
                records[item] = row
            held = sum(row["held"] for row in rows)
            heading.configure(text=f"共享预占  ${usd(held)}     ·     {len(rows)} 笔待核验")
        except (sqlite3.Error, OSError, ValueError):
            heading.configure(text="读取失败，请检查本机账本后刷新。")

    def settle():
        row = selected_row()
        if not row:
            return
        try:
            if confirm_amount(dialog, row, amount.get()):
                refresh()
                hint.configure(text=f"已核对请求 {row['request_id']}。")
        except PolicyError as error:
            messagebox.showerror("未能对账", str(error), parent=dialog)
        except (sqlite3.Error, OSError):
            messagebox.showerror("未能确认结果", "请先刷新列表核对记录。", parent=dialog)

    submit = ttk.Button(footer, text="核对这笔…", command=settle)
    submit.pack(side="left")
    ttk.Button(footer, text="关闭", command=dialog.destroy).pack(side="right")
    ttk.Button(footer, text="刷新", command=refresh).pack(side="right", padx=8)
    table.bind("<<TreeviewSelect>>", selection)
    refresh()
    if parent is None:
        dialog.mainloop()


if __name__ == "__main__":
    window()
