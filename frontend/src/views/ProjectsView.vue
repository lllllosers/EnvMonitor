<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Plus, Search } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import type { FormInstance } from 'element-plus'
import ProjectTable from '../components/ProjectTable.vue'
import { createProject, projects, projectStatuses } from '../projects'
import type { ProjectStatus } from '../projects'

const route = useRoute()
const router = useRouter()
const search = ref('')
const status = ref<ProjectStatus | 'all'>('all')
const dialog = ref(false)
const projectForm = ref<FormInstance>()
const draft = ref({ name: '', description: '' })
const filtered = computed(() => {
  const keyword = search.value.trim().toLocaleLowerCase()
  return projects.filter((project) => (status.value === 'all' || status.value === project.status)
    && project.name.toLocaleLowerCase().includes(keyword))
})

function openDialog() {
  draft.value = { name: '', description: '' }
  dialog.value = true
  void nextTick(() => projectForm.value?.clearValidate())
}

watch(() => route.query.create, (value) => {
  if (value === '1') {
    openDialog()
    void router.replace({ path: '/projects' })
  }
}, { immediate: true })

async function saveProject() {
  if (!await projectForm.value?.validate().catch(() => false)) return
  if (!dialog.value) return
  dialog.value = false
  const project = createProject(draft.value.name.trim(), draft.value.description.trim())
  ElMessage.success('演示项目已创建')
  await router.push(`/projects/${project.id}`)
}
</script>

<template>
  <div class="page-heading">
    <div>
      <h1>项目管理</h1>
      <p>查找、浏览或新建演示监测项目。</p>
    </div>
    <el-button type="primary" :icon="Plus" @click="openDialog">新建项目</el-button>
  </div>
  <section class="panel" aria-label="项目列表">
    <div class="filters">
      <el-input
        v-model="search"
        :prefix-icon="Search"
        clearable
        placeholder="搜索项目名称"
        aria-label="搜索项目名称"
        class="search-input"
      />
      <el-select v-model="status" aria-label="项目状态" class="status-filter">
        <el-option label="全部状态" value="all" />
        <el-option v-for="item in projectStatuses" :key="item" :label="item" :value="item" />
      </el-select>
      <span class="filter-count" role="status">共 {{ filtered.length }} 个项目</span>
    </div>
    <ProjectTable :rows="filtered" empty-text="没有符合条件的项目" />
  </section>

  <el-dialog v-model="dialog" title="新建演示项目" width="min(520px, 92vw)" destroy-on-close>
    <p class="dialog-note">新增项目只保留在当前页面会话中。</p>
    <el-form ref="projectForm" :model="draft" label-position="top" @submit.prevent="saveProject">
      <el-form-item
        label="项目名称"
        prop="name"
        :rules="[{ required: true, whitespace: true, message: '请输入项目名称', trigger: 'blur' }]"
      >
        <el-input v-model="draft.name" placeholder="输入项目名称" maxlength="100" />
      </el-form-item>
      <el-form-item label="项目说明">
        <el-input v-model="draft.description" type="textarea" :rows="3" maxlength="500" placeholder="选填" />
      </el-form-item>
      <div class="dialog-actions">
        <el-button @click="dialog = false">取消</el-button>
        <el-button type="primary" native-type="submit">创建项目</el-button>
      </div>
    </el-form>
  </el-dialog>
</template>
