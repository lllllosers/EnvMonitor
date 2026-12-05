<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { ApiError, message, request } from '../api'
import { checklistStates, emptySample, samplePasteHeader, samplePayload, sampleRequest, toLocalTime,
  type SampleDraft, type SampleOptions, type SamplePreview } from '../samples'
import SampleFields from './SampleFields.vue'

const props = defineProps<{ projectId: string; options: SampleOptions }>()
const emit = defineEmits<{ saved: [] }>()
const open = defineModel<boolean>({ required: true })
const drafts = ref<SampleDraft[]>([])
const defaults = ref(emptySample())
const previews = ref<SamplePreview[]>([])
const receiverChoices = ref<{ id: string; name: string }[]>([])
const meta = ref({ received_at: '', receiver_id: '', sender: '', checklist_status: '未收到', notes: '' })
const quick = ref('')
const pasted = ref('')
const showPaste = ref(false)
const showDefaults = ref(false)
const busy = ref(false)
const error = ref('')
const confirmed = ref(false)
const requestId = ref('')
const payloadFrozen = ref('')
const quickInput = ref<HTMLInputElement>()
const previewRevision = ref(0)
const edited = ref<number>()
const previewReady = computed(() => previews.value.length === drafts.value.length &&
  previews.value.every((row) => row.preview_token && !row.error))

watch(open, async (visible) => {
  if (!visible) return
  drafts.value = []
  defaults.value = emptySample()
  showPaste.value = false
  showDefaults.value = false
  meta.value = { received_at: toLocalTime(new Date().toISOString()), receiver_id: '', sender: '', checklist_status: '未收到', notes: '' }
  quick.value = pasted.value = error.value = payloadFrozen.value = ''
  requestId.value = crypto.randomUUID()
  edited.value = undefined
  await nextTick()
  quickInput.value?.focus()
  try { receiverChoices.value = await request('/samples/receivers') } catch (cause) { error.value = message(cause) }
})
watch(drafts, () => {
  previews.value = []
  confirmed.value = false
  previewRevision.value++
}, { deep: true })

function addQuick() {
  if (!quick.value.trim() || drafts.value.length >= 500) return
  drafts.value.push({ ...defaults.value, indicator_ids: [...defaults.value.indicator_ids], original_code: quick.value })
  quick.value = ''
  quickInput.value?.focus()
  void showPreview(false)
}

function removeRow(index: number) {
  drafts.value.splice(index, 1)
  edited.value = undefined
}

function indicatorNames(row: SampleDraft, preview?: SamplePreview) {
  const names = preview?.indicator_names ?? row.indicator_ids.map(
    id => props.options.indicators.find(item => item.id === id)?.name ?? id,
  )
  return names.join('、')
}

async function copyHeader() {
  try {
    await navigator.clipboard.writeText(samplePasteHeader)
    ElMessage.success('已复制扩展表头')
  } catch {
    pasted.value = samplePasteHeader + '\n' + pasted.value
  }
}

async function addPasted() {
  busy.value = true
  error.value = ''
  try {
    const rows = await sampleRequest<Partial<SampleDraft>[]>('/projects/' + props.projectId + '/paste', 'POST', { text: pasted.value })
    if (drafts.value.length + rows.length > 500) throw new ApiError(422, '同次接收最多 500 瓶。')
    drafts.value.push(...rows.map((row) => ({ ...defaults.value, indicator_ids: [...defaults.value.indicator_ids], ...row })))
    pasted.value = ''
    showPaste.value = false
    await showPreview()
  } catch (cause) {
    error.value = message(cause)
  } finally {
    busy.value = false
  }
}

async function showPreview(showErrors = true) {
  if (!drafts.value.length) return
  if (showErrors) error.value = ''
  previews.value = []
  confirmed.value = false
  await nextTick()
  const revision = ++previewRevision.value
  try {
    const result = await sampleRequest<SamplePreview[]>('/projects/' + props.projectId + '/preview', 'POST', {
      samples: drafts.value.map(samplePayload),
    })
    if (revision === previewRevision.value) previews.value = result
  } catch (cause) {
    if (showErrors && revision === previewRevision.value) error.value = message(cause)
  }
}

async function submit() {
  if (!drafts.value.length || busy.value) return
  if (!payloadFrozen.value && !previewReady.value) return
  if (!payloadFrozen.value && (quick.value.trim() || pasted.value.trim())) {
    error.value = '还有编号或粘贴资料未加入清单，请先加入或清除。'
    return
  }
  busy.value = true
  error.value = ''
  try {
    const payload = payloadFrozen.value || JSON.stringify({
      ...meta.value, receiver_id: meta.value.receiver_id || null,
      received_at: meta.value.received_at ? new Date(meta.value.received_at).toISOString() : null,
      request_id: requestId.value, confirm_duplicates: confirmed.value, samples: drafts.value.map(samplePayload),
      preview_tokens: previews.value.map((row) => row.preview_token),
    })
    payloadFrozen.value = payload
    const result = await request<{ count: number }>('/samples/projects/' + props.projectId + '/receipts', { method: 'POST', body: payload })
    payloadFrozen.value = ''
    open.value = false
    ElMessage.success('已接收 ' + result.count + ' 个物理瓶')
    emit('saved')
  } catch (cause) {
    error.value = message(cause)
    if (cause instanceof ApiError && cause.status >= 400 && cause.status < 500) {
      payloadFrozen.value = ''
      if (cause.status === 409) {
        previewRevision.value++
        previews.value = []
        confirmed.value = false
      }
    } else {
      error.value += ' 提交结果待确认，请重试同一次接收，避免重复建单。'
    }
  } finally {
    busy.value = false
  }
}

async function close(done: () => void) {
  if (busy.value || payloadFrozen.value) return
  if (drafts.value.length || pasted.value.trim() || quick.value.trim()) {
    try { await ElMessageBox.confirm('尚未提交的清单将丢失。', '关闭接收清单', { confirmButtonText: '关闭', cancelButtonText: '继续录入' }) }
    catch { return }
  }
  done()
}
</script>

<template>
  <el-dialog v-model="open" class="receipt-dialog" title="接收样品" :before-close="close"
    :show-close="!payloadFrozen" :close-on-click-modal="false">
    <fieldset class="sample-fields" :disabled="busy || !!payloadFrozen">
      <label>本次实际接收时间<input v-model="meta.received_at" type="datetime-local" class="entry-input" /></label>
      <label>实际接收人<select v-model="meta.receiver_id" class="entry-input">
        <option value="">当前登录人员</option><option v-for="person in receiverChoices" :key="person.id" :value="person.id">{{ person.name }}</option>
      </select></label>
      <label>送样信息<input v-model="meta.sender" class="entry-input" maxlength="160" /></label>
      <label>交接清单<select v-model="meta.checklist_status" class="entry-input"><option v-for="item in checklistStates" :key="item">{{ item }}</option></select></label>
      <label class="reference-full-field">本次接收备注<textarea v-model="meta.notes" class="entry-input" maxlength="500" rows="2" /></label>
    </fieldset>
    <div class="reference-actions">
      <el-button :disabled="busy || !!payloadFrozen" @click="showDefaults = !showDefaults">本次录入默认值</el-button>
      <el-button :disabled="busy || !!payloadFrozen" @click="showPaste = !showPaste">批量粘贴</el-button>
    </div>
    <SampleFields v-if="showDefaults" v-model="defaults" :options="options" :disabled="busy || !!payloadFrozen" defaults />
    <div v-if="showPaste" class="receipt-paste">
      <p>可粘贴一列原编号，或使用扩展表头。Excel 长数字和前导零请先设为文本，拟检指标名称用「、」分隔。</p>
      <textarea v-model="pasted" class="entry-input" rows="4" aria-label="粘贴样品清单" :disabled="busy || !!payloadFrozen" />
      <div class="reference-actions">
        <el-button :disabled="busy || !!payloadFrozen" @click="copyHeader">复制扩展表头</el-button>
        <el-button :disabled="busy || !pasted.trim() || !!payloadFrozen" @click="addPasted">读取并预览</el-button>
      </div>
    </div>
    <form class="receipt-quick" @submit.prevent="addQuick">
      <input ref="quickInput" v-model="quick" class="entry-input" aria-label="连续录入瓶身编号" placeholder="输入瓶身编号，回车加入清单" maxlength="160" :disabled="busy || !!payloadFrozen" />
      <el-button native-type="submit" :disabled="busy || !quick.trim() || drafts.length >= 500 || !!payloadFrozen">加入清单</el-button>
    </form>
    <ul v-if="drafts.length" class="receipt-rows">
      <li v-for="(row, index) in drafts" :key="index">
        <div class="receipt-row">
          <div><strong>{{ row.original_code }}</strong>
            <p v-if="previews[index] && !previews[index]?.error">
              {{ [previews[index]?.actual_category || '待确认', previews[index]?.actual_site_code || '未关联点位',
                previews[index]?.actual_site_name, previews[index]?.status].filter(Boolean).join(' · ') }}
            </p>
            <p v-if="previews[index]?.duplicates.length" class="reference-error">{{ previews[index]?.duplicates.join(' · ') }}</p>
            <p v-if="previews[index]?.error" class="reference-error">{{ previews[index]?.error }}</p>
            <p v-if="previews[index]?.bottle_name">分瓶组合：{{ previews[index]?.bottle_name }}</p>
            <p v-if="row.indicator_ids.length">拟检：{{ indicatorNames(row, previews[index]) }}</p>
          </div>
          <div class="reference-actions">
            <el-button text :disabled="busy || !!payloadFrozen" @click="edited = edited === index ? undefined : index">{{ edited === index ? '完成调整' : '调整' }}</el-button>
            <el-button text type="danger" :disabled="busy || !!payloadFrozen" @click="removeRow(index)">移除</el-button>
          </div>
        </div>
        <SampleFields v-if="edited === index" :model-value="row" :disabled="busy || !!payloadFrozen" :options="options" />
      </li>
    </ul>
    <p v-if="error" role="alert" class="reference-error">{{ error }}</p>
    <label v-if="previews.some(item => item.duplicates.length)" class="reference-correction">
      <input v-model="confirmed" type="checkbox" :disabled="!!payloadFrozen" /> 已核对，同编号确属不同物理瓶
    </label>
    <template #footer>
      <el-button :disabled="busy || !drafts.length || !!payloadFrozen" @click="showPreview()">重新预览</el-button>
      <el-button type="primary" :loading="busy"
        :disabled="!drafts.length || (!payloadFrozen && (!previewReady || (previews.some(row => row.duplicates.length) && !confirmed)))"
        @click="submit">{{ payloadFrozen ? '重试同一次接收' : '确认接收 ' + drafts.length + ' 瓶' }}</el-button>
    </template>
  </el-dialog>
</template>
