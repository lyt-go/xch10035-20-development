#!/usr/bin/env python3
"""养护费用对账场景回放/办结脚本（运维与验收用）。

在当前 WORKBENCH_DB（默认 backend/runtime/workbench.sqlite3）上，把种子检查点
推进到题目要求的最终状态：

  预算 900 + 首件冻结支出 700（差额 200，DZ-2026-0001 审核中）
  → 档案审核通过首件，入卷 700
  → 对已复核并勾入同一验收的 240 元垫付导出后补对账件 DZ-...-2
  → 档案审核通过补档件，入卷 240
  → 最终实际入卷 940；首件再次下载仍核对原差额 200

脚本可重复执行：已办结的步骤不会重复入卷（一笔实支只采用一次）。

用法：
    cd backend && .venv/bin/python scripts/replay_reconcile_scenario.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

# 允许从 backend 目录直接运行，也允许 python scripts/xxx.py 运行。
BACKEND_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND_DIR))

from app.services.reconcile import DOC_APPROVED, DOC_REVIEWING, reconcile_service  # noqa: E402


def main() -> int:
    svc = reconcile_service

    def snapshot() -> dict:
        return svc.scenario()

    before = snapshot()
    first = next(d for d in before["docs"] if d["doc_no"] == "DZ-2026-0001")
    print(f"[起点] 首件 {first['doc_no']} 状态={first['status']} "
          f"预算={first['budget_amount']} 冻结支出={first['spend_amount']} 差额={first['difference']}")
    print(f"[起点] 验收当前已核验采用={before['totals']['current_adopted']} "
          f"已入卷={before['totals']['filed']} 冲突={before['acceptance']['scope_conflict']}")

    # 第一步：先结原文件（按首件冻结快照入卷 700）。
    if first["status"] == DOC_REVIEWING:
        result = svc.approve_doc(first["id"], reviewer="王主任", note="首件范围核对无误，先结原文件")
        print(f"[步骤1] {result['message']}")
    else:
        print(f"[步骤1] 首件已是 {first['status']}，跳过审核")

    # 第二步：为同一验收中尚未入卷的已核验支出（240 元垫付）导出补档件。
    state = svc._read()
    supplement = next(
        (d for d in state["docs"] if d.get("kind") == "supplement" and d["acceptance_id"] == 1),
        None,
    )
    if supplement is None:
        supplement_view = svc.create_supplement(1, operator="赵养护", remark="240元垫付复核通过并勾入同一验收，后补入账")
        print(f"[步骤2] 导出补档件 {supplement_view['doc_no']} 后补金额={supplement_view['supplement_amount']}")
        supplement_id = supplement_view["id"]
    else:
        supplement_id = supplement["id"]
        print(f"[步骤2] 补档件 {supplement['doc_no']} 已存在，状态={supplement['status']}")

    # 第三步：审核通过补档件（入卷 240）。
    sup_view = svc.get_doc(supplement_id)
    if sup_view["status"] == DOC_REVIEWING:
        result = svc.approve_doc(supplement_id, reviewer="王主任", note="补档支出已核验且勾入同一验收，准予入卷")
        print(f"[步骤3] {result['message']}")
    else:
        print(f"[步骤3] 补档件已是 {sup_view['status']}，跳过审核")

    # 核对最终结果。
    final = snapshot()
    first_final = next(d for d in final["docs"] if d["doc_no"] == "DZ-2026-0001")
    filings = final["filings"]
    errors: list[str] = []
    if final["totals"]["filed"] != 940:
        errors.append(f"最终实际入卷应为940，实际 {final['totals']['filed']}")
    if first_final["difference"] != 200 or first_final["spend_amount"] != 700:
        errors.append("首件快照被改动：" + json.dumps(
            {"spend": first_final["spend_amount"], "difference": first_final["difference"]}, ensure_ascii=False))
    if sum(f["amount"] for f in filings) != 940:
        errors.append("入卷登记金额合计不是940")
    voucher_trace = final["acceptance"]["filed_through"]
    if not voucher_trace or voucher_trace["voucher_no"] != "ADV-2026-1105":
        errors.append(f"未查到截至240元垫付已入卷：{voucher_trace}")

    print("\n===== 最终核对 =====")
    print(json.dumps({
        "budget": final["totals"]["budget"],
        "first_doc": {"doc_no": first_final["doc_no"], "status": first_final["status"],
                      "spend": first_final["spend_amount"], "difference": first_final["difference"]},
        "current_adopted": final["totals"]["current_adopted"],
        "filed_total": final["totals"]["filed"],
        "filings": [{"no": f["filing_no"], "doc": f["doc_no"], "amount": f["amount"],
                     "archive_entry_id": f["archive_entry_id"]} for f in filings],
        "filed_through": voucher_trace,
        "acceptance_status": final["acceptance"]["status"],
    }, ensure_ascii=False, indent=2))

    if errors:
        print("\n核对失败：", file=sys.stderr)
        for err in errors:
            print(" -", err, file=sys.stderr)
        return 1
    print("\n核对通过：最后实际入卷 940 元；首次文件仍可核对原差额 200 元。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
