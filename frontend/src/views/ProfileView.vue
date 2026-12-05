<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ElMessage } from 'element-plus'
import { account, message, request } from '../api'
import { preferredIndicators, recordLabel, type Profile, type ReferenceRecord } from '../reference'

const profile = ref<Profile>()
const departments = ref<ReferenceRecord[]>([])
const indicators = ref<ReferenceRecord[]>([])
const loading = ref(false)
const saving = ref(false)
const loadError = ref('')
const saveError = ref('')
const preferred = computed(() => indicators.value
  .filter((row) => row.active && preferredIndicators.includes(row.name)).map((row) => row.id))
const selected = computed(() => new Set(profile.value?.favorite_indicator_ids ?? []))

async function load() {
  loading.value = true
  loadError.value = ''
  try {
    const [data, departmentOptions, indicatorOptions] = await Promise.all([
      request<Profile>('/auth/profile'), request<ReferenceRecord[]>('/reference/departments'),
      request<ReferenceRecord[]>('/reference/indicators'),
    ])
    profile.value = data
    departments.value = departmentOptions
    indicators.value = indicatorOptions
  } catch (cause) {
    loadError.value = message(cause)
  } finally {
    loading.value = false
  }
}

function addPreferred() {
  if (profile.value) {
    profile.value.favorite_indicator_ids = [...new Set([...selected.value, ...preferred.value])]
  }
}

async function save() {
  if (!profile.value || saving.value) return
  saving.value = true
  saveError.value = ''
  try {
    profile.value = await request<Profile>('/auth/profile', {
      method: 'PUT', body: JSON.stringify(profile.value),
    })
    ElMessage.success('个人资料已保存。')
  } catch (cause) {
    saveError.value = message(cause)
  } finally {
    saving.value = false
  }
}

onMounted(load)
</script>

<template>
  <section>
    <div class="page-heading"><h1>个人资料</h1></div>
    <div class="panel reference-profile" :aria-busy="loading">
      <p v-if="loading" role="status">正在加载个人资料…</p>
      <template v-else-if="loadError">
        <p class="reference-error" role="alert">{{ loadError }}</p>
        <el-button @click="load">重试</el-button>
      </template>
      <el-form v-else-if="profile" label-position="top" :disabled="saving" @submit.prevent="save">
        <p class="dialog-note">登录账号 {{ account?.username }}</p>
        <div class="reference-form-grid">
          <el-form-item label="真实姓名"><el-input v-model="profile.full_name" maxlength="100" /></el-form-item>
          <el-form-item label="人员编号"><el-input v-model="profile.personnel_no" maxlength="60" /></el-form-item>
          <el-form-item label="所属科室">
            <el-select v-model="profile.department_id" filterable clearable :value-on-clear="null" placeholder="选择科室">
              <el-option v-for="row in departments.filter((item) => item.active || item.id === profile?.department_id)"
                :key="row.id" :label="recordLabel(row)" :value="row.id" />
            </el-select>
          </el-form-item>
          <el-form-item label="岗位"><el-input v-model="profile.position" maxlength="100" /></el-form-item>
        </div>
        <el-form-item label="个人常用指标">
          <el-select v-model="profile.favorite_indicator_ids" multiple filterable placeholder="选择检测指标" :multiple-limit="200">
            <el-option v-for="row in indicators.filter((item) => item.active || selected.has(item.id))"
              :key="row.id" :label="recordLabel(row)" :value="row.id" />
          </el-select>
        </el-form-item>
        <p class="dialog-note">常用指标用于快捷选择。检测授权由实际业务安排确定。</p>
        <div class="reference-actions">
          <el-button native-type="submit" type="primary" :loading="saving">保存资料</el-button>
          <el-button :disabled="!preferred.some((id) => !selected.has(id))" @click="addPreferred">加入常用五项</el-button>
        </div>
        <p v-if="saveError" class="reference-error" role="alert">{{ saveError }}</p>
      </el-form>
    </div>
  </section>
</template>
