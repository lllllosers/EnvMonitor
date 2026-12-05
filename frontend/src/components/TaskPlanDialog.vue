<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { account, message } from '../api'
import {
  matchingMethods, methodLabel, methodNeedsReview, taskRequest,
  type ListResult, type PlanEntry, type PlanResult, type TaskOptions, type TaskSample,
} from '../tasks'

const props = defineProps<{ projectId: string; options: TaskOptions }>()
const emit = defineEmits<{ saved: [] }>()
const open = defineModel<boolean>({ required: true })
const step = ref(1)
const code = ref('')
const page = ref(1)
const source = ref<ListResult<TaskSample>>({ rows: [], total: 0 })
const selected = ref<Record<string, TaskSample>>({})
const additions = ref<string[]>([])
const planned = ref(true)
const favoritesOnly = ref(false)
const additionalReason = ref('')
const entries = ref<PlanEntry[]>([])
const result = ref<PlanResult[]>([])
const batchIndicator = ref('')
const batchMethod = ref('')
const batchAssignee = ref('')
const error = ref('')
const busy = ref(false)
const loadingSamples = ref(false)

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

watch(open, visible => {
  if (!visible) return
  step.value = 1
  code.value = additionalReason.value = batchAssignee.value = batchMethod.value = batchIndicator.value = ''
  page.value = 1
  selected.value = {}
  additions.value = []
  entries.value = []
  result.value = []
  planned.value = true
  favoritesOnly.value = false
  error.value = ''
})
watch(code, () => { page.value = 1 })
watch([open, page, code], async ([visible], _, onCleanup) => {
  if (!visible) return
  const controller = new AbortController()
  onCleanup(() => controller.abort())
  loadingSamples.value = true
  try {
    const query = new URLSearchParams({ code: code.value, page: String(page.value) })
    const response = await taskRequest<ListResult<TaskSample>>(endpoint.value + '/candidates?' + query, 'GET', undefined, controller.signal)
    if (!controller.signal.aborted) source.value = response
  } catch (cause) {
    if (!controller.signal.aborted) error.value = message(cause)
  } finally {
    if (!controller.signal.aborted) loadingSamples.value = false
  }
})
watch(entries, () => { result.value = [] }, { deep: true })
watch(batchIndicator, () => { batchMethod.value = '' })

function toggle(sample: TaskSample, checked: boolean) {
  if (checked) selected.value[sample.id] = sample
  else delete selected.value[sample.id]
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
  if (!rows.length || rows.length > 500) {
    error.value = rows.length ? '单次最多安排 500 项检测，请缩小选择范围。' : '所选物理瓶没有待安排指标，请明确选择检测指标。'
    return
  }
  error.value = ''
  entries.value = rows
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
  if (busy.value || !newTotal.value || result.value.some(row => row.error)) return
  error.value = ''
  busy.value = true
  try {
    const done = await taskRequest<{ created: number; skipped: number }>(endpoint.value + '/generate', 'POST', { entries: entries.value })
    ElMessage.success(`已新增 ${done.created} 项，跳过 ${done.skipped} 项已有任务`)
    open.value = false
    emit('saved')
  } catch (cause) {
    error.value = message(cause)
    result.value = []
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <el-dialog v-model="open" title="安排检测任务" class="task-plan-dialog" :close-on-click-modal="false"
    :show-close="!busy" :close-on-press-escape="!busy">
    <fieldset class="task-fieldset" :disabled="busy">
      <template v-if="step === 1">
        <div class="task-fields">
          <label>筛选样品编号<input v-model="code" class="entry-input" maxlength="160" /></label>
          <label class="task-check"><input v-model="planned" type="checkbox" /> 使用接收时拟检指标</label>
          <label class="task-check"><input v-model="favoritesOnly" type="checkbox" /> 仅查看我的常用指标</label>
        </div>
        <p role="status">已选 {{ samples.length }} 瓶</p>
        <p v-if="loadingSamples">正在加载样品…</p>
        <p v-else-if="!source.rows.length">没有符合条件的样品。</p>
        <ul v-else class="task-plan-rows">
          <li v-for="sample in source.rows" :key="sample.id">
            <label class="task-check"><input type="checkbox" :checked="!!selected[sample.id]"
              @change="toggle(sample, ($event.target as HTMLInputElement).checked)" />
              <strong>{{ sample.code }}</strong> · {{ sample.category || '类别待确认' }} · {{ sample.status }}<span v-if="sample.blind"> · 盲样</span>
            </label>
            <small>待安排拟检 {{ pendingNames(sample).join('、') || '无' }} · 已建 {{ sample.tasks.length }} 项</small>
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
          <li v-for="(row, index) in entries" :key="row.sample_id + row.indicator_id">
            <div class="task-row-heading"><strong>{{ selected[row.sample_id]?.code }} · {{ indicatorName(row.indicator_id) }}</strong>
              <el-button text @click="entries.splice(index, 1)">移除此项</el-button>
            </div>
            <p v-if="existing(row) || ['existing', 'cancelled'].includes(result[index]?.state ?? '')">
              {{ existing(row)?.cancelled || result[index]?.state === 'cancelled' ? '已有取消任务，须单独恢复' : '已有任务，保留原安排' }}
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
            <p v-if="result[index]?.error" class="reference-error">{{ result[index]?.error }}</p>
            <p v-else-if="result[index]?.warnings.length">{{ result[index]?.warnings.join(' · ') }}</p>
          </li>
        </ul>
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
        <el-button :disabled="busy" @click="step = 1; result = []">返回选样</el-button>
        <el-button :loading="busy" :disabled="!entries.length" @click="preview">预览生成</el-button>
        <el-button type="primary" :disabled="busy || !newTotal || result.some(row => row.error)" @click="generate">确认生成 {{ newTotal }} 项</el-button>
      </div>
    </template>
  </el-dialog>
</template>
