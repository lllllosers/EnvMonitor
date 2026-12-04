<script setup lang="ts">
import { ref, watch } from 'vue'
import type { FormInstance } from 'element-plus'
import type { ProjectInput } from '../projects'

const props = defineProps<{
  initial?: ProjectInput
  saving: boolean
  error: string
}>()
const open = defineModel<boolean>({ required: true })
const emit = defineEmits<{ submit: [ProjectInput] }>()
const form = ref<FormInstance>()
const draft = ref<ProjectInput>({ name: '', description: '' })

watch(open, (visible) => {
  if (visible) draft.value = { name: props.initial?.name ?? '', description: props.initial?.description ?? '' }
})

async function submit() {
  if (props.saving || !await form.value?.validate().catch(() => false) || props.saving || !open.value) return
  emit('submit', { name: draft.value.name.trim(), description: draft.value.description.trim() })
}
</script>

<template>
  <el-dialog
    v-model="open" :title="initial ? '编辑项目' : '新建项目'" width="min(520px, 92vw)"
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
      <p v-if="error" class="feedback-error" role="alert">{{ error }}</p>
      <div class="dialog-actions">
        <el-button :disabled="saving" @click="open = false">取消</el-button>
        <el-button type="primary" native-type="submit" :loading="saving">{{ initial ? '保存修改' : '创建项目' }}</el-button>
      </div>
    </el-form>
  </el-dialog>
</template>
