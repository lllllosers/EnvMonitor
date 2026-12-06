<script setup lang="ts">
import { ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { message, request } from '../api'
import { checklistStates, sampleRequest } from '../samples'
interface Batch { id: string; receiver_name: string; received_at: string; sender: string; checklist_status: string; bottles: number; pending: number }
const props = defineProps<{ projectId: string; archived?: boolean }>()
const emit = defineEmits<{ changed: [] }>()
const rows = ref<Batch[]>([])
const total = ref(0)
const page = ref(1)
const error = ref('')
const saving = ref('')
const draft = ref<Record<string, string>>({})
watch([() => props.projectId, page], async (_, _old, onCleanup) => {
  const controller = new AbortController()
  onCleanup(() => controller.abort())
  try {
    const report = await request<{ total: number; rows: Batch[] }>('/samples/projects/' + props.projectId +
      '/batches?offset=' + ((page.value - 1) * 30), { signal: controller.signal })
    rows.value = report.rows
    total.value = report.total
    draft.value = Object.fromEntries(report.rows.map(row => [row.id, row.checklist_status]))
  } catch (cause) { if (!controller.signal.aborted) error.value = message(cause) }
}, { immediate: true })
async function save(row: Batch) {
  if (saving.value) return
  saving.value = row.id
  error.value = ''
  try {
    const result = await sampleRequest<{ checklist_status: string }>('/receipts/' + row.id + '/checklist', 'PATCH',
      { checklist_status: draft.value[row.id] })
    row.checklist_status = result.checklist_status
    emit('changed')
  } catch (cause) { error.value = message(cause) }
  finally { saving.value = '' }
}
async function review(row: Batch) {
  if (saving.value) return
  try {
    await ElMessageBox.confirm(`确认已人工检查本批 ${row.pending} 个待核对物理瓶？`, '核对整批资料', {
      confirmButtonText: '确认已核对', cancelButtonText: '返回',
    })
  } catch { return }
  saving.value = row.id
  error.value = ''
  try {
    const result = await sampleRequest<{ reviewed: number }>('/projects/' + props.projectId + '/review', 'POST',
      { receipt_id: row.id })
    row.pending = Math.max(0, row.pending - result.reviewed)
    ElMessage.success(`已记录 ${result.reviewed} 瓶的人工核对`)
    emit('changed')
  } catch (cause) { error.value = message(cause) }
  finally { saving.value = '' }
}
function date(value: string) { return new Date(value).toLocaleString('zh-CN', { hour12: false }) }
</script>
<template>
  <section aria-label="接收批次" class="workflow-panel">
    <h2>接收批次</h2>
    <p v-if="error" class="reference-error" role="alert">{{ error }}</p>
    <p v-if="!rows.length">暂无接收批次。</p>
    <ul v-else class="workflow-list">
      <li v-for="row in rows" :key="row.id" class="task-row-heading">
        <div><strong>{{ date(row.received_at) }} · {{ row.receiver_name }}</strong>
          <p>{{ row.bottles }} 瓶 · {{ row.pending }} 瓶资料待核对<span v-if="row.sender"> · {{ row.sender }}</span></p>
        </div>
        <div v-if="!archived" class="reference-actions">
          <select v-model="draft[row.id]" aria-label="本批交接清单状态" class="entry-input" :disabled="!!saving">
            <option v-for="item in checklistStates" :key="item">{{ item }}</option>
          </select>
          <el-button :disabled="draft[row.id] === row.checklist_status || !!saving" @click="save(row)">保存交接状态</el-button>
          <el-button :disabled="!row.pending || !!saving" @click="review(row)">核对整批资料</el-button>
        </div>
        <p v-else>交接清单 {{ row.checklist_status }}</p>
      </li>
    </ul>
    <el-pagination v-if="total > 30" v-model:current-page="page" :total="total" :page-size="30" layout="prev, pager, next" />
  </section>
</template>
