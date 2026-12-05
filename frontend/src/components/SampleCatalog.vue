<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { useRoute, useRouter } from 'vue-router'
import { message, request } from '../api'
import type { Project } from '../projects'
import { recordLabel, type ReferenceRecord } from '../reference'
import { checklistStates, emptySample, getSampleOptions, samplePayload, sampleRequest, sampleStates, toLocalTime,
  type SampleOptions, type SampleRow } from '../samples'
import ReceiptDialog from './ReceiptDialog.vue'
import SampleFields from './SampleFields.vue'

const props = defineProps<{ projectId?: string }>()
const emit = defineEmits<{ changed: [] }>()
const route = useRoute()
const router = useRouter()
const filters = ref({ search: '', project_id: '', series_id: '', business_year: '', category: '*',
  site_id: String(route.query.site_id ?? ''), sampled_on: '', received_on: '', status: '', unlinked: false })
const records = ref<SampleRow[]>([])
const projects = ref<Project[]>([])
const series = ref<ReferenceRecord[]>([])
const options = ref<SampleOptions>()
const loading = ref(false)
const error = ref('')
const retry = ref(0)
const page = ref(1)
const pageSize = 30
const total = ref(0)
const receiveOpen = ref(false)
const activeRow = ref<SampleRow>()
const detailOpen = ref(false)
const mode = ref<'view' | 'edit' | 'cancel'>('view')
const draft = ref(emptySample())
const reason = ref('')
const check = ref('')
const confirmDuplicates = ref(false)
const saving = ref(false)
const editError = ref('')
const projectRoute = computed(() => props.projectId ?? filters.value.project_id)
const siteFilter = computed(() => options.value?.sites.find((item) => item.id === filters.value.site_id))

async function loadOptions() {
  try {
    const [data, choices, groups] = await Promise.all([
      getSampleOptions(), props.projectId ? Promise.resolve([]) : request<Project[]>('/projects'),
      props.projectId ? Promise.resolve([]) : request<ReferenceRecord[]>('/reference/series'),
    ])
    options.value = data
    projects.value = choices
    series.value = groups
  } catch (cause) {
    error.value = message(cause)
  }
}

void loadOptions()
watch(() => route.query.site_id, (value) => { if (!props.projectId) filters.value.site_id = String(value ?? '') })
watch(filters, () => { page.value = 1 }, { deep: true })
watch([filters, () => props.projectId, page, retry], async (_value, _old, onCleanup) => {
  const controller = new AbortController()
  onCleanup(() => controller.abort())
  loading.value = true
  error.value = ''
  const params = new URLSearchParams({ offset: String((page.value - 1) * pageSize), limit: String(pageSize) })
  for (const [key, value] of Object.entries(filters.value)) {
    if (value || (key === 'category' && value === '')) params.set(key, String(value))
  }
  if (filters.value.category === '*') params.delete('category')
  if (props.projectId) params.set('project_id', props.projectId)
  try {
    const result = await request<{ rows: SampleRow[]; total: number }>('/samples?' + params, { signal: controller.signal })
    if (!controller.signal.aborted) {
      records.value = result.rows
      total.value = result.total
      if (!records.value.length && page.value > 1) page.value = Math.max(1, Math.ceil(total.value / pageSize))
    }
  } catch (cause) {
    if (!controller.signal.aborted) error.value = message(cause)
  } finally {
    if (!controller.signal.aborted) loading.value = false
  }
}, { deep: true, immediate: true })

function refresh() {
  retry.value++
  emit('changed')
}

function show(row: SampleRow) {
  activeRow.value = row
  detailOpen.value = true
  mode.value = 'view'
  editError.value = ''
  check.value = row.checklist_status
}

function edit() {
  const current = activeRow.value
  if (!current || saving.value || mode.value !== 'view') return
  draft.value = {
    ...emptySample(), original_code: current.original_code, category: current.category,
    site_id: current.site_id, auto_match: false, blind: current.blind,
    sampled_on: current.sampled_on, received_at: toLocalTime(current.received_at),
    bottle_id: current.bottle_id, indicator_ids: current.indicator_snapshot.map((item) => item.id),
    reviewed: current.status === '已接收', notes: current.notes,
  }
  reason.value = ''
  confirmDuplicates.value = false
  editError.value = ''
  mode.value = 'edit'
}

function beginCancellation() {
  if (saving.value || mode.value !== 'view') return
  mode.value = 'cancel'
  reason.value = ''
  editError.value = ''
}

async function persist(operation: (row: SampleRow) => Promise<SampleRow>) {
  if (!activeRow.value || saving.value) return
  const row = activeRow.value
  saving.value = true
  editError.value = ''
  try {
    activeRow.value = await operation(row)
    check.value = activeRow.value.checklist_status
    mode.value = 'view'
    ElMessage.success('已保存')
    refresh()
  } catch (cause) {
    editError.value = message(cause)
  } finally {
    saving.value = false
  }
}

function saveChecklist() {
  if (mode.value !== 'view' || !activeRow.value || check.value === activeRow.value.checklist_status) return
  const checklistStatus = check.value
  return persist(async (row) => {
    await sampleRequest('/receipts/' + row.receipt_id + '/checklist', 'PATCH', { checklist_status: checklistStatus })
    return { ...row, checklist_status: checklistStatus }
  })
}

function saveCorrection() {
  if (mode.value !== 'edit' || !reason.value.trim()) return
  return persist((row) => {
    const payload = samplePayload(draft.value)
    if (draft.value.received_at === toLocalTime(row.received_at)) payload.received_at = row.received_at_override
    return sampleRequest<SampleRow>('/' + row.id, 'PUT', {
      ...payload, reason: reason.value, confirm_duplicates: confirmDuplicates.value,
    })
  })
}

function confirmCancellation() {
  if (mode.value !== 'cancel' || !reason.value.trim()) return
  const cancellationReason = reason.value
  return persist(async (row) => {
    await sampleRequest('/' + row.id + '/cancel', 'PATCH', { reason: cancellationReason })
    return { ...row, status: '已取消', cancel_reason: cancellationReason.trim() }
  })
}

function returnToDetails() {
  if (saving.value || !activeRow.value) return
  check.value = activeRow.value.checklist_status
  mode.value = 'view'
  editError.value = ''
}

function returnToAll() {
  filters.value.site_id = ''
  if (route.query.site_id) void router.replace({ path: '/samples', query: {} })
}

function dateLabel(value: string) {
  return new Date(value).toLocaleString('zh-CN', { timeZone: 'Asia/Shanghai', dateStyle: 'short', timeStyle: 'short' })
}
</script>

<template>
  <section class="sample-catalog" aria-label="样品管理">
    <div class="sample-heading">
      <div>
        <h2 v-if="projectId">项目样品</h2><h1 v-else>样品管理</h1>
        <p v-if="siteFilter">点位历史 · {{ siteFilter.display_code }} · {{ siteFilter.name }}</p>
      </div>
      <div class="reference-actions">
        <el-button v-if="siteFilter" @click="returnToAll">全部点位</el-button>
        <el-button type="primary" :disabled="!projectRoute || !options" @click="receiveOpen = true">接收样品</el-button>
      </div>
    </div>
    <div class="sample-filters">
      <label>原始编号<input v-model="filters.search" class="entry-input" maxlength="160" placeholder="搜索瓶身编号" /></label>
      <label v-if="!projectId">所属项目<select v-model="filters.project_id" class="entry-input">
        <option value="">全部项目</option>
        <option v-for="item in projects" :key="item.id" :value="item.id">{{ item.name }}{{ item.business_year ? ' · ' + item.business_year : '' }}</option>
      </select></label>
      <label v-if="!projectId">监测系列<select v-model="filters.series_id" class="entry-input"><option value="">全部系列</option><option v-for="item in series" :key="item.id" :value="item.id">{{ recordLabel(item) }}</option></select></label>
      <label v-if="!projectId">业务年度<input v-model="filters.business_year" class="entry-input" type="number" min="1900" max="9999" /></label>
      <label>水样类别<select v-model="filters.category" class="entry-input"><option value="*">全部水样类别</option><option value="">待确认</option><option v-for="item in options?.categories" :key="item">{{ item }}</option></select></label>
      <label>点位<select v-model="filters.site_id" class="entry-input"><option value="">全部点位</option><option v-for="item in options?.sites" :key="item.id" :value="item.id">{{ item.display_code }} · {{ item.name }}</option></select></label>
      <label>接收日期<input v-model="filters.received_on" type="date" class="entry-input" /></label>
      <label>采样日期<input v-model="filters.sampled_on" type="date" class="entry-input" /></label>
      <label>样品状态<select v-model="filters.status" class="entry-input"><option value="">全部状态</option><option v-for="item in sampleStates" :key="item">{{ item }}</option></select></label>
      <label class="reference-correction"><input v-model="filters.unlinked" type="checkbox" /> 仅未关联点位</label>
    </div>
    <p v-if="error" class="reference-error" role="alert">{{ error }} <el-button text @click="retry++; loadOptions()">重试</el-button></p>
    <p v-else-if="loading" role="status">正在加载样品…</p>
    <p v-else-if="!records.length">未找到符合条件的样品。</p>
    <template v-else>
      <p class="sample-total">共 {{ total }} 个物理瓶</p>
      <table class="reference-table sample-table" aria-label="样品列表">
        <thead><tr><th>原始编号</th><th v-if="!projectId">项目</th><th>水样与点位</th><th>采样日期</th>
          <th>接收时间</th><th>样品状态</th><th>操作</th></tr></thead>
        <tbody><tr v-for="row in records" :key="row.id">
          <td data-label="原始编号"><button type="button" class="reference-detail-link" @click="show(row)">{{ row.original_code }}</button></td>
          <td v-if="!projectId" data-label="项目"><RouterLink class="text-link" :to="'/projects/' + row.project_id">{{ row.project_name }}</RouterLink></td>
          <td data-label="水样与点位">{{ row.category || '待确认' }} · {{ row.site_snapshot?.display_code || '未关联' }}</td>
          <td data-label="采样日期">{{ row.sampled_on || '未记录' }}</td>
          <td data-label="接收时间">{{ dateLabel(row.received_at) }}</td>
          <td data-label="样品状态"><span class="reference-state" :class="{ 'reference-state-active': row.status === '已接收' }">{{ row.status }}</span></td>
          <td data-label="操作"><el-button text type="primary" @click="show(row)">详情</el-button></td>
        </tr></tbody>
      </table>
      <el-pagination v-if="total > pageSize" v-model:current-page="page" :page-size="pageSize" :total="total" layout="prev, pager, next" :pager-count="5" />
    </template>
    <ReceiptDialog v-if="options && projectRoute" v-model="receiveOpen" :project-id="projectRoute" :options="options" @saved="refresh" />
    <el-dialog v-model="detailOpen" class="reference-dialog" title="样品详情" :close-on-click-modal="false"
      :close-on-press-escape="!saving" :show-close="!saving">
      <template v-if="activeRow">
        <dl v-if="mode === 'view'" class="reference-detail-fields">
          <dt>瓶身原编号</dt><dd>{{ activeRow.original_code }}</dd>
          <dt>水样类别</dt><dd>{{ activeRow.category || '待确认' }}</dd>
          <dt>接收时点位</dt><dd>{{ activeRow.site_snapshot ? activeRow.site_snapshot.display_code + ' · ' + activeRow.site_snapshot.name : '未关联' }}</dd>
          <dt>原编号识别</dt><dd>{{ [activeRow.recognition.year_month, activeRow.recognition.marker, activeRow.recognition.suffix, activeRow.recognition.status].filter(Boolean).join(' · ') }}</dd>
          <dt>采样日期</dt><dd>{{ activeRow.sampled_on || '未记录' }}</dd>
          <dt>接收时间</dt><dd>{{ dateLabel(activeRow.received_at) }}</dd>
          <dt>接收人员</dt><dd>{{ activeRow.receiver_name }}</dd>
          <dt>录入账号</dt><dd>{{ activeRow.recorder_name }}</dd>
          <dt>送样信息</dt><dd>{{ activeRow.sender || '—' }}</dd>
          <dt>分瓶组合</dt><dd>{{ activeRow.bottle_name || '—' }}</dd>
          <dt>接收拟检指标</dt><dd>{{ activeRow.indicator_snapshot.map(item => item.name).join('、') || '—' }}</dd>
          <dt>检测安排</dt><dd><RouterLink class="text-link" :to="{ path: '/tasks', query: { sample_id: activeRow.id } }">查看本瓶检测任务</RouterLink></dd>
          <dt>本次接收备注</dt><dd>{{ activeRow.receipt_notes || '—' }}</dd>
          <dt>样品备注</dt><dd>{{ activeRow.notes || '—' }}</dd>
          <dt>样品状态</dt><dd>{{ activeRow.status }}{{ activeRow.cancel_reason ? ' · ' + activeRow.cancel_reason : '' }}</dd>
          <dt>交接清单</dt><dd class="reference-actions">
            <select v-model="check" :disabled="saving" class="entry-input" aria-label="交接清单状态"><option v-for="item in checklistStates" :key="item">{{ item }}</option></select>
            <el-button :disabled="saving || check === activeRow.checklist_status" @click="saveChecklist">保存清单状态</el-button>
          </dd>
        </dl>
        <div v-if="mode === 'view' && activeRow.status !== '已取消'" class="reference-actions">
          <el-button :disabled="saving || !options" @click="edit">纠正样品</el-button>
          <el-button type="danger" :disabled="saving" plain @click="beginCancellation">取消误登记</el-button>
        </div>
        <SampleFields v-if="mode === 'edit' && options" v-model="draft" :options="options" :disabled="saving" />
        <fieldset v-if="mode !== 'view'" class="sample-fields" :disabled="saving">
          <label class="reference-full-field">{{ mode === 'edit' ? '纠错原因' : '取消原因' }}<textarea v-model="reason" class="entry-input" rows="2" maxlength="500" /></label>
          <label v-if="mode === 'edit' && draft.original_code !== activeRow.original_code" class="reference-correction"><input v-model="confirmDuplicates" type="checkbox" /> 已确认同编号确属不同瓶</label>
        </fieldset>
        <div v-if="mode !== 'view'" class="reference-actions">
          <el-button :disabled="saving" @click="returnToDetails">返回详情</el-button>
          <el-button v-if="mode === 'edit'" type="primary" :disabled="!reason.trim()" :loading="saving" @click="saveCorrection">保存纠错</el-button>
          <el-button v-else-if="mode === 'cancel'" type="danger" :disabled="!reason.trim()" :loading="saving" @click="confirmCancellation">确认取消样品</el-button>
        </div>
      </template>
      <p v-if="editError" class="reference-error" role="alert">{{ editError }}</p>
    </el-dialog>
  </section>
</template>
