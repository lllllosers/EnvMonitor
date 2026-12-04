<script setup lang="ts">
import { computed } from 'vue'
import { Collection, Finished, FolderOpened, Operation, Plus } from '@element-plus/icons-vue'
import ProjectTable from '../components/ProjectTable.vue'
import { projects } from '../projects'

const recent = computed(() => projects.slice(0, 5))
const metrics = computed(() => [
  { label: '进行中项目', value: projects.filter((project) => project.status === '进行中').length, icon: FolderOpened, color: 'teal' },
  { label: '待测任务', value: projects.reduce((sum, project) => sum + project.pendingTasks, 0), icon: Collection, color: 'blue' },
  { label: '实验中批次', value: projects.reduce((sum, project) => sum + project.activeBatches, 0), icon: Operation, color: 'lilac' },
  { label: '待确认结果', value: projects.reduce((sum, project) => sum + project.pendingResults, 0), icon: Finished, color: 'amber' },
])
</script>

<template>
  <div class="dashboard">
    <div class="page-heading">
      <div>
        <h1>工作台</h1>
        <p>查看实验工作进度，继续处理手头的项目。</p>
      </div>
      <RouterLink class="primary-link" :to="{ path: '/projects', query: { create: '1' } }">
        <el-icon :size="17"><Plus /></el-icon>新建项目
      </RouterLink>
    </div>

    <section class="overview" aria-label="实验工作概览">
      <div v-for="item in metrics" :key="item.label" class="metric">
        <span class="metric-icon" :class="item.color">
          <el-icon :size="21"><component :is="item.icon" /></el-icon>
        </span>
        <div>
          <div class="metric-label">{{ item.label }}</div>
          <strong>{{ item.value }}</strong>
        </div>
      </div>
    </section>

    <section class="panel" aria-labelledby="recent-heading">
      <div class="panel-heading">
        <h2 id="recent-heading">近期项目</h2>
        <RouterLink class="text-link" to="/projects">查看全部项目</RouterLink>
      </div>
      <ProjectTable :rows="recent" empty-text="暂无项目" />
    </section>
    <p class="workspace-note"><span class="note-dot"></span>当前展示演示数据</p>
  </div>
</template>
