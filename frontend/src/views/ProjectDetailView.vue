<script setup lang="ts">
import { ref, watch } from 'vue'
import { Back, Collection, Document, EditPen, List, Operation, Tickets } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import { useRoute } from 'vue-router'
import { message } from '../api'
import ProjectFormDialog from '../components/ProjectFormDialog.vue'
import { formatDate, getProject, projectStatuses, statusStyles, updateProject, updateStatus } from '../projects'
import type { Project, ProjectInput, ProjectStatus } from '../projects'

const route = useRoute()
const project = ref<Project>()
const status = ref<ProjectStatus>('进行中')
const loading = ref(true)
const error = ref('')
const retry = ref(0)
const dialog = ref(false)
const saving = ref(false)
const formError = ref('')
const changingStatus = ref(false)
const statusError = ref('')
const tabs = [
  { title: '样品', icon: Collection, description: '样品接收功能将在 M1 开放。' },
  { title: '检测任务', icon: List, description: '检测任务将在实验业务阶段开放。' },
  { title: '实验记录', icon: Operation, description: '实验记录将在实验业务阶段开放。' },
  { title: '检测结果', icon: Tickets, description: '检测结果将在实验业务阶段开放。' },
  { title: '项目资料', icon: Document, description: '项目资料管理待开发。' },
]
const activeTab = ref(tabs[0].title)

watch([() => route.params.id, retry], async ([id], _old, onCleanup) => {
  const controller = new AbortController()
  onCleanup(() => controller.abort())
  activeTab.value = tabs[0].title
  project.value = undefined
  loading.value = true
  error.value = ''
  statusError.value = ''
  try {
    const result = await getProject(String(id), controller.signal)
    if (!controller.signal.aborted) {
      project.value = result
      status.value = result.status
    }
  } catch (exception) {
    if (!controller.signal.aborted) error.value = message(exception)
  } finally {
    if (!controller.signal.aborted) loading.value = false
  }
}, { immediate: true })

function openEditor() {
  formError.value = ''
  dialog.value = true
}

async function saveProject(data: ProjectInput) {
  if (!project.value || saving.value || changingStatus.value) return
  const id = project.value.id
  saving.value = true
  formError.value = ''
  try {
    const result = await updateProject(id, data)
    if (project.value?.id === id) project.value = result
    dialog.value = false
    ElMessage.success('项目已更新')
  } catch (exception) {
    formError.value = message(exception)
  } finally {
    saving.value = false
  }
}

async function saveStatus() {
  if (!project.value || status.value === project.value.status || changingStatus.value || saving.value) return
  const id = project.value.id
  changingStatus.value = true
  statusError.value = ''
  try {
    const result = await updateStatus(id, status.value)
    if (project.value?.id === id) {
      project.value = result
      status.value = result.status
    }
    ElMessage.success('项目状态已更新')
  } catch (exception) {
    statusError.value = message(exception)
  } finally {
    changingStatus.value = false
  }
}
</script>

<template>
  <RouterLink class="back-link text-link" to="/projects">
    <el-icon :size="15"><Back /></el-icon>返回项目列表
  </RouterLink>
  <template v-if="project">
    <div class="page-heading detail-heading">
      <div>
        <div class="detail-title">
          <h1>{{ project.name }}</h1>
          <span class="status-pill" :class="statusStyles[project.status]">{{ project.status }}</span>
        </div>
        <p>{{ project.description || '暂无项目说明' }}</p>
        <p class="detail-date">建立于 {{ formatDate(project.created_at) }}</p>
      </div>
      <el-button :icon="EditPen" :disabled="changingStatus" @click="openEditor">编辑项目</el-button>
    </div>
    <section class="panel detail-panel" aria-label="项目工作区">
      <div class="detail-controls">
        <el-select v-model="status" aria-label="项目状态" class="status-filter" :disabled="saving || changingStatus">
          <el-option v-for="item in projectStatuses" :key="item" :label="item" :value="item" />
        </el-select>
        <el-button
          :disabled="status === project.status || saving" :loading="changingStatus"
          @click="saveStatus"
        >保存状态</el-button>
        <p v-if="statusError" class="feedback-error" role="alert">{{ statusError }}</p>
      </div>
      <el-tabs v-model="activeTab">
        <el-tab-pane v-for="tab in tabs" :key="tab.title" :label="tab.title" :name="tab.title">
          <div class="empty-state">
            <span class="empty-icon"><el-icon :size="28"><component :is="tab.icon" /></el-icon></span>
            <h2>{{ tab.title }}</h2>
            <p>{{ tab.description }}</p>
          </div>
        </el-tab-pane>
      </el-tabs>
    </section>
    <ProjectFormDialog v-model="dialog" :initial="project" :saving="saving" :error="formError" @submit="saveProject" />
  </template>
  <p v-else-if="loading" class="panel panel-feedback" role="status">正在加载项目…</p>
  <div v-else class="panel empty-state">
    <p class="feedback-error" role="alert">{{ error }}</p>
    <el-button @click="retry++">重新加载</el-button>
  </div>
</template>
