import { request } from './api'

export const projectStatuses = ['进行中', '分析中', '已完成', '已归档'] as const
export type ProjectStatus = typeof projectStatuses[number]

export const statusStyles: Record<ProjectStatus, string> = {
  进行中: 'active',
  分析中: 'analysis',
  已完成: 'complete',
  已归档: 'archived',
}

export interface ProjectInput {
  name: string
  description: string
  series_id?: string | null
  business_year?: number | null
  period_type?: string
  period_month?: number | null
  period_quarter?: number | null
  period_notes?: string
  business_type?: string
  client_name?: string
  sampling_organization?: string
  notified_on?: string | null
  expected_bottles?: number | null
  due_on?: string | null
}

export interface Project extends ProjectInput {
  id: string
  status: ProjectStatus
  created_at: string
  updated_at: string
  created_by: string
  updated_by: string
  series_name: string
  received_count?: number
  pending_count?: number
  task_count?: number
  my_task_count?: number
  checklist_counts?: Record<string, number>
  can_revoke?: boolean
  revoked_at?: string | null
  revoke_reason?: string
}

export const businessTypes = ['例行监测', '委托监测', '采测分离', '其他']
export const periodTypes = ['月度', '季度', '其他']
export const months = Array.from({ length: 12 }, (_, index) => index + 1)
export const quarters = [1, 2, 3, 4]

export function periodLabel(project: Project) {
  return [project.business_year && project.business_year + ' 年',
    project.period_month && project.period_month + ' 月',
    project.period_quarter && '第 ' + project.period_quarter + ' 季度', project.period_notes].filter(Boolean).join(' · ')
}

interface Overview {
  active_count: number
  recent: Project[]
}

const dateFormat = new Intl.DateTimeFormat('zh-CN', { dateStyle: 'medium' })
export function formatDate(value: string) {
  return dateFormat.format(new Date(value))
}

export function listProjects(search: string, status: ProjectStatus | 'all', signal: AbortSignal, filters: Record<string, string> = {}) {
  const params = new URLSearchParams()
  if (search.trim()) params.set('search', search.trim())
  if (status !== 'all') params.set('status', status)
  for (const [key, value] of Object.entries(filters)) if (value) params.set(key, value)
  return request<Project[]>(`/projects?${params}`, { signal })
}

export function overview() {
  return request<Overview>('/projects/overview')
}

export function getProject(id: string, signal: AbortSignal) {
  return request<Project>(`/projects/${encodeURIComponent(id)}`, { signal })
}

export function createProject(data: ProjectInput) {
  return request<Project>('/projects', { method: 'POST', body: JSON.stringify(data) })
}

export function updateProject(id: string, data: ProjectInput) {
  return request<Project>(`/projects/${id}`, { method: 'PUT', body: JSON.stringify(data) })
}

export function updateStatus(id: string, status: ProjectStatus) {
  return request<Project>(`/projects/${id}/status`, { method: 'PATCH', body: JSON.stringify({ status }) })
}

export function copyProjectSettings(project: Project): ProjectInput {
  return { name: '', description: project.description, series_id: project.series_id, business_year: project.business_year,
    business_type: project.business_type, client_name: project.client_name, sampling_organization: project.sampling_organization }
}
