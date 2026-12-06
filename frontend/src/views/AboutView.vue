<script setup lang="ts">
import { ref } from 'vue'
import { message, request } from '../api'

type Source = { commit: string | null; dirty: boolean | null }
type Version = {
  stage: string; backend: Source; frontend: (Source & { built_at: string }) | null; workspace: Source
  database: { current: string[]; required: string[]; local_required: string[] }; states: string[]
}
const report = ref<Version>()
const error = ref('')
const loading = ref(false)
const states: Record<string, string> = {
  consistent: '当前运行版本一致', unknown: '版本来源无法确认',
  source_update: '本地存在尚未应用的源码更新', rebuild_frontend: '前端需要重新构建',
  restart_web: '已有新版前端构建，需要重启 Web 服务',
  migrate_database: '数据库需要迁移', database_incompatible: '运行版本与数据库不相容',
  database_unavailable: '数据库暂不可用',
}

function source(value: Source | null) {
  if (!value?.commit) return '来源未确认'
  return value.commit.slice(0, 12) + (value.dirty ? '（含未提交修改）' : '')
}

async function refresh() {
  loading.value = true
  error.value = ''
  try { report.value = await request<Version>('/diagnostics/version') }
  catch (cause) { report.value = undefined; error.value = message(cause) }
  finally { loading.value = false }
}
void refresh()
</script>

<template>
  <div class="page-heading"><h1>关于 EnvMonitor</h1><el-button :loading="loading" @click="refresh">重新检查</el-button></div>
  <section class="panel workflow-panel" aria-label="运行版本">
    <p v-if="loading" role="status">正在检查版本…</p>
    <p v-if="error" class="reference-error" role="alert">{{ error }}</p>
    <template v-if="report">
      <h2>{{ report.stage }}</h2>
      <ul class="workflow-list">
        <li v-for="state in report.states" :key="state">{{ states[state] ?? state }}</li>
      </ul>
      <dl class="reference-detail-fields">
        <dt>运行后端</dt><dd>{{ source(report.backend) }}</dd>
        <dt>已加载的前端构建</dt><dd>{{ source(report.frontend) }}</dd>
        <dt>本地工作区</dt><dd>{{ source(report.workspace) }}</dd>
        <dt>当前数据库</dt><dd>{{ report.database.current.join('、') || '版本未确认' }}</dd>
        <dt>运行后端要求</dt><dd>{{ report.database.required.join('、') }}</dd>
        <dt>本地源码要求</dt><dd>{{ report.database.local_required.join('、') || '版本未确认' }}</dd>
      </dl>
    </template>
  </section>
</template>
