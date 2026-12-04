<script setup lang="ts">
import { ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { changePassword, message } from '../api'

const open = defineModel<boolean>({ required: true })
const current = ref('')
const next = ref('')
const confirm = ref('')
const errorText = ref('')
const saving = ref(false)

watch(open, () => {
  current.value = ''
  next.value = ''
  confirm.value = ''
  errorText.value = ''
})

async function submit() {
  if (saving.value) return
  errorText.value = ''
  if (!current.value) {
    errorText.value = '请输入原密码。'
    return
  }
  const length = [...next.value].length
  if (length < 8 || length > 256) {
    errorText.value = '新密码须为 8 至 256 个字符。'
    return
  }
  if (next.value !== confirm.value) {
    errorText.value = '两次输入的新密码不一致。'
    return
  }
  saving.value = true
  try {
    await changePassword(current.value, next.value, confirm.value)
    open.value = false
    ElMessage.success('密码已修改，请重新登录。')
  } catch (error) {
    errorText.value = message(error)
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <el-dialog
    v-model="open" title="修改密码" width="min(460px, 92vw)" destroy-on-close
    :close-on-click-modal="!saving" :close-on-press-escape="!saving" :show-close="!saving"
  >
    <el-form label-position="top" :disabled="saving" @submit.prevent="submit">
      <el-form-item label="原密码">
        <el-input v-model="current" type="password" autocomplete="current-password" show-password />
      </el-form-item>
      <el-form-item label="新密码">
        <el-input v-model="next" type="password" autocomplete="new-password" show-password placeholder="8 至 256 个字符" />
      </el-form-item>
      <el-form-item label="确认新密码">
        <el-input v-model="confirm" type="password" autocomplete="new-password" show-password />
      </el-form-item>
      <p v-if="errorText" class="feedback-error" role="alert">{{ errorText }}</p>
      <p>修改后，此账号的所有会话将退出。</p>
      <div class="dialog-actions">
        <el-button :disabled="saving" @click="open = false">取消</el-button>
        <el-button type="primary" native-type="submit" :loading="saving">保存新密码</el-button>
      </div>
    </el-form>
  </el-dialog>
</template>
