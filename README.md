# 古树名木保护管理系统

古树保护工程师、巡护技师和养护专员共同管理古树名木保护信息，记录生长监测数据，制定养护方案后按规程编制保护档案。

界面使用 Vue 3 + Vite + TypeScript，服务使用 FastAPI（Python）。
两边各自独立启动，前端 dev server 已关掉自动打开页面，启动后按终端打印的地址手工打开。

## 目录结构

```text
.
├── frontend/                 Vue 3 + Vite + TypeScript 前端
│   ├── src/views/WorkbenchView.vue|tsx  全部模块共享工作台
│   ├── src/data/modules.ts              18个业务模块配置
│   ├── src/api/              统一请求封装
│   └── vite.config.ts        dev server 配置（open: false）
├── backend/                  FastAPI（Python） 后端
│   ├── app/routers/resource.py  通用查询/导出/登记/动作接口
│   ├── app/services/<key>.py    每个模块独立领域逻辑
│   ├── app/services/base.py     共享服务骨架
│   └── app/store.py          内存数据仓库与示例数据
├── .gitignore
└── docker-compose.yml
```

## 启动

### 后端

```bash
cd backend
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
./run.sh
```

健康检查：`curl http://127.0.0.1:8000/api/health`

### 前端

```bash
cd frontend
npm ci
npm run dev
```

前端默认监听 `http://127.0.0.1:5173/`，dev server 不会自动打开浏览器，
需要自己访问。`/api` 由 vite 代理到后端 `http://127.0.0.1:8000`。

## 业务模块

| 模块 | 目录 | 业务对象 | 主要字段 |
| --- | --- | --- | --- |
| 古树登记 | `tree_register` | 古树档案 | 古树编号、树种名称、树龄估算 |
| 生长监测 | `growth_monitor` | 监测记录 | 监测编号、古树编号、新梢长度 |
| 土壤检测 | `soil_test` | 检测记录 | 检测编号、古树编号、有机质含量 |
| 养护方案 | `conserve_plan` | 养护方案 | 方案编号、古树编号、养护类型 |
| 病虫害防治 | `pest_control` | 防治记录 | 防治编号、古树编号、害虫种类 |
| 空洞探测 | `cavity_detect` | 探测记录 | 探测编号、古树编号、探测方法 |
| 修剪记录 | `pruning_record` | 修剪记录 | 修剪编号、古树编号、修剪部位 |
| 支撑加固 | `support_install` | 加固记录 | 加固编号、古树编号、支撑类型 |
| 根系保护 | `root_protect` | 保护记录 | 记录编号、古树编号、根系裸露 |
| 树干测量 | `trunk_measure` | 测量记录 | 测量编号、古树编号、胸径CM |
| 叶片分析 | `leaf_analysis` | 分析记录 | 分析编号、古树编号、叶片含氮 |
| 灌溉记录 | `irrigation_log` | 灌溉记录 | 灌溉编号、古树编号、灌溉方式 |
| 铭牌管理 | `heritage_sign` | 铭牌档案 | 铭牌编号、古树编号、铭牌材质 |
| 光照条件 | `light_condition` | 光照记录 | 记录编号、古树编号、光照强度 |
| 风险评估 | `risk_assess` | 评估记录 | 评估编号、古树编号、倒伏风险 |
| 施肥方案 | `fertilizer_plan` | 施肥记录 | 施肥编号、古树编号、肥料类型 |
| 周边环境 | `surround_env` | 环境记录 | 记录编号、古树编号、硬化面积 |
| 繁殖培育 | `propagation` | 繁殖记录 | 繁殖编号、母树编号、繁殖方式 |
| 应急救护 | `emergency_rescue` | 救护记录 | 救护编号、古树编号、受灾类型 |
| 保护档案 | `archive_report` | 档案记录 | 档案编号、古树编号、档案类型 |

## 养护费用对账（按实施事项导出验收差额）

养护方案原来只能导出当前经费预算，缺少对应验收版本的差额凭据。系统新增
**养护费用对账件**能力（独立于 20 个通用模块，数据存于本库 `reconcile_state` 表，
不改变模块计数与运营概览）：

- 领域逻辑：`backend/app/services/reconcile.py`
- 接口路由：`backend/app/routers/reconcile.py`
- 前端工作台：`frontend/src/views/ReconcileView.vue`（侧边栏「养护对账」，
  养护方案页头部「养护费用对账件」可跳转）
- 端到端场景测试：`backend/tests/test_reconcile.py`（15 个用例）
- 场景办结脚本：`cd backend && .venv/bin/python scripts/replay_reconcile_scenario.py`

### 业务规则

1. 对账件只计算**被选择方案 / 实施事项实际采用的已核验支出**：
   其他古树的发票（如 TREE-0003 的 INV-2026-1103）与已退回费用
   （如 INV-2026-1104，90 元）一律不计。
2. 对账件导出时冻结预算、明细与差额（快照）。已入卷件再次下载仍保留当时差额，
   后补金额以单独补档件体现，绝不回写旧件。
3. 档案审核通过即对该验收事项作**入卷登记**并同步一条 `archive_report`
   档案记录；一笔实支在同一验收只能被采用/入卷一次（支出上记录
   `doc_id/filing_id`，重复审核、重复勾入、跨件重复入卷都会被拒绝）。
4. 原养护方案可查「截至哪笔支出已经入卷」：
   `GET /api/conserve_plan/{plan_id}/reconciliation` 返回 `filed_through`
   与累计入卷额。
5. 首件审核中验收范围又并入新支出时，系统给出两条路径并推荐分次办结：
   - **先结原文件再收补档（推荐）**：首件 DZ-2026-0001 按 700 元冻结范围入卷
     （差额 200 永久保留）→ 240 元垫付导出补档件 DZ-2026-0002 并入卷；
     最终实际入卷 **940 元**，首件仍可核对原差额 **200 元**。
   - **等合并范围统一回执**：按当前 940 元导出合并件一次入卷；在审首件保留
     200 元历史快照且不得再重复入卷。

### 种子场景（每个测试库 / 新运行库自动就绪）

- 养护方案 `CONS-900`（TREE-0002 国槐），经费预算 **900 元**；
- 验收事项 `YS-2026-0001`；原已核验勾入支出 INV-2026-1101（420）+
  INV-2026-1102（280）= **700 元**；
- 首件对账 `DZ-2026-0001`：预算 900、支出 700、差额 **200**，状态**审核中**；
- 垫付 `ADV-2026-1105` **240 元**：复核通过并由经办人孙经办勾入同一验收；
- 干扰项：TREE-0003 发票 360 元、本树已退回费用 90 元。

### 主要接口

| 方法与路径 | 作用 |
| --- | --- |
| `GET /api/reconcile/scenario` | 完整场景：方案、验收、支出、对账件、入卷、汇总与办理建议 |
| `GET /api/reconcile/acceptances` / `/{id}` | 验收事项与实时派生视图（冲突、入卷进度、工作流） |
| `GET/POST /api/reconcile/expenditures` | 支出凭据查询 / 登记（兼容 `{values:{...}}` 与扁平字段） |
| `POST /api/reconcile/expenditures/{id}/actions` | `复核通过` / `退回` / `勾入验收` / `取消勾入` |
| `POST /api/reconcile/acceptances/{id}/include` | 经办人批量勾入（校验古树/方案归属与重复采用） |
| `GET /api/conserve_plan/{plan_id}/reconciliation` | 从养护方案查入卷进度 |
| `GET /api/reconciliations` | 对账件列表（别名 `/api/reconcile/docs` 等） |
| `POST /api/reconciliations/export` | 按范围导出快照件（`mode=current|supplement|merged`，可传 `expenditure_ids`） |
| `POST /api/reconciliations/supplement` | 对未入卷已核验支出导出后补件 |
| `GET /api/reconciliations/{id}` | 对账件快照详情（含实时参照与明细状态） |
| `GET /api/reconciliations/{id}/download?format=txt|csv|json` | 下载对账件（数字取冻结快照，CSV 带 BOM） |
| `POST /api/reconciliations/{id}/actions` | 档案动作 `审核通过` / `退回`；通过即入卷登记 |
| `GET /api/reconcile/filings` | 入卷登记列表 |

动作接口沿用全站约定：业务失败返回 HTTP 200 与 `{ok:false,message}`，
资源不存在返回 404。

## 约定

- 全部模块共享`frontend/src/views/WorkbenchView.vue|tsx`和一套资源路由。
- 各模块的校验和状态流转位于对应的服务文件中。
- 列表接口统一返回 `{ items, total, page, size }`，动作接口统一返回 `{ ok, message }`。
- 状态流转只允许在 `app/services` 里改，路由层不做业务判断。
