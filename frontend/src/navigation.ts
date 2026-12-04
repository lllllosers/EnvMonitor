import {
  Collection, DataAnalysis, Document, FolderOpened, Grid,
  List, Operation, SetUp, Tickets,
} from '@element-plus/icons-vue'

export const futureModules = [
  { path: '/samples', title: '样品管理', icon: Collection, scope: '样品接收与原始编号管理' },
  { path: '/tasks', title: '检测任务', icon: List, scope: '样品、检测指标与实验方法的任务安排' },
  { path: '/experiments', title: '实验管理', icon: Operation, scope: '实验计划、组批与原始记录' },
  { path: '/analysis', title: '数据分析', icon: DataAnalysis, scope: '实验数据计算与质量控制' },
  { path: '/reports', title: '成果报告', icon: Document, scope: '检测结果与成果导出' },
  { path: '/methods', title: '方法知识库', icon: Tickets, scope: '实验方法及版本资料' },
  { path: '/settings', title: '系统设置', icon: SetUp, scope: '本地使用配置' },
]

export const navigation = [
  { path: '/', title: '工作台', icon: Grid },
  { path: '/projects', title: '项目管理', icon: FolderOpened },
  ...futureModules,
]
