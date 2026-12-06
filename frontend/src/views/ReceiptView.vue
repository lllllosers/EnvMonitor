<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { onBeforeRouteLeave, onBeforeRouteUpdate, useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { ApiError, message, request } from '../api'
import { copyText, newRequestId } from '../browser'
import { getProject, type Project } from '../projects'
import { checklistStates, emptySample, getSampleOptions, normalizeBottle, samplePasteHeader, samplePayload, sampleRequest,
  toLocalTime, type SampleDraft, type SampleOptions, type SamplePreview } from '../samples'
import SampleFields from '../components/SampleFields.vue'

type Overrides = Partial<Omit<SampleDraft, 'original_code' | 'reviewed'>>
type Common = { sampled_on: string | null; received_at: string; bottle_id: string | null; indicator_ids: string[] }
type CommonField = keyof Common
interface BottleGroup { id: number; code: string; count: number; changes: Overrides; reviewKey?: string }
const commonLabels = { sampled_on: '采样日期', received_at: '接收时间', bottle_id: '分瓶组合', indicator_ids: '拟检指标' }
const commonFields = Object.keys(commonLabels) as CommonField[]
const route = useRoute()
const router = useRouter()
const projectId = String(route.params.id)
const endpoint = '/projects/' + projectId
const project = ref<Project>()
const options = ref<SampleOptions>()
const people = ref<{ id: string; name: string }[]>([])
const step = ref(1)
const day = ref<string | null>(null)
const defaults = ref(emptySample())
const meta = ref({ received_at: toLocalTime(new Date().toISOString()), receiver_id: '', sender: '', checklist_status: '未收到', notes: '' })
const originalMeta = JSON.stringify(meta.value)
const applied = ref<Common>({ sampled_on: null, received_at: meta.value.received_at, bottle_id: null, indicator_ids: [] })
const scope = ref<'inherit' | 'all' | 'selected'>('inherit')
const fieldsToApply = ref<CommonField[]>([])
const groups = ref<BottleGroup[]>([])
let nextId = 0
const selection = ref<number[]>([])
const page = ref(1)
const exceptions = ref(false)
const code = ref('')
const count = ref<number | string>(1)
const quick = ref<HTMLInputElement>()
const pasteText = ref('')
const pasteOpen = ref(false)
const copyFallback = ref('')
const edit = ref<BottleGroup>()
const editOpen = ref(false)
const editDraft = ref(emptySample())
const editCount = ref<number | string>(1)
const patchField = ref('sampled_on')
const patch = ref(emptySample())
const busy = ref(false)
const previewing = ref(false)
const previews = ref<SamplePreview[]>([])
const error = ref('')
const reviewNotice = ref('')
const previewError = ref('')
const duplicateConfirmed = ref(false)
const retryPreview = ref(0)
const frozen = ref('')
const requestId = newRequestId()
const finished = ref(false)
const total = computed(() => groups.value.reduce((sum, group) => sum + (validCount(group.count) ? Number(group.count) : 0), 0))
const valid = computed(() => groups.value.length > 0 && total.value <= 1000 && groups.value.every(group => validCount(group.count)))
const chosen = computed(() => groups.value.filter(group => selection.value.includes(group.id)))
const chosenCount = computed(() => chosen.value.reduce((sum, group) => sum + (Number(group.count) || 0), 0))
const indexed = computed(() => {
  let index = 0
  return groups.value.map(group => {
    const row = { group, preview: previews.value[index] }
    index += validCount(group.count) ? Number(group.count) : 0
    return row
  })
})
const visible = computed(() => indexed.value.filter(({ group, preview }) =>
  !exceptions.value || !validCount(group.count) || !group.reviewKey || !!preview?.error))
const pageRows = computed(() => visible.value.slice((page.value - 1) * 20, page.value * 20))
const duplicates = computed(() => previews.value.filter(row => row.duplicates.length).length)
const invalid = computed(() => previews.value.filter(row => row.error).length)
const matched = computed(() => previews.value.filter(row => row.actual_site_code && !row.error).length)
const previewReady = computed(() => valid.value && !previewing.value && previews.value.length === total.value &&
  previews.value.every(row => row.preview_token && !row.error))
const nextCommon = computed<Common>(() => ({ sampled_on: day.value || null, received_at: meta.value.received_at,
  bottle_id: defaults.value.bottle_id, indicator_ids: [...defaults.value.indicator_ids] }))
const commonPlan = computed(() => {
  const selectedIds = new Set(selection.value)
  const counts: Record<CommonField, number> = { sampled_on: 0, received_at: 0, bottle_id: 0, indicator_ids: 0 }
  const rows = groups.value.map(group => {
    const changes = { ...group.changes }
    let affected = false
    for (const field of commonFields) {
      const before = commonValue(group.changes, applied.value, field)
      if (fieldsToApply.value.includes(field)) {
        if (scope.value === 'all' || (scope.value === 'selected' && selectedIds.has(group.id))) {
          delete changes[field]
        } else if (scope.value === 'selected' && !sameField(field, before, commonValue(changes, nextCommon.value, field))) {
          setCommonField(changes, field, applied.value)
        }
      }
      if (!sameField(field, before, commonValue(changes, nextCommon.value, field))) {
        counts[field] += Number(group.count) || 0
        affected = true
      }
    }
    return { group, changes, affected }
  })
  return { rows, counts }
})

onMounted(async () => {
  try {
    const [loadedProject, loadedOptions, loadedPeople] = await Promise.all([
      getProject(projectId, AbortSignal.timeout(12000)), getSampleOptions(), request<{ id: string; name: string }[]>('/samples/receivers'),
    ])
    project.value = loadedProject
    options.value = loadedOptions
    people.value = loadedPeople
  } catch (cause) { error.value = message(cause) }
})
const dirtyDraft = computed(() => !finished.value && Boolean(groups.value.length || code.value || pasteText.value ||
  day.value || defaults.value.bottle_id || defaults.value.indicator_ids.length || JSON.stringify(meta.value) !== originalMeta))

async function confirmLeave() {
  if (!dirtyDraft.value) return true
  if (busy.value || frozen.value) return false
  try {
    await ElMessageBox.confirm('离开后本批未提交清单将丢失。', '离开接收页面', { confirmButtonText: '离开', cancelButtonText: '继续接收' })
    return true
  } catch { return false }
}
onBeforeRouteLeave(confirmLeave)
onBeforeRouteUpdate((to, from) => to.params.id === from.params.id || confirmLeave())

function beforeUnload(event: BeforeUnloadEvent) {
  event.preventDefault()
  event.returnValue = ''
}
watch(dirtyDraft, dirty => {
  if (dirty) window.addEventListener('beforeunload', beforeUnload)
  else window.removeEventListener('beforeunload', beforeUnload)
})
onUnmounted(() => window.removeEventListener('beforeunload', beforeUnload))
watch(exceptions, () => { page.value = 1 })
watch(() => visible.value.length, length => { page.value = Math.min(page.value, Math.max(1, Math.ceil(length / 20))) })

function validCount(value: number | string) {
  const number = Number(value)
  return Number.isInteger(number) && number >= 1 && number <= 1000
}
function materialize(group: BottleGroup): SampleDraft {
  return { ...emptySample(), sampled_on: applied.value.sampled_on, bottle_id: applied.value.bottle_id,
    ...group.changes, indicator_ids: [...(group.changes.indicator_ids ?? applied.value.indicator_ids)],
    original_code: group.code, reviewed: !!group.reviewKey }
}
function commonValue(changes: Overrides, common: Common, field: CommonField) {
  if (field === 'received_at') return changes.received_at || common.received_at
  return changes[field] === undefined ? common[field] : changes[field]
}
function setCommonField<K extends CommonField>(changes: Overrides, field: K, common: Common) {
  changes[field] = common[field]
}
function sameField(field: string, before: unknown, after: unknown) {
  if (field === 'indicator_ids') return JSON.stringify([...(before as string[])].sort()) === JSON.stringify([...(after as string[])].sort())
  if (field === 'received_at' && before && after) return new Date(String(before)).valueOf() === new Date(String(after)).valueOf()
  if (field === 'sampled_on') return (before || null) === (after || null)
  return before === after
}
function reviewChanged(before: SampleDraft, after: SampleDraft) {
  if (!sameField('received_at', before.received_at || applied.value.received_at, after.received_at || applied.value.received_at)) return true
  const keys = ['original_code', 'category', 'site_id', 'blind', 'sampled_on', 'bottle_id', 'indicator_ids'] as const
  return keys.some(key => !sameField(key, before[key], after[key]))
}
function clearReview(group: BottleGroup) {
  if (!group.reviewKey) return
  delete group.reviewKey
  reviewNotice.value = '关键资料或识别结果已变化，受影响的瓶需重新核对。'
}
function expanded() {
  return groups.value.flatMap(group => {
    const row = samplePayload(materialize(group))
    return Array.from({ length: Number(group.count) }, () => row)
  })
}

watch([groups, step, retryPreview], (_, _old, onCleanup) => {
  if (step.value === 1 || frozen.value) return
  previews.value = []
  duplicateConfirmed.value = false
  previewError.value = ''
  previewing.value = false
  if (!valid.value) return
  const controller = new AbortController()
  const timer = window.setTimeout(async () => {
    try {
      const result = await sampleRequest<SamplePreview[]>(endpoint + '/preview', 'POST', { samples: expanded() },
        AbortSignal.any([controller.signal, AbortSignal.timeout(60000)]))
      if (!controller.signal.aborted) {
        previews.value = result
        for (const { group, preview } of indexed.value) {
          if (group.reviewKey && (!preview?.review_ready || group.reviewKey !== preview.review_key)) clearReview(group)
        }
      }
    } catch (cause) {
      if (!controller.signal.aborted) previewError.value = message(cause)
    } finally {
      if (!controller.signal.aborted) previewing.value = false
    }
  }, 260)
  previewing.value = true
  onCleanup(() => { window.clearTimeout(timer); controller.abort() })
}, { deep: true })

function applyCommon() {
  if (!meta.value.received_at || Number.isNaN(new Date(meta.value.received_at).valueOf())) {
    error.value = '请填写有效的本批实际接收时间。'
    return
  }
  if (fieldsToApply.value.length && scope.value === 'selected' && !selection.value.length) {
    error.value = '请先在样品清单中选择要应用公共值的记录。'
    return
  }
  error.value = ''
  reviewNotice.value = ''
  for (const { group, changes, affected } of commonPlan.value.rows) {
    group.changes = changes
    if (affected) clearReview(group)
  }
  applied.value = nextCommon.value
  fieldsToApply.value = []
  scope.value = 'inherit'
  step.value = 2
}
function addQuick() {
  if (!code.value.trim() || !validCount(count.value) || total.value + Number(count.value) > 1000) {
    error.value = '请输入编号和有效瓶数，整批最多 1000 瓶。'
    return
  }
  const same = groups.value.find(group => group.code === code.value && !group.reviewKey && !Object.keys(group.changes).length)
  if (same) same.count = Number(same.count) + Number(count.value)
  else groups.value.push({ id: ++nextId, code: code.value, count: Number(count.value), changes: {} })
  code.value = ''
  count.value = 1
  error.value = ''
  quick.value?.focus()
}
async function paste() {
  busy.value = true
  error.value = ''
  try {
    const rows = await sampleRequest<(Partial<SampleDraft> & { original_code: string; quantity?: number })[]>(
      endpoint + '/paste', 'POST', { text: pasteText.value })
    if (rows.reduce((sum, row) => sum + (row.quantity ?? 1), total.value) > 1000) throw new ApiError(422, '整批最多接收 1000 瓶。')
    for (const { original_code, quantity, received_at, ...changes } of rows) {
      if (received_at) changesReceived(changes, received_at)
      groups.value.push({ id: ++nextId, code: original_code, count: quantity ?? 1, changes })
    }
    pasteOpen.value = false
    pasteText.value = ''
  } catch (cause) { error.value = message(cause) }
  finally { busy.value = false }
}
function changesReceived(changes: Overrides, value: string) { changes.received_at = toLocalTime(value) }
async function copyTemplate(simple: boolean) {
  const template = simple ? '瓶身编号\t瓶数' : samplePasteHeader
  if (await copyText(template)) { copyFallback.value = ''; ElMessage.success('已复制表头') }
  else copyFallback.value = template
}
function adjust(group: BottleGroup, split = false) {
  if (split) {
    const quantity = Number(group.count)
    const index = groups.value.findIndex(item => item.id === group.id)
    group.count = quantity - 1
    group = { ...group, id: ++nextId, count: 1, changes: { ...group.changes } }
    groups.value.splice(index + 1, 0, group)
  }
  edit.value = group
  editDraft.value = materialize(group)
  editCount.value = group.count
  editOpen.value = true
}
function saveEdit() {
  const target = edit.value
  if (!target || !editDraft.value.original_code.trim() || !validCount(editCount.value) ||
      total.value - Number(target.count) + Number(editCount.value) > 1000) return
  const previous = materialize(target)
  const { original_code, reviewed: _reviewed, ...edited } = editDraft.value
  const changes = Object.fromEntries(Object.entries(edited).filter(([key, value]) =>
    !sameField(key, value, previous[key as keyof Overrides]))) as Overrides
  if (reviewChanged(previous, editDraft.value) || target.count !== Number(editCount.value)) clearReview(target)
  target.code = original_code
  target.count = Number(editCount.value)
  Object.assign(target.changes, changes)
  editOpen.value = false
}
function editQuantity(group: BottleGroup, event: Event) {
  const count = (event.target as HTMLInputElement).valueAsNumber
  if (count !== group.count) clearReview(group)
  group.count = count
}
function remove(group: BottleGroup) {
  groups.value = groups.value.filter(item => item.id !== group.id)
  selection.value = selection.value.filter(id => id !== group.id)
}
function applyPatch() {
  const targets = chosen.value.length ? chosen.value : groups.value
  if (patchField.value === 'reviewed') {
    const current = new Map(indexed.value.map(({ group, preview }) => [group.id, preview]))
    if (!patch.value.reviewed || previewing.value || targets.some(group => {
      const preview = current.get(group.id)
      return !preview?.review_ready || !preview.review_key
    })) {
      error.value = '请核对当前识别结果，并只选择资料可核对的记录。'
      return
    }
    for (const group of targets) group.reviewKey = current.get(group.id)?.review_key
    error.value = reviewNotice.value = ''
    patch.value.reviewed = false
    return
  }
  const key = patchField.value as keyof Overrides
  if (key === 'site_id' && patch.value.site_id) {
    const site = options.value?.sites.find(item => item.id === patch.value.site_id)
    if (!site || targets.some(group => {
      const row = materialize(group)
      const detected = indexed.value.find(item => item.group.id === group.id)?.preview?.actual_category
      return row.blind || ((row.category || detected) && (row.category || detected) !== site.category)
    })) {
      error.value = '所选记录与点位水样类别不相容，或包含盲样，请缩小选择范围。'
      return
    }
  }
  if (key === 'category' && patch.value.category && targets.some(group => {
    const row = materialize(group)
    return row.site_id && options.value?.sites.find(item => item.id === row.site_id)?.category !== patch.value.category
  })) {
    error.value = '有手工指定点位与所选类别不一致，请先处理对应记录。'
    return
  }
  for (const group of targets) {
    const previous = materialize(group)
    Object.assign(group.changes, { [key]: patch.value[key] })
    if (key === 'site_id') group.changes.auto_match = false
    if (reviewChanged(previous, materialize(group))) clearReview(group)
  }
  error.value = ''
}
async function submit() {
  if (busy.value || (!frozen.value && (!previewReady.value || (duplicates.value && !duplicateConfirmed.value)))) return
  busy.value = true
  error.value = ''
  try {
    const body = frozen.value || JSON.stringify({
      ...meta.value, receiver_id: meta.value.receiver_id || null, received_at: new Date(meta.value.received_at).toISOString(),
      request_id: requestId, confirm_duplicates: duplicateConfirmed.value, samples: expanded(),
      preview_tokens: previews.value.map(row => row.preview_token),
    })
    frozen.value = body
    const result = await request<{ count: number }>('/samples' + endpoint + '/receipts',
      { method: 'POST', body, signal: AbortSignal.timeout(60000) })
    finished.value = true
    ElMessage.success('已接收 ' + result.count + ' 个物理瓶')
    await router.push(endpoint)
  } catch (cause) {
    error.value = message(cause)
    if (cause instanceof ApiError && cause.status >= 400 && cause.status < 500) {
      frozen.value = ''
      if (cause.status === 409) retryPreview.value++
    } else error.value += ' 请使用「重试本次接收」确认同一次提交。'
  } finally { busy.value = false }
}
function previewLabel(state?: SamplePreview) {
  return state?.error || [state?.actual_category, state?.actual_site_code, state?.actual_site_name, state?.status].filter(Boolean).join(' · ')
}
</script>

<template>
  <RouterLink class="back-link text-link" :to="endpoint">返回项目</RouterLink>
  <header class="page-heading"><div><h1>接收样品</h1><p v-if="project">{{ project.name }}</p></div></header>
  <p v-if="project?.revoked_at" role="alert">项目已撤销，仅可查询历史资料。</p>
  <section v-else-if="options && project" class="panel workflow-panel receipt-workspace">
    <ol class="receipt-steps"><li :aria-current="step === 1 ? 'step' : undefined">本批样品公共信息</li>
      <li :aria-current="step === 2 ? 'step' : undefined">录入样品清单</li><li :aria-current="step === 3 ? 'step' : undefined">核对并接收</li></ol>
    <template v-if="step === 1">
      <div class="workflow-filters">
        <label>本批实际接收时间<input v-model="meta.received_at" class="entry-input" type="datetime-local" required /></label>
        <label>实际接收人员<select v-model="meta.receiver_id" aria-label="实际接收人员" class="entry-input"><option value="">当前登录人员</option>
          <option v-for="user in people" :key="user.id" :value="user.id">{{ user.name }}</option></select></label>
        <label>统一采样日期<input v-model="day" class="entry-input" type="date" /></label>
        <label>送样信息<input v-model="meta.sender" class="entry-input" maxlength="160" /></label>
        <label>交接清单状态<select v-model="meta.checklist_status" class="entry-input"><option v-for="item in checklistStates" :key="item">{{ item }}</option></select></label>
        <label>本批备注<input v-model="meta.notes" class="entry-input" maxlength="500" /></label>
        <label>统一分瓶组合<select v-model="defaults.bottle_id" class="entry-input"><option :value="null">暂不指定</option>
          <option v-for="item in options.bottles.filter(x => x.active)" :key="item.id" :value="item.id">{{ item.name }}</option></select></label>
        <label>统一拟检指标<el-select v-model="defaults.indicator_ids" multiple filterable aria-label="统一拟检指标">
          <el-option v-for="item in options.indicators.filter(x => x.active)" :key="item.id" :label="item.name" :value="item.id" />
        </el-select></label>
      </div>
      <fieldset v-if="groups.length" class="workflow-panel receipt-inset">
        <legend>将指定公共值应用到清单</legend>
        <p>只调整公共默认值时，继承该字段的记录随之更新。需要主动覆盖例外时，请勾选对应字段并选择范围。</p>
        <div class="reference-actions">
          <label v-for="field in commonFields" :key="field" class="task-check">
            <input v-model="fieldsToApply" type="checkbox" :value="field" /> {{ commonLabels[field] }}
          </label>
        </div>
        <label>所勾字段的应用范围<select v-model="scope" aria-label="所勾字段的应用范围" class="entry-input" :disabled="!fieldsToApply.length">
          <option value="inherit">仅未单独指定记录</option><option value="all">全部记录（{{ total }} 瓶）</option>
          <option value="selected" :disabled="!chosen.length">所选记录（{{ chosenCount }} 瓶）</option>
        </select></label>
        <p role="status">
          实际值将变化：
          {{ commonFields.filter(field => commonPlan.counts[field]).map(field => commonLabels[field] + ' ' + commonPlan.counts[field] + ' 瓶').join(' · ') || '0 瓶' }}
        </p>
      </fieldset>
    </template>
    <template v-else-if="step === 2">
      <form class="receipt-entry-row" @submit.prevent="addQuick">
        <label>瓶身编号<input ref="quick" v-model="code" class="entry-input" maxlength="160" /></label>
        <label>瓶数<input v-model.number="count" class="entry-input" type="number" min="1" max="1000" step="1" /></label>
        <el-button native-type="submit" type="primary">加入清单</el-button>
        <el-button @click="pasteOpen = !pasteOpen">Excel 粘贴</el-button>
      </form>
      <details><summary>虚拟编号示例</summary><p>202612DB01-1 地表水 · 202612DX02 地下水 · 202612FS01 污水 · 202612WT01-1 委托，类别待确认</p></details>
      <div v-if="pasteOpen" class="workflow-panel receipt-inset">
        <p>支持单列编号、编号加瓶数及扩展表头。空白字段继承公共信息，采样日期、点位、组合、指标及备注可填「留空」。长数字请在 Excel 中设为文本。</p>
        <textarea v-model="pasteText" aria-label="粘贴样品清单" class="entry-input" rows="4" />
        <label v-if="copyFallback">请手动选择并复制表头
          <textarea class="entry-input" :value="copyFallback" rows="2" readonly @focus="($event.target as HTMLTextAreaElement).select()" />
        </label>
        <div class="reference-actions"><el-button text @click="copyTemplate(true)">复制编号瓶数表头</el-button>
          <el-button text @click="copyTemplate(false)">复制扩展表头</el-button>
          <el-button :disabled="!pasteText.trim()" :loading="busy" @click="paste">读取清单</el-button></div>
      </div>
      <div v-if="groups.length" class="workflow-panel receipt-inset">
        <div class="reference-actions">
          <el-button text @click="selection = visible.map(item => item.group.id)">选择符合筛选的记录</el-button>
          <el-button text :disabled="!selection.length" @click="selection = []">取消选择</el-button>
          <label class="task-check"><input v-model="exceptions" type="checkbox" /> 只看异常或待核对</label>
        </div>
        <div class="workflow-filters">
          <label>批量修改字段<select v-model="patchField" aria-label="批量修改字段" class="entry-input">
            <option value="sampled_on">采样日期</option><option value="received_at">接收时间</option><option value="category">水样类别</option>
            <option value="site_id">关联点位</option><option value="bottle_id">分瓶组合</option><option value="indicator_ids">拟检指标</option>
            <option value="notes">备注</option><option value="reviewed">资料核对</option>
          </select></label>
          <label v-if="patchField === 'sampled_on'">采样日期<input v-model="patch.sampled_on" type="date" class="entry-input" /></label>
          <label v-else-if="patchField === 'received_at'">接收时间<input v-model="patch.received_at" type="datetime-local" class="entry-input" /></label>
          <label v-else-if="patchField === 'category'">水样类别<select v-model="patch.category" class="entry-input"><option value="">按编号辅助识别</option>
            <option v-for="item in options.categories" :key="item">{{ item }}</option></select></label>
          <label v-else-if="patchField === 'site_id'">点位<select v-model="patch.site_id" class="entry-input"><option :value="null">不关联点位</option>
            <option v-for="item in options.sites.filter(x => x.active)" :key="item.id" :value="item.id">{{ item.display_code }} · {{ item.name }}</option></select></label>
          <label v-else-if="patchField === 'bottle_id'">分瓶组合<select v-model="patch.bottle_id" class="entry-input"><option :value="null">暂不指定</option>
            <option v-for="item in options.bottles.filter(x => x.active)" :key="item.id" :value="item.id">{{ item.name }}</option></select></label>
          <label v-else-if="patchField === 'indicator_ids'">拟检指标<el-select v-model="patch.indicator_ids" multiple filterable aria-label="批量拟检指标">
            <el-option v-for="item in options.indicators.filter(x => x.active)" :key="item.id" :label="item.name" :value="item.id" /></el-select></label>
          <label v-else-if="patchField === 'notes'">备注<input v-model="patch.notes" class="entry-input" maxlength="500" /></label>
          <label v-else class="task-check"><input v-model="patch.reviewed" type="checkbox" /> 已人工核对相容记录</label>
          <el-button @click="applyPatch">应用批量修改（{{ chosen.length ? chosenCount : total }} 瓶）</el-button>
        </div>
      </div>
    </template>
    <div v-if="step > 1" class="workflow-panel">
      <p role="status">{{ groups.length }} 组 · {{ total }} 个物理瓶<span v-if="selection.length"> · 已选 {{ chosenCount }} 瓶</span>
        <span v-if="previewing"> · 正在识别</span></p>
      <p v-if="step === 3">已匹配点位 {{ matched }} 瓶 · 资料待核对 {{ previews.filter(row => !row.review_ready || row.error || !row.preview_token).length + indexed.filter(item => item.preview?.review_ready && !materialize(item.group).reviewed).reduce((sum, item) => sum + Number(item.group.count), 0) }} 瓶 ·
        同编号 {{ duplicates }} 瓶 · 无法保存 {{ invalid }} 瓶</p>
      <p v-if="step === 3">接收时间 {{ meta.received_at.replace('T', ' ') }} · 统一采样 {{ day || '留空' }} · 清单 {{ meta.checklist_status }}</p>
      <p v-if="step === 3">接收人员 {{ people.find(user => user.id === meta.receiver_id)?.name || '当前登录人员' }}
        <span v-if="meta.sender"> · 送样 {{ meta.sender }}</span><span v-if="meta.notes"> · 本批备注 {{ meta.notes }}</span>
        · {{ groups.filter(group => Object.keys(group.changes).length).length }} 组有单独设置
      </p>
      <table v-if="pageRows.length" class="reference-table receipt-grid" aria-label="本批样品清单">
        <thead><tr><th v-if="step === 2">选择</th><th>瓶身编号</th><th>瓶数</th><th>类别 / 点位 / 提示</th><th>日期 / 时间</th><th>组合 / 拟检</th><th v-if="step === 2">操作</th></tr></thead>
        <tbody><tr v-for="{ group, preview } in pageRows" :key="group.id">
          <td v-if="step === 2" data-label="选择"><input v-model="selection" :value="group.id" type="checkbox" :aria-label="'选择 ' + normalizeBottle(group.code)" /></td>
          <td data-label="瓶身编号"><strong>{{ normalizeBottle(group.code) }}</strong></td>
          <td data-label="瓶数"><input v-if="step === 2" :value="Number.isNaN(group.count) ? '' : group.count" aria-label="记录瓶数" class="entry-input entry-count" type="number" min="1" max="1000" @input="editQuantity(group, $event)" /><span v-else>{{ group.count }}</span></td>
          <td data-label="识别"><div>{{ previewLabel(preview) || '等待识别' }}<small>{{ group.reviewKey ? '资料已核对' : '资料待核对' }}</small>
            <small v-if="preview?.duplicates.length">{{ preview.duplicates.join(' · ') }}</small></div></td>
          <td data-label="时间"><div>{{ 'sampled_on' in group.changes ? group.changes.sampled_on || '采样留空' : '使用本批采样日期' }}
            <small>{{ group.changes.received_at ? group.changes.received_at.replace('T', ' ') : '使用本批接收时间' }}</small></div></td>
          <td data-label="组合 / 拟检"><div>{{ preview?.bottle_name || '暂未指定组合' }}<small>{{ preview?.indicator_names?.join('、') || '暂未安排指标' }}</small></div></td>
          <td v-if="step === 2" data-label="操作"><div class="reference-actions"><el-button text @click="adjust(group)">调整</el-button>
            <el-button v-if="Number(group.count) > 1" text @click="adjust(group, true)">拆出 1 瓶</el-button><el-button text type="danger" @click="remove(group)">移除</el-button></div></td>
        </tr></tbody>
      </table>
      <el-pagination v-if="visible.length > 20" v-model:current-page="page" :total="visible.length" :page-size="20" layout="prev, pager, next" />
      <label v-if="step === 3 && duplicates" class="task-check"><input v-model="duplicateConfirmed" type="checkbox" :disabled="!!frozen" /> 已核对，同编号确属不同物理瓶</label>
      <p v-if="step === 2 && groups.length && !valid" class="reference-error">每行瓶数须为正整数，累计不得超过 1000 瓶。</p>
    </div>
    <p v-if="previewError" class="reference-error" role="alert">{{ previewError }} <el-button text @click="retryPreview++">重试识别</el-button></p>
    <p v-if="reviewNotice" role="status">{{ reviewNotice }}</p>
    <p v-if="error" class="reference-error" role="alert">{{ error }}</p>
    <footer class="receipt-actions reference-actions">
      <el-button v-if="step > 1" :disabled="busy || !!frozen" @click="step--; error = ''">上一步</el-button>
      <el-button v-if="step === 1" type="primary" @click="applyCommon">录入样品清单</el-button>
      <el-button v-if="step === 2" type="primary" :disabled="!valid || busy || !!code.trim() || !!pasteText.trim()" @click="step = 3; exceptions = false; page = 1">核对并接收</el-button>
      <el-button v-if="step === 3" type="primary" :loading="busy" :disabled="!frozen && (!previewReady || (!!duplicates && !duplicateConfirmed))" @click="submit">{{ frozen ? '重试本次接收' : '确认接收 ' + total + ' 瓶' }}</el-button>
    </footer>
  </section>
  <p v-else-if="error" class="reference-error" role="alert">{{ error }}</p>
  <p v-else role="status">正在加载接收资料…</p>
  <el-dialog v-if="options" v-model="editOpen" title="调整瓶组" class="reference-dialog" :close-on-click-modal="false" destroy-on-close>
    <label>本组瓶数<input v-model.number="editCount" class="entry-input" type="number" min="1" max="1000" /></label>
    <SampleFields v-model="editDraft" :options="options" hide-review />
    <template #footer><el-button type="primary" :disabled="!validCount(editCount) || !editDraft.original_code.trim()" @click="saveEdit">保存瓶组调整</el-button></template>
  </el-dialog>
</template>
