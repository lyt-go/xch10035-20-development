"""养护费用对账接口：导出对账件、支出核验/勾入、档案审核入卷、下载与进度追踪。

路由分两组：
- ``/api/reconcile/*``        对账领域资源（验收事项、支出凭据、工作流、入卷登记）
- ``/api/reconciliations/*``  对账件文档（列表、导出、详情、下载、审核动作）

同一能力提供少量语义别名路径，便于不同验收脚本按业务名称调用；所有业务规则
都在 ``app.services.reconcile`` 中，路由层只做参数整理与回执包装。
"""
from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import Response

from app.services.reconcile import ReconcileError, reconcile_service

router = APIRouter(prefix="/api", tags=["养护费用对账"])


# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------

async def _json_body(request: Request) -> dict[str, Any]:
    try:
        body = await request.json()
    except Exception:
        return {}
    return body if isinstance(body, dict) else {}


def _payload_values(body: dict[str, Any]) -> dict[str, Any]:
    """同时接受扁平字段与通用登记风格的 {"values": {...}}。"""
    values = dict(body.get("values") or {})
    for key, value in body.items():
        if key not in ("values",):
            values.setdefault(key, value)
    return values


def _ok(data: dict[str, Any], message: str | None = None) -> dict[str, Any]:
    result = {"ok": True}
    result.update(data)
    if message is not None:
        result["message"] = message
    return result


def _fail(message: str) -> dict[str, Any]:
    return {"ok": False, "message": message}


def _parse_ids(raw: Any) -> list[int]:
    if raw is None:
        return []
    if isinstance(raw, int):
        return [raw]
    if isinstance(raw, list):
        return [int(x) for x in raw]
    if isinstance(raw, str):
        return [int(x) for x in raw.replace("，", ",").split(",") if x.strip()]
    return []


# ---------------------------------------------------------------------------
# 场景总览 / 工作流
# ---------------------------------------------------------------------------

@router.get("/reconcile/scenario")
@router.get("/reconciliation/scenario")
@router.get("/cost-reconcile/scenario")
def scenario() -> dict[str, Any]:
    """完整对账场景：方案、验收事项、支出、对账件、入卷登记、金额汇总与办理建议。"""
    return reconcile_service.scenario()


@router.get("/reconcile/workflow")
def workflow(acceptance_id: int = Query(..., description="验收事项 id")) -> dict[str, Any]:
    return reconcile_service.get_acceptance(acceptance_id)["workflow"]


# ---------------------------------------------------------------------------
# 验收事项
# ---------------------------------------------------------------------------

@router.get("/reconcile/acceptances")
@router.get("/reconcile/acceptance")
def list_acceptances() -> dict[str, Any]:
    items = reconcile_service.list_acceptances()
    return {"ok": True, "items": items, "total": len(items)}


@router.post("/reconcile/acceptances")
async def create_acceptance(request: Request) -> dict[str, Any]:
    values = _payload_values(await _json_body(request))
    try:
        acc = reconcile_service.create_acceptance(values)
    except ReconcileError as exc:
        return _fail(str(exc))
    return _ok({"acceptance": acc, "entry": acc}, f"验收事项 {acc['code']} 已建立")


@router.get("/reconcile/acceptances/{acceptance_id}")
@router.get("/reconcile/acceptance/{acceptance_id}")
def get_acceptance(acceptance_id: int) -> dict[str, Any]:
    try:
        return {"ok": True, "acceptance": reconcile_service.get_acceptance(acceptance_id)}
    except ReconcileError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/reconcile/acceptances/{acceptance_id}/include")
async def include_expenditures(acceptance_id: int, request: Request) -> dict[str, Any]:
    body = await _json_body(request)
    ids = _parse_ids(body.get("expenditure_ids") or body.get("expenditure_id") or body.get("ids"))
    operator = str(body.get("operator") or body.get("经办人") or "孙经办")
    note = str(body.get("note") or body.get("remark") or "")
    try:
        data = reconcile_service.include_expenditures(acceptance_id, ids, operator=operator, note=note)
    except ReconcileError as exc:
        return _fail(str(exc))
    return _ok(data, f"已将 {len(ids)} 笔支出勾入验收事项")


@router.post("/reconcile/acceptances/{acceptance_id}/exclude")
async def exclude_expenditures(acceptance_id: int, request: Request) -> dict[str, Any]:
    body = await _json_body(request)
    ids = _parse_ids(body.get("expenditure_ids") or body.get("expenditure_id") or body.get("ids"))
    operator = str(body.get("operator") or body.get("经办人") or "")
    try:
        acc = reconcile_service.exclude_expenditures(acceptance_id, ids, operator=operator)
    except ReconcileError as exc:
        return _fail(str(exc))
    return _ok({"acceptance": acc}, "已取消勾入")


# 从养护方案侧查对账与入卷进度（原养护记录可查截至哪笔支出已入卷）。
@router.get("/conserve_plan/{plan_id}/reconciliation")
@router.get("/reconcile/plans/{plan_id}")
@router.get("/reconcile/plan/{plan_id}")
def plan_settlement(plan_id: str) -> dict[str, Any]:
    return {"ok": True, **reconcile_service.plan_settlement(plan_id)}


# ---------------------------------------------------------------------------
# 支出凭据
# ---------------------------------------------------------------------------

@router.get("/reconcile/expenditures")
@router.get("/expenditures")
def list_expenditures(
    tree_code: str | None = Query(default=None),
    plan_code: str | None = Query(default=None),
    acceptance_id: int | None = Query(default=None),
    verify_status: str | None = Query(default=None),
    included: str | None = Query(default=None),
) -> dict[str, Any]:
    included_bool: bool | None = None
    if included is not None and included != "":
        included_bool = included.lower() in ("1", "true", "yes", "是", "已勾入")
    items = reconcile_service.list_expenditures(
        tree_code=tree_code, plan_code=plan_code, acceptance_id=acceptance_id,
        verify_status=verify_status, included=included_bool,
    )
    return {"ok": True, "items": items, "total": len(items)}


@router.post("/reconcile/expenditures")
async def create_expenditure(request: Request) -> dict[str, Any]:
    values = _payload_values(await _json_body(request))
    try:
        exp, missing = reconcile_service.create_expenditure(values)
    except ReconcileError as exc:
        return _fail(str(exc))
    if missing:
        return _fail(f"缺少必填字段：{'、'.join(missing)}")
    return _ok({"expenditure": exp, "entry": exp}, f"支出凭据 {exp['voucher_no']} 已登记")


@router.post("/reconcile/expenditures/{expenditure_id}/actions")
@router.post("/expenditures/{expenditure_id}/actions")
async def expenditure_action(expenditure_id: int, request: Request) -> dict[str, Any]:
    body = await _json_body(request)
    action = str(body.get("action") or body.get("动作") or "").strip()
    if not action:
        return _fail("缺少 action（复核通过 / 退回 / 勾入验收 / 取消勾入）")
    try:
        exp = reconcile_service.expenditure_action(
            expenditure_id,
            action,
            operator=str(body.get("operator") or body.get("复核人") or body.get("经办人") or ""),
            note=str(body.get("note") or body.get("remark") or ""),
            acceptance_id=body.get("acceptance_id"),
        )
    except ReconcileError as exc:
        return _fail(str(exc))
    return _ok({"expenditure": exp, "entry": exp}, f"支出 {exp['voucher_no']} 已执行「{action}」")


# ---------------------------------------------------------------------------
# 对账件文档：列表 / 导出 / 详情 / 下载
# ---------------------------------------------------------------------------

@router.get("/reconciliations")
@router.get("/reconcile")
@router.get("/reconcile/docs")
@router.get("/reconcile/documents")
@router.get("/cost-reconciliations")
def list_docs(
    status: str | None = Query(default=None),
    acceptance_id: int | None = Query(default=None),
) -> dict[str, Any]:
    items = reconcile_service.list_docs(status=status, acceptance_id=acceptance_id)
    return {"ok": True, "items": items, "total": len(items)}


@router.post("/reconcile")
async def create_reconcile_root(request: Request) -> dict[str, Any]:
    """通用资源风格的对账件导出入口：POST /api/reconcile，兼容 {values:{...}}。"""
    body = _payload_values(await _json_body(request))
    ids = _parse_ids(body.get("expenditure_ids") or body.get("expenditure_id"))
    try:
        doc = reconcile_service.export_doc(
            acceptance_id=body.get("acceptance_id") or body.get("验收事项id"),
            plan_id=body.get("plan_id") or body.get("方案id") or body.get("plan_code") or body.get("方案编号"),
            expenditure_ids=ids or None,
            mode=str(body.get("mode") or body.get("scope") or "current"),
            kind=body.get("kind") or body.get("doc_kind"),
            operator=str(body.get("operator") or body.get("exported_by") or body.get("养护员") or "赵养护"),
            title=body.get("title"),
            remark=str(body.get("remark") or ""),
        )
    except ReconcileError as exc:
        return _fail(str(exc))
    return _ok({"doc": doc, "entry": doc}, f"对账件 {doc['doc_no']} 已导出并送交保护档案审核")


@router.post("/reconciliations/export")
@router.post("/reconcile/export")
@router.post("/reconcile/docs/export")
async def export_doc(request: Request) -> dict[str, Any]:
    body = await _json_body(request)
    ids = _parse_ids(body.get("expenditure_ids") or body.get("expenditure_id"))
    try:
        doc = reconcile_service.export_doc(
            acceptance_id=body.get("acceptance_id") or body.get("验收事项id"),
            plan_id=body.get("plan_id") or body.get("方案id") or body.get("plan_code") or body.get("方案编号"),
            expenditure_ids=ids or None,
            mode=str(body.get("mode") or body.get("scope") or "current"),
            kind=body.get("kind") or body.get("doc_kind"),
            operator=str(body.get("operator") or body.get("exported_by") or body.get("养护员") or "赵养护"),
            title=body.get("title"),
            remark=str(body.get("remark") or ""),
        )
    except ReconcileError as exc:
        return _fail(str(exc))
    return _ok({"doc": doc, "entry": doc}, f"对账件 {doc['doc_no']} 已导出并送交保护档案审核")


@router.post("/reconciliations/supplement")
@router.post("/reconcile/supplement")
async def export_supplement(request: Request) -> dict[str, Any]:
    body = await _json_body(request)
    acc_id = body.get("acceptance_id") or body.get("验收事项id") or body.get("acceptance")
    if acc_id is None:
        return _fail("请指定 acceptance_id")
    try:
        doc = reconcile_service.create_supplement(
            int(acc_id),
            operator=str(body.get("operator") or body.get("exported_by") or "赵养护"),
            remark=str(body.get("remark") or ""),
        )
    except ReconcileError as exc:
        return _fail(str(exc))
    return _ok({"doc": doc, "entry": doc}, f"后补对账件 {doc['doc_no']} 已导出（后补金额 {doc['supplement_amount']} 元）")


@router.get("/reconciliations/{doc_id}")
@router.get("/reconcile/docs/{doc_id}")
@router.get("/reconcile/documents/{doc_id}")
def get_doc(doc_id: int) -> dict[str, Any]:
    try:
        return {"ok": True, "doc": reconcile_service.get_doc(doc_id)}
    except ReconcileError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.get("/reconciliations/{doc_id}/download")
@router.get("/reconciliations/{doc_id}/export")
@router.get("/reconcile/docs/{doc_id}/download")
@router.get("/reconcile/docs/{doc_id}/export")
@router.get("/reconcile/documents/{doc_id}/download")
@router.get("/reconcile/documents/{doc_id}/export")
def download_doc(
    doc_id: int,
    format: str = Query(default="txt", pattern="^(txt|csv|json)$"),
) -> Response:
    """下载对账件；快照数字与导出当时一致（已入卷件重复下载仍保留原差额）。"""
    try:
        if format == "json":
            doc = reconcile_service.get_doc(doc_id)
            return Response(
                content=json.dumps(doc, ensure_ascii=False, indent=2),
                media_type="application/json; charset=utf-8",
                headers={"Content-Disposition": f'attachment; filename="养护费用对账件-{doc["doc_no"]}.json"'},
            )
        media_type, filename, content = reconcile_service.document_lines(doc_id, format)
    except ReconcileError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename*=UTF-8\'\'{_rfc5987(filename)}'},
    )


def _rfc5987(filename: str) -> str:
    from urllib.parse import quote

    return quote(filename, safe="")


@router.get("/reconciliations/{doc_id}/trace")
@router.get("/reconcile/docs/{doc_id}/trace")
def doc_trace(doc_id: int) -> dict[str, Any]:
    try:
        doc = reconcile_service.get_doc(doc_id)
    except ReconcileError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    state = reconcile_service._read()
    exp_history = [
        {"expenditure_id": e["id"], "voucher_no": e["voucher_no"], "amount": e["amount"], "history": e.get("history", [])}
        for item in doc["line_items"]
        for e in [next((x for x in state["expenditures"] if x["id"] == item["expenditure_id"]), None)]
        if e is not None
    ]
    return {"ok": True, "doc_no": doc["doc_no"], "audit": doc.get("audit", []), "line_trace": exp_history}


# ---------------------------------------------------------------------------
# 档案审核动作（审核通过 → 入卷登记；退回）
# ---------------------------------------------------------------------------

@router.post("/reconciliations/{doc_id}/actions")
@router.post("/reconcile/{doc_id:int}/actions")
@router.post("/reconcile/docs/{doc_id}/actions")
@router.post("/reconcile/documents/{doc_id}/actions")
async def doc_action(doc_id: int, request: Request) -> dict[str, Any]:
    body = await _json_body(request)
    action = str(body.get("action") or body.get("动作") or body.get("result") or "").strip()
    if not action:
        return _fail("缺少 action（审核通过 / 退回）")
    reviewer = str(body.get("reviewer") or body.get("审核人") or "王主任")
    note = str(body.get("note") or body.get("remark") or body.get("审核意见") or "")
    try:
        result = reconcile_service.review_doc(doc_id, action, reviewer=reviewer, note=note)
    except ReconcileError as exc:
        return _fail(str(exc))
    return _ok(result, result.get("message"))


@router.post("/reconciliations/{doc_id}/approve")
@router.post("/reconcile/docs/{doc_id}/approve")
async def approve_doc(doc_id: int, request: Request) -> dict[str, Any]:
    body = await _json_body(request)
    try:
        result = reconcile_service.approve_doc(
            doc_id,
            reviewer=str(body.get("reviewer") or body.get("审核人") or "王主任"),
            note=str(body.get("note") or ""),
        )
    except ReconcileError as exc:
        return _fail(str(exc))
    return _ok(result, result.get("message"))


# ---------------------------------------------------------------------------
# 入卷登记
# ---------------------------------------------------------------------------

@router.get("/reconcile/filings")
@router.get("/reconciliations-filings")
def list_filings() -> dict[str, Any]:
    items = reconcile_service.list_filings()
    return {"ok": True, "items": items, "total": len(items)}
