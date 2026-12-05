<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { message, request } from '../api'

interface PreviewRow {
  line: number
  category: string
  code: string
  name: string
  notes: string
  errors: string[]
}

const open = defineModel<boolean>({ required: true })
const emit = defineEmits<{ imported: [] }>()
const pasted = ref('')
const rows = ref<PreviewRow[]>([])
const checkedText = ref('')
const busy = ref(false)
const error = ref('')
const conflicts = computed(() => rows.value.filter((row) => row.errors.length).length)
const canImport = computed(() => checkedText.value === pasted.value && rows.value.length > 0 && !conflicts.value)

watch(open, (visible) => {
  if (visible) {
    pasted.value = ''
    checkedText.value = ''
    rows.value = []
    error.value = ''
  }
})

async function preview() {
  const text = pasted.value
  busy.value = true
  error.value = ''
  rows.value = []
  try {
    rows.value = await request<PreviewRow[]>('/reference/sites/import/preview', {
      method: 'POST', body: JSON.stringify({ text }),
    })
    checkedText.value = text
  } catch (cause) {
    error.value = message(cause)
  } finally {
    busy.value = false
  }
}

async function importSites() {
  if (!canImport.value || busy.value) return
  busy.value = true
  error.value = ''
  try {
    const result = await request<{ created: number }>('/reference/sites/import', {
      method: 'POST', body: JSON.stringify({ text: checkedText.value }),
    })
    ElMessage.success('已导入 ' + result.created + ' 个点位。')
    open.value = false
    emit('imported')
  } catch (cause) {
    checkedText.value = ''
    error.value = message(cause)
  } finally {
    busy.value = false
  }
}
</script>

<template>
  <el-dialog v-model="open" title="批量粘贴点位" class="reference-dialog"
    :close-on-click-modal="false" :close-on-press-escape="!busy" :show-close="!busy">
    <el-form label-position="top" @submit.prevent="preview">
      <p class="dialog-note">从 Excel 复制最多 500 行，列顺序为水样类别、点位编号、点位名称、备注（可省略）。在 Excel 中先将带前导零的编号设为文本。</p>
      <el-form-item label="点位表格">
        <el-input v-model="pasted" type="textarea" :rows="5" :disabled="busy" maxlength="350000" />
      </el-form-item>
      <el-button native-type="submit" :loading="busy" :disabled="!pasted.trim()">预览并校验</el-button>
    </el-form>
    <p v-if="error" class="reference-error" role="alert">{{ error }}</p>
    <section v-if="rows.length && checkedText === pasted" class="import-preview" aria-label="导入预览">
      <p role="status">共 {{ rows.length }} 行，{{ conflicts }} 行需修正。</p>
      <ol>
        <li v-for="row in rows" :key="row.line">
          <strong>第 {{ row.line }} 行</strong> · {{ row.category }} {{ row.code }} {{ row.name }}
          <p v-if="row.notes">{{ row.notes }}</p>
          <p v-if="row.errors.length" class="reference-error">{{ row.errors.join(' ') }}</p>
        </li>
      </ol>
    </section>
    <template #footer>
      <el-button :disabled="busy" @click="open = false">取消</el-button>
      <el-button type="primary" :loading="busy" :disabled="!canImport" @click="importSites">确认导入</el-button>
    </template>
  </el-dialog>
</template>
