/** 养护费用对账件 API：场景总览、支出勾入/核验、对账件导出、档案审核入卷与下载。 */
import { request } from './client'

export type Amount = number

export interface VoucherLine {
  expenditure_id: number
  voucher_no: string
  title?: string
  kind?: string
  amount: number
}

export interface Expenditure {
  id: number
  voucher_no: string
  title: string
  tree_code: string
  plan_code: string
  plan_id?: number | string
  acceptance_id: number | null
  kind: string
  amount: number
  verify_status: string
  verify_note?: string
  verified_by?: string
  included: boolean
  included_by?: string
  included_at?: string
  return_reason?: string
  filed: boolean
  filing_id: number | null
  doc_id: number | null
  filed_at?: string | null
  excluded_reason?: string
  history?: { at: string; action: string; by: string; note?: string }[]
}

export interface ReconcileDoc {
  id: number
  doc_no: string
  kind: string
  title: string
  acceptance_id: number
  plan_code: string
  tree_code: string
  budget_amount: number
  spend_amount: number
  difference: number
  difference_basis: string
  line_items: VoucherLine[]
  line_count: number
  status: string
  exported_by: string
  created_at: string
  submitted_at?: string
  reviewer?: string
  reviewed_at?: string
  review_note?: string
  filing_id: number | null
  supplement_of?: number | null
  prior_doc_no?: string
  prior_difference?: number | null
  supplement_amount?: number | null
  cumulative_spend?: number | null
  audit?: { at: string; event: string; by: string; detail: string }[]
  current_acceptance_adopted_total?: number
  current_acceptance_difference?: number
  live_line_status?: {
    expenditure_id: number
    voucher_no: string
    amount: number
    verify_status: string
    filed: boolean
    doc_id: number | null
  }[]
  filing?: Filing | null
}

export interface Filing {
  id: number
  filing_no: string
  acceptance_id: number
  acceptance_code?: string
  doc_id: number
  doc_no: string
  doc_kind?: string
  tree_code: string
  plan_code?: string
  amount: number
  line_expenditure_ids: number[]
  line_voucher_nos: string[]
  archive_entry_id: number | null
  reviewer: string
  reviewed_at: string
  filed_at: string
  note?: string
}

export interface Conflict {
  doc_id: number
  doc_no: string
  frozen_spend: number
  frozen_difference: number
  current_adopted_total: number
  new_expenditure_ids: number[]
  new_vouchers: { expenditure_id: number; voucher_no: string; kind: string; amount: number }[]
  new_amount: number
  conflict: string
}

export interface WorkflowOption {
  key: string
  label: string
  applicable: boolean
  steps: string[]
  result: Record<string, unknown>
  recommended: boolean
}

export interface Workflow {
  question: string
  scope_conflict: boolean
  reviewing_doc_nos: string[]
  approved_doc_nos: string[]
  current_adopted_total: number
  filed_total: number
  unfiled_adopted_total: number
  new_supplement_amount: number
  options: WorkflowOption[]
  recommended: string
  answer: string
}

export interface FiledThrough {
  expenditure_id: number
  voucher_no: string
  title: string
  amount: number
  doc_id: number
  doc_no: string
  filed_at: string
  cumulative_filed: number
}

export interface Acceptance {
  id: number
  code: string
  title: string
  plan_id?: number | string
  plan_code: string
  tree_code: string
  budget_amount: number
  budget_text: string
  status: string
  handler?: string
  adopted_expenditures: Expenditure[]
  adopted_total: number
  adopted_difference: number
  filed_total: number
  filed_expenditure_count: number
  unfiled_adopted_total: number
  filed_through: FiledThrough | null
  docs: ReconcileDoc[]
  filings: Filing[]
  scope_conflicts: Conflict[]
  scope_conflict: boolean
  workflow: Workflow
}

export interface ScenarioBundle {
  ok: boolean
  plan: Record<string, string | number> | null
  acceptance: Acceptance
  expenditures: Expenditure[]
  docs: ReconcileDoc[]
  filings: Filing[]
  totals: {
    budget: number
    original_spend: number
    original_difference: number
    current_adopted: number
    current_difference: number
    filed: number
    unfiled: number
    supplement_pending: number
  }
}

async function postJson<T>(path: string, body: Record<string, unknown> = {}): Promise<T & { ok: boolean; message?: string }> {
  const response = await request(path, { method: 'POST', body: JSON.stringify(body) })
  return (await response.json()) as T & { ok: boolean; message?: string }
}

export function loadScenario(): Promise<ScenarioBundle> {
  return fetch('/api/reconcile/scenario').then((r) => {
    if (!r.ok) throw new Error('对账场景读取失败')
    return r.json() as Promise<ScenarioBundle>
  })
}

export function reviewDoc(docId: number, action: string, note = '') {
  return postJson<{ doc: ReconcileDoc; filing?: Filing; message?: string }>(
    `/api/reconciliations/${docId}/actions`,
    { action, reviewer: '王主任', note },
  )
}

export function createSupplement(acceptanceId: number) {
  return postJson<{ doc: ReconcileDoc; message?: string }>('/api/reconciliations/supplement', {
    acceptance_id: acceptanceId,
    operator: '赵养护',
  })
}

export function exportCurrentScope(acceptanceId: number, mode = 'current') {
  return postJson<{ doc: ReconcileDoc; message?: string }>('/api/reconciliations/export', {
    acceptance_id: acceptanceId,
    mode,
    operator: '赵养护',
  })
}

export function expenditureAction(expId: number, action: string) {
  return postJson<{ expenditure: Expenditure; message?: string }>(
    `/api/reconcile/expenditures/${expId}/actions`,
    { action, operator: '钱复核' },
  )
}

export function includeExpenditures(acceptanceId: number, ids: number[]) {
  return postJson<{ acceptance: Acceptance; message?: string }>(
    `/api/reconcile/acceptances/${acceptanceId}/include`,
    { expenditure_ids: ids, operator: '孙经办' },
  )
}

export async function downloadDoc(docId: number, format: 'txt' | 'csv' = 'txt'): Promise<void> {
  const response = await request(`/api/reconciliations/${docId}/download?format=${format}`)
  if (!response.ok) throw new Error('对账件下载失败')
  const blob = await response.blob()
  const disposition = response.headers.get('Content-Disposition') ?? ''
  const match = /filename\*=UTF-8''([^;]+)/i.exec(disposition)
  const filename = match ? decodeURIComponent(match[1]) : `养护费用对账件-${docId}.${format}`
  const url = URL.createObjectURL(blob)
  const anchor = document.createElement('a')
  anchor.href = url
  anchor.download = filename
  document.body.appendChild(anchor)
  anchor.click()
  document.body.removeChild(anchor)
  URL.revokeObjectURL(url)
}
