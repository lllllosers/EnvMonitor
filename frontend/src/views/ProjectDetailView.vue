<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { Back, Collection, Document, EditPen, List, Operation, Tickets } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import { useRoute, useRouter } from 'vue-router'
import { message, request } from '../api'
import ProjectFormDialog from '../components/ProjectFormDialog.vue'
import SampleCatalog from '../components/SampleCatalog.vue'
import TaskCatalog from '../components/TaskCatalog.vue'
import ReceiptBatches from '../components/ReceiptBatches.vue'
import { formatDate, getProject, periodLabel, projectStatuses, statusStyles, updateProject, updateStatus } from '../projects'
import type { Project, ProjectInput, ProjectStatus } from '../projects'

const route = useRoute()
const router = useRouter()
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
type Impact = { samples: number; cancelled_samples: number; tasks: number; cancelled_tasks: number; receipts: number; scopes: number; allowed: boolean }
const impact = ref<Impact>()
const revokeOpen = ref(false)
const revokeReason = ref('')
const revokeConfirmed = ref(false)
const revokeError = ref('')
const revoking = ref(false)
let countsRequest = 0
const tabs = [
  { title: '样品', icon: Collection, description: '' },
  { title: '接收批次', icon: Collection, description: '' },
  { title: '检测任务', icon: List, description: '' },
  { title: '实验记录', icon: Operation, description: '实验记录将在实验业务阶段开放。' },
  { title: '检测结果', icon: Tickets, description: '检测结果将在实验业务阶段开放。' },
  { title: '项目资料', icon: Document, description: '项目资料管理待开发。' },
]
const tabQueries = { 样品: 'samples', 接收批次: 'batches', 检测任务: 'tasks', 实验记录: 'experiments', 检测结果: 'results', 项目资料: 'files' }
const activeTab = computed({
  get: () => tabs.find(tab => tabQueries[tab.title as keyof typeof tabQueries] === route.query.tab)?.title ?? tabs[0].title,
  set: (title: string) => {
    if (title === activeTab.value) return
    void router.replace({ query: { tab: tabQueries[title as keyof typeof tabQueries] } })
  },
})

function backToProjects(event: MouseEvent) {
  const previous = window.history.state?.back
  if (typeof previous === 'string' && /^\/projects(?:\?|$)/.test(previous) && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey) {
    event.preventDefault()
    router.back()
  }
}

watch([() => route.params.id, retry], async ([id], _old, onCleanup) => {
  const controller = new AbortController()
  onCleanup(() => controller.abort())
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

async function refreshCounts() {
  const id = project.value?.id
  if (!id) return
  const requestId = ++countsRequest
  try {
    const result = await getProject(id, AbortSignal.timeout(12000))
    if (project.value?.id === id && requestId === countsRequest) {
      project.value.received_count = result.received_count
      project.value.pending_count = result.pending_count
      project.value.checklist_counts = result.checklist_counts
      project.value.task_count = result.task_count
      project.value.my_task_count = result.my_task_count
    }
  } catch (cause) {
    if (project.value?.id === id) ElMessage.error(message(cause))
  }
}

async function previewRevoke() {
  if (!project.value) return
  impact.value = undefined
  revokeReason.value = revokeError.value = ''
  revokeConfirmed.value = false
  revokeOpen.value = true
  try { impact.value = await request<Impact>('/projects/' + project.value.id + '/revoke') }
  catch (cause) { revokeError.value = message(cause) }
}

async function revoke() {
  if (!project.value || !revokeReason.value.trim() || !revokeConfirmed.value || !impact.value?.allowed) return
  revoking.value = true
  try {
    const changed = await request<Project>('/projects/' + project.value.id + '/revoke', {
      method: 'POST', body: JSON.stringify({ reason: revokeReason.value, confirmed: true }),
    })
    project.value = { ...project.value, ...changed, can_revoke: false }
    revokeOpen.value = false
    ElMessage.success('项目已撤销，历史资料仍可查询')
  } catch (cause) { revokeError.value = message(cause) }
  finally { revoking.value = false }
}

async function saveProject(data: ProjectInput) {
  if (!project.value || saving.value || changingStatus.value) return
  const id = project.value.id
  saving.value = true
  formError.value = ''
  try {
    const result = await updateProject(id, data)
    if (project.value?.id === id) project.value = { ...project.value, ...result }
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
      project.value = { ...project.value, ...result }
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
  <RouterLink v-slot="{ href, navigate }" :to="{ path: '/projects', query: { focus: project?.series_id ?? undefined } }" custom>
    <a class="back-link text-link" :href="href" @click="backToProjects($event); !$event.defaultPrevented && navigate($event)">
      <el-icon :size="15"><Back /></el-icon>返回项目列表
    </a>
  </RouterLink>
  <template v-if="project">
    <div class="page-heading detail-heading">
      <div>
        <div class="detail-title">
          <h1>{{ project.name }}</h1>
          <span class="status-pill" :class="statusStyles[project.status]">{{ project.revoked_at ? '已撤销' : project.status }}</span>
        </div>
        <p>{{ [project.series_name || '未分类', periodLabel(project) || '年度或周期待确认', project.business_type].filter(Boolean).join(' · ') }}</p>
      </div>
      <div class="reference-actions">
        <RouterLink v-if="!project.revoked_at" class="primary-link" :to="'/projects/' + project.id + '/receive'">接收样品</RouterLink>
        <el-button v-if="!project.revoked_at" :icon="EditPen" :disabled="changingStatus" @click="openEditor">编辑项目</el-button>
        <RouterLink class="text-link" :to="{ path: '/projects', query: { copy: project.id } }">复制项目设置</RouterLink>
      </div>
    </div>
    <section class="panel workflow-panel">
      <dl class="task-metrics">
        <div><dt>预计瓶数</dt><dd>{{ project.expected_bottles ?? '未登记' }}</dd></div>
        <div><dt>实际接收</dt><dd>{{ project.received_count ?? 0 }} 瓶</dd></div>
        <div><dt>资料待核对</dt><dd>{{ project.pending_count ?? 0 }} 瓶</dd></div>
        <div><dt>交接清单待处理</dt><dd>{{ (project.checklist_counts?.['未收到'] ?? 0) + (project.checklist_counts?.['待核对'] ?? 0) }} 批</dd></div>
        <div><dt>检测任务</dt><dd>{{ project.task_count ?? 0 }} 项</dd></div>
        <div><dt>本人任务</dt><dd>{{ project.my_task_count ?? 0 }} 项</dd></div>
      </dl>
      <p v-if="project.revoked_at">撤销原因：{{ project.revoke_reason }}</p>
      <p v-if="project.notified_on || project.due_on">{{ [project.notified_on && '任务通知 ' + project.notified_on, project.due_on && '预计完成 ' + project.due_on].filter(Boolean).join(' · ') }}</p>
      <details><summary>其他项目信息</summary>
        <p>建立于 {{ formatDate(project.created_at) }}</p>
        <p v-if="project.description">{{ project.description }}</p>
        <p v-if="project.client_name || project.sampling_organization">{{ [project.client_name, project.sampling_organization].filter(Boolean).join(' · ') }}</p>
      </details>
    </section>
    <section class="panel detail-panel" aria-label="项目工作区">
      <div v-if="!project.revoked_at" class="detail-controls">
        <el-select v-model="status" aria-label="项目状态" class="status-filter" :disabled="saving || changingStatus">
          <el-option v-for="item in projectStatuses" :key="item" :label="item" :value="item" />
        </el-select>
        <el-button
          :disabled="status === project.status || saving" :loading="changingStatus"
          @click="saveStatus"
        >保存状态</el-button>
        <el-button v-if="project.can_revoke" text type="danger" @click="previewRevoke">撤销项目</el-button>
        <p v-if="statusError" class="feedback-error" role="alert">{{ statusError }}</p>
      </div>
      <el-tabs v-model="activeTab">
        <el-tab-pane v-for="tab in tabs" :key="tab.title" :label="tab.title" :name="tab.title">
          <SampleCatalog v-if="tab.title === '样品'" :key="project.id" :project-id="project.id" :archived="!!project.revoked_at" @changed="refreshCounts" />
          <template v-else-if="tab.title === '接收批次'">
            <ReceiptBatches v-if="activeTab === '接收批次'" :project-id="project.id" :archived="!!project.revoked_at" @changed="refreshCounts" />
          </template>
          <template v-else-if="tab.title === '检测任务'">
            <TaskCatalog v-if="activeTab === '检测任务'" :key="project.id" :project-id="project.id" :archived="!!project.revoked_at" @changed="refreshCounts" />
          </template>
          <div v-else class="empty-state">
            <span class="empty-icon"><el-icon :size="28"><component :is="tab.icon" /></el-icon></span>
            <h2>{{ tab.title }}</h2>
            <p>{{ tab.description }}</p>
          </div>
        </el-tab-pane>
      </el-tabs>
    </section>
    <ProjectFormDialog v-model="dialog" editing :initial="project" :saving="saving" :error="formError" @submit="saveProject" />
    <el-dialog v-model="revokeOpen" title="撤销项目" class="reference-dialog" :close-on-click-modal="false">
      <template v-if="impact">
        <p>{{ impact.receipts }} 批接收 · {{ impact.samples }} 瓶（已撤销 {{ impact.cancelled_samples }}）·
          {{ impact.tasks }} 项任务（已取消 {{ impact.cancelled_tasks }}）· {{ impact.scopes }} 份个人范围记录</p>
        <p v-if="!impact.allowed">请先在项目中取消待撤销的任务，再处理有效样品。</p>
        <template v-else>
          <label>原因<textarea v-model="revokeReason" class="entry-input" rows="3" maxlength="500" /></label>
          <label class="task-check"><input v-model="revokeConfirmed" type="checkbox" /> 确认撤销项目并保留历史</label>
        </template>
      </template>
      <p v-if="revokeError" class="reference-error" role="alert">{{ revokeError }}</p>
      <template #footer><el-button type="danger" :loading="revoking" :disabled="!impact?.allowed || !revokeConfirmed || !revokeReason.trim()" @click="revoke">确认撤销项目</el-button></template>
    </el-dialog>
  </template>
  <p v-else-if="loading" class="panel panel-feedback" role="status">正在加载项目…</p>
  <div v-else class="panel empty-state">
    <p class="feedback-error" role="alert">{{ error }}</p>
    <el-button @click="retry++">重新加载</el-button>
  </div>
</template>
