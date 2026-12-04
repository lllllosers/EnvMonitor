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
}

export interface Project extends ProjectInput {
  id: string
  status: ProjectStatus
  created_at: string
  updated_at: string
  created_by: string
  updated_by: string
}

interface Overview {
  active_count: number
  recent: Project[]
}

const dateFormat = new Intl.DateTimeFormat('zh-CN', { dateStyle: 'medium' })
export function formatDate(value: string) {
  return dateFormat.format(new Date(value))
}

export function listProjects(search: string, status: ProjectStatus | 'all', signal: AbortSignal) {
  const params = new URLSearchParams()
  if (search.trim()) params.set('search', search.trim())
  if (status !== 'all') params.set('status', status)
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
