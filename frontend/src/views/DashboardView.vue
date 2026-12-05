<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { Collection, Finished, FolderOpened, Operation, Plus } from '@element-plus/icons-vue'
import ProjectTable from '../components/ProjectTable.vue'
import { message } from '../api'
import { overview } from '../projects'
import type { Project } from '../projects'
import { taskRequest, type WorkloadItem } from '../tasks'

const recent = ref<Project[]>([])
const active = ref<number | null>(null)
const loading = ref(true)
const error = ref('')
const workload = ref<WorkloadItem[]>()
const workloadError = ref('')
const taskCount = computed(() => workload.value?.reduce((sum, item) => sum + item.count, 0))
const pending = [
  { label: '实验中批次', icon: Operation, color: 'lilac' },
  { label: '待确认结果', icon: Finished, color: 'amber' },
]

async function load() {
  loading.value = true
  error.value = ''
  try {
    const data = await overview()
    recent.value = data.recent
    active.value = data.active_count
  } catch (exception) {
    error.value = message(exception)
  } finally {
    loading.value = false
  }
}

async function loadWorkload() {
  workloadError.value = ''
  try { workload.value = await taskRequest<WorkloadItem[]>('/workload') }
  catch (cause) { workloadError.value = message(cause) }
}

onMounted(() => { void load(); void loadWorkload() })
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
      <div class="metric">
        <span class="metric-icon teal"><el-icon :size="21"><FolderOpened /></el-icon></span>
        <div><div class="metric-label">进行中项目</div><strong>{{ active ?? '—' }}</strong></div>
      </div>
      <RouterLink class="metric task-metric-link" :to="{ path: '/tasks', query: { status: 'open' } }">
        <span class="metric-icon blue"><el-icon :size="21"><Collection /></el-icon></span>
        <div><div class="metric-label">我的检测任务</div><strong>{{ taskCount ?? '—' }}</strong></div>
      </RouterLink>
      <div v-for="item in pending" :key="item.label" class="metric">
        <span class="metric-icon" :class="item.color">
          <el-icon :size="21"><component :is="item.icon" /></el-icon>
        </span>
        <div><div class="metric-label">{{ item.label }}</div><span class="metric-pending">待接入</span></div>
      </div>
    </section>

    <section class="panel" aria-labelledby="task-workload-heading">
      <div class="panel-heading">
        <h2 id="task-workload-heading">我的检测任务</h2>
        <RouterLink class="text-link" :to="{ path: '/tasks', query: { status: 'open' } }">查看我的任务</RouterLink>
      </div>
      <p v-if="workloadError" class="panel-feedback reference-error" role="alert">{{ workloadError }}
        <el-button text @click="loadWorkload">重试</el-button>
      </p>
      <p v-else-if="!workload" class="panel-feedback" role="status">正在加载任务汇总…</p>
      <p v-else-if="!workload.length" class="panel-feedback">暂无分配给本人的检测任务。</p>
      <ul v-else class="task-workload">
        <li v-for="item in workload" :key="item.indicator_id">
          <RouterLink :to="{ path: '/tasks', query: { indicator_id: item.indicator_id, status: 'open' } }">
            {{ item.name }} <strong>{{ item.count }} 项</strong>
          </RouterLink>
        </li>
      </ul>
    </section>

    <section class="panel" aria-labelledby="recent-heading">
      <div class="panel-heading">
        <h2 id="recent-heading">近期项目</h2>
        <RouterLink class="text-link" to="/projects">查看全部项目</RouterLink>
      </div>
      <p v-if="loading" class="panel-feedback" role="status">正在加载项目…</p>
      <div v-else-if="error" class="panel-feedback">
        <p class="feedback-error" role="alert">{{ error }}</p>
        <el-button @click="load">重新加载</el-button>
      </div>
      <ProjectTable v-else :rows="recent" empty-text="暂无项目" />
    </section>
  </div>
</template>
