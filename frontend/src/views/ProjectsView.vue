<script setup lang="ts">
import { ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Plus, Search } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import ProjectFormDialog from '../components/ProjectFormDialog.vue'
import ProjectTable from '../components/ProjectTable.vue'
import { message } from '../api'
import { createProject, listProjects, projectStatuses } from '../projects'
import type { Project, ProjectInput, ProjectStatus } from '../projects'

const route = useRoute()
const router = useRouter()
const search = ref('')
const status = ref<ProjectStatus | 'all'>('all')
const rows = ref<Project[]>([])
const loading = ref(true)
const listError = ref('')
const retry = ref(0)
const dialog = ref(false)
const saving = ref(false)
const formError = ref('')

watch([search, status, retry], (_value, old, onCleanup) => {
  const signal = new AbortController()
  loading.value = true
  listError.value = ''
  const task = window.setTimeout(async () => {
    try {
      const results = await listProjects(search.value, status.value, signal.signal)
      if (!signal.signal.aborted) rows.value = results
    } catch (error) {
      if (!signal.signal.aborted) listError.value = message(error)
    } finally {
      if (!signal.signal.aborted) loading.value = false
    }
  }, old.length && search.value !== old[0] ? 240 : 0)
  onCleanup(() => {
    window.clearTimeout(task)
    signal.abort()
  })
}, { immediate: true })

function openDialog() {
  formError.value = ''
  dialog.value = true
}

watch(() => route.query.create, (value) => {
  if (value === '1') {
    openDialog()
    void router.replace({ path: '/projects' })
  }
}, { immediate: true })

async function saveProject(data: ProjectInput) {
  if (saving.value) return
  saving.value = true
  formError.value = ''
  try {
    const project = await createProject(data)
    dialog.value = false
    ElMessage.success('项目已创建')
    await router.push(`/projects/${project.id}`)
  } catch (error) {
    formError.value = message(error)
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <div class="page-heading">
    <div>
      <h1>项目管理</h1>
      <p>查找、浏览或新建监测项目。</p>
    </div>
    <el-button type="primary" :icon="Plus" @click="openDialog">新建项目</el-button>
  </div>
  <section class="panel" aria-label="项目列表">
    <div class="filters">
      <el-input
        v-model="search" :prefix-icon="Search" clearable placeholder="搜索项目名称"
        aria-label="搜索项目名称" class="search-input" maxlength="100"
      />
      <el-select v-model="status" aria-label="项目状态" class="status-filter">
        <el-option label="全部状态" value="all" />
        <el-option v-for="item in projectStatuses" :key="item" :label="item" :value="item" />
      </el-select>
      <span v-if="!loading && !listError" class="filter-count" role="status">共 {{ rows.length }} 个项目</span>
    </div>
    <p v-if="loading" class="panel-feedback" role="status">正在加载项目…</p>
    <div v-else-if="listError" class="panel-feedback">
      <p class="feedback-error" role="alert">{{ listError }}</p>
      <el-button @click="retry++">重新加载</el-button>
    </div>
    <ProjectTable
      v-else :rows="rows"
      :empty-text="search.trim() || status !== 'all' ? '没有符合条件的项目' : '暂无项目，可新建第一个项目'"
    />
  </section>

  <ProjectFormDialog v-model="dialog" :saving="saving" :error="formError" @submit="saveProject" />
</template>
