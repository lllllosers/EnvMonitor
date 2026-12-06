<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useRoute } from 'vue-router'
import { message } from '../api'
import { readListHistory, writeListHistory } from '../listHistory'
import { bottleLabel, taskCategories, taskRequest, taskStates, type ListResult, type TaskOptions, type TaskRow, type TaskSummary } from '../tasks'
import TaskActionsDialog from './TaskActionsDialog.vue'
import TaskPlanDialog from './TaskPlanDialog.vue'

const props = defineProps<{ projectId?: string; archived?: boolean }>()
const emit = defineEmits<{ changed: [] }>()
const route = useRoute()
const options = ref<TaskOptions>()
const summary = ref<TaskSummary>()
const data = ref<ListResult<TaskRow>>({ rows: [], total: 0 })
const queryValue = (key: string) => typeof route.query[key] === 'string' ? route.query[key] as string : ''
const defaultFilters = {
  view: props.projectId || queryValue('sample_id') ? 'all' : 'mine', indicator_id: queryValue('indicator_id'), method_id: '',
  project_id: props.projectId ?? '', series_id: '', category: '', assignee_id: '', business_year: '',
  code: '', status: props.archived ? '已取消' : queryValue('status'), sample_id: queryValue('sample_id'),
}
const previous = props.projectId ? { filters: defaultFilters, page: 1 } : readListHistory('tasks', { filters: defaultFilters, page: 1 })
const filters = ref(previous.filters)
const page = ref(previous.page)
const refreshKey = ref(0)
const selected = ref<Record<string, TaskRow>>({})
const actionRows = ref<TaskRow[]>([])
const batchAction = ref(false)
const planOpen = ref(false)
const actionOpen = ref(false)
const loading = ref(false)
const confirming = ref(false)
const error = ref('')
const optionsError = ref('')
const summaryError = ref('')
const countSelected = computed(() => Object.keys(selected.value).length)
const allOnPage = computed(() => data.value.rows.filter(item => item.can_edit && !item.cancelled))
const methodFilter = computed(() => options.value?.methods.filter(item => !filters.value.indicator_id ||
  filters.value.indicator_id === item.indicator_id))
const scope = computed(() => summary.value?.scope)

watch(() => route.query.indicator_id, () => { if (!props.projectId) filters.value.indicator_id = queryValue('indicator_id') })
watch(() => route.query.status, () => { if (!props.projectId) filters.value.status = queryValue('status') })
watch(() => route.query.sample_id, () => {
  if (!props.projectId) {
    filters.value.sample_id = queryValue('sample_id')
    filters.value.view = filters.value.sample_id ? 'all' : 'mine'
  }
})
watch(() => filters.value.indicator_id, () => { filters.value.method_id = '' })
watch(filters, () => { page.value = 1; selected.value = {} }, { deep: true })
watch([filters, page], () => {
  if (!props.projectId && route.path === '/tasks') writeListHistory('tasks', { filters: { ...filters.value }, page: page.value })
}, { deep: true })
watch([filters, page, refreshKey], async (_, _old, onCleanup) => {
  const controller = new AbortController()
  onCleanup(() => controller.abort())
  const query = new URLSearchParams({ page: String(page.value) })
  for (const [key, value] of Object.entries(filters.value)) {
    if (value !== '' && (key !== 'business_year' || Number(value) >= 1900 && Number(value) <= 9999)) query.set(key, value)
  }
  loading.value = true
  error.value = ''
  try {
    data.value = await taskRequest<ListResult<TaskRow>>('?' + query, 'GET', undefined, controller.signal)
  } catch (cause) {
    if (!controller.signal.aborted) error.value = message(cause)
  } finally {
    if (!controller.signal.aborted) loading.value = false
  }
}, { deep: true, immediate: true })

watch(refreshKey, loadSummary)
onMounted(() => { void loadOptions(); void loadSummary() })

async function loadOptions() {
  optionsError.value = ''
  try { options.value = await taskRequest<TaskOptions>('/options') }
  catch (cause) { optionsError.value = message(cause) }
}

async function loadSummary() {
  if (!props.projectId) return
  summaryError.value = ''
  try { summary.value = await taskRequest<TaskSummary>('/projects/' + props.projectId + '/summary') }
  catch (cause) { summaryError.value = message(cause) }
}

async function confirmScope() {
  if (!props.projectId || confirming.value) return
  try {
    await ElMessageBox.confirm('确认本项目中由本人承担的物理瓶和指标已全部登记为个人任务。', '确认个人工作范围', {
      confirmButtonText: '确认本人范围', cancelButtonText: '返回核对',
    })
  } catch { return }
  confirming.value = true
  try {
    await taskRequest('/projects/' + props.projectId + '/scope', 'PUT')
    await loadSummary()
    ElMessage.success('已确认个人工作范围')
  } catch (cause) {
    summaryError.value = message(cause)
  } finally {
    confirming.value = false
  }
}

function tick(row: TaskRow, on: boolean) {
  if (!on) delete selected.value[row.id]
  else if (countSelected.value < 500) selected.value[row.id] = row
}

function show(rows: TaskRow[], batch = false) {
  actionRows.value = rows
  batchAction.value = batch
  actionOpen.value = true
}

function refresh() {
  selected.value = {}
  refreshKey.value++
  emit('changed')
}

function formatted(value: string) {
  return new Intl.DateTimeFormat('zh-CN', { dateStyle: 'short', timeStyle: 'short' }).format(new Date(value))
}
</script>

<template>
  <section class="task-catalog" :class="{ 'panel task-global': !projectId }" aria-label="检测任务">
    <header class="task-row-heading">
      <h2 v-if="projectId">项目检测任务</h2><h1 v-else>检测任务</h1>
      <el-button v-if="projectId && !archived" type="primary" :disabled="!options" @click="planOpen = true">安排检测任务</el-button>
    </header>
    <template v-if="summary">
      <dl class="task-metrics">
        <div><dt>已接收物理瓶</dt><dd>{{ summary.received }}</dd></div>
        <div><dt>已建立检测任务</dt><dd>{{ summary.tasks }}</dd></div>
        <div><dt>检测指标种类</dt><dd>{{ summary.indicator_kinds }}</dd></div>
        <div><dt>待安排拟检项</dt><dd>{{ summary.pending_planned }}</dd></div>
        <div><dt>我的任务</dt><dd>{{ summary.mine }}</dd></div>
        <div><dt>待分配</dt><dd>{{ summary.states['待分配'] }}</dd></div>
        <div><dt>待确定方法</dt><dd>{{ summary.states['待确定方法'] }}</dd></div>
        <div><dt>待核对</dt><dd>{{ summary.states['待核对'] }}</dd></div>
        <div><dt>待实验</dt><dd>{{ summary.states['待实验'] }}</dd></div>
        <div><dt>已取消任务</dt><dd>{{ summary.states['已取消'] }}</dd></div>
      </dl>
      <div class="task-scope">
        <div><strong>个人工作范围</strong>
          <p v-if="scope?.confirmed_at">
            {{ scope.needs_review ? '工作范围有变化，请重新核对' : '本人已确认登记完整' }} · 上次确认 {{ formatted(scope.confirmed_at) }}
          </p>
          <p v-else>尚未确认个人工作范围是否完整</p>
          <small>项目整体检测范围由项目安排另行维护。</small>
        </div>
        <el-button v-if="!archived" :loading="confirming" @click="confirmScope">{{ scope?.confirmed_at ? '重新确认个人范围' : '确认个人工作范围' }}</el-button>
      </div>
    </template>
    <p v-if="summaryError" class="reference-error" role="alert">{{ summaryError }} <el-button text @click="loadSummary">重试汇总</el-button></p>
    <p v-if="optionsError" class="reference-error" role="alert">{{ optionsError }} <el-button text @click="loadOptions">重试选项</el-button></p>
    <div v-if="filters.sample_id" class="reference-actions">
      <span>正在查看所选物理瓶的任务</span><RouterLink class="text-link" to="/tasks">返回全局任务</RouterLink>
    </div>
    <div class="task-fields">
      <label>任务范围<select v-model="filters.view" aria-label="任务范围" class="entry-input">
        <option value="mine">我的检测任务</option><option value="all">全部任务</option><option value="unassigned">待分配任务</option>
      </select></label>
      <label>检测指标<select v-model="filters.indicator_id" aria-label="检测指标" class="entry-input">
        <option value="">全部指标</option><option v-for="item in options?.indicators" :key="item.id" :value="item.id">{{ item.name }}</option>
      </select></label>
      <label>方法及版本<select v-model="filters.method_id" class="entry-input">
        <option value="">全部方法</option><option v-for="item in methodFilter" :key="item.id" :value="item.id">{{ item.standard_no }} · {{ item.version }} · {{ item.name }}</option>
      </select></label>
      <label v-if="!projectId">所属项目<select v-model="filters.project_id" class="entry-input">
        <option value="">全部项目</option><option v-for="item in options?.projects" :key="item.id" :value="item.id">{{ item.name }}</option>
      </select></label>
      <label v-if="!projectId">项目分类<select v-model="filters.series_id" class="entry-input">
        <option value="">全部分类</option><option v-for="item in options?.series" :key="item.id" :value="item.id">{{ item.name }}</option>
      </select></label>
      <label v-if="!projectId">业务年度<input v-model="filters.business_year" class="entry-input" type="number" min="1900" max="9999" /></label>
      <label>负责人<select v-model="filters.assignee_id" class="entry-input">
        <option value="">全部负责人</option><option v-for="item in options?.users" :key="item.id" :value="item.id">{{ item.name }}</option>
      </select></label>
      <label>水样类别<select v-model="filters.category" class="entry-input">
        <option value="">全部水样类别</option><option value="unknown">类别待确认</option>
        <option v-for="item in taskCategories" :key="item">{{ item }}</option>
      </select></label>
      <label>样品原编号<input v-model="filters.code" class="entry-input" maxlength="160" /></label>
      <label>任务状态<select v-model="filters.status" class="entry-input">
        <option value="">全部状态</option><option value="open">未取消</option>
        <option v-for="item in taskStates" :key="item">{{ item }}</option>
      </select></label>
    </div>
    <p v-if="error" class="reference-error" role="alert">{{ error }} <el-button text @click="refresh">重试</el-button></p>
    <p v-else-if="loading" role="status">正在加载检测任务…</p>
    <template v-else>
      <div class="reference-actions task-list-toolbar">
        <span>共 {{ data.total }} 项 · 已选 {{ countSelected }} 项</span>
        <el-button v-if="allOnPage.length" text @click="allOnPage.forEach(item => tick(item, true))">选择本页可调整项</el-button>
        <el-button v-if="countSelected" text @click="selected = {}">清除选择</el-button>
        <el-button :disabled="!countSelected || !options" @click="show(Object.values(selected), true)">批量调整</el-button>
      </div>
      <p v-if="!data.rows.length">没有符合条件的检测任务。</p>
      <table v-else class="reference-table sample-table task-table" aria-label="检测任务列表">
        <thead><tr><th>选择</th><th>物理瓶</th><th v-if="!projectId">项目</th><th>检测指标</th><th>方法版本</th><th>负责人</th><th>任务状态</th><th>操作</th></tr></thead>
        <tbody><tr v-for="item in data.rows" :key="item.id">
          <td data-label="选择"><input v-if="item.can_edit && !item.cancelled" type="checkbox" :checked="!!selected[item.id]"
            :aria-label="'选择 ' + item.code + ' ' + item.indicator_name" @change="tick(item, ($event.target as HTMLInputElement).checked)" /><span v-else>—</span></td>
          <td data-label="物理瓶"><div><RouterLink class="text-link" :to="{ path: '/samples', query: { sample_id: item.sample_id, project_id: item.project_id } }">{{ bottleLabel(item) }}</RouterLink><small>{{ item.category || '类别待确认' }} · {{ item.sample_status }}{{ item.blind ? ' · 盲样' : '' }} · {{ item.bottle_name || '未指定组合' }}</small></div></td>
          <td v-if="!projectId" data-label="项目"><RouterLink class="text-link" :to="'/projects/' + item.project_id">{{ item.project_name }}</RouterLink></td>
          <td data-label="检测指标">{{ item.indicator_name }}</td>
          <td data-label="方法版本"><RouterLink v-if="item.method_id && item.method_snapshot" class="text-link"
            :to="'/reference/methods/' + item.method_id">{{ item.method_snapshot.standard_no }} · {{ item.method_snapshot.version }}</RouterLink><span v-else>暂未确定</span></td>
          <td data-label="负责人">{{ item.assignee_name || '暂未分配' }}</td>
          <td data-label="任务状态"><div class="task-state-list"><span v-for="state in item.states" :key="state" class="reference-state"
            :class="{ 'reference-state-active': state === '待实验' }">{{ state }}</span></div></td>
          <td data-label="操作"><el-button text type="primary" :disabled="!options" @click="show([item])">详情</el-button></td>
        </tr></tbody>
      </table>
      <el-pagination v-if="data.total > 30" v-model:current-page="page" :page-size="30" :total="data.total" layout="prev, pager, next" />
    </template>
    <TaskPlanDialog v-if="projectId && options" v-model="planOpen" :options="options" :project-id="projectId" @saved="refresh" />
    <TaskActionsDialog v-if="options" v-model="actionOpen" :options="options" :rows="actionRows" :batch="batchAction" @saved="refresh" />
  </section>
</template>
