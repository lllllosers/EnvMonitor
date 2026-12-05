<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { message, request } from '../api'
import type { ReferenceRecord } from '../reference'

const route = useRoute()
const method = ref<ReferenceRecord>()
const loading = ref(false)
const error = ref('')
const categories = computed(() => Array.isArray(method.value?.sample_categories)
  ? method.value.sample_categories : [])
const official = computed(() => {
  try {
    const link = new URL(String(method.value?.official_url))
    if (link.protocol === 'https:' || link.protocol === 'http:') return link.href
  } catch {
    return ''
  }
  return ''
})

async function load() {
  loading.value = true
  error.value = ''
  try {
    method.value = await request<ReferenceRecord>('/reference/methods/' + encodeURIComponent(String(route.params.id)))
  } catch (cause) {
    error.value = message(cause)
  } finally {
    loading.value = false
  }
}
onMounted(load)
</script>

<template>
  <section :aria-busy="loading">
    <RouterLink class="back-link text-link" to="/reference/methods">返回检测方法</RouterLink>
    <div v-if="loading" class="reference-feedback" role="status">正在加载方法…</div>
    <div v-else-if="error" class="reference-feedback" role="alert">
      <p class="reference-error">{{ error }}</p>
      <el-button @click="load">重试</el-button>
    </div>
    <template v-else-if="method">
      <div class="page-heading method-heading">
        <h1>{{ method.name }}</h1>
        <el-tag :type="method.active ? 'success' : 'info'">{{ method.active ? '启用' : '停用' }}</el-tag>
      </div>
      <div class="panel reference-profile">
        <dl class="reference-detail-fields">
          <dt>检测指标</dt><dd>{{ method.indicator_name }}</dd>
          <dt>标准编号</dt><dd>{{ method.standard_no }}</dd>
          <dt>版本标识</dt><dd>{{ method.version }}</dd>
          <dt>适用水样类别</dt>
          <dd class="reference-tags">
            <el-tag v-for="category in categories" :key="category" effect="plain">{{ category }}</el-tag>
            <span v-if="!categories.length">待确认</span>
          </dd>
          <dt>适用范围</dt><dd>{{ method.scope || '待确认' }}</dd>
          <dt>标准来源</dt><dd>{{ method.source || '未填写' }}</dd>
          <dt>官方原文</dt><dd><a v-if="official" class="text-link" :href="official" target="_blank" rel="noopener noreferrer">查看标准原文（新窗口）</a><span v-else>未登记</span></dd>
          <dt>备注</dt><dd>{{ method.notes || '—' }}</dd>
        </dl>
        <p class="reference-notes method-pending">方法解读与实验规则待 M2 完善。具体样品能否采用此方法，需核对标准条件。</p>
      </div>
    </template>
  </section>
</template>
