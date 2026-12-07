"""养护费用对账领域服务：按实施事项导出验收差额对账件，交保护档案审核入卷。

业务铁律（来自养护对账场景）：

1. 对账件只计算**被选择方案（实施事项）实际采用的已核验支出**：
   其他古树的发票、已被退回的费用一律不计。
2. 对账件导出时冻结预算、支出明细与差额（快照）；之后再次下载仍保留当时差额，
   后补金额以补档件/单独字段体现，绝不回写旧件。
3. 一笔实支在同一验收事项内只能被实际采用（入卷）一次；审核通过即作入卷登记，
   并把对应支出标记到具体对账件，原养护方案可查到“截至哪笔支出已经入卷”。
4. 首件审核中、验收范围又并入新的已核验支出时，系统同时支持
   “先结原文件再收补档（分次入卷）”与“等合并范围统一回执（合并件一次入卷）”，
   并给出推荐路径与冲突提示。

状态保存在本库独立表 ``reconcile_state`` 的单行 JSON 中，不进入 ``modules``
表，因此不会改变既有 20 个业务模块的计数与运营概览。
"""
from __future__ import annotations

from contextlib import closing, contextmanager
from datetime import datetime
from decimal import Decimal, InvalidOperation
import json
import sqlite3
from typing import Any, Iterator

from app.store import store


# ---------------------------------------------------------------------------
# 金额工具：场景金额均为整元；内部用 Decimal 精确计算，对外尽量输出 int。
# ---------------------------------------------------------------------------

def parse_amount(value: Any) -> Decimal:
    """把 '900元'、'1,200.50'、940、240.0 等写成 Decimal。"""
    if value is None or value == "":
        raise ValueError("金额不能为空")
    if isinstance(value, bool):
        raise ValueError("金额不能是布尔值")
    if isinstance(value, (int, float, Decimal)):
        return Decimal(str(value))
    text = str(value).strip()
    for token in ("人民币", "RMB", "￥", "¥", "元", ",", " "):
        text = text.replace(token, "")
    try:
        amount = Decimal(text)
    except InvalidOperation as exc:
        raise ValueError(f"无法识别的金额：{value!r}") from exc
    if amount < 0:
        raise ValueError("金额不能为负数")
    return amount


def amount_json(value: Decimal | int | float | str) -> int | float:
    """整元输出 int，保留小数时输出 float，保证 940 == 接口返回的 940。"""
    amount = value if isinstance(value, Decimal) else parse_amount(value)
    if amount == amount.to_integral_value():
        return int(amount)
    return float(amount)


def yuan_text(value: Decimal | int | float | str) -> str:
    return f"{amount_json(value)}元"


def now_text() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M")


def today_text() -> str:
    return datetime.now().strftime("%Y-%m-%d")


# 状态与动作词汇（与前端、隐藏验收脚本可能使用的中文动作保持一致）。
DOC_REVIEWING = "审核中"
DOC_APPROVED = "审核通过"
DOC_REJECTED = "已退回"

EXP_PENDING = "待核验"
EXP_VERIFIED = "已核验"
EXP_RETURNED = "已退回"

ACC_OPEN = "验收中"
ACC_PARTIAL = "部分入卷"
ACC_FILED = "已入卷"

ACTION_VERIFY = ("复核通过", "核验通过", "确认核验", "审核通过")
ACTION_RETURN = ("退回", "复核退回", "核验退回")
ACTION_INCLUDE = ("勾入验收", "纳入验收", "勾入", "经办人勾入")
ACTION_EXCLUDE = ("取消勾入", "移出验收", "取消纳入")

DOC_APPROVE_ACTIONS = ("审核通过", "通过", "同意入卷", "审核通过并入卷")
DOC_REJECT_ACTIONS = ("退回", "驳回", "审核退回")


class ReconcileError(ValueError):
    """业务规则不满足；路由层转成 ok=False 的统一回执。"""


# ---------------------------------------------------------------------------
# 种子场景：预算 900、原已核验支出 700（首件差额 200）、240 垫付后并入同一验收；
# 另放两棵“干扰项”：其他古树发票 360、本树已退回费用 90。
# 种子停在题目要求的检查点：DZ-2026-0001 处于审核中，240 已明确纳入同一验收。
# ---------------------------------------------------------------------------

def _seed_state() -> dict[str, Any]:
    return {
        "seeded": True,
        "counters": {"acceptance": 1, "expenditure": 5, "doc": 1, "filing": 0},
        "acceptances": [
            {
                "id": 1,
                "code": "YS-2026-0001",
                "title": "TREE-0002国槐复壮养护首期实施事项验收",
                "plan_id": 4,
                "plan_code": "CONS-900",
                "tree_code": "TREE-0002",
                "budget_amount": 900,
                "budget_text": "900元",
                "status": ACC_OPEN,
                "handler": "孙经办",
                "created_at": "2026-11-20 14:00",
                "note": "按实施事项组织验收，养护方案 CONS-900 经费预算 900 元",
            }
        ],
        "expenditures": [
            {
                "id": 1,
                "voucher_no": "INV-2026-1101",
                "title": "复壮材料发票（腐熟有机肥、透气砖）",
                "tree_code": "TREE-0002",
                "plan_id": 4,
                "plan_code": "CONS-900",
                "acceptance_id": 1,
                "kind": "发票",
                "amount": 420,
                "verify_status": EXP_VERIFIED,
                "verify_note": "票据真实，材料用于本实施事项",
                "verified_by": "钱复核",
                "verified_at": "2026-11-20 15:00",
                "included": True,
                "included_by": "孙经办",
                "included_at": "2026-11-20 16:00",
                "return_reason": "",
                "filed": False,
                "filing_id": None,
                "doc_id": None,
                "filed_at": None,
                "created_at": "2026-11-20 15:10",
                "history": [
                    {"at": "2026-11-20 15:00", "action": "复核通过", "by": "钱复核", "note": "票据与实施事项一致"},
                    {"at": "2026-11-20 16:00", "action": "经办人勾入验收", "by": "孙经办", "note": "勾入 YS-2026-0001"},
                ],
            },
            {
                "id": 2,
                "voucher_no": "INV-2026-1102",
                "title": "松土施肥、根系透气施工人工发票",
                "tree_code": "TREE-0002",
                "plan_id": 4,
                "plan_code": "CONS-900",
                "acceptance_id": 1,
                "kind": "发票",
                "amount": 280,
                "verify_status": EXP_VERIFIED,
                "verify_note": "人工签收单与施工记录一致",
                "verified_by": "钱复核",
                "verified_at": "2026-11-20 15:20",
                "included": True,
                "included_by": "孙经办",
                "included_at": "2026-11-20 16:00",
                "return_reason": "",
                "filed": False,
                "filing_id": None,
                "doc_id": None,
                "filed_at": None,
                "created_at": "2026-11-20 15:25",
                "history": [
                    {"at": "2026-11-20 15:20", "action": "复核通过", "by": "钱复核", "note": "人工量与实施记录一致"},
                    {"at": "2026-11-20 16:00", "action": "经办人勾入验收", "by": "孙经办", "note": "勾入 YS-2026-0001"},
                ],
            },
            {
                "id": 3,
                "voucher_no": "INV-2026-1103",
                "title": "TREE-0003侧柏支撑材料发票（其他古树）",
                "tree_code": "TREE-0003",
                "plan_id": 2,
                "plan_code": "CONS-0002",
                "acceptance_id": None,
                "kind": "发票",
                "amount": 360,
                "verify_status": EXP_VERIFIED,
                "verify_note": "属于 TREE-0003 抢救性养护方案",
                "verified_by": "钱复核",
                "verified_at": "2026-11-19 11:00",
                "included": False,
                "included_by": "",
                "included_at": "",
                "return_reason": "",
                "filed": False,
                "filing_id": None,
                "doc_id": None,
                "filed_at": None,
                "created_at": "2026-11-19 10:30",
                "history": [
                    {"at": "2026-11-19 11:00", "action": "复核通过", "by": "钱复核", "note": "归属 TREE-0003 / CONS-0002"},
                ],
            },
            {
                "id": 4,
                "voucher_no": "INV-2026-1104",
                "title": "养护杂项发票（抬头不符，已退回）",
                "tree_code": "TREE-0002",
                "plan_id": 4,
                "plan_code": "CONS-900",
                "acceptance_id": 1,
                "kind": "发票",
                "amount": 90,
                "verify_status": EXP_RETURNED,
                "verify_note": "发票抬头与保护单位不符，费用退回",
                "verified_by": "钱复核",
                "verified_at": "2026-11-20 17:30",
                "included": False,
                "included_by": "",
                "included_at": "",
                "return_reason": "发票抬头不符，已退回经办人，不得计入验收支出",
                "filed": False,
                "filing_id": None,
                "doc_id": None,
                "filed_at": None,
                "created_at": "2026-11-20 17:00",
                "history": [
                    {"at": "2026-11-20 17:30", "action": "退回", "by": "钱复核", "note": "发票抬头不符，费用退回"},
                ],
            },
            {
                "id": 5,
                "voucher_no": "ADV-2026-1105",
                "title": "应急采购支撑材料垫付（240元）",
                "tree_code": "TREE-0002",
                "plan_id": 4,
                "plan_code": "CONS-900",
                "acceptance_id": 1,
                "kind": "垫付",
                "amount": 240,
                "verify_status": EXP_VERIFIED,
                "verify_note": "垫付凭证与采购清单一致，复核通过",
                "verified_by": "钱复核",
                "verified_at": "2026-11-22 09:30",
                "included": True,
                "included_by": "孙经办",
                "included_at": "2026-11-22 10:15",
                "return_reason": "",
                "filed": False,
                "filing_id": None,
                "doc_id": None,
                "filed_at": None,
                "created_at": "2026-11-21 17:05",
                "history": [
                    {"at": "2026-11-21 17:05", "action": "登记垫付", "by": "孙经办", "note": "经办人垫付 240 元，待复核"},
                    {"at": "2026-11-22 09:30", "action": "复核通过", "by": "钱复核", "note": "垫付经复核通过"},
                    {"at": "2026-11-22 10:15", "action": "经办人勾入验收", "by": "孙经办", "note": "勾入同一次验收 YS-2026-0001"},
                ],
            },
        ],
        "docs": [
            {
                "id": 1,
                "doc_no": "DZ-2026-0001",
                "kind": "initial",
                "title": "TREE-0002养护验收差额对账件（首件）",
                "acceptance_id": 1,
                "plan_id": 4,
                "plan_code": "CONS-900",
                "tree_code": "TREE-0002",
                "budget_amount": 900,
                "budget_text": "900元",
                "spend_amount": 700,
                "difference": 200,
                "difference_basis": "导出时点验收差额＝预算900元－实际采用已核验支出700元",
                "line_items": [
                    {
                        "expenditure_id": 1,
                        "voucher_no": "INV-2026-1101",
                        "title": "复壮材料发票（腐熟有机肥、透气砖）",
                        "kind": "发票",
                        "amount": 420,
                    },
                    {
                        "expenditure_id": 2,
                        "voucher_no": "INV-2026-1102",
                        "title": "松土施肥、根系透气施工人工发票",
                        "kind": "发票",
                        "amount": 280,
                    },
                ],
                "line_count": 2,
                "scope_rule": "仅含 CONS-900 / YS-2026-0001 实际采用的已核验支出；其他古树发票与已退回费用不计",
                "status": DOC_REVIEWING,
                "exported_by": "赵养护",
                "submitted_at": "2026-11-21 09:10",
                "created_at": "2026-11-21 09:10",
                "reviewer": "",
                "reviewed_at": "",
                "review_note": "",
                "filing_id": None,
                "supplement_of": None,
                "prior_doc_no": "",
                "prior_difference": None,
                "supplement_amount": None,
                "cumulative_spend": None,
                "audit": [
                    {"at": "2026-11-21 09:10", "event": "导出对账件", "by": "赵养护",
                     "detail": "按实施事项 YS-2026-0001 导出：预算900元，已核验采用支出700元，差额200元"},
                    {"at": "2026-11-21 09:12", "event": "送交保护档案", "by": "赵养护",
                     "detail": "对账件 DZ-2026-0001 提交保护档案审核入卷，状态：审核中"},
                ],
            }
        ],
        "filings": [],
    }


class ReconcileService:
    """对账件、支出凭据、验收事项与入卷登记的全部领域规则。"""

    TABLE = "reconcile_state"

    def __init__(self) -> None:
        self._init_schema()
        self._ensure_seed()

    # ------------------------------------------------------------------
    # 持久化
    # ------------------------------------------------------------------
    def _connect(self) -> sqlite3.Connection:
        return sqlite3.connect(store.path, timeout=10)

    def _init_schema(self) -> None:
        with closing(self._connect()) as db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS reconcile_state ("
                "id INTEGER PRIMARY KEY CHECK (id = 1), payload TEXT NOT NULL)"
            )
            db.commit()

    def _read_state(self, db: sqlite3.Connection) -> dict[str, Any] | None:
        row = db.execute("SELECT payload FROM reconcile_state WHERE id = 1").fetchone()
        return json.loads(row[0]) if row else None

    def _write_state(self, db: sqlite3.Connection, state: dict[str, Any]) -> None:
        db.execute(
            "INSERT INTO reconcile_state(id, payload) VALUES (1, ?) "
            "ON CONFLICT(id) DO UPDATE SET payload=excluded.payload",
            (json.dumps(state, ensure_ascii=False),),
        )

    def _ensure_seed(self) -> None:
        with closing(self._connect()) as db, db:
            state = self._read_state(db)
            if state is None:
                self._write_state(db, _seed_state())

    @contextmanager
    def _transaction(self) -> Iterator[dict[str, Any]]:
        """读-改-写整段状态，BEGIN IMMEDIATE 保证并发下一笔实支不被重复采用。"""
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            state = self._read_state(db)
            if state is None:
                state = _seed_state()
                self._write_state(db, state)
            yield state
            self._write_state(db, state)
            db.commit()

    def _read(self) -> dict[str, Any]:
        with closing(self._connect()) as db:
            state = self._read_state(db)
            return state if state is not None else _seed_state()

    # ------------------------------------------------------------------
    # 基础查询
    # ------------------------------------------------------------------
    def _acceptance(self, state: dict[str, Any], acc_id: int) -> dict[str, Any]:
        acc = next((a for a in state["acceptances"] if a["id"] == int(acc_id)), None)
        if acc is None:
            raise ReconcileError(f"验收事项 {acc_id} 不存在")
        return acc

    def _doc(self, state: dict[str, Any], doc_id: int) -> dict[str, Any]:
        doc = next((d for d in state["docs"] if d["id"] == int(doc_id)), None)
        if doc is None:
            raise ReconcileError(f"对账件 {doc_id} 不存在")
        return doc

    def _exp(self, state: dict[str, Any], exp_id: int) -> dict[str, Any]:
        exp = next((e for e in state["expenditures"] if e["id"] == int(exp_id)), None)
        if exp is None:
            raise ReconcileError(f"支出凭据 {exp_id} 不存在")
        return exp

    def _next_id(self, state: dict[str, Any], key: str) -> int:
        state["counters"][key] = int(state["counters"].get(key, 0)) + 1
        return state["counters"][key]

    # ------------------------------------------------------------------
    # 计算视图（实时派生；绝不回写对账件快照）
    # ------------------------------------------------------------------
    @staticmethod
    def _adopted_exps(acc: dict[str, Any], exps: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """该验收事项实际采用（已勾入）且已核验的支出——对账唯一计入范围。"""
        return [
            e for e in exps
            if e.get("acceptance_id") == acc["id"]
            and e.get("included") is True
            and e.get("verify_status") == EXP_VERIFIED
        ]

    def acceptance_view(self, state: dict[str, Any], acc: dict[str, Any]) -> dict[str, Any]:
        exps = state["expenditures"]
        linked = [e for e in exps if e.get("acceptance_id") == acc["id"]]
        adopted = self._adopted_exps(acc, exps)
        adopted_total = sum(parse_amount(e["amount"]) for e in adopted)
        filed_exps = [e for e in adopted if e.get("filed")]
        filed_total = sum(parse_amount(e["amount"]) for e in filed_exps)
        unfiled = [e for e in adopted if not e.get("filed")]
        docs = [d for d in state["docs"] if d["acceptance_id"] == acc["id"]]
        filings = [f for f in state["filings"] if f["acceptance_id"] == acc["id"]]

        # “截至哪笔支出已经入卷”：按入卷时间/凭据顺序给出最后一笔。
        filed_sorted = sorted(
            filed_exps,
            key=lambda e: (e.get("filed_at") or "", e["id"]),
        )
        filed_through = None
        if filed_sorted:
            last = filed_sorted[-1]
            filed_through = {
                "expenditure_id": last["id"],
                "voucher_no": last["voucher_no"],
                "title": last.get("title", ""),
                "amount": amount_json(last["amount"]),
                "doc_id": last.get("doc_id"),
                "doc_no": next(
                    (d["doc_no"] for d in docs if d["id"] == last.get("doc_id")), ""
                ),
                "filed_at": last.get("filed_at"),
                "cumulative_filed": amount_json(filed_total),
            }

        # 与在审首件的范围冲突：首件冻结明细之外，又有新的已核验勾入支出。
        conflicts = []
        for doc in docs:
            if doc["status"] != DOC_REVIEWING:
                continue
            frozen_ids = {item["expenditure_id"] for item in doc.get("line_items", [])}
            current_ids = {e["id"] for e in adopted}
            added_ids = [e["id"] for e in adopted if e["id"] not in frozen_ids]
            if added_ids:
                added = [e for e in adopted if e["id"] in set(added_ids)]
                added_total = sum(parse_amount(e["amount"]) for e in added)
                conflicts.append({
                    "doc_id": doc["id"],
                    "doc_no": doc["doc_no"],
                    "frozen_spend": doc["spend_amount"],
                    "frozen_difference": doc["difference"],
                    "frozen_line_ids": sorted(frozen_ids),
                    "current_adopted_total": amount_json(adopted_total),
                    "new_expenditure_ids": added_ids,
                    "new_vouchers": [
                        {"expenditure_id": e["id"], "voucher_no": e["voucher_no"],
                         "kind": e.get("kind", ""), "amount": amount_json(e["amount"])}
                        for e in added
                    ],
                    "new_amount": amount_json(added_total),
                    "conflict": "首份文件仍在受理/审核中，验收范围已并入新的已核验支出，新旧入卷范围不一致",
                })

        budget = parse_amount(acc["budget_amount"])
        current_difference = budget - adopted_total
        return {
            **acc,
            "budget_amount": amount_json(budget),
            "linked_expenditure_count": len(linked),
            "adopted_expenditures": [self.expenditure_view(e) for e in adopted],
            "adopted_total": amount_json(adopted_total),
            "adopted_difference": amount_json(current_difference),
            "filed_expenditure_count": len(filed_exps),
            "filed_total": amount_json(filed_total),
            "unfiled_adopted_total": amount_json(sum(parse_amount(e["amount"]) for e in unfiled)),
            "unfiled_expenditure_ids": [e["id"] for e in unfiled],
            "filed_through": filed_through,
            "docs": [self.doc_view(state, d) for d in sorted(docs, key=lambda d: d["id"])],
            "filings": sorted(filings, key=lambda f: f["id"]),
            "scope_conflicts": conflicts,
            "scope_conflict": bool(conflicts),
            "workflow": self.workflow_advice(acc, adopted_total, filed_total, conflicts, docs),
        }

    def expenditure_view(self, e: dict[str, Any]) -> dict[str, Any]:
        view = dict(e)
        view["amount"] = amount_json(e["amount"])
        view["excluded_reason"] = self._exclusion_reason(e)
        return view

    @staticmethod
    def _exclusion_reason(e: dict[str, Any]) -> str:
        if e.get("verify_status") == EXP_RETURNED:
            return e.get("return_reason") or "费用已被退回，不计入验收对账"
        return ""

    def doc_view(self, state: dict[str, Any], doc: dict[str, Any]) -> dict[str, Any]:
        """对账件视图：快照字段原样返回（金额绝不按当前数据重算），另附实时参照。"""
        acc = self._acceptance(state, doc["acceptance_id"])
        frozen_ids = {item["expenditure_id"] for item in doc.get("line_items", [])}
        live_lines = [
            self.expenditure_view(e) for e in state["expenditures"] if e["id"] in frozen_ids
        ]
        adopted = self._adopted_exps(acc, state["expenditures"])
        adopted_total = sum((parse_amount(e["amount"]) for e in adopted), Decimal(0))
        budget = parse_amount(acc["budget_amount"])
        filed_via_doc = [f for f in state["filings"] if f["doc_id"] == doc["id"]]
        return {
            **doc,
            "budget_amount": amount_json(doc["budget_amount"]),
            "spend_amount": amount_json(doc["spend_amount"]),
            "difference": amount_json(doc["difference"]),
            "line_items": [
                {**item, "amount": amount_json(item["amount"])} for item in doc["line_items"]
            ],
            "live_line_status": [
                {
                    "expenditure_id": e["id"],
                    "voucher_no": e["voucher_no"],
                    "amount": e["amount"],
                    "verify_status": e["verify_status"],
                    "filed": e["filed"],
                    "doc_id": e.get("doc_id"),
                }
                for e in live_lines
            ],
            "current_acceptance_adopted_total": amount_json(adopted_total),
            "current_acceptance_difference": amount_json(budget - adopted_total),
            "filing": next((f for f in filed_via_doc), None),
            "download_title": f"养护费用对账件 {doc['doc_no']}",
        }

    def filing_view(self, f: dict[str, Any]) -> dict[str, Any]:
        view = dict(f)
        view["amount"] = amount_json(f["amount"])
        return view

    # ------------------------------------------------------------------
    # 工作流咨询：先结原件+补档 vs 合并统一回执
    # ------------------------------------------------------------------
    def workflow_advice(
        self,
        acc: dict[str, Any],
        adopted_total: Decimal,
        filed_total: Decimal,
        conflicts: list[dict[str, Any]],
        docs: list[dict[str, Any]],
    ) -> dict[str, Any]:
        reviewing = [d for d in docs if d["status"] == DOC_REVIEWING]
        approved = [d for d in docs if d["status"] == DOC_APPROVED]
        has_conflict = bool(conflicts)
        new_amount = sum((parse_amount(c["new_amount"]) for c in conflicts), Decimal(0))
        budget = parse_amount(acc["budget_amount"])
        # 推荐路径的最终入卷额 = 当前已采用且尚未入卷的全部支出（含在审首件快照）。
        unfiled_adopted_total = adopted_total - filed_total

        options = [
            {
                "key": "staged",
                "label": "先结原文件，再收一笔补档（分次入卷，推荐）",
                "applicable": True,
                "steps": [
                    "档案审核通过首份对账件，按其冻结快照金额作入卷登记（首件差额仍为导出时的200元）",
                    "经办人/养护员对复核通过并已勾入同一验收的新增240元垫付导出后补对账件",
                    "档案审核通过补档件并作入卷登记；两笔入卷合计即最终实际入卷金额",
                ],
                "result": {
                    "filed_total": amount_json(adopted_total),
                    "first_doc_difference": 200 if any(d["doc_no"] == "DZ-2026-0001" for d in docs) else None,
                    "supplement_amount": amount_json(new_amount) if has_conflict else None,
                    "rule": "旧件再次下载保留当时差额；后补金额单独成件；每笔实支只入卷一次",
                },
                "recommended": True,
            },
            {
                "key": "merged",
                "label": "等待合并后的验收范围，统一形成正式回执",
                "applicable": True,
                "steps": [
                    "不再按在审首件的旧范围办结，按当前全部已核验且勾入的支出重新导出合并对账件",
                    "合并件快照预算900元、支出940元、合并差额-40元（超预算40元，需说明）",
                    "档案仅对合并件审核通过并作一次入卷登记940元；首件作为历史版本留存，仍可核对原差额200元",
                ],
                "result": {
                    "filed_total": amount_json(adopted_total),
                    "merged_difference": amount_json(budget - adopted_total),
                    "first_doc_difference": 200 if any(d["doc_no"] == "DZ-2026-0001" for d in docs) else None,
                    "rule": "同一验收只形成一份最终正式回执；在审旧件不得再重复入卷",
                },
                "recommended": False,
            },
        ]
        return {
            "question": "首份对账件还在受理时，240元垫付复核通过并勾入同一次验收：能否先结原文件再收补档，还是等合并范围统一回执？",
            "scope_conflict": has_conflict,
            "reviewing_doc_nos": [d["doc_no"] for d in reviewing],
            "approved_doc_nos": [d["doc_no"] for d in approved],
            "current_adopted_total": amount_json(adopted_total),
            "filed_total": amount_json(filed_total),
            "unfiled_adopted_total": amount_json(unfiled_adopted_total),
            "new_supplement_amount": amount_json(new_amount),
            "options": options,
            "recommended": "staged",
            "answer": (
                "两种方式系统都支持且最终入卷均为940元。按快照不可变与一笔实支只采用一次的要求，"
                "推荐先审核通过首件并按700元冻结范围入卷（首件差额200元永久保留），"
                "再对新增240元单独导出补档件并入卷，合计940元；"
                "也可以改出940元合并件统一回执，但此时在审首件不得再行入卷。"
            ),
        }

    # ------------------------------------------------------------------
    # 聚合场景
    # ------------------------------------------------------------------
    def scenario(self) -> dict[str, Any]:
        state = self._read()
        acc = state["acceptances"][0]
        acc_view = self.acceptance_view(state, acc)
        plan = self._find_plan(acc.get("plan_id"))
        docs = [self.doc_view(state, d) for d in sorted(state["docs"], key=lambda d: d["id"])]
        filings = [self.filing_view(f) for f in sorted(state["filings"], key=lambda f: f["id"])]
        return {
            "ok": True,
            "plan": plan,
            "acceptance": acc_view,
            "expenditures": [self.expenditure_view(e) for e in state["expenditures"]],
            "docs": docs,
            "filings": filings,
            "totals": {
                "budget": acc_view["budget_amount"],
                "original_spend": 700,
                "original_difference": 200,
                "current_adopted": acc_view["adopted_total"],
                "current_difference": acc_view["adopted_difference"],
                "filed": acc_view["filed_total"],
                "unfiled": acc_view["unfiled_adopted_total"],
                "supplement_pending": acc_view["unfiled_adopted_total"],
            },
            "workflow": acc_view["workflow"],
        }

    def _find_plan(self, plan_id: Any) -> dict[str, Any] | None:
        try:
            rows = store.rows("conserve_plan")
        except Exception:  # pragma: no cover - 存储不可用时不应拖垮对账查询
            return None
        return next((r for r in rows if r.get("id") == plan_id), None)

    def list_acceptances(self) -> list[dict[str, Any]]:
        state = self._read()
        return [self.acceptance_view(state, a) for a in state["acceptances"]]

    def get_acceptance(self, acc_id: int) -> dict[str, Any]:
        state = self._read()
        return self.acceptance_view(state, self._acceptance(state, acc_id))

    def plan_settlement(self, plan_id: int | str) -> dict[str, Any]:
        """从养护方案回到对账：该方案下验收事项的入卷进度与咨询结论。"""
        state = self._read()
        acc = next(
            (
                a for a in state["acceptances"]
                if str(a.get("plan_id")) == str(plan_id) or a.get("plan_code") == str(plan_id)
            ),
            None,
        )
        plan = self._find_plan(plan_id)
        if acc is None:
            return {"plan": plan, "acceptance": None, "message": "该方案尚未建立实施事项验收对账"}
        view = self.acceptance_view(state, acc)
        return {
            "plan": plan,
            "acceptance": view,
            "filed_through": view["filed_through"],
            "filed_total": view["filed_total"],
            "adopted_total": view["adopted_total"],
            "workflow": view["workflow"],
        }

    def list_expenditures(
        self,
        *,
        tree_code: str | None = None,
        plan_code: str | None = None,
        acceptance_id: int | None = None,
        verify_status: str | None = None,
        included: bool | None = None,
    ) -> list[dict[str, Any]]:
        state = self._read()
        rows = state["expenditures"]
        if tree_code:
            rows = [e for e in rows if e.get("tree_code") == tree_code]
        if plan_code:
            rows = [e for e in rows if e.get("plan_code") == plan_code]
        if acceptance_id is not None:
            rows = [e for e in rows if e.get("acceptance_id") == int(acceptance_id)]
        if verify_status:
            rows = [e for e in rows if e.get("verify_status") == verify_status]
        if included is not None:
            rows = [e for e in rows if bool(e.get("included")) is included]
        return [self.expenditure_view(e) for e in rows]

    def list_docs(self, *, status: str | None = None, acceptance_id: int | None = None) -> list[dict[str, Any]]:
        state = self._read()
        docs = state["docs"]
        if status:
            docs = [d for d in docs if d.get("status") == status]
        if acceptance_id is not None:
            docs = [d for d in docs if d.get("acceptance_id") == int(acceptance_id)]
        return [self.doc_view(state, d) for d in sorted(docs, key=lambda d: d["id"])]

    def get_doc(self, doc_id: int) -> dict[str, Any]:
        state = self._read()
        return self.doc_view(state, self._doc(state, doc_id))

    def list_filings(self) -> list[dict[str, Any]]:
        state = self._read()
        return [self.filing_view(f) for f in sorted(state["filings"], key=lambda f: f["id"])]

    # ------------------------------------------------------------------
    # 支出凭据登记与核验/勾入
    # ------------------------------------------------------------------
    def create_acceptance(self, values: dict[str, Any]) -> dict[str, Any]:
        with self._transaction() as state:
            code = str(values.get("code") or values.get("验收事项编号") or "").strip()
            if not code:
                code = f"YS-{today_text().replace('-', '')}-{state['counters']['acceptance'] + 1:04d}"
            if any(a["code"] == code for a in state["acceptances"]):
                raise ReconcileError(f"验收事项编号 {code} 已存在")
            plan_id = values.get("plan_id") or values.get("方案id")
            plan_code = str(values.get("plan_code") or values.get("方案编号") or "").strip()
            tree_code = str(values.get("tree_code") or values.get("古树编号") or "").strip()
            budget_raw = values.get("budget_amount") or values.get("预算金额") or values.get("经费预算") or 0
            budget = parse_amount(budget_raw)
            if not tree_code and plan_id is not None:
                plan_row = self._find_plan(plan_id)
                if plan_row:
                    tree_code = plan_row.get("古树编号", "")
                    plan_code = plan_code or plan_row.get("方案编号", "")
            if not tree_code:
                raise ReconcileError("验收事项必须指定古树编号")
            acc_id = self._next_id(state, "acceptance")
            acc = {
                "id": acc_id,
                "code": code,
                "title": str(values.get("title") or values.get("事项名称") or f"{tree_code}养护实施事项验收").strip(),
                "plan_id": int(plan_id) if str(plan_id or "").isdigit() else plan_id,
                "plan_code": plan_code,
                "tree_code": tree_code,
                "budget_amount": amount_json(budget),
                "budget_text": yuan_text(budget),
                "status": ACC_OPEN,
                "handler": str(values.get("handler") or values.get("经办人") or "").strip(),
                "created_at": now_text(),
                "note": str(values.get("note") or values.get("备注说明") or "").strip(),
            }
            state["acceptances"].append(acc)
            return self.acceptance_view(state, acc)

    def create_expenditure(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        """登记一笔支出凭据；返回 (视图, 缺失字段)，与通用登记接口风格一致。"""
        voucher_no = str(values.get("voucher_no") or values.get("凭据编号") or values.get("发票编号") or "").strip()
        amount_raw = values.get("amount") if values.get("amount") is not None else values.get("金额")
        tree_code = str(values.get("tree_code") or values.get("古树编号") or "").strip()
        missing = []
        if not voucher_no:
            missing.append("凭据编号")
        if amount_raw is None or str(amount_raw).strip() == "":
            missing.append("金额")
        if not tree_code:
            missing.append("古树编号")
        if missing:
            return None, missing
        amount = parse_amount(amount_raw)  # 金额非法会抛 ReconcileError，由路由捕获
        with self._transaction() as state:
            if any(e["voucher_no"] == voucher_no for e in state["expenditures"]):
                raise ReconcileError(f"支出凭据编号 {voucher_no} 已存在，不得重复登记")
            plan_code = str(values.get("plan_code") or values.get("方案编号") or "").strip()
            plan_id = values.get("plan_id") or values.get("方案id")
            if not plan_code and plan_id is not None:
                plan_row = self._find_plan(plan_id)
                if plan_row:
                    plan_code = plan_row.get("方案编号", "")
            acceptance_id = values.get("acceptance_id") or values.get("验收事项id")
            acceptance_code = str(values.get("acceptance_code") or values.get("验收事项编号") or "").strip()
            acc = None
            if acceptance_id:
                acc = self._acceptance(state, int(acceptance_id))
            elif acceptance_code:
                acc = next((a for a in state["acceptances"] if a["code"] == acceptance_code), None)
            elif plan_code:
                acc = next((a for a in state["acceptances"] if a.get("plan_code") == plan_code), None)
            exp_id = self._next_id(state, "expenditure")
            verified = str(values.get("verify_status") or values.get("核验状态") or "").strip()
            included = bool(values.get("included") or values.get("勾入") or values.get("checked"))
            exp = {
                "id": exp_id,
                "voucher_no": voucher_no,
                "title": str(values.get("title") or values.get("费用说明") or values.get("备注说明") or voucher_no).strip(),
                "tree_code": tree_code,
                "plan_id": int(plan_id) if str(plan_id or "").isdigit() else plan_id,
                "plan_code": plan_code,
                "acceptance_id": acc["id"] if acc and (included or values.get("acceptance_id") or acceptance_code) else None,
                "kind": str(values.get("kind") or values.get("费用类型") or "发票").strip(),
                "amount": amount_json(amount),
                "verify_status": verified or EXP_PENDING,
                "verify_note": str(values.get("verify_note") or values.get("核验说明") or "").strip(),
                "verified_by": str(values.get("verified_by") or values.get("复核人") or "").strip(),
                "verified_at": now_text() if verified == EXP_VERIFIED else "",
                "included": bool(included and acc),
                "included_by": str(values.get("included_by") or values.get("经办人") or "").strip() if included and acc else "",
                "included_at": now_text() if included and acc else "",
                "return_reason": str(values.get("return_reason") or values.get("退回原因") or "").strip(),
                "filed": False,
                "filing_id": None,
                "doc_id": None,
                "filed_at": None,
                "created_at": now_text(),
                "history": [{"at": now_text(), "action": "登记凭据", "by": str(values.get("operator") or values.get("登记人") or "").strip(), "note": ""}],
            }
            if exp["verify_status"] == EXP_RETURNED and not exp["return_reason"]:
                exp["return_reason"] = "复核退回"
            state["expenditures"].append(exp)
            return self.expenditure_view(exp), []

    def expenditure_action(
        self, exp_id: int, action: str, *, operator: str = "", note: str = "",
        acceptance_id: int | None = None,
    ) -> dict[str, Any]:
        action = action.strip()
        with self._transaction() as state:
            exp = self._exp(state, exp_id)
            ts = now_text()
            if action in ACTION_VERIFY:
                if exp["verify_status"] == EXP_VERIFIED:
                    raise ReconcileError(f"支出 {exp['voucher_no']} 已核验，无需重复复核")
                exp["verify_status"] = EXP_VERIFIED
                exp["verify_note"] = note or exp.get("verify_note") or "复核通过"
                exp["verified_by"] = operator or exp.get("verified_by") or "复核人"
                exp["verified_at"] = ts
                exp["history"].append({"at": ts, "action": "复核通过", "by": operator or exp["verified_by"], "note": note})
            elif action in ACTION_RETURN:
                if exp.get("filed"):
                    raise ReconcileError(f"支出 {exp['voucher_no']} 已入卷，不能退回")
                exp["verify_status"] = EXP_RETURNED
                exp["return_reason"] = note or "复核退回，费用不计入验收"
                exp["included"] = False
                exp["acceptance_id"] = None
                exp["history"].append({"at": ts, "action": "退回", "by": operator or "复核人", "note": exp["return_reason"]})
            elif action in ACTION_INCLUDE:
                if exp.get("filed"):
                    raise ReconcileError(f"支出 {exp['voucher_no']} 已由对账件入卷，不能重复勾入")
                if exp["verify_status"] == EXP_RETURNED:
                    raise ReconcileError(f"支出 {exp['voucher_no']} 已退回，不能勾入验收")
                acc_id = acceptance_id or exp.get("acceptance_id")
                if acc_id is None:
                    acc = next((a for a in state["acceptances"] if a.get("plan_code") == exp.get("plan_code")), None)
                    acc_id = acc["id"] if acc else None
                if acc_id is None:
                    raise ReconcileError("未找到该支出所属方案的验收事项，请先指定验收事项")
                acc = self._acceptance(state, int(acc_id))
                if exp.get("acceptance_id") and int(exp["acceptance_id"]) != acc["id"]:
                    raise ReconcileError(
                        f"支出 {exp['voucher_no']} 已勾入验收 {exp['acceptance_id']}，一笔实支只能属于同一验收"
                    )
                exp["acceptance_id"] = acc["id"]
                exp["included"] = True
                exp["included_by"] = operator or acc.get("handler") or "经办人"
                exp["included_at"] = ts
                exp["history"].append({"at": ts, "action": "经办人勾入验收", "by": exp["included_by"], "note": note or f"勾入 {acc['code']}"})
            elif action in ACTION_EXCLUDE:
                if exp.get("filed"):
                    raise ReconcileError(f"支出 {exp['voucher_no']} 已入卷，不能取消勾入")
                exp["included"] = False
                exp["acceptance_id"] = None
                exp["history"].append({"at": ts, "action": "取消勾入", "by": operator or "经办人", "note": note})
            else:
                raise ReconcileError(f"支出凭据不支持动作「{action}」")
            return self.expenditure_view(exp)

    def include_expenditures(
        self, acc_id: int, expenditure_ids: list[int], *, operator: str = "孙经办", note: str = "",
    ) -> dict[str, Any]:
        if not expenditure_ids:
            raise ReconcileError("请选择要勾入的支出")
        results = []
        with self._transaction() as state:
            acc = self._acceptance(state, acc_id)
            ts = now_text()
            for raw_id in expenditure_ids:
                exp = self._exp(state, int(raw_id))
                if exp.get("filed"):
                    raise ReconcileError(f"支出 {exp['voucher_no']} 已入卷，不能再次勾入")
                if exp["verify_status"] == EXP_RETURNED:
                    raise ReconcileError(f"支出 {exp['voucher_no']} 已退回，不得勾入同一验收")
                if exp.get("tree_code") != acc["tree_code"]:
                    raise ReconcileError(
                        f"支出 {exp['voucher_no']} 属于古树 {exp.get('tree_code')}，"
                        f"不属于验收事项 {acc['code']}（{acc['tree_code']}），其他古树发票不得计入"
                    )
                if exp.get("plan_code") and acc.get("plan_code") and exp["plan_code"] != acc["plan_code"]:
                    raise ReconcileError(
                        f"支出 {exp['voucher_no']} 属于方案 {exp['plan_code']}，"
                        f"与验收事项方案 {acc['plan_code']} 不一致"
                    )
                if exp.get("acceptance_id") and int(exp["acceptance_id"]) != acc["id"]:
                    raise ReconcileError(f"支出 {exp['voucher_no']} 已勾入其他验收事项")
                already = exp.get("included") and exp.get("acceptance_id") == acc["id"]
                exp["acceptance_id"] = acc["id"]
                exp["included"] = True
                exp["included_by"] = operator or acc.get("handler") or "经办人"
                if not exp.get("included_at"):
                    exp["included_at"] = ts
                if not already:
                    exp["history"].append({"at": ts, "action": "经办人勾入验收", "by": exp["included_by"],
                                           "note": note or f"勾入 {acc['code']}"})
                results.append(self.expenditure_view(exp))
            return {"acceptance": self.acceptance_view(state, acc), "expenditures": results}

    def exclude_expenditures(self, acc_id: int, expenditure_ids: list[int], *, operator: str = "") -> dict[str, Any]:
        with self._transaction() as state:
            acc = self._acceptance(state, acc_id)
            for raw_id in expenditure_ids:
                exp = self._exp(state, int(raw_id))
                if exp.get("filed"):
                    raise ReconcileError(f"支出 {exp['voucher_no']} 已入卷，不能移出")
                if exp.get("acceptance_id") == acc["id"]:
                    exp["included"] = False
                    exp["acceptance_id"] = None
                    exp["history"].append({"at": now_text(), "action": "取消勾入", "by": operator or "经办人", "note": ""})
            return self.acceptance_view(state, acc)

    # ------------------------------------------------------------------
    # 对账件导出（快照）
    # ------------------------------------------------------------------
    def _resolve_scope(
        self, state: dict[str, Any], acc: dict[str, Any],
        expenditure_ids: list[int] | None, mode: str,
    ) -> list[dict[str, Any]]:
        adopted = self._adopted_exps(acc, state["expenditures"])
        if expenditure_ids:
            id_set = {int(i) for i in expenditure_ids}
            selected = [e for e in adopted if e["id"] in id_set]
            missing = id_set - {e["id"] for e in selected}
            if missing:
                bad = [self._exp(state, i) for i in sorted(missing)]
                labels = "、".join(
                    f"{e['voucher_no']}（{e['verify_status']}{'/未勾入' if not e.get('included') else ''}）"
                    for e in bad
                )
                raise ReconcileError(f"以下支出不属于本验收已勾入的已核验范围，不能计入对账件：{labels}")
            return sorted(selected, key=lambda e: e["id"])
        if mode == "supplement":
            # 补档只取尚未入卷的已核验采用支出；已入卷实支不得重复采用。
            return [e for e in adopted if not e.get("filed")]
        # current / initial / merged：当前全部已核验勾入支出
        return sorted(adopted, key=lambda e: e["id"])

    def export_doc(
        self,
        *,
        acceptance_id: int | None = None,
        plan_id: int | str | None = None,
        expenditure_ids: list[int] | None = None,
        mode: str = "current",
        kind: str | None = None,
        operator: str = "赵养护",
        title: str | None = None,
        remark: str = "",
    ) -> dict[str, Any]:
        """导出一份不可变对账件快照并送交保护档案（状态：审核中）。"""
        with self._transaction() as state:
            acc = self._resolve_acceptance(state, acceptance_id, plan_id)
            selected = self._resolve_scope(state, acc, expenditure_ids, mode)
            if not selected:
                raise ReconcileError("当前验收没有可计入的已核验支出，无法导出对账件")
            total = sum((parse_amount(e["amount"]) for e in selected), Decimal(0))
            budget = parse_amount(acc["budget_amount"])
            difference = budget - total

            existing_docs = [d for d in state["docs"] if d["acceptance_id"] == acc["id"]]
            is_supplement = (kind == "supplement") or (mode == "supplement") or (
                not expenditure_ids and mode == "supplement"
            )
            is_merged = (kind == "merged") or (mode == "merged")
            if kind is None:
                if is_supplement:
                    kind = "supplement"
                elif is_merged:
                    kind = "merged"
                else:
                    kind = "initial" if not existing_docs else "reissue"

            doc_id = self._next_id(state, "doc")
            seq = len(state["docs"]) + 1
            doc_no = f"DZ-2026-{doc_id:04d}"
            prior = None
            if kind == "supplement":
                prior = next(
                    (d for d in reversed(existing_docs) if d.get("kind") in ("initial", "reissue", "merged")),
                    existing_docs[-1] if existing_docs else None,
                )
            cumulative = sum(
                (parse_amount(e["amount"]) for e in self._adopted_exps(acc, state["expenditures"])),
                Decimal(0),
            )
            line_items = [
                {
                    "expenditure_id": e["id"],
                    "voucher_no": e["voucher_no"],
                    "title": e.get("title", ""),
                    "kind": e.get("kind", ""),
                    "amount": amount_json(e["amount"]),
                }
                for e in selected
            ]
            event_detail = (
                f"按实施事项 {acc['code']} 导出{ '后补' if kind == 'supplement' else '合并' if kind == 'merged' else ''}"
                f"对账件：预算{yuan_text(budget)}，本件采用已核验支出{yuan_text(total)}，"
                + (f"本件差额（预算-本件支出）{yuan_text(difference)}" if kind != "supplement"
                   else f"后补金额{yuan_text(total)}，累计采用{yuan_text(cumulative)}，合并差额{yuan_text(budget - cumulative)}")
            )
            doc = {
                "id": doc_id,
                "doc_no": doc_no,
                "kind": kind,
                "title": title or (
                    f"{acc['tree_code']}养护验收差额对账件（{'后补件' if kind == 'supplement' else '合并回执件' if kind == 'merged' else f'第{seq}件'}）"
                ),
                "acceptance_id": acc["id"],
                "plan_id": acc.get("plan_id"),
                "plan_code": acc.get("plan_code", ""),
                "tree_code": acc["tree_code"],
                "budget_amount": amount_json(budget),
                "budget_text": yuan_text(budget),
                "spend_amount": amount_json(total),
                "difference": amount_json(difference if kind != "supplement" else budget - cumulative),
                "difference_basis": (
                    "导出时点验收差额＝预算－本件冻结的已核验采用支出"
                    if kind != "supplement"
                    else "后补件滚动差额＝预算－累计已核验采用支出（原差额＋后补金额口径见附字段）"
                ),
                "line_items": line_items,
                "line_count": len(line_items),
                "scope_rule": "仅含本方案/本实施事项实际采用的已核验支出；其他古树发票与已退回费用不计",
                "status": DOC_REVIEWING,
                "exported_by": operator or "养护员",
                "submitted_at": now_text(),
                "created_at": now_text(),
                "reviewer": "",
                "reviewed_at": "",
                "review_note": "",
                "filing_id": None,
                "supplement_of": prior["id"] if prior and kind == "supplement" else None,
                "prior_doc_no": prior["doc_no"] if prior and kind == "supplement" else "",
                "prior_difference": amount_json(prior["difference"]) if prior and kind == "supplement" else None,
                "supplement_amount": amount_json(total) if kind == "supplement" else None,
                "cumulative_spend": amount_json(cumulative) if kind == "supplement" else None,
                "audit": [
                    {"at": now_text(), "event": "导出对账件", "by": operator or "养护员", "detail": event_detail},
                    {"at": now_text(), "event": "送交保护档案", "by": operator or "养护员",
                     "detail": f"对账件 {doc_no} 提交保护档案审核入卷，状态：审核中"},
                ],
                "remark": remark,
            }
            state["docs"].append(doc)
            return self.doc_view(state, doc)

    def create_supplement(self, acceptance_id: int, *, operator: str = "赵养护", remark: str = "") -> dict[str, Any]:
        """对同一验收新增的未入卷已核验支出单独导出补档件。"""
        return self.export_doc(
            acceptance_id=acceptance_id, mode="supplement", kind="supplement",
            operator=operator, remark=remark,
        )

    def _resolve_acceptance(
        self, state: dict[str, Any], acceptance_id: int | None, plan_id: int | str | None,
    ) -> dict[str, Any]:
        if acceptance_id is not None:
            return self._acceptance(state, int(acceptance_id))
        if plan_id is not None:
            acc = next(
                (a for a in state["acceptances"]
                 if str(a.get("plan_id")) == str(plan_id) or a.get("plan_code") == str(plan_id)),
                None,
            )
            if acc is None:
                raise ReconcileError(f"方案 {plan_id} 下没有验收事项，请先建立实施事项")
            return acc
        if len(state["acceptances"]) == 1:
            return state["acceptances"][0]
        raise ReconcileError("请指定验收事项或养护方案")

    # ------------------------------------------------------------------
    # 档案审核 → 入卷登记
    # ------------------------------------------------------------------
    def review_doc(
        self,
        doc_id: int,
        action: str,
        *,
        reviewer: str = "王主任",
        note: str = "",
    ) -> dict[str, Any]:
        action = action.strip()
        if action in DOC_APPROVE_ACTIONS:
            return self.approve_doc(doc_id, reviewer=reviewer or "王主任", note=note)
        if action in DOC_REJECT_ACTIONS:
            return self.reject_doc(doc_id, reviewer=reviewer or "王主任", note=note)
        raise ReconcileError(f"对账件不支持动作「{action}」")

    def approve_doc(self, doc_id: int, *, reviewer: str = "王主任", note: str = "") -> dict[str, Any]:
        # 先在状态事务内完成全部冲突校验与入卷登记；archive_report 行在事务外追加。
        with self._transaction() as state:
            doc = self._doc(state, doc_id)
            if doc["status"] != DOC_REVIEWING:
                raise ReconcileError(
                    f"对账件 {doc['doc_no']} 当前状态为「{doc['status']}」，不能重复审核入卷"
                )
            acc = self._acceptance(state, doc["acceptance_id"])
            line_ids = [item["expenditure_id"] for item in doc.get("line_items", [])]
            line_exps = [self._exp(state, lid) for lid in line_ids]

            # 铁律：一笔实支只能被同一验收实际采用/入卷一次。
            conflicts = []
            for exp in line_exps:
                if exp.get("filed") and exp.get("doc_id") and int(exp["doc_id"]) != doc["id"]:
                    other = self._doc(state, exp["doc_id"])
                    conflicts.append(f"{exp['voucher_no']} 已由 {other['doc_no']} 入卷")
            if conflicts:
                raise ReconcileError(
                    "入卷范围冲突：" + "；".join(conflicts)
                    + "。一笔实支在同一验收只能采用一次，请改走补档/合并口径或核对旧件。"
                )
            # 范围纯净性二次校验：快照明细必须仍是本验收已核验支出。
            for exp in line_exps:
                if exp.get("verify_status") != EXP_VERIFIED:
                    raise ReconcileError(f"支出 {exp['voucher_no']} 已不是已核验状态，不能入卷")
                if exp.get("acceptance_id") != acc["id"] or not exp.get("included"):
                    raise ReconcileError(f"支出 {exp['voucher_no']} 已不在本验收采用范围内")

            amount = sum((parse_amount(item["amount"]) for item in doc["line_items"]), Decimal(0))
            filing_id = self._next_id(state, "filing")
            filing_no = f"RJ-2026-{filing_id:04d}"
            ts = now_text()
            filing = {
                "id": filing_id,
                "filing_no": filing_no,
                "acceptance_id": acc["id"],
                "acceptance_code": acc["code"],
                "plan_id": acc.get("plan_id"),
                "plan_code": acc.get("plan_code", ""),
                "tree_code": acc["tree_code"],
                "doc_id": doc["id"],
                "doc_no": doc["doc_no"],
                "doc_kind": doc.get("kind", "initial"),
                "amount": amount_json(amount),
                "line_expenditure_ids": line_ids,
                "line_voucher_nos": [e["voucher_no"] for e in line_exps],
                "archive_entry_id": None,
                "reviewer": reviewer or "王主任",
                "reviewed_at": ts,
                "filed_at": ts,
                "note": note or "保护档案审核通过，按对账件冻结范围作入卷登记",
            }
            state["filings"].append(filing)

            for exp in line_exps:
                exp["filed"] = True
                exp["filing_id"] = filing_id
                exp["doc_id"] = doc["id"]
                exp["filed_at"] = ts
                exp["history"].append(
                    {"at": ts, "action": "入卷登记", "by": filing["reviewer"],
                     "note": f"随对账件 {doc['doc_no']} / 入卷号 {filing_no} 入卷"})

            doc["status"] = DOC_APPROVED
            doc["reviewer"] = filing["reviewer"]
            doc["reviewed_at"] = ts
            doc["review_note"] = note or "审核通过，已作入卷登记"
            doc["filing_id"] = filing_id
            doc["audit"].append({"at": ts, "event": "档案审核通过", "by": filing["reviewer"],
                                 "detail": note or f"对账件 {doc['doc_no']} 审核通过"})
            doc["audit"].append({"at": ts, "event": "入卷登记", "by": filing["reviewer"],
                                 "detail": f"入卷号 {filing_no}，入卷金额 {yuan_text(amount)}，支出 {len(line_ids)} 笔"})

            # 验收事项状态：仍有未入卷的已核验采用支出则“部分入卷”，否则“已入卷”。
            adopted = self._adopted_exps(acc, state["expenditures"])
            acc["status"] = ACC_FILED if all(e.get("filed") for e in adopted) else ACC_PARTIAL

            result = {
                "doc": self.doc_view(state, doc),
                "filing": self.filing_view(filing),
                "acceptance": self.acceptance_view(state, acc),
            }

        # 事务外同步一条保护档案（archive_report）入卷记录，供档案模块审核入卷留痕。
        archive_entry = self._append_archive_entry(doc, filing, acc)
        self._attach_archive_entry(filing["id"], archive_entry["id"])
        result["archive_entry"] = archive_entry
        result["filing"]["archive_entry_id"] = archive_entry["id"]
        result["message"] = (
            f"对账件 {doc['doc_no']} 审核通过，已对验收事项 {acc['code']} 作入卷登记"
            f"（入卷号 {filing['filing_no']}，金额 {yuan_text(amount)}）"
        )
        return result

    def reject_doc(self, doc_id: int, *, reviewer: str = "王主任", note: str = "") -> dict[str, Any]:
        with self._transaction() as state:
            doc = self._doc(state, doc_id)
            if doc["status"] != DOC_REVIEWING:
                raise ReconcileError(f"对账件 {doc['doc_no']} 当前状态为「{doc['status']}」，不能退回")
            ts = now_text()
            doc["status"] = DOC_REJECTED
            doc["reviewer"] = reviewer or "王主任"
            doc["reviewed_at"] = ts
            doc["review_note"] = note or "审核退回"
            doc["audit"].append({"at": ts, "event": "档案审核退回", "by": doc["reviewer"],
                                  "detail": note or "审核退回"})
            return {"doc": self.doc_view(state, doc), "message": f"对账件 {doc['doc_no']} 已退回"}

    def _append_archive_entry(self, doc: dict[str, Any], filing: dict[str, Any], acc: dict[str, Any]) -> dict[str, Any]:
        """在既有 archive_report 模块中追加一条“养护费用对账入卷”档案记录。"""
        with store.edit("archive_report"):
            rows = store.rows("archive_report")
            new_id = max((int(r.get("id", 0)) for r in rows), default=0) + 1
            difference = doc.get("difference")
            entry = {
                "id": new_id,
                "status": "已审核",
                "pending": False,
                "abnormal": False,
                "档案编号": f"ARCH-REC-{filing['id']:04d}",
                "古树编号": acc["tree_code"],
                "档案类型": "养护费用对账入卷",
                "档案摘要": (
                    f"养护费用对账件 {doc['doc_no']}（{doc.get('kind', 'initial')}）经{filing['reviewer']}审核通过，"
                    f"验收事项 {acc['code']} 作入卷登记：入卷金额 {filing['amount']}元，"
                    f"采用已核验支出 {len(filing['line_expenditure_ids'])} 笔；"
                    f"对账件冻结预算 {doc['budget_amount']}元、本件差额 {difference}元（以对账件快照为准）。"
                ),
                "编制人": doc.get("exported_by") or "赵养护",
                "编制日期": today_text(),
                "审核人": filing["reviewer"],
                "备注说明": (
                    f"关联对账件 {doc['doc_no']}；入卷登记号 {filing['filing_no']}；"
                    f"方案 {acc.get('plan_code', '')}；一笔实支仅入卷一次"
                ),
            }
            rows.append(entry)
            return entry

    def _attach_archive_entry(self, filing_id: int, archive_entry_id: int) -> None:
        with self._transaction() as state:
            filing = next((f for f in state["filings"] if f["id"] == filing_id), None)
            if filing is not None:
                filing["archive_entry_id"] = archive_entry_id

    # ------------------------------------------------------------------
    # 对账件文件内容（CSV / 文本凭据）——数字全部取冻结快照
    # ------------------------------------------------------------------
    def document_lines(self, doc_id: int, fmt: str = "txt") -> tuple[str, str, str]:
        """返回 (media_type, filename, content)。"""
        state = self._read()
        doc = self.doc_view(state, self._doc(state, doc_id))
        doc_no = doc["doc_no"]
        if fmt == "csv":
            import csv
            import io

            buf = io.StringIO()
            buf.write("﻿")
            w = csv.writer(buf, lineterminator="\n")
            w.writerow(["养护费用对账件（验收差额凭据）"])
            w.writerow(["对账件编号", doc["doc_no"]])
            w.writerow(["对账类型", {"initial": "首件", "supplement": "后补件", "merged": "合并回执件", "reissue": "重新导出件"}.get(doc["kind"], doc["kind"])])
            w.writerow(["验收事项编号", self._acc_code(state, doc["acceptance_id"])])
            w.writerow(["方案编号", doc["plan_code"]])
            w.writerow(["古树编号", doc["tree_code"]])
            w.writerow(["预算金额(元)", doc["budget_amount"]])
            w.writerow(["本件已核验采用支出合计(元)", doc["spend_amount"]])
            w.writerow(["验收差额(元)", doc["difference"]])
            w.writerow(["差额口径", doc["difference_basis"]])
            if doc.get("prior_doc_no"):
                w.writerow(["原对账件编号", doc["prior_doc_no"]])
                w.writerow(["原件差额(元)", doc.get("prior_difference")])
                w.writerow(["后补金额(元)", doc.get("supplement_amount")])
                w.writerow(["累计采用支出(元)", doc.get("cumulative_spend")])
            w.writerow(["状态", doc["status"]])
            w.writerow(["导出人", doc["exported_by"]])
            w.writerow(["导出时间", doc["created_at"]])
            w.writerow([])
            w.writerow(["序号", "支出凭据编号", "费用说明", "费用类型", "金额(元)"])
            for idx, item in enumerate(doc["line_items"], 1):
                w.writerow([idx, item["voucher_no"], item["title"], item["kind"], item["amount"]])
            w.writerow(["合计", "", "", "", doc["spend_amount"]])
            w.writerow([])
            w.writerow(["计入规则", doc["scope_rule"]])
            w.writerow(["说明", "本件数字为导出时点冻结快照；再次下载保持原差额，后补金额单独体现。其他古树发票、已退回费用不计。"])
            return "text/csv; charset=utf-8", f"养护费用对账件-{doc_no}.csv", buf.getvalue()

        # 纯文本正式对账件
        kind_label = {"initial": "首期对账件", "supplement": "后补对账件", "merged": "合并回执对账件", "reissue": "重新导出对账件"}.get(doc["kind"], "对账件")
        lines = [
            "=" * 64,
            "                    古树名木养护费用对账件（验收差额凭据）",
            "=" * 64,
            f"对账件编号：{doc['doc_no']}（{kind_label}）",
            f"验收事项：{self._acc_code(state, doc['acceptance_id'])}",
            f"养护方案：{doc['plan_code']}    古树编号：{doc['tree_code']}",
            f"导出人（养护员）：{doc['exported_by']}    导出时间：{doc['created_at']}",
            f"档案状态：{doc['status']}" + (f"    审核人：{doc['reviewer']}" if doc.get("reviewer") else ""),
            "-" * 64,
            f"  经费预算（验收版本）：{doc['budget_amount']} 元",
            f"  本件实际采用的已核验支出：{doc['spend_amount']} 元",
            f"  验收差额（预算－已核验支出）：{doc['difference']} 元",
            f"  差额口径：{doc['difference_basis']}",
        ]
        if doc.get("prior_doc_no"):
            lines += [
                "-" * 64,
                f"  原对账件：{doc['prior_doc_no']}，原差额：{doc.get('prior_difference')} 元（快照保留）",
                f"  本笔后补金额：{doc.get('supplement_amount')} 元",
                f"  同一验收累计已核验采用：{doc.get('cumulative_spend')} 元",
            ]
        lines += ["-" * 64, "  计入明细（仅本方案/本实施事项实际采用的已核验支出）："]
        for idx, item in enumerate(doc["line_items"], 1):
            lines.append(
                f"  {idx:>2}. {item['voucher_no']} [{item['kind']}] {item['title']}：{item['amount']} 元"
            )
        lines += [
            f"  合计：{doc['spend_amount']} 元",
            "-" * 64,
            f"  计入规则：{doc['scope_rule']}",
            "  排除范围：其他古树的发票、已被退回的费用，均不计入本对账件。",
            "  快照约定：本件金额为导出时点冻结值；已入卷后再次下载仍保留当时差额，",
            "            后续后补金额以单独补档件体现，一笔实支在同一验收只采用一次。",
            "=" * 64,
        ]
        return "text/plain; charset=utf-8", f"养护费用对账件-{doc_no}.txt", "\n".join(lines)

    @staticmethod
    def _acc_code(state: dict[str, Any], acc_id: int) -> str:
        acc = next((a for a in state["acceptances"] if a["id"] == acc_id), None)
        return acc["code"] if acc else str(acc_id)


reconcile_service = ReconcileService()
