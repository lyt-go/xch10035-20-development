<template>
  <section class="page reconcile-page" data-testid="reconcile-view">
    <header class="page-head">
      <div>
        <h2>养护费用对账</h2>
        <p class="page-desc">
          按实施事项导出验收差额的养护费用对账件，交保护档案审核入卷；
          对账件冻结导出时点的预算与已核验支出，旧件差额永久可核对，后补金额单独体现。
        </p>
      </div>
      <div class="page-actions">
        <RouterLink class="btn" to="/conserve_plan">回到养护方案</RouterLink>
        <RouterLink class="btn" to="/archive_report">保护档案</RouterLink>
        <button class="btn" type="button" data-testid="reload-scenario" :disabled="loading" @click="reload()">
          {{ loading ? '读取中…' : '刷新对账数据' }}
        </button>
      </div>
    </header>

    <p v-if="errorMessage" class="error-text" data-testid="reconcile-error">{{ errorMessage }}</p>
    <p v-if="notice" class="notice-text" data-testid="reconcile-notice">{{ notice }}</p>

    <template v-if="bundle">
      <!-- 关键金额看板 -->
      <div class="stat-row" data-testid="reconcile-stats">
        <article class="stat-card">
          <span class="stat-label">方案预算（CONS-900）</span>
          <strong class="stat-value">{{ money(bundle.totals.budget) }}</strong>
        </article>
        <article class="stat-card">
          <span class="stat-label">首件原支出 / 原差额（DZ-2026-0001）</span>
          <strong class="stat-value">
            {{ money(bundle.totals.original_spend) }}
            <em class="diff-pill" :class="bundle.totals.original_difference >= 0 ? 'pos' : 'neg'">
              差额 {{ money(bundle.totals.original_difference) }}
            </em>
          </strong>
        </article>
        <article class="stat-card">
          <span class="stat-label">同一验收当前已核验采用</span>
          <strong class="stat-value">{{ money(bundle.totals.current_adopted) }}</strong>
        </article>
        <article class="stat-card">
          <span class="stat-label">档案实际入卷合计</span>
          <strong class="stat-value" data-testid="filed-total">{{ money(bundle.totals.filed) }}</strong>
        </article>
      </div>

      <!-- 新旧范围冲突与办理路径 -->
      <div v-if="bundle.acceptance.scope_conflict" class="conflict-banner" data-testid="scope-conflict">
        <div class="conflict-head">
          <strong>⚠ 新旧入卷范围冲突：首份文件仍在审核中，验收范围已并入新的已核验支出</strong>
          <span v-for="c in bundle.acceptance.scope_conflicts" :key="c.doc_id" class="conflict-detail">
            {{ c.doc_no }} 冻结支出 {{ money(c.frozen_spend) }}（差额 {{ money(c.frozen_difference) }}）；
            新增
            <template v-for="v in c.new_vouchers" :key="v.expenditure_id">
              {{ v.voucher_no }}（{{ money(v.amount) }}）
            </template>
            合计 {{ money(c.new_amount) }}，当前范围 {{ money(c.current_adopted_total) }}
          </span>
        </div>
        <p class="advice-text">{{ bundle.acceptance.workflow.answer }}</p>
        <div class="path-actions">
          <button
            class="btn primary"
            type="button"
            data-testid="run-staged"
            :disabled="busy !== ''"
            @click="runStaged"
          >
            {{ busy === 'staged' ? '正在办结…' : '按推荐路径办结：先结首件 700 → 补档 240' }}
          </button>
          <button
            class="btn"
            type="button"
            data-testid="export-merged"
            :disabled="busy !== ''"
            @click="runExportMerged"
          >
            {{ busy === 'merged' ? '导出中…' : '改出合并回执件（940 元统一入卷）' }}
          </button>
        </div>
        <ol class="steps">
          <li v-for="opt in bundle.acceptance.workflow.options" :key="opt.key">
            <strong :class="{ recommended: opt.recommended }">
              {{ opt.recommended ? '【推荐】' : '【备选】' }}{{ opt.label }}
            </strong>
            <span v-for="(step, i) in opt.steps" :key="i" class="step-line">{{ i + 1 }}. {{ step }}</span>
          </li>
        </ol>
      </div>
      <div v-else class="done-banner" data-testid="settled-banner">
        <strong>✓ 验收范围已办结：</strong>
        实际入卷 {{ money(bundle.totals.filed) }}；首份对账件 DZ-2026-0001 再次下载仍保留原差额
        {{ money(bundle.totals.original_difference) }}，后补金额已单独成件体现。
      </div>

      <!-- 养护方案入卷进度：截至哪笔支出已经入卷 -->
      <section class="panel">
        <div class="panel-head">
          <h3>养护方案入卷进度（从档案回到养护方案核对）</h3>
          <RouterLink class="link" to="/conserve_plan">打开养护方案模块 →</RouterLink>
        </div>
        <div class="progress-grid">
          <div class="progress-item">
            <span>验收事项</span>
            <strong>{{ bundle.acceptance.code }} · {{ bundle.acceptance.title }}</strong>
            <small>状态：{{ bundle.acceptance.status }} · 经办人：{{ bundle.acceptance.handler || '—' }}</small>
          </div>
          <div class="progress-item">
            <span>截至哪笔支出已经入卷</span>
            <strong v-if="bundle.acceptance.filed_through" data-testid="filed-through">
              {{ bundle.acceptance.filed_through.voucher_no }}
              （{{ money(bundle.acceptance.filed_through.amount) }}）
            </strong>
            <strong v-else>尚无支出入卷</strong>
            <small>
              累计已入卷 {{ money(bundle.acceptance.filed_total) }}
              <template v-if="bundle.acceptance.filed_through">
                ｜入卷时间 {{ bundle.acceptance.filed_through.filed_at }}
                ｜对账件 {{ bundle.acceptance.filed_through.doc_no }}
              </template>
            </small>
          </div>
        </div>
      </section>

      <!-- 对账件 -->
      <section class="panel">
        <div class="panel-head">
          <h3>养护费用对账件（快照不可变，重复下载保留当时差额）</h3>
          <div class="row-actions">
            <button class="btn" type="button" data-testid="export-current" :disabled="busy !== ''" @click="runExportCurrent">
              按当前范围导出对账件
            </button>
            <button class="btn primary" type="button" data-testid="create-supplement" :disabled="busy !== '' || bundle.totals.unfiled === 0" @click="runSupplement">
              导出后补件（未入卷已核验支出 {{ money(bundle.totals.unfiled) }}）
            </button>
          </div>
        </div>
        <div class="table-scroll">
          <table class="data-table">
            <thead>
              <tr>
                <th>对账件编号</th><th>类型</th><th>状态</th><th>预算</th><th>本件支出</th>
                <th>冻结差额</th><th>明细</th><th>导出人/时间</th><th>档案动作与下载</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="doc in bundle.docs" :key="doc.id" :data-testid="`doc-row-${doc.id}`">
                <td>
                  <strong>{{ doc.doc_no }}</strong>
                  <div v-if="doc.prior_doc_no" class="sub-line">补于 {{ doc.prior_doc_no }}</div>
                </td>
                <td>{{ kindLabel(doc.kind) }}</td>
                <td><span class="badge" :class="statusClass(doc.status)">{{ doc.status }}</span></td>
                <td>{{ money(doc.budget_amount) }}</td>
                <td>{{ money(doc.spend_amount) }}<span v-if="doc.supplement_amount" class="sub-line">后补 {{ money(doc.supplement_amount) }}</span></td>
                <td><strong :class="doc.difference >= 0 ? 'diff-pos' : 'diff-neg'">{{ money(doc.difference) }}</strong></td>
                <td>
                  <button class="link" type="button" :data-testid="`doc-detail-${doc.id}`" @click="detailDoc = doc">
                    {{ doc.line_count }} 笔
                  </button>
                </td>
                <td>{{ doc.exported_by }}<div class="sub-line">{{ doc.created_at }}</div></td>
                <td class="row-actions">
                  <button
                    v-if="doc.status === '审核中'"
                    class="link"
                    type="button"
                    :data-testid="`approve-doc-${doc.id}`"
                    :disabled="busy !== ''"
                    @click="approve(doc)"
                  >审核通过入卷</button>
                  <button
                    v-if="doc.status === '审核中'"
                    class="link danger"
                    type="button"
                    :data-testid="`reject-doc-${doc.id}`"
                    @click="reject(doc)"
                  >退回</button>
                  <button class="link" type="button" :data-testid="`download-txt-${doc.id}`" @click="download(doc, 'txt')">下载件</button>
                  <button class="link" type="button" :data-testid="`download-csv-${doc.id}`" @click="download(doc, 'csv')">CSV</button>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <!-- 支出凭据 -->
      <section class="panel">
        <div class="panel-head"><h3>支出凭据与核验勾入（其他古树发票、已退回费用不计对账）</h3></div>
        <div class="table-scroll">
          <table class="data-table">
            <thead>
              <tr>
                <th>凭据编号</th><th>说明</th><th>类型</th><th>古树/方案</th><th>金额</th>
                <th>核验状态</th><th>勾入验收</th><th>入卷</th><th>操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="e in bundle.expenditures" :key="e.id" :data-testid="`exp-row-${e.id}`" :data-excluded="e.verify_status === '已退回' || e.tree_code !== bundle.acceptance.tree_code">
                <td>{{ e.voucher_no }}</td>
                <td>{{ e.title }}<div v-if="e.excluded_reason" class="sub-line danger">{{ e.excluded_reason }}</div></td>
                <td>{{ e.kind }}</td>
                <td>{{ e.tree_code }}<div class="sub-line">{{ e.plan_code || '—' }}</div></td>
                <td>{{ money(e.amount) }}</td>
                <td><span class="badge" :class="verifyClass(e.verify_status)">{{ e.verify_status }}</span></td>
                <td>{{ e.included ? `已勾入（${e.included_by || '经办人'}）` : '未勾入' }}</td>
                <td>
                  <span v-if="e.filed" class="badge filed">已入卷 {{ e.doc_id ? `· 件${e.doc_id}` : '' }}</span>
                  <span v-else>—</span>
                </td>
                <td class="row-actions">
                  <button
                    v-if="e.verify_status === '待核验'"
                    class="link"
                    type="button"
                    :data-testid="`verify-exp-${e.id}`"
                    @click="verify(e)"
                  >复核通过</button>
                  <button
                    v-if="e.verify_status === '已核验' && !e.included && e.tree_code === bundle.acceptance.tree_code"
                    class="link"
                    type="button"
                    :data-testid="`include-exp-${e.id}`"
                    @click="include(e)"
                  >勾入同一验收</button>
                  <span v-if="e.verify_status === '已退回'" class="muted">不计入</span>
                  <span v-if="e.tree_code !== bundle.acceptance.tree_code" class="muted">其他古树</span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <!-- 入卷登记 -->
      <section class="panel">
        <div class="panel-head">
          <h3>保护档案入卷登记</h3>
          <RouterLink class="link" to="/archive_report">在保护档案模块查看 →</RouterLink>
        </div>
        <div class="table-scroll">
          <table class="data-table">
            <thead>
              <tr><th>入卷登记号</th><th>对账件</th><th>验收事项</th><th>入卷金额</th><th>采用支出</th><th>档案记录</th><th>审核人/时间</th></tr>
            </thead>
            <tbody>
              <tr v-for="f in bundle.filings" :key="f.id" data-testid="filing-row">
                <td>{{ f.filing_no }}</td>
                <td>{{ f.doc_no }}</td>
                <td>{{ f.acceptance_code }}</td>
                <td><strong>{{ money(f.amount) }}</strong></td>
                <td>{{ f.line_voucher_nos.join('、') }}</td>
                <td>
                  <RouterLink v-if="f.archive_entry_id" class="link" :to="`/archive_report`">
                    ARCH-REC-{{ String(f.id).padStart(4, '0') }}（档案 #{{ f.archive_entry_id }}）
                  </RouterLink>
                  <span v-else>—</span>
                </td>
                <td>{{ f.reviewer }}<div class="sub-line">{{ f.filed_at }}</div></td>
              </tr>
              <tr v-if="!bundle.filings.length"><td colspan="7" class="empty-state">暂无入卷登记：对账件经保护档案审核通过后在此登记</td></tr>
            </tbody>
          </table>
        </div>
      </section>
    </template>

    <footer class="page-foot">
      <span>养护费用对账件 · 预算/支出/差额以导出快照为准 · 一笔实支同一验收仅采用一次</span>
    </footer>

    <!-- 对账件明细 + 审计轨迹 -->
    <div v-if="detailDoc" class="modal-backdrop" data-testid="doc-detail-modal" @click.self="detailDoc = null">
      <div class="modal doc-modal">
        <h3>{{ detailDoc.doc_no }} · {{ kindLabel(detailDoc.kind) }}</h3>
        <p class="page-desc">{{ detailDoc.title }}</p>
        <dl class="detail-grid">
          <dt>预算金额</dt><dd>{{ money(detailDoc.budget_amount) }}</dd>
          <dt>本件支出合计</dt><dd>{{ money(detailDoc.spend_amount) }}</dd>
          <dt>冻结差额</dt><dd><strong :class="detailDoc.difference >= 0 ? 'diff-pos' : 'diff-neg'">{{ money(detailDoc.difference) }}</strong></dd>
          <dt>差额口径</dt><dd>{{ detailDoc.difference_basis }}</dd>
          <dt>状态</dt><dd><span class="badge" :class="statusClass(detailDoc.status)">{{ detailDoc.status }}</span></dd>
          <dt>导出人/时间</dt><dd>{{ detailDoc.exported_by }} / {{ detailDoc.created_at }}</dd>
          <template v-if="detailDoc.prior_doc_no">
            <dt>原对账件</dt><dd>{{ detailDoc.prior_doc_no }}（原差额 {{ money(detailDoc.prior_difference ?? 0) }}）</dd>
            <dt>后补/累计</dt><dd>后补 {{ money(detailDoc.supplement_amount ?? 0) }}；累计采用 {{ money(detailDoc.cumulative_spend ?? 0) }}</dd>
          </template>
        </dl>
        <h4>计入明细（冻结快照）</h4>
        <table class="data-table">
          <thead><tr><th>凭据编号</th><th>类型</th><th>说明</th><th>金额</th><th>当前入卷状态</th></tr></thead>
          <tbody>
            <tr v-for="item in detailDoc.line_items" :key="item.expenditure_id">
              <td>{{ item.voucher_no }}</td><td>{{ item.kind }}</td><td>{{ item.title }}</td>
              <td>{{ money(item.amount) }}</td>
              <td>
                <span v-for="live in detailDoc.live_line_status" :key="live.expenditure_id">
                  <template v-if="live.expenditure_id === item.expenditure_id">
                    {{ live.verify_status }} · {{ live.filed ? `已随件${live.doc_id}入卷` : '未入卷' }}
                  </template>
                </span>
              </td>
            </tr>
          </tbody>
        </table>
        <h4>办理轨迹</h4>
        <ul class="audit-list">
          <li v-for="(a, i) in detailDoc.audit" :key="i">
            <span class="audit-at">{{ a.at }}</span><strong>{{ a.event }}</strong>（{{ a.by }}）：{{ a.detail }}
          </li>
        </ul>
        <div class="page-actions">
          <button class="btn" type="button" @click="download(detailDoc, 'txt')">下载文本对账件</button>
          <button class="btn" type="button" @click="download(detailDoc, 'csv')">下载 CSV</button>
          <button class="btn primary" type="button" @click="detailDoc = null">关闭</button>
        </div>
      </div>
    </div>
  </section>
</template>

<script setup lang="ts">
import { onMounted, ref } from 'vue'

import {
  createSupplement,
  downloadDoc,
  expenditureAction,
  exportCurrentScope,
  includeExpenditures,
  loadScenario,
  reviewDoc,
  type ReconcileDoc,
  type ScenarioBundle,
} from '@/api/reconcile'

const bundle = ref<ScenarioBundle | null>(null)
const loading = ref(false)
const busy = ref('')
const errorMessage = ref('')
const notice = ref('')
const detailDoc = ref<ReconcileDoc | null>(null)

function money(value: number | null | undefined): string {
  const n = Number(value ?? 0)
  return `${n.toLocaleString('zh-CN')} 元`
}

function kindLabel(kind: string): string {
  return { initial: '首件', supplement: '后补件', merged: '合并回执件', reissue: '重新导出件' }[kind] ?? kind
}

function statusClass(status: string): string {
  if (status === '审核通过' || status === '已入卷' || status === '已核验') return 'badge-green'
  if (status === '审核中' || status === '待核验' || status === '部分入卷') return 'badge-amber'
  if (status === '已退回') return 'badge-red'
  return 'badge-gray'
}

function verifyClass(status: string): string {
  return statusClass(status)
}

async function reload(silent = false): Promise<void> {
  if (!silent) loading.value = true
  errorMessage.value = ''
  try {
    bundle.value = await loadScenario()
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '对账数据读取失败'
  } finally {
    loading.value = false
  }
}

function showResult(result: { ok: boolean; message?: string }, success: string): boolean {
  if (!result.ok) {
    errorMessage.value = result.message || '操作被业务规则拒绝'
    return false
  }
  notice.value = result.message || success
  return true
}

async function approve(doc: ReconcileDoc): Promise<void> {
  busy.value = `approve-${doc.id}`
  errorMessage.value = ''
  try {
    const result = await reviewDoc(doc.id, '审核通过')
    if (showResult(result, `对账件 ${doc.doc_no} 已审核通过并入卷`)) await reload(true)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '审核失败'
  } finally {
    busy.value = ''
  }
}

async function reject(doc: ReconcileDoc): Promise<void> {
  try {
    const result = await reviewDoc(doc.id, '退回', '界面退回：请核对范围后重新导出')
    showResult(result, `对账件 ${doc.doc_no} 已退回`)
    await reload(true)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '退回失败'
  }
}

async function verify(exp: { id: number; voucher_no: string }): Promise<void> {
  busy.value = `verify-${exp.id}`
  try {
    const result = await expenditureAction(exp.id, '复核通过')
    if (showResult(result, `支出 ${exp.voucher_no} 已复核通过`)) await reload(true)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '复核失败'
  } finally {
    busy.value = ''
  }
}

async function include(exp: { id: number; voucher_no: string }): Promise<void> {
  if (!bundle.value) return
  busy.value = `include-${exp.id}`
  try {
    const result = await includeExpenditures(bundle.value.acceptance.id, [exp.id])
    if (showResult(result, `支出 ${exp.voucher_no} 已勾入同一验收`)) await reload(true)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '勾入失败'
  } finally {
    busy.value = ''
  }
}

async function download(doc: ReconcileDoc, format: 'txt' | 'csv'): Promise<void> {
  errorMessage.value = ''
  try {
    await downloadDoc(doc.id, format)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '下载失败'
  }
}

async function runExportCurrent(): Promise<void> {
  if (!bundle.value) return
  busy.value = 'export-current'
  try {
    const result = await exportCurrentScope(bundle.value.acceptance.id, 'current')
    if (showResult(result, '已按当前范围导出对账件')) await reload(true)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '导出失败'
  } finally {
    busy.value = ''
  }
}

async function runSupplement(): Promise<void> {
  if (!bundle.value) return
  busy.value = 'supplement'
  try {
    const result = await createSupplement(bundle.value.acceptance.id)
    if (showResult(result, '后补对账件已导出')) await reload(true)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '补档导出失败'
  } finally {
    busy.value = ''
  }
}

/** 推荐路径的一键办结：先结在审首件（冻结 700），再把未入卷的 240 单独补档并入卷。 */
async function runStaged(): Promise<void> {
  if (!bundle.value) return
  busy.value = 'staged'
  errorMessage.value = ''
  try {
    await reload(true)
    const current = bundle.value
    if (!current) return
    const reviewingFirst = current.docs.find((d) => d.status === '审核中' && d.doc_no === 'DZ-2026-0001')
      ?? current.docs.find((d) => d.status === '审核中')
    if (reviewingFirst) {
      const approved = await reviewDoc(reviewingFirst.id, '审核通过', '先结原文件：按首件冻结范围入卷')
      if (!approved.ok) {
        errorMessage.value = approved.message || '首件审核入卷被拒绝'
        await reload(true)
        return
      }
      notice.value = approved.message || '首件已入卷'
      await reload(true)
    }
    const after = bundle.value
    if (after && after.acceptance.unfiled_adopted_total > 0) {
      const supp = await createSupplement(after.acceptance.id)
      if (!supp.ok || !supp.doc) {
        errorMessage.value = supp.message || '补档件导出失败'
        await reload(true)
        return
      }
      const approvedSupp = await reviewDoc(supp.doc.id, '审核通过', '240元垫付已复核并勾入同一验收，补档入卷')
      if (!approvedSupp.ok) {
        errorMessage.value = approvedSupp.message || '补档件审核入卷被拒绝'
      } else {
        notice.value = approvedSupp.message || '补档已入卷'
      }
    }
    await reload(true)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '推荐路径办结失败'
  } finally {
    busy.value = ''
  }
}

async function runExportMerged(): Promise<void> {
  if (!bundle.value) return
  busy.value = 'merged'
  try {
    const result = await exportCurrentScope(bundle.value.acceptance.id, 'merged')
    if (showResult(result, '合并回执件已导出（940 元），可在对账件列表审核通过统一入卷')) await reload(true)
  } catch (error) {
    errorMessage.value = error instanceof Error ? error.message : '合并件导出失败'
  } finally {
    busy.value = ''
  }
}

onMounted(reload)
</script>

<style scoped>
.reconcile-page {
  --brand-green: #175849;
}
.notice-text {
  background: #e6f4ea;
  border: 1px solid #9cc7ab;
  color: #1d5c3f;
  border-radius: 8px;
  padding: 10px 14px;
  font-size: 13px;
}
.conflict-banner,
.done-banner,
.panel {
  background: #fff;
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 16px 18px;
  margin: 14px 0;
}
.conflict-banner {
  border-left: 5px solid #b7791f;
  background: #fff8ec;
}
.done-banner {
  border-left: 5px solid #2f855a;
  background: #f0f9f2;
  font-size: 14px;
  line-height: 1.8;
}
.conflict-head { display: flex; flex-direction: column; gap: 6px; font-size: 14px; }
.conflict-detail { font-size: 13px; color: #7c5a12; font-weight: 400; }
.advice-text { font-size: 13px; color: #50665e; line-height: 1.7; margin: 10px 0; }
.path-actions { display: flex; gap: 10px; flex-wrap: wrap; margin: 10px 0; }
.steps { margin: 8px 0 0; padding-left: 0; list-style: none; display: grid; gap: 8px; }
.steps li { display: flex; flex-direction: column; gap: 2px; font-size: 13px; background: #faf7ef; border: 1px dashed #d9c79a; border-radius: 8px; padding: 8px 12px; }
.steps strong.recommended { color: #175849; }
.step-line { color: #50665e; }
.panel-head { display: flex; justify-content: space-between; align-items: center; gap: 12px; flex-wrap: wrap; margin-bottom: 10px; }
.panel-head h3 { margin: 0; font-size: 17px; }
.progress-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 12px; }
.progress-item { display: flex; flex-direction: column; gap: 4px; background: #f6f9f7; border: 1px solid var(--border); border-radius: 8px; padding: 12px 14px; }
.progress-item span { font-size: 12px; color: var(--muted); }
.progress-item strong { font-size: 15px; }
.progress-item small { color: var(--muted); }
.sub-line { font-size: 11px; color: var(--muted); margin-top: 2px; }
.muted { color: var(--muted); font-size: 12px; }
.danger { color: #b42318; }
.badge { display: inline-block; padding: 2px 8px; border-radius: 999px; font-size: 12px; white-space: nowrap; }
.badge-green { background: #e3f3e8; color: #1d6b3a; }
.badge-amber { background: #fdf0d5; color: #92600a; }
.badge-red { background: #fde4e1; color: #b42318; }
.badge-gray { background: #eef1f0; color: #50665e; }
.badge.filed { background: #e0ecff; color: #1d4ed8; }
.diff-pill { font-style: normal; font-size: 13px; padding: 2px 8px; border-radius: 999px; vertical-align: middle; margin-left: 6px; }
.diff-pill.pos { background: #e3f3e8; color: #1d6b3a; }
.diff-pill.neg { background: #fde4e1; color: #b42318; }
.diff-pos { color: #1d6b3a; }
.diff-neg { color: #b42318; }
.doc-modal { width: min(860px, 100%); }
.detail-grid { display: grid; grid-template-columns: 110px 1fr; gap: 6px 12px; font-size: 13px; margin: 10px 0; }
.detail-grid dt { color: var(--muted); }
.detail-grid dd { margin: 0; }
.audit-list { padding-left: 18px; font-size: 13px; line-height: 1.9; }
.audit-at { font-family: 'IBM Plex Mono', monospace; color: var(--muted); margin-right: 8px; }
@media (max-width: 720px) {
  .detail-grid { grid-template-columns: 90px 1fr; }
}
</style>
