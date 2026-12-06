import { request } from './api'
import type { ReferenceRecord, WaterOptions } from './reference'

export interface SampleDraft {
  original_code: string
  category: string
  site_id: string | null
  auto_match: boolean
  blind: boolean
  sampled_on: string | null
  received_at: string | null
  bottle_id: string | null
  indicator_ids: string[]
  reviewed: boolean
  notes: string
}

export interface SamplePreview {
  category?: string
  actual_category?: string
  actual_site_name?: string
  actual_site_code?: string
  bottle_name?: string
  indicator_names?: string[]
  review_ready?: boolean
  review_key?: string
  preview_token?: string
  year_month?: string
  marker?: string
  suffix?: string
  status?: string
  duplicates: string[]
  error: string
}

export interface SampleRow {
  id: string
  project_id: string
  project_name: string
  receipt_id: string
  original_code: string
  normalized_code: string
  bottle_no: number
  category: string
  site_id: string | null
  site_snapshot: ReferenceRecord | null
  recognition: SamplePreview
  blind: boolean
  sampled_on: string | null
  received_at: string
  received_at_override: string | null
  receiver_name: string
  receiver_id: string
  recorded_by: string
  recorder_name: string
  sender: string
  checklist_status: string
  receipt_notes: string
  bottle_id: string | null
  bottle_name: string
  indicator_snapshot: { id: string; name: string }[]
  status: string
  cancel_reason: string
  notes: string
  physical_status: string
  review_status: string
  reviewed_at?: string | null
  reviewer_name?: string
  project_revoked?: boolean
  group_key?: string
  group_count?: number
  current_tasks: SampleTaskLink[]
  additional_tasks: SampleTaskLink[]
  cancelled_tasks: SampleTaskLink[]
  history?: { action: string; at: string; actor: string; changes: Record<string, { from: unknown; to: unknown }> }[]
}

export interface SampleTaskLink { id: string; name: string; source: string }

export interface SampleOptions {
  sites: ReferenceRecord[]
  bottles: ReferenceRecord[]
  indicators: ReferenceRecord[]
  favoriteIds: string[]
  categories: string[]
}

export const checklistStates = ['未收到', '待核对', '已核对']
export const sampleStates = ['已接收', '待核对', '已取消']
export const samplePasteHeader = ['瓶身编号', '瓶数', '水样类别', '点位代码', '采样日期', '单独接收时间', '分瓶组合', '拟检指标', '备注'].join('\t')
export const normalizeBottle = (code: string) => code.replace(/[a-z]/g, letter => letter.toUpperCase())

export function emptySample(): SampleDraft {
  return {
    original_code: '', category: '', site_id: null, auto_match: true, blind: false,
    sampled_on: null, received_at: null, bottle_id: null, indicator_ids: [], reviewed: false, notes: '',
  }
}

export async function getSampleOptions(): Promise<SampleOptions> {
  const [sites, bottles, indicators, profile, water] = await Promise.all([
    request<ReferenceRecord[]>('/reference/sites'), request<ReferenceRecord[]>('/reference/bottles'),
    request<ReferenceRecord[]>('/reference/indicators'), request<{ favorite_indicator_ids: string[] }>('/auth/profile'),
    request<WaterOptions>('/reference/water-categories'),
  ])
  return { sites, bottles, indicators, favoriteIds: profile.favorite_indicator_ids, categories: Object.keys(water.codes) }
}

export function toLocalTime(iso: string) {
  const date = new Date(iso)
  date.setMinutes(date.getMinutes() - date.getTimezoneOffset())
  return date.toISOString().slice(0, 16)
}

export function samplePayload(row: SampleDraft) {
  return { ...row, sampled_on: row.sampled_on || null, received_at: row.received_at ? new Date(row.received_at).toISOString() : null }
}

export function sampleRequest<T>(path: string, method: string, data: unknown, signal?: AbortSignal) {
  return request<T>('/samples' + path, { method, body: JSON.stringify(data), signal: signal ?? AbortSignal.timeout(60000) })
}
