<script setup lang="ts">
import { newRequestId } from '../browser'
import { computed, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { onBeforeRouteLeave, onBeforeRouteUpdate } from 'vue-router'
import { account, ApiError, message } from '../api'
import {
  bottleLabel, matchingMethods, methodLabel, methodNeedsReview, taskRequest,
  type ListResult, type PlanEntry, type PlanResult, type TaskOptions, type TaskSample,
} from '../tasks'

const props = defineProps<{ projectId: string; options: TaskOptions }>()
const emit = defineEmits<{ saved: [] }>()
const open = defineModel<boolean>({ required: true })
const step = ref(1)
const code = ref('')
const bottleFilter = ref('')
const page = ref(1)
const source = ref<ListResult<TaskSample>>({ rows: [], total: 0 })
const selected = ref<Record<string, TaskSample>>({})
const additions = ref<string[]>([])
const planned = ref(true)
const favoritesOnly = ref(false)
const additionalReason = ref('')
const entries = ref<PlanEntry[]>([])
const planPage = ref(1)
const result = ref<PlanResult[]>([])
const batchIndicator = ref('')
const batchMethod = ref('')
const batchAssignee = ref('')
const error = ref('')
const busy = ref(false)
const loadingSamples = ref(false)
const requestId = ref('')
const frozen = ref<{ entries: PlanEntry[]; request_id: string; preview_tokens: string[] }>()
const sampleGroups = computed(() => {
  const groups = new Map<string, TaskSample[]>()
  for (const row of source.value.rows) {
    const key = JSON.stringify([row.code, row.receipt_id, row.bottle_id, row.sampled_on, row.received_at,
      row.category, row.blind, row.sample_site_id, row.sample_notes, row.planned.map(item => item.id)])
    const group = groups.get(key)
    if (group) group.push(row)
    else groups.set(key, [row])
  }
  return [...groups.entries()]
})
const pageEntries = computed(() => entries.value.slice((planPage.value - 1) * 30, planPage.value * 30))
const pageResults = computed(() => result.value.slice((planPage.value - 1) * 30, planPage.value * 30))

const endpoint = computed(() => '/projects/' + props.projectId)
const samples = computed(() => Object.values(selected.value))
const indicators = computed(() => props.options.indicators.filter(item => item.active &&
  (!favoritesOnly.value || item.favorite)))
const assignees = computed(() => props.options.users.filter(user =>
  account.value?.role === 'admin' || user.id === props.options.current_user_id))
const batchIndicators = computed(() => props.options.indicators.filter(item =>
  entries.value.some(row => row.indicator_id === item.id && !existing(row))))
const batchMethods = computed(() => props.options.methods.filter(method => method.active &&
  method.indicator_id === batchIndicator.value && entries.value.every(row =>
    row.indicator_id !== method.indicator_id || existing(row) ||
    matchingMethods([method], row.indicator_id, selected.value[row.sample_id]?.category ?? '').length > 0)))
const newTotal = computed(() => result.value.filter(row => row.state === 'new').length)

async function confirmDiscard() {
  if (!open.value) return true
  if (busy.value || frozen.value) return false
  if (!samples.value.length && !additions.value.length) return true
  try {
    await ElMessageBox.confirm('离开后未提交的任务安排将丢失。', '离开任务安排',
      { confirmButtonText: '离开', cancelButtonText: '继续安排' })
    return true
  } catch { return false }
}

onBeforeRouteLeave(confirmDiscard)
onBeforeRouteUpdate(confirmDiscard)
async function closePlan(done: () => void) { if (await confirmDiscard()) done() }

watch(open, visible => {
  if (!visible) return
  step.value = 1
  frozen.value = undefined
  requestId.value = newRequestId()
  code.value = additionalReason.value = batchAssignee.value = batchMethod.value = batchIndicator.value = ''
  bottleFilter.value = ''
  page.value = 1
  selected.value = {}
  additions.value = []
  entries.value = []
  result.value = []
  planned.value = true
  favoritesOnly.value = false
  error.value = ''
})
watch([code, bottleFilter], () => { page.value = 1 })
function candidateQuery(extra: Record<string, string>) {
  const params = new URLSearchParams({ code: code.value, ...extra })
  if (bottleFilter.value) params.set('bottle_id', bottleFilter.value)
  return endpoint.value + '/candidates?' + params
}
watch([open, page, code, bottleFilter], async ([visible], _, onCleanup) => {
  if (!visible) return
  const controller = new AbortController()
  onCleanup(() => controller.abort())
  loadingSamples.value = true
  try {
    const response = await taskRequest<ListResult<TaskSample>>(candidateQuery({ page: String(page.value) }), 'GET', undefined, controller.signal)
    if (!controller.signal.aborted) source.value = response
  } catch (cause) {
    if (!controller.signal.aborted) error.value = message(cause)
  } finally {
    if (!controller.signal.aborted) loadingSamples.value = false
  }
})
watch(entries, () => { result.value = []; planPage.value = Math.min(planPage.value, Math.max(1, Math.ceil(entries.value.length / 30))) }, { deep: true })
watch(batchIndicator, () => { batchMethod.value = '' })

function toggle(sample: TaskSample, checked: boolean) {
  if (checked) selected.value[sample.id] = sample
  else delete selected.value[sample.id]
}
async function selectMatching() {
  busy.value = true
  error.value = ''
  try {
    const response = await taskRequest<ListResult<TaskSample>>(candidateQuery({ all_matching: 'true' }))
    if (new Set([...Object.keys(selected.value), ...response.rows.map(row => row.id)]).size > 1000) {
      throw new ApiError(422, '一次最多选择 1000 瓶，请先清除部分选择。')
    }
    response.rows.forEach(row => { selected.value[row.id] = row })
  } catch (cause) { error.value = message(cause) }
  finally { busy.value = false }
}

function indicatorName(id: string) {
  return props.options.indicators.find(item => item.id === id)?.name ?? '未知指标'
}

function existing(row: PlanEntry) {
  return selected.value[row.sample_id]?.tasks.find(task => task.indicator_id === row.indicator_id)
}

function pendingNames(sample: TaskSample) {
  return sample.planned.filter(item => !sample.tasks.some(task => task.indicator_id === item.id)).map(item => item.name)
}

function prepare() {
  const retained = new Map(entries.value.map(row => [row.sample_id + row.indicator_id, row]))
  const visibleIds = new Set(indicators.value.map(item => item.id))
  const rows: PlanEntry[] = []
  for (const sample of samples.value) {
    const original = new Set(sample.planned.map(item => item.id))
    const ids = new Set(planned.value
      ? sample.planned.filter(item => !favoritesOnly.value || visibleIds.has(item.id)).map(item => item.id) : [])
    additions.value.forEach(id => ids.add(id))
    for (const id of ids) {
      const source = original.has(id) ? 'planned' : 'additional'
      rows.push(retained.get(sample.id + id) ?? {
        sample_id: sample.id, indicator_id: id, source, method_id: null, assignee_id: null, notes: '',
        reason: source === 'additional' ? additionalReason.value : '',
      })
    }
  }
  if (!rows.length || rows.length > 10000) {
    error.value = rows.length ? '单次最多安排 10000 项检测，请缩小选择范围。' : '所选物理瓶没有待安排指标，请明确选择检测指标。'
    return
  }
  error.value = ''
  entries.value = rows
  planPage.value = 1
  step.value = 2
}

function applyMethod() {
  for (const row of entries.value) {
    if (!existing(row) && row.indicator_id === batchIndicator.value) row.method_id = batchMethod.value || null
  }
}

function applyAssignee() {
  for (const row of entries.value) {
    if (!existing(row)) row.assignee_id = batchAssignee.value || null
  }
}

async function preview() {
  error.value = ''
  result.value = []
  busy.value = true
  try {
    result.value = await taskRequest<PlanResult[]>(endpoint.value + '/preview', 'POST', { entries: entries.value })
  } catch (cause) {
    error.value = message(cause)
  } finally {
    busy.value = false
  }
}

async function generate() {
  if (busy.value || (!frozen.value && (!newTotal.value || result.value.some(row => row.error)))) return
  error.value = ''
  busy.value = true
  try {
    const payload = frozen.value ?? { entries: entries.value.map(entry => ({ ...entry })), request_id: requestId.value,
      preview_tokens: result.value.map(item => item.preview_token ?? '') }
    frozen.value = payload
    const done = await taskRequest<{ created: number; skipped: number }>(endpoint.value + '/generate', 'POST', payload)
    ElMessage.success(`已新增 ${done.created} 项，跳过 ${done.skipped} 项已有任务`)
    frozen.value = undefined
    open.value = false
    emit('saved')
  } catch (cause) {
    error.value = message(cause)
    if (cause instanceof ApiError && cause.status >= 400 && cause.status < 500) {
      result.value = []
      frozen.value = undefined
    } else error.value += ' 请重试同一次任务提交。'
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <el-dialog v-model="open" title="安排检测任务" class="task-plan-dialog" :close-on-click-modal="false"
    :before-close="closePlan" :show-close="!busy && !frozen" :close-on-press-escape="!busy && !frozen">
    <fieldset class="task-fieldset" :disabled="busy || !!frozen">
      <template v-if="step === 1">
        <div class="task-fields">
          <label>筛选样品编号<input v-model="code" class="entry-input" maxlength="160" /></label>
          <label>分瓶组合<select v-model="bottleFilter" class="entry-input"><option value="">全部组合</option><option value="none">未指定</option>
            <option v-for="item in options.bottles" :key="item.id" :value="item.id">{{ item.name }}</option></select></label>
          <label class="task-check"><input v-model="planned" type="checkbox" /> 使用接收时拟检指标</label>
          <label class="task-check"><input v-model="favoritesOnly" type="checkbox" /> 仅查看我的常用指标</label>
        </div>
        <div class="reference-actions"><p role="status">跨页已选 {{ samples.length }} 瓶 · 符合筛选 {{ source.total }} 瓶</p>
          <el-button text :disabled="!source.total || loadingSamples" @click="selectMatching">选择全部符合筛选</el-button>
          <el-button v-if="samples.length" text @click="selected = {}">清除选择</el-button></div>
        <p v-if="loadingSamples">正在加载样品…</p>
        <p v-else-if="!source.rows.length">没有符合条件的样品。</p>
        <ul v-else class="task-plan-rows">
          <li v-for="[key, bottles] in sampleGroups" :key="key">
            <details :open="bottles.length === 1"><summary>{{ bottles[0]?.code }} · {{ bottles.length }} 瓶 · {{ bottles[0]?.bottle_name || '未指定组合' }}</summary>
              <div v-for="sample in bottles" :key="sample.id" class="task-plan-bottle">
                <label class="task-check"><input type="checkbox" :checked="!!selected[sample.id]" :aria-label="'选择 ' + bottleLabel(sample)"
                    @change="toggle(sample, ($event.target as HTMLInputElement).checked)" />
                  <strong>{{ bottleLabel(sample) }}</strong> · {{ sample.category || '类别待确认' }} · {{ sample.status }}<span v-if="sample.blind"> · 盲样</span>
                </label>
                <small>采样 {{ sample.sampled_on || '待确认' }} · 接收 {{ new Date(sample.received_at).toLocaleString('zh-CN') }} ·
                  接收拟检 {{ sample.planned.map(item => item.name).join('、') || '无' }} · 待安排 {{ pendingNames(sample).join('、') || '无' }} · 已建 {{ sample.tasks.length }} 项</small>
                <p v-if="sample.tasks.length"><small>当前 {{ sample.tasks.filter(item => !item.cancelled).map(item => item.name + (item.source === 'additional' ? '（追加）' : '')).join('、') || '无' }}
                  · 已取消 {{ sample.tasks.filter(item => item.cancelled).map(item => item.name).join('、') || '无' }}</small></p>
              </div>
            </details>
          </li>
        </ul>
        <el-pagination v-if="source.total > 40" v-model:current-page="page" :page-size="40" :total="source.total" layout="prev, pager, next" />
        <div class="task-fields task-plan-additions">
          <label>另选检测指标
            <el-select v-model="additions" aria-label="另选检测指标" multiple filterable>
              <el-option v-for="item in indicators" :key="item.id" :label="item.name" :value="item.id" />
            </el-select>
          </label>
          <label v-if="additions.length">补充或追加原因<input v-model="additionalReason" class="entry-input" maxlength="500" /></label>
        </div>
      </template>
      <template v-else>
        <p role="status">{{ samples.length }} 瓶 · {{ entries.length }} 个瓶与指标组合</p>
        <div class="task-fields">
          <label>批量方法对应指标<select v-model="batchIndicator" aria-label="批量方法对应指标" class="entry-input"><option value="">选择指标</option>
            <option v-for="item in batchIndicators" :key="item.id" :value="item.id">{{ item.name }}</option></select></label>
          <label>批量默认方法<select v-model="batchMethod" aria-label="批量默认方法" class="entry-input" :disabled="!batchIndicator">
            <option value="">暂未确定</option><option v-for="method in batchMethods" :key="method.id" :value="method.id">{{ methodLabel(method) }}</option>
          </select></label>
          <el-button :disabled="!batchIndicator" @click="applyMethod">应用同指标方法</el-button>
          <label>批量负责人<select v-model="batchAssignee" aria-label="批量负责人" class="entry-input">
            <option value="">暂未分配</option><option v-for="user in assignees" :key="user.id" :value="user.id">{{ user.id === options.current_user_id ? '分配给本人' : user.name }}</option>
          </select></label>
          <el-button @click="applyAssignee">应用负责人</el-button>
        </div>
        <ul class="task-plan-rows">
          <li v-for="(row, pageIndex) in pageEntries" :key="row.sample_id + row.indicator_id">
            <div class="task-row-heading"><strong>{{ bottleLabel(selected[row.sample_id]!) }} · {{ pageResults[pageIndex]?.indicator_name || indicatorName(row.indicator_id) }}</strong>
              <el-button text @click="entries.splice((planPage - 1) * 30 + pageIndex, 1)">移除此项</el-button>
            </div>
            <small>{{ selected[row.sample_id]?.bottle_name || '未指定组合' }} · {{ row.source === 'planned' ? '接收拟检' : '后续追加' }}</small>
            <p v-if="existing(row) || ['existing', 'cancelled'].includes(pageResults[pageIndex]?.state ?? '')">
              {{ existing(row)?.cancelled || pageResults[pageIndex]?.state === 'cancelled' ? '已有取消任务，须单独恢复' : '已有任务，保留原安排' }}
            </p>
            <template v-else>
              <div class="task-fields">
                <label>方法版本<select v-model="row.method_id" class="entry-input">
                  <option :value="null">暂未确定</option>
                  <option v-for="method in matchingMethods(options.methods, row.indicator_id, selected[row.sample_id]?.category ?? '')"
                    :key="method.id" :value="method.id">{{ methodLabel(method) }}</option>
                </select></label>
                <label>负责人<select v-model="row.assignee_id" class="entry-input">
                  <option :value="null">暂未分配</option><option v-for="user in assignees" :key="user.id" :value="user.id">{{ user.id === options.current_user_id ? '分配给本人' : user.name }}</option>
                </select></label>
                <label v-if="row.source === 'additional'">补充或追加原因<input v-model="row.reason" class="entry-input" maxlength="500" /></label>
              </div>
              <RouterLink v-if="row.method_id" class="text-link" :to="'/reference/methods/' + row.method_id" target="_blank" rel="noopener noreferrer">查看所选方法（新窗口）</RouterLink>
              <p v-if="methodNeedsReview(options.methods.find(item => item.id === row.method_id), selected[row.sample_id]?.category ?? '')">
                方法适用性待核对
              </p>
            </template>
            <template v-if="pageResults[pageIndex]?.state === 'new'">
              <p>{{ pageResults[pageIndex]?.category || '类别待确认' }} · {{ pageResults[pageIndex]?.assignee_name || '暂未分配' }}</p>
              <p v-if="pageResults[pageIndex]?.method">{{ methodLabel(pageResults[pageIndex]!.method!) }}
                <small>· {{ pageResults[pageIndex]!.method!.scope || '适用范围待核对' }}</small>
              </p>
            </template>
            <p v-if="pageResults[pageIndex]?.error" class="reference-error">{{ pageResults[pageIndex]?.error }}</p>
            <p v-else-if="pageResults[pageIndex]?.warnings.length">{{ pageResults[pageIndex]?.warnings.join(' · ') }}</p>
          </li>
        </ul>
        <el-pagination v-if="entries.length > 30" v-model:current-page="planPage" :page-size="30" :total="entries.length" layout="prev, pager, next" />
        <p v-if="result.length" role="status">
          将新增 {{ newTotal }} 项 · 已有 {{ result.filter(row => row.state === 'existing').length }} 项 ·
          已取消 {{ result.filter(row => row.state === 'cancelled').length }} 项 · 无法生成 {{ result.filter(row => row.error).length }} 项
        </p>
      </template>
    </fieldset>
    <p v-if="error" class="reference-error" role="alert">{{ error }}</p>
    <template #footer>
      <el-button v-if="step === 1" type="primary" :disabled="!samples.length" @click="prepare">核对任务清单</el-button>
      <div v-else class="reference-actions">
        <el-button :disabled="busy || !!frozen" @click="step = 1; result = []">返回选样</el-button>
        <el-button :loading="busy" :disabled="!entries.length || !!frozen" @click="preview">预览生成</el-button>
        <el-button type="primary" :disabled="busy || (!frozen && (!newTotal || result.some(row => row.error)))" @click="generate">{{ frozen ? '重试本次任务提交' : '确认生成 ' + newTotal + ' 项' }}</el-button>
      </div>
    </template>
  </el-dialog>
</template>
