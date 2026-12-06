<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { useRoute, useRouter } from 'vue-router'
import { message, request } from '../api'
import { readListHistory, writeListHistory } from '../listHistory'
import type { Project } from '../projects'
import { recordLabel, type ReferenceRecord } from '../reference'
import { checklistStates, emptySample, getSampleOptions, samplePayload, sampleRequest, toLocalTime,
  type SampleOptions, type SampleRow } from '../samples'
import SampleFields from './SampleFields.vue'

const props = defineProps<{ projectId?: string; archived?: boolean }>()
const emit = defineEmits<{ changed: [] }>()
const route = useRoute()
const router = useRouter()
const emptyFilters = () => ({ search: '', project_id: '', series_id: '', business_year: '', category: '*',
  site_id: '', site_search: '', sampled_from: '', sampled_to: '', received_from: '', received_to: '',
  receipt_id: '', review: '', checklist: '', physical: props.archived ? 'all' : 'active', unlinked: false })
const queryValue = (key: string) => typeof route.query[key] === 'string' ? route.query[key] : ''
const defaults = { filters: { ...emptyFilters(), site_id: queryValue('site_id'), receipt_id: queryValue('receipt_id'), project_id: queryValue('project_id') },
  page: 1, grouped: false, more: false }
const previous = props.projectId ? defaults : readListHistory('samples', defaults)
const filters = ref(previous.filters)
const records = ref<SampleRow[]>([])
const projects = ref<Project[]>([])
const series = ref<ReferenceRecord[]>([])
const options = ref<SampleOptions>()
const loading = ref(false)
const error = ref('')
const retry = ref(0)
const page = ref(previous.page)
const pageSize = 30
const total = ref(0)
const grouped = ref(previous.grouped)
const more = ref(previous.more)
const expanded = ref<{ key: string; rows: SampleRow[]; total: number; page: number }>()
const choicesForReview = ref<string[]>([])
const activeRow = ref<SampleRow>()
const detailOpen = ref(false)
const mode = ref<'view' | 'edit' | 'cancel'>('view')
const draft = ref(emptySample())
const reason = ref('')
const confirmDuplicates = ref(false)
const saving = ref(false)
const editError = ref('')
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
watch(() => route.query.receipt_id, () => { filters.value.receipt_id = queryValue('receipt_id') })
watch(() => route.query.project_id, () => { if (!props.projectId) filters.value.project_id = queryValue('project_id') })
watch(() => route.query.sample_id, async (_, _old, onCleanup) => {
  const id = queryValue('sample_id')
  if (props.projectId || route.path !== '/samples' || !/^[\da-f-]{36}$/i.test(id)) return
  const controller = new AbortController()
  onCleanup(() => controller.abort())
  activeRow.value = undefined
  editError.value = ''
  mode.value = 'view'
  detailOpen.value = true
  try {
    activeRow.value = await request<SampleRow>('/samples/' + id, { signal: controller.signal })
  } catch (cause) {
    if (!controller.signal.aborted) editError.value = message(cause)
  }
}, { immediate: true })
watch(detailOpen, value => {
  if (!value && !props.projectId && route.path === '/samples' && route.query.sample_id) {
    const { sample_id: _, ...query } = route.query
    void router.replace({ query })
  }
})
watch([filters, grouped], () => { page.value = 1; expanded.value = undefined; choicesForReview.value = [] }, { deep: true })
watch([filters, grouped, more, page], () => {
  if (!props.projectId && route.path === '/samples') writeListHistory('samples', { filters: { ...filters.value },
    grouped: grouped.value, more: more.value, page: page.value })
}, { deep: true })
watch(() => props.archived, value => { if (value) filters.value.physical = 'all' })
watch([filters, grouped, () => props.projectId, page, retry], async (_value, _old, onCleanup) => {
  const controller = new AbortController()
  onCleanup(() => controller.abort())
  loading.value = true
  error.value = ''
  const params = filterParams()
  params.set('offset', String((page.value - 1) * pageSize))
  params.set('limit', String(pageSize))
  params.set('grouped', String(grouped.value))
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

function filterParams() {
  const params = new URLSearchParams()
  for (const [key, value] of Object.entries(filters.value)) {
    if (value || (key === 'category' && value === '')) params.set(key, String(value))
  }
  if (filters.value.category === '*') params.delete('category')
  if (props.projectId) params.set('project_id', props.projectId)
  return params
}

async function expand(key: string, groupPage = 1) {
  if (groupPage === 1 && expanded.value?.key === key) { expanded.value = undefined; return }
  try {
    const params = filterParams()
    params.set('group_key', key)
    params.set('offset', String((groupPage - 1) * 20))
    params.set('limit', '20')
    expanded.value = { key, ...(await request<{ rows: SampleRow[]; total: number }>('/samples?' + params)), page: groupPage }
  } catch (cause) { error.value = message(cause) }
}

async function reviewSelected() {
  if (!props.projectId || !choicesForReview.value.length || saving.value) return
  try {
    await ElMessageBox.confirm(`确认已人工检查所选 ${choicesForReview.value.length} 瓶的样品资料？`, '批量核对资料', {
      confirmButtonText: '确认已核对', cancelButtonText: '返回',
    })
  } catch { return }
  saving.value = true
  try {
    const result = await sampleRequest<{ reviewed: number }>('/projects/' + props.projectId + '/review', 'POST',
      { sample_ids: choicesForReview.value })
    ElMessage.success(`已记录 ${result.reviewed} 瓶的人工核对`)
    choicesForReview.value = []
    refresh()
  } catch (cause) { error.value = message(cause) }
  finally { saving.value = false }
}

function refresh() {
  retry.value++
  emit('changed')
}

async function show(row: SampleRow) {
  activeRow.value = row
  detailOpen.value = true
  mode.value = 'view'
  editError.value = ''
  try {
    const details = await request<SampleRow>('/samples/' + row.id)
    if (detailOpen.value && activeRow.value?.id === row.id && mode.value === 'view') activeRow.value = details
  } catch (cause) { editError.value = message(cause) }
}

function edit() {
  const current = activeRow.value
  if (!current || saving.value || mode.value !== 'view') return
  draft.value = {
    ...emptySample(), original_code: current.original_code, category: current.category,
    site_id: current.site_id, auto_match: false, blind: current.blind,
    sampled_on: current.sampled_on, received_at: toLocalTime(current.received_at),
    bottle_id: current.bottle_id, indicator_ids: current.indicator_snapshot.map((item) => item.id),
    reviewed: false, notes: current.notes,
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
    await operation(row)
    activeRow.value = { ...row, ...await request<SampleRow>('/samples/' + row.id) }
    mode.value = 'view'
    ElMessage.success('已保存')
    refresh()
  } catch (cause) {
    editError.value = message(cause)
  } finally {
    saving.value = false
  }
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
  mode.value = 'view'
  editError.value = ''
}

function reset() {
  filters.value = emptyFilters()
  if (props.projectId && route.query.receipt_id) void router.replace({ query: { tab: 'samples' } })
  if (!props.projectId && Object.keys(route.query).length) void router.replace({ path: '/samples' })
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
  <section class="sample-catalog" aria-label="样品总库">
    <div class="sample-heading">
      <div>
        <h2 v-if="projectId">项目样品</h2><h1 v-else>样品总库</h1>
        <p v-if="siteFilter">点位历史 · {{ siteFilter.display_code }} · {{ siteFilter.name }}</p>
      </div>
      <div class="reference-actions">
        <el-button v-if="siteFilter" @click="returnToAll">全部点位</el-button>
        <el-button text :aria-expanded="more" @click="more = !more">更多筛选</el-button>
        <el-button text @click="reset">重置筛选</el-button>
        <el-button text @click="grouped = !grouped">{{ grouped ? '按物理瓶查看' : '按编号分组' }}</el-button>
        <el-button v-if="projectId && !archived && !grouped" :disabled="!choicesForReview.length || saving" @click="reviewSelected">核对所选 {{ choicesForReview.length }} 瓶</el-button>
      </div>
    </div>
    <div class="workflow-filters">
      <label>瓶身编号<input v-model="filters.search" class="entry-input" maxlength="160" placeholder="搜索瓶身编号" /></label>
      <label>点位代码或名称<input v-model="filters.site_search" class="entry-input" maxlength="160" /></label>
      <label v-if="!projectId">所属项目<select v-model="filters.project_id" class="entry-input">
        <option value="">全部项目</option>
        <option v-for="item in projects" :key="item.id" :value="item.id">{{ item.name }}{{ item.business_year ? ' · ' + item.business_year : '' }}</option>
      </select></label>
      <label>资料核对<select v-model="filters.review" class="entry-input"><option value="">不限</option><option value="pending">待核对</option><option value="reviewed">已核对</option></select></label>
    </div>
    <div v-if="more" class="workflow-filters">
      <label v-if="!projectId">项目分类<select v-model="filters.series_id" class="entry-input"><option value="">全部分类</option><option v-for="item in series" :key="item.id" :value="item.id">{{ recordLabel(item) }}</option></select></label>
      <label v-if="!projectId">业务年度<input v-model="filters.business_year" class="entry-input" type="number" min="1900" max="9999" /></label>
      <label>水样类别<select v-model="filters.category" class="entry-input"><option value="*">全部水样类别</option><option value="">待确认</option><option v-for="item in options?.categories" :key="item">{{ item }}</option></select></label>
      <label>点位<select v-model="filters.site_id" class="entry-input"><option value="">全部点位</option><option v-for="item in options?.sites" :key="item.id" :value="item.id">{{ item.display_code }} · {{ item.name }}</option></select></label>
      <label>接收起日<input v-model="filters.received_from" type="date" class="entry-input" /></label>
      <label>接收止日<input v-model="filters.received_to" type="date" class="entry-input" /></label>
      <label>采样起日<input v-model="filters.sampled_from" type="date" class="entry-input" /></label>
      <label>采样止日<input v-model="filters.sampled_to" type="date" class="entry-input" /></label>
      <label>交接清单<select v-model="filters.checklist" class="entry-input"><option value="">全部</option><option v-for="item in checklistStates" :key="item">{{ item }}</option></select></label>
      <label>实物状态<select v-model="filters.physical" class="entry-input"><option value="active">有效接收</option><option value="cancelled">已撤销</option><option value="all">包括历史</option></select></label>
      <label class="task-check"><input v-model="filters.unlinked" type="checkbox" /> 仅未关联点位</label>
    </div>
    <p v-if="error" class="reference-error" role="alert">{{ error }} <el-button text @click="retry++; loadOptions()">重试</el-button></p>
    <p v-else-if="loading" role="status">正在加载样品…</p>
    <p v-else-if="!records.length">未找到符合条件的样品。</p>
    <template v-else>
      <p class="sample-total">共 {{ total }} {{ grouped ? '组' : '个物理瓶' }}</p>
      <table class="reference-table sample-table" aria-label="样品列表">
        <thead><tr><th v-if="projectId && !archived && !grouped">选择</th><th>瓶身编号</th><th v-if="!projectId">项目</th><th>水样与点位</th><th>采样日期</th>
          <th>接收时间</th><th>状态</th><th>操作</th></tr></thead>
        <tbody><template v-for="row in records" :key="row.id"><tr>
          <td v-if="projectId && !archived && !grouped" data-label="选择"><input v-if="row.physical_status === '已接收' && row.review_status === '待核对'"
            v-model="choicesForReview" :value="row.id" type="checkbox" :aria-label="'选择 ' + row.normalized_code + ' 第' + row.bottle_no + '瓶'" /></td>
          <td data-label="瓶身编号"><div><button type="button" class="reference-detail-link"
            @click="row.group_key ? expand(row.group_key) : show(row)">{{ row.normalized_code }}</button>
            <small v-if="row.group_key"> · {{ row.group_count }} 瓶</small><small v-else> · 第{{ row.bottle_no }}瓶</small></div></td>
          <td v-if="!projectId" data-label="项目"><RouterLink class="text-link" :to="'/projects/' + row.project_id">{{ row.project_name }}</RouterLink></td>
          <td data-label="水样与点位">{{ row.category || '待确认' }} · {{ row.site_snapshot?.display_code || '未关联' }}</td>
          <td data-label="采样日期">{{ row.sampled_on || '未记录' }}</td>
          <td data-label="接收时间">{{ dateLabel(row.received_at) }}</td>
          <td data-label="状态"><div>{{ row.physical_status }} · 资料{{ row.review_status }}<small class="workflow-secondary">清单{{ row.checklist_status }}<span v-if="!row.group_key"> · {{ row.current_tasks.length }} 项任务</span></small></div></td>
          <td data-label="操作"><el-button text type="primary" @click="row.group_key ? expand(row.group_key) : show(row)">{{ row.group_key ? '查看物理瓶' : '详情' }}</el-button></td>
        </tr>
        <tr v-if="row.group_key && expanded?.key === row.group_key"><td :colspan="projectId ? 6 : 7" data-label="物理瓶">
          <ul class="workflow-list"><li v-for="member in expanded.rows" :key="member.id">
            <button type="button" class="reference-detail-link" @click="show(member)">第{{ member.bottle_no }}瓶 · {{ member.bottle_name || '未指定组合' }} · {{ member.current_tasks.length }} 项任务</button>
          </li></ul>
          <el-pagination v-if="expanded.total > 20" :current-page="expanded.page" :total="expanded.total" :page-size="20"
            layout="prev, pager, next" @update:current-page="expand(row.group_key!, $event)" />
        </td></tr></template></tbody>
      </table>
      <el-pagination v-if="total > pageSize" v-model:current-page="page" :page-size="pageSize" :total="total" layout="prev, pager, next" :pager-count="5" />
    </template>
    <el-dialog v-model="detailOpen" class="reference-dialog" title="样品详情" :close-on-click-modal="false"
      :close-on-press-escape="!saving" :show-close="!saving">
      <template v-if="activeRow">
        <dl v-if="mode === 'view'" class="reference-detail-fields">
          <dt>瓶身原编号</dt><dd>{{ activeRow.original_code }}</dd>
          <dt>规范编号</dt><dd>{{ activeRow.normalized_code }} · 第{{ activeRow.bottle_no }}瓶（系统记录序号）</dd>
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
          <dt>当前检测安排</dt><dd>{{ activeRow.current_tasks.map(task => task.name).join('、') || '尚未安排' }}
            <RouterLink class="text-link" :to="{ path: '/tasks', query: { sample_id: activeRow.id } }">查看本瓶任务</RouterLink></dd>
          <dt>后续追加</dt><dd>{{ activeRow.additional_tasks.map(task => task.name).join('、') || '—' }}</dd>
          <dt>已取消任务</dt><dd>{{ activeRow.cancelled_tasks.map(task => task.name + (task.source === 'additional' ? '（追加）' : '')).join('、') || '—' }}</dd>
          <dt>本次接收备注</dt><dd>{{ activeRow.receipt_notes || '—' }}</dd>
          <dt>样品备注</dt><dd>{{ activeRow.notes || '—' }}</dd>
          <dt>实物</dt><dd>{{ activeRow.physical_status }}{{ activeRow.cancel_reason ? ' · ' + activeRow.cancel_reason : '' }}</dd>
          <dt>资料核对</dt><dd>{{ activeRow.review_status }}<template v-if="activeRow.reviewed_at"> · {{ activeRow.reviewer_name }} · {{ dateLabel(activeRow.reviewed_at) }}</template></dd>
          <dt>交接清单</dt><dd>{{ activeRow.checklist_status }}
            <RouterLink class="text-link" :to="{ path: '/projects/' + activeRow.project_id, query: { tab: 'batches', receipt_id: activeRow.receipt_id } }">查看接收批次</RouterLink></dd>
          <template v-if="!projectId"><dt>所属项目</dt><dd><RouterLink class="text-link" :to="'/projects/' + activeRow.project_id">{{ activeRow.project_name }}</RouterLink></dd></template>
        </dl>
        <details v-if="mode === 'view' && activeRow.history?.length"><summary>历史变更</summary><ul class="workflow-list">
          <li v-for="(item, index) in activeRow.history" :key="index">{{ ({ receive: '收样', review: '人工核对', edit: '纠错', cancel: '撤销' } as Record<string, string>)[item.action] || item.action }}
            · {{ item.actor }} · {{ dateLabel(item.at) }}<span v-if="item.changes.reason?.to"> · {{ item.changes.reason.to }}</span></li>
        </ul></details>
        <div v-if="projectId && !archived && mode === 'view' && activeRow.status !== '已取消'" class="reference-actions">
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
