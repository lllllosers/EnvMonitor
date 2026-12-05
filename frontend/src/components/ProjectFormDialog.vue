<script setup lang="ts">
import { ref, watch } from 'vue'
import type { FormInstance } from 'element-plus'
import { businessTypes, months, periodTypes, quarters, type ProjectInput } from '../projects'
import { message, request } from '../api'
import { recordLabel, type ReferenceRecord } from '../reference'

const props = defineProps<{
  initial?: ProjectInput
  saving: boolean
  error: string
}>()
const open = defineModel<boolean>({ required: true })
const emit = defineEmits<{ submit: [ProjectInput] }>()
const form = ref<FormInstance>()
const draft = ref<ProjectInput>({ name: '', description: '' })
const series = ref<ReferenceRecord[]>([])
const seriesError = ref('')
const periodError = ref('')

watch(open, async (visible) => {
  if (!visible) return
  periodError.value = ''
  seriesError.value = ''
  draft.value = {
    name: '', description: '', series_id: null, business_year: null, period_type: '', period_month: null,
    period_quarter: null, period_notes: '', business_type: '', client_name: '', sampling_organization: '',
    notified_on: null, expected_bottles: null, due_on: null, ...props.initial,
  }
  try {
    series.value = await request<ReferenceRecord[]>('/reference/series')
  } catch (error) {
    seriesError.value = message(error)
  }
})

async function submit() {
  if (props.saving || !await form.value?.validate().catch(() => false) || props.saving || !open.value) return
  const data = draft.value
  if ((data.period_type === '月度' && !data.period_month) || (data.period_type === '季度' && !data.period_quarter)) {
    periodError.value = '请填写所选监测周期的月份或季度。'
    return
  }
  periodError.value = ''
  emit('submit', { ...data, name: data.name.trim(), description: data.description.trim(),
    series_id: data.series_id || null, business_year: data.business_year || null,
    period_month: data.period_type === '月度' ? data.period_month : null,
    period_quarter: data.period_type === '季度' ? data.period_quarter : null,
    expected_bottles: typeof data.expected_bottles === 'number' ? data.expected_bottles : null,
    notified_on: data.notified_on || null, due_on: data.due_on || null,
  })
}
</script>

<template>
  <el-dialog
    v-model="open" :title="initial ? '编辑项目' : '新建项目'" width="min(690px, 94vw)"
    :show-close="!saving" :close-on-click-modal="!saving" :close-on-press-escape="!saving" destroy-on-close
  >
    <el-form ref="form" :model="draft" label-position="top" :disabled="saving" @submit.prevent="submit">
      <el-form-item
        label="项目名称" prop="name"
        :rules="[{ required: true, whitespace: true, message: '请输入项目名称', trigger: 'blur' }]"
      >
        <el-input v-model="draft.name" placeholder="输入项目名称" maxlength="100" />
      </el-form-item>
      <el-form-item label="项目说明">
        <el-input v-model="draft.description" type="textarea" :rows="3" maxlength="500" placeholder="选填" />
      </el-form-item>
      <div class="reference-form-grid">
        <el-form-item label="监测系列">
          <select v-model="draft.series_id" aria-label="监测系列" class="entry-input" :disabled="saving">
            <option :value="null">不归属系列</option>
            <option v-for="item in series.filter(row => row.active || row.id === initial?.series_id)"
              :key="item.id" :value="item.id">{{ recordLabel(item) }}</option>
          </select>
          <p v-if="seriesError" class="feedback-error">{{ seriesError }}</p>
        </el-form-item>
        <el-form-item label="业务年度"><input v-model.number="draft.business_year" aria-label="业务年度" type="number" min="1900" max="9999" class="entry-input" :disabled="saving" /></el-form-item>
        <el-form-item label="监测周期">
          <select v-model="draft.period_type" aria-label="监测周期" class="entry-input" :disabled="saving">
            <option value="">待确认</option><option v-for="item in periodTypes" :key="item">{{ item }}</option>
          </select>
        </el-form-item>
        <el-form-item v-if="draft.period_type === '月度'" label="监测月份">
          <select v-model="draft.period_month" aria-label="监测月份" class="entry-input" :disabled="saving"><option :value="null">请选择</option><option v-for="item in months" :key="item" :value="item">{{ item }} 月</option></select>
        </el-form-item>
        <el-form-item v-if="draft.period_type === '季度'" label="监测季度">
          <select v-model="draft.period_quarter" aria-label="监测季度" class="entry-input" :disabled="saving"><option :value="null">请选择</option><option v-for="item in quarters" :key="item" :value="item">第 {{ item }} 季度</option></select>
        </el-form-item>
        <el-form-item label="周期说明"><el-input v-model="draft.period_notes" maxlength="160" placeholder="选填" /></el-form-item>
        <el-form-item label="业务类型">
          <select v-model="draft.business_type" aria-label="业务类型" class="entry-input" :disabled="saving"><option value="">待确认</option><option v-for="item in businessTypes" :key="item">{{ item }}</option></select>
        </el-form-item>
        <el-form-item label="委托单位"><el-input v-model="draft.client_name" maxlength="160" placeholder="选填" /></el-form-item>
        <el-form-item label="采样或送样单位"><el-input v-model="draft.sampling_organization" maxlength="160" placeholder="选填" /></el-form-item>
        <el-form-item label="预计物理瓶数"><input v-model.number="draft.expected_bottles" aria-label="预计物理瓶数" type="number" min="0" max="2147483647" class="entry-input" :disabled="saving" /></el-form-item>
        <el-form-item label="任务通知日期"><input v-model="draft.notified_on" aria-label="任务通知日期" type="date" class="entry-input" :disabled="saving" /></el-form-item>
        <el-form-item label="预计完成日期"><input v-model="draft.due_on" aria-label="预计完成日期" type="date" class="entry-input" :disabled="saving" /></el-form-item>
      </div>
      <p v-if="periodError" class="feedback-error" role="alert">{{ periodError }}</p>
      <p v-if="error" class="feedback-error" role="alert">{{ error }}</p>
      <div class="dialog-actions">
        <el-button :disabled="saving" @click="open = false">取消</el-button>
        <el-button type="primary" native-type="submit" :loading="saving">{{ initial ? '保存修改' : '创建项目' }}</el-button>
      </div>
    </el-form>
  </el-dialog>
</template>
