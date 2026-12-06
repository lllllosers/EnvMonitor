import { request } from './api'

export const taskStates = ['待分配', '待确定方法', '待核对', '待实验', '已取消'] as const
export const taskCategories = ['地表水', '地下水', '污水']

export interface Choice { id: string; name: string }
export interface TaskIndicator extends Choice { active: boolean; favorite: boolean }
export interface TaskMethod extends Choice {
  indicator_id: string
  standard_no: string
  version: string
  sample_categories: string[]
  scope: string
  official_url: string
  active: boolean
}
export interface TaskOptions {
  current_user_id: string
  indicators: TaskIndicator[]
  methods: TaskMethod[]
  users: Choice[]
  projects: Choice[]
  series: Choice[]
  bottles: Choice[]
}
export interface TaskSummary {
  received: number
  tasks: number
  indicator_kinds: number
  mine: number
  pending_planned: number
  states: Record<(typeof taskStates)[number], number>
  scope: { confirmed_at: string | null; needs_review: boolean }
}
export interface TaskRow {
  id: string
  sample_id: string
  project_id: string
  project_name: string
  code: string
  bottle_no: number
  bottle_name: string
  sampled_on: string | null
  received_at: string
  receipt_id: string
  checklist_status: string
  planned: Choice[]
  category: string
  sample_status: string
  blind: boolean
  indicator_id: string
  indicator_name: string
  method_id: string | null
  method_snapshot: Omit<TaskMethod, 'indicator_id' | 'active'> | null
  assignee_id: string | null
  assignee_name: string
  source: 'planned' | 'additional'
  states: string[]
  cancelled: boolean
  cancel_reason: string
  notes: string
  can_edit: boolean
  can_manage: boolean
}
export interface TaskSample {
  id: string
  code: string
  bottle_no: number
  bottle_name: string
  bottle_id: string | null
  sampled_on: string | null
  received_at: string
  receipt_id: string
  category: string
  status: string
  sample_site_id: string | null
  sample_notes: string
  blind: boolean
  planned: Choice[]
  tasks: { indicator_id: string; name: string; source: string; cancelled: boolean }[]
}
export interface PlanEntry {
  sample_id: string
  indicator_id: string
  source: TaskRow['source']
  method_id: string | null
  assignee_id: string | null
  notes: string
  reason: string
}
export interface PlanResult {
  code: string
  indicator_name: string
  state: 'new' | 'existing' | 'cancelled' | 'invalid'
  warnings: string[]
  error: string
  preview_token?: string
  category?: string
  method?: Omit<TaskMethod, 'indicator_id' | 'active'> | null
  assignee_name?: string
}
export interface WorkloadItem { indicator_id: string; name: string; count: number }
export interface ListResult<T> { rows: T[]; total: number }

export function taskRequest<T>(path: string, method = 'GET', data?: object, signal?: AbortSignal) {
  return request<T>('/tasks' + path, { method, body: data ? JSON.stringify(data) : undefined,
    signal: signal ?? AbortSignal.timeout(method === 'POST' ? 60000 : 12000) })
}

export function bottleLabel(bottle: Pick<TaskRow, 'code' | 'bottle_no'>) {
  return `${bottle.code} · 第${bottle.bottle_no}瓶`
}

export function methodLabel(method: Pick<TaskMethod, 'name' | 'standard_no' | 'version'>) {
  return `${method.standard_no} · ${method.version} · ${method.name}`
}

export function matchingMethods(methods: TaskMethod[], indicator: string, category: string) {
  return methods.filter(method => method.active && method.indicator_id === indicator &&
    (!category || !method.sample_categories.length || method.sample_categories.includes(category)))
}

export function methodNeedsReview(method: TaskMethod | undefined, category: string) {
  return !!method && (!category || !method.sample_categories.length || !method.scope)
}
