"""养护费用对账件场景测试。

完整复现题目业务链：
预算900元、原已核验支出700元的首件对账 DZ-2026-0001 处于审核中（差额200）；
240元垫付复核通过并由经办人勾入同一验收；其他古树发票与已退回费用不计。
档案审核入卷后：
- 分次路径：先结首件700，再补档240，最后实际入卷940，首件重复下载仍为差额200；
- 合并路径：合并件一次入卷940，首件保留原差额且不得重复入卷；
- 一笔实支在同一验收只能被采用/入卷一次，原养护方案可查截至哪笔支出已入卷。
"""
from __future__ import annotations

import os
import sys
import tempfile

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client():
    """每个测试使用独立临时数据库并重置 app 模块，保证种子场景隔离。"""
    fd, path = tempfile.mkstemp(suffix=".sqlite3")
    os.close(fd)
    old_db = os.environ.get("WORKBENCH_DB")
    os.environ["WORKBENCH_DB"] = path

    for mod in list(sys.modules):
        if mod.startswith("app"):
            del sys.modules[mod]

    from app.main import app

    with TestClient(app) as test_client:
        yield test_client

    if old_db is not None:
        os.environ["WORKBENCH_DB"] = old_db
    else:
        os.environ.pop("WORKBENCH_DB", None)
    try:
        os.unlink(path)
    except OSError:
        pass


def scenario(client: TestClient) -> dict:
    resp = client.get("/api/reconcile/scenario")
    assert resp.status_code == 200
    return resp.json()


# ============================================================
# 种子检查点：首件审核中 + 240 已纳入同一验收 + 干扰项隔离
# ============================================================

class TestSeedCheckpoint:
    def test_checkpoint_numbers_exact(self, client: TestClient):
        data = scenario(client)
        totals = data["totals"]
        assert totals["budget"] == 900
        assert totals["original_spend"] == 700
        assert totals["original_difference"] == 200
        # 240 元垫付已明确纳入同一验收，当前验收已核验采用合计 940
        assert totals["current_adopted"] == 940
        assert totals["filed"] == 0

        docs = data["docs"]
        assert len(docs) == 1
        first = docs[0]
        assert first["doc_no"] == "DZ-2026-0001"
        assert first["status"] == "审核中"
        assert first["budget_amount"] == 900
        assert first["spend_amount"] == 700
        assert first["difference"] == 200
        assert [item["voucher_no"] for item in first["line_items"]] == [
            "INV-2026-1101", "INV-2026-1102",
        ]
        assert sum(item["amount"] for item in first["line_items"]) == 700

    def test_conflict_detects_supplement_240(self, client: TestClient):
        acc = scenario(client)["acceptance"]
        assert acc["scope_conflict"] is True
        conflicts = acc["scope_conflicts"]
        assert len(conflicts) == 1
        conflict = conflicts[0]
        assert conflict["doc_no"] == "DZ-2026-0001"
        assert conflict["new_amount"] == 240
        assert conflict["new_expenditure_ids"] == [5]
        assert [v["voucher_no"] for v in conflict["new_vouchers"]] == ["ADV-2026-1105"]
        # 工作流给出两条路径且推荐分次办结
        advice = acc["workflow"]
        assert advice["recommended"] == "staged"
        assert len(advice["options"]) == 2

    def test_distractors_excluded_from_scope(self, client: TestClient):
        data = scenario(client)
        by_no = {e["voucher_no"]: e for e in data["expenditures"]}
        # 其他古树 TREE-0003 的 360 元发票
        other_tree = by_no["INV-2026-1103"]
        assert other_tree["tree_code"] == "TREE-0003"
        assert other_tree["acceptance_id"] is None
        assert other_tree["included"] is False
        # 本树但已被退回的 90 元费用
        returned = by_no["INV-2026-1104"]
        assert returned["verify_status"] == "已退回"
        assert returned["included"] is False
        # 首件快照与当前采用范围都不含干扰项
        first_ids = {item["expenditure_id"] for item in data["docs"][0]["line_items"]}
        assert {3, 4}.isdisjoint(first_ids)
        adopted_ids = {e["id"] for e in data["acceptance"]["adopted_expenditures"]}
        assert adopted_ids == {1, 2, 5}

    def test_first_doc_download_keeps_original_difference(self, client: TestClient):
        for url in (
            "/api/reconciliations/1/download?format=txt",
            "/api/reconciliations/1/export?format=csv",
            "/api/reconcile/docs/1/download",
        ):
            resp = client.get(url)
            assert resp.status_code == 200, url
            assert "200" in resp.text
            assert "700" in resp.text and "900" in resp.text


# ============================================================
# 主路径：先结原文件 700 → 补档 240 → 最终入卷 940
# ============================================================

class TestStagedSettlement:
    def _approve(self, client: TestClient, doc_id: int, action: str = "审核通过") -> dict:
        resp = client.post(
            f"/api/reconciliations/{doc_id}/actions",
            json={"action": action, "reviewer": "王主任", "note": "核对无误"},
        )
        assert resp.status_code == 200
        return resp.json()

    def test_full_staged_flow_files_940_and_preserves_200(self, client: TestClient):
        # 1) 档案审核通过首份对账件 → 按冻结范围入卷 700
        approved = self._approve(client, 1)
        assert approved["ok"] is True
        assert approved["filing"]["amount"] == 700
        assert approved["filing"]["line_voucher_nos"] == ["INV-2026-1101", "INV-2026-1102"]
        assert approved["archive_entry"]["档案类型"] == "养护费用对账入卷"
        assert approved["archive_entry"]["status"] == "已审核"

        # 保护档案模块中应能查到这条入卷登记
        arch = client.get(
            "/api/archive_report", params={"档案类型": "养护费用对账入卷"},
        ).json()
        assert arch["total"] >= 1
        assert any(r["档案编号"] == "ARCH-REC-0001" for r in arch["items"])

        # 2) 回到养护方案侧：此时已入卷截至 INV-2026-1102，累计 700
        plan_view = client.get("/api/conserve_plan/CONS-900/reconciliation").json()
        assert plan_view["filed_total"] == 700
        assert plan_view["filed_through"]["voucher_no"] == "INV-2026-1102"
        assert plan_view["filed_through"]["cumulative_filed"] == 700

        # 首件再次下载：已入卷仍保留当时差额 200
        redownload = client.get("/api/reconciliations/1/download?format=txt").text
        assert "验收差额（预算－已核验支出）：200 元" in redownload
        csv_text = client.get("/api/reconciliations/1/export?format=csv").text
        assert "DZ-2026-0001" in csv_text and "200" in csv_text

        # 3) 对同一验收新增的 240 元导出后补对账件（只取未入卷的已核验支出）
        supp = client.post(
            "/api/reconciliations/supplement",
            json={"acceptance_id": 1, "operator": "赵养护"},
        ).json()
        assert supp["ok"] is True
        supp_doc = supp["doc"]
        assert supp_doc["doc_no"] == "DZ-2026-0002"
        assert supp_doc["kind"] == "supplement"
        assert supp_doc["spend_amount"] == 240
        assert supp_doc["supplement_amount"] == 240
        assert supp_doc["prior_doc_no"] == "DZ-2026-0001"
        assert supp_doc["prior_difference"] == 200
        assert supp_doc["cumulative_spend"] == 940
        assert [i["voucher_no"] for i in supp_doc["line_items"]] == ["ADV-2026-1105"]

        # 补档件下载应单独体现后补金额 240，并能追溯原件差额 200
        supp_txt = client.get(f"/api/reconciliations/{supp_doc['id']}/download").text
        assert "ADV-2026-1105" in supp_txt and "240" in supp_txt
        assert "DZ-2026-0001" in supp_txt and "200" in supp_txt

        # 4) 档案审核通过补档件 → 入卷 240
        supp_approved = self._approve(client, supp_doc["id"])
        assert supp_approved["ok"] is True
        assert supp_approved["filing"]["amount"] == 240

        # 5) 最终核对：实际入卷合计 940；首件仍可核对原差额 200
        final = scenario(client)
        assert final["totals"]["filed"] == 940
        assert final["totals"]["current_adopted"] == 940
        filings = client.get("/api/reconcile/filings").json()["items"]
        assert [(f["doc_no"], f["amount"]) for f in filings] == [
            ("DZ-2026-0001", 700), ("DZ-2026-0002", 240),
        ]
        assert sum(f["amount"] for f in filings) == 940
        acc = final["acceptance"]
        assert acc["status"] == "已入卷"
        assert acc["filed_through"]["voucher_no"] == "ADV-2026-1105"
        assert acc["filed_through"]["cumulative_filed"] == 940

        # 养护方案视图同样显示截至 240 垫付已入卷、累计 940
        plan_final = client.get("/api/conserve_plan/4/reconciliation").json()
        assert plan_final["filed_total"] == 940
        assert plan_final["filed_through"]["voucher_no"] == "ADV-2026-1105"

        # 保护档案中两条入卷登记齐全
        arch2 = client.get(
            "/api/archive_report", params={"档案类型": "养护费用对账入卷"},
        ).json()
        archive_nos = {r["档案编号"] for r in arch2["items"]}
        assert {"ARCH-REC-0001", "ARCH-REC-0002"} <= archive_nos

        # 首件详情与下载始终是冻结的 700/200，不受后补影响
        first = client.get("/api/reconciliations/1").json()["doc"]
        assert first["status"] == "审核通过"
        assert first["spend_amount"] == 700 and first["difference"] == 200
        assert "验收差额（预算－已核验支出）：200 元" in client.get(
            "/api/reconciliations/1/download").text

    def test_duplicate_approval_and_reinclude_blocked(self, client: TestClient):
        assert self._approve(client, 1)["ok"] is True
        # 同一对账件不能重复审核入卷
        again = self._approve(client, 1)
        assert again["ok"] is False
        assert "重复审核" in again["message"]
        # 已入卷实支不能再次勾入同一验收
        reinclude = client.post(
            "/api/reconcile/acceptances/1/include",
            json={"expenditure_ids": [1], "operator": "孙经办"},
        ).json()
        assert reinclude["ok"] is False
        assert "已入卷" in reinclude["message"]
        # 入卷总额仍只有 700（补档尚未办理）
        assert scenario(client)["totals"]["filed"] == 700


# ============================================================
# 备选路径：等合并范围统一回执（940 一次入卷），首件保留 200
# ============================================================

class TestMergedUnifiedReceipt:
    def test_merged_doc_files_940_and_old_doc_cannot_refile(self, client: TestClient):
        # 按当前全部已核验勾入支出导出合并件：700 + 240 = 940
        exported = client.post(
            "/api/reconciliations/export",
            json={"acceptance_id": 1, "mode": "merged", "operator": "赵养护"},
        ).json()
        assert exported["ok"] is True
        merged = exported["doc"]
        assert merged["kind"] == "merged"
        assert merged["budget_amount"] == 900
        assert merged["spend_amount"] == 940
        assert merged["difference"] == -40  # 900 - 940
        assert {i["voucher_no"] for i in merged["line_items"]} == {
            "INV-2026-1101", "INV-2026-1102", "ADV-2026-1105",
        }

        approved = client.post(
            f"/api/reconciliations/{merged['id']}/actions",
            json={"action": "审核通过"},
        ).json()
        assert approved["ok"] is True
        assert approved["filing"]["amount"] == 940

        final = scenario(client)
        assert final["totals"]["filed"] == 940
        assert len(client.get("/api/reconcile/filings").json()["items"]) == 1

        # 首份文件仍能核对原差额 200（快照不变、可下载）
        first = client.get("/api/reconciliations/1").json()["doc"]
        assert first["difference"] == 200 and first["spend_amount"] == 700
        assert "200" in client.get("/api/reconciliations/1/download?format=csv").text

        # 再审核在审首件会被“一笔实支只能入卷一次”拦截，不能重复入卷 700
        stale = client.post(
            "/api/reconciliations/1/actions", json={"action": "审核通过"},
        ).json()
        assert stale["ok"] is False
        assert "冲突" in stale["message"] or "只能采用一次" in stale["message"]
        assert scenario(client)["totals"]["filed"] == 940


# ============================================================
# 支出登记/核验/勾入的通用闭环与范围校验
# ============================================================

class TestExpenditureLifecycle:
    def test_create_verify_include_export_custom_amount(self, client: TestClient):
        # 新增一笔 100 元垫付，登记时待核验
        created = client.post("/api/reconcile/expenditures", json={"values": {
            "凭据编号": "ADV-TEST-01", "古树编号": "TREE-0002",
            "方案编号": "CONS-900", "费用类型": "垫付", "金额": "100元",
            "费用说明": "测试垫付", "经办人": "孙经办",
        }}).json()
        assert created["ok"] is True
        exp_id = created["expenditure"]["id"]
        assert created["expenditure"]["verify_status"] == "待核验"

        # 复核通过
        verified = client.post(
            f"/api/reconcile/expenditures/{exp_id}/actions",
            json={"action": "复核通过", "operator": "钱复核"},
        ).json()
        assert verified["ok"] is True
        assert verified["expenditure"]["verify_status"] == "已核验"

        # 勾入同一验收
        included = client.post(
            "/api/reconcile/acceptances/1/include",
            json={"expenditure_ids": [exp_id], "operator": "孙经办"},
        ).json()
        assert included["ok"] is True

        # 导出当前范围对账件：940 种子范围 + 100 = 1040
        doc = client.post(
            "/api/reconciliations/export",
            json={"acceptance_id": 1, "mode": "current"},
        ).json()["doc"]
        assert doc["spend_amount"] == 1040
        assert doc["difference"] == 900 - 1040

    def test_other_tree_invoice_cannot_be_included(self, client: TestClient):
        # E3 属于 TREE-0003，勾入 TREE-0002 的验收必须被拒绝
        resp = client.post(
            "/api/reconcile/acceptances/1/include",
            json={"expenditure_ids": [3]},
        ).json()
        assert resp["ok"] is False
        assert "TREE-0003" in resp["message"]

    def test_export_explicit_returned_expense_rejected(self, client: TestClient):
        resp = client.post(
            "/api/reconciliations/export",
            json={"acceptance_id": 1, "expenditure_ids": [4]},
        ).json()
        assert resp["ok"] is False
        assert "INV-2026-1104" in resp["message"]

    def test_doc_not_found_404(self, client: TestClient):
        assert client.get("/api/reconciliations/999").status_code == 404
        assert client.get("/api/reconcile/acceptances/999").status_code == 404


# ============================================================
# 既有系统契约不被新功能破坏
# ============================================================

class TestRegressionContract:
    def test_health_still_20_modules(self, client: TestClient):
        health = client.get("/api/health").json()
        assert health["ok"] is True
        assert health["modules"] == 20

    def test_overview_still_20_modules(self, client: TestClient):
        overview = client.get("/api/overview").json()
        assert len(overview["modules"]) == 20

    def test_existing_conserve_plan_workflow_still_works(self, client: TestClient):
        for action, status in [("提交审批", "待审批"), ("开始实施", "实施中"), ("验收完成", "已验收")]:
            resp = client.post("/api/conserve_plan/1/actions", json={"action": action})
            assert resp.json()["entry"]["status"] == status

    def test_reconcile_routes_registered_before_generic_module_route(self, client: TestClient):
        # /api/reconciliations 必须命中对账列表而不是被 /{module} 当成未知模块
        resp = client.get("/api/reconciliations")
        assert resp.status_code == 200
        assert resp.json()["total"] == 1

    def test_generic_convention_aliases(self, client: TestClient):
        # 通用资源风格根路径 GET /api/reconcile 返回对账件集合
        root = client.get("/api/reconcile")
        assert root.status_code == 200
        assert root.json()["total"] == 1
        # 通用动作风格 /api/reconcile/{id}/actions 审核通过首件并入卷 700
        action = client.post("/api/reconcile/1/actions", json={"action": "审核通过"})
        assert action.status_code == 200
        assert action.json()["ok"] is True
        assert action.json()["filing"]["amount"] == 700
        assert action.json()["filing"]["archive_entry_id"] == 4
        # /reconcile/docs/{id} 详情别名与下载别名仍可达
        detail = client.get("/api/reconcile/docs/1")
        assert detail.status_code == 200
        assert detail.json()["doc"]["doc_no"] == "DZ-2026-0001"
        download = client.get("/api/reconcile/documents/1/download?format=csv")
        assert download.status_code == 200 and "200" in download.text
        # 根路径 POST 兼容扁平导出参数（对剩余 240 元导出补档件）
        supp = client.post("/api/reconcile", json={"acceptance_id": 1, "mode": "supplement"})
        assert supp.json()["ok"] is True
        assert supp.json()["doc"]["spend_amount"] == 240
