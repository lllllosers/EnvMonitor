import { reactive } from 'vue'

export const projectStatuses = ['进行中', '分析中', '已完成', '已归档'] as const
export type ProjectStatus = typeof projectStatuses[number]

export const statusStyles: Record<ProjectStatus, string> = {
  进行中: 'active',
  分析中: 'analysis',
  已完成: 'complete',
  已归档: 'archived',
}

interface Project {
  id: string
  name: string
  status: ProjectStatus
  createdOn: string
  description: string
  samples: number
  pendingTasks: number
  activeBatches: number
  pendingResults: number
}

const emptyCounts = { samples: 0, pendingTasks: 0, activeBatches: 0, pendingResults: 0 }

// Artificial examples for M0-B. M0-C replaces this module with API-backed data.
export const projects = reactive<Project[]>([
  {
    id: 'a8b87222-3965-45ee-a209-c0d5a8235011',
    name: '青岚河流域水质巡测',
    status: '进行中',
    createdOn: '2026-11-28',
    description: '演示河流断面水样从接收至检测任务安排的过程。',
    samples: 18, pendingTasks: 12, activeBatches: 2, pendingResults: 0,
  },
  {
    id: '4981993e-23ad-4bd9-a8a5-56699c703176',
    name: '栖云湖入湖口氨氮调查',
    status: '分析中',
    createdOn: '2026-11-25',
    description: '演示氨氮检测项目及待确认结果的工作状态。',
    samples: 12, pendingTasks: 0, activeBatches: 1, pendingResults: 6,
  },
  {
    id: '14641b72-cf4a-4d87-bd92-4c1b84a07aa8',
    name: '松汀园区排口水样检测',
    status: '进行中',
    createdOn: '2026-11-21',
    description: '演示园区排口水样的接收与检测任务管理。',
    samples: 10, pendingTasks: 6, activeBatches: 0, pendingResults: 0,
  },
  {
    id: '810aaa89-9acd-4436-9f58-137552300db0',
    name: '石涧溪秋季地表水监测',
    status: '已完成',
    createdOn: '2026-11-14',
    description: '演示已完成项目的详情。',
    ...emptyCounts, samples: 24,
  },
  {
    id: 'a3598722-6eaf-4fad-a63f-8b07834490fc',
    name: '西岭湿地例行监测',
    status: '已归档',
    createdOn: '2026-10-30',
    description: '演示已归档项目的详情。',
    ...emptyCounts, samples: 16,
  },
])

export function createProject(name: string, description: string): Project {
  const date = new Date()
  const createdOn = new Intl.DateTimeFormat('sv-SE').format(date)
  const project: Project = {
    id: crypto.randomUUID(),
    name,
    description,
    status: '进行中',
    createdOn,
    ...emptyCounts,
  }
  projects.unshift(project)
  return project
}
