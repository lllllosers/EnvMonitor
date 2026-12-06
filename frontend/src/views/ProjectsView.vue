<script setup lang="ts">
import { computed, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import ProjectFormDialog from '../components/ProjectFormDialog.vue'
import ProjectTable from '../components/ProjectTable.vue'
import { message, request } from '../api'
import { readListHistory, writeListHistory } from '../listHistory'
import { businessTypes, copyProjectSettings, createProject, getProject, listProjects, months, projectStatuses, quarters,
  type Project, type ProjectInput, type ProjectStatus } from '../projects'
import { recordLabel, type ReferenceRecord } from '../reference'

const route = useRoute()
const router = useRouter()
const previous = readListHistory('projects', { search: '', status: 'all' as ProjectStatus | 'all', directory: true,
  more: false, history: false, filters: { business_year: '', series_id: '', period_month: '', period_quarter: '', business_type: '' },
  years: [] as (number | null)[], classes: [] as string[] })
const search = ref(previous.search)
const status = ref(previous.status)
const rows = ref<Project[]>([])
const loading = ref(true)
const listError = ref('')
const retry = ref(0)
const dialog = ref(false)
const saving = ref(false)
const formError = ref('')
const initial = ref<ProjectInput>()
const directory = ref(previous.directory)
const more = ref(previous.more)
const history = ref(previous.history)
const filters = reactive(previous.filters)
const series = ref<ReferenceRecord[]>([])
const openYears = ref(new Set(previous.years))
const openClasses = ref(new Set(previous.classes))
const preferredClass = typeof route.query.focus === 'string' ? route.query.focus : ''
const grouped = computed(() => {
  const years = new Map<number | null, Map<string, { id: string; label: string; rows: Project[] }>>()
  for (const row of rows.value) {
    const year = row.business_year ?? null
    let classes = years.get(year)
    if (!classes) years.set(year, classes = new Map())
    const id = row.series_id ?? ''
    let category = classes.get(id)
    if (!category) classes.set(id, category = { id, label: row.series_name || '未分类项目', rows: [] })
    category.rows.push(row)
  }
  return Array.from(years, ([year, categories]) => ({
    year, categories: [...categories.values()].sort((a, b) => a.label.localeCompare(b.label, 'zh-CN')),
  })).sort((a, b) => (b.year ?? 0) - (a.year ?? 0))
})
let directoryOpened = previous.years.length > 0

watch([search, status, directory, more, history, filters, openYears, openClasses], () => {
  if (route.path !== '/projects') return
  writeListHistory('projects', { search: search.value, status: status.value, directory: directory.value,
    more: more.value, history: history.value, filters: { ...filters }, years: [...openYears.value], classes: [...openClasses.value] })
}, { deep: true })

request<ReferenceRecord[]>('/reference/series').then(data => { series.value = data }).catch(cause => { listError.value = message(cause) })
watch([search, status, retry, filters, history], (_value, _, onCleanup) => {
  const controller = new AbortController()
  loading.value = true
  listError.value = ''
  const timer = window.setTimeout(async () => {
    try {
      rows.value = await listProjects(search.value, status.value, controller.signal,
        { ...filters, revoked: String(history.value) })
      if (!directoryOpened && grouped.value[0]) {
        const first = grouped.value[0]
        openYears.value.add(first.year)
        const working = grouped.value.find(group => group.categories.some(item => preferredClass && item.id === preferredClass))
        if (working) {
          openYears.value.add(working.year)
          openClasses.value.add(classKey(working.year, preferredClass))
        } else if (first.categories[0]) openClasses.value.add(classKey(first.year, first.categories[0].id))
        directoryOpened = true
      }
      if (search.value || Object.values(filters).some(Boolean) || status.value !== 'all' || history.value) {
        for (const group of grouped.value) {
          openYears.value.add(group.year)
          group.categories.forEach(item => openClasses.value.add(classKey(group.year, item.id)))
        }
      }
    } catch (cause) {
      if (!controller.signal.aborted) listError.value = message(cause)
    } finally {
      if (!controller.signal.aborted) loading.value = false
    }
  }, 170)
  onCleanup(() => { window.clearTimeout(timer); controller.abort() })
}, { immediate: true, deep: true })

function classKey(year: number | null, id: string) { return String(year) + ':' + id }
function toggle<T>(set: Set<T>, key: T) { if (set.has(key)) set.delete(key); else set.add(key) }
function reset() {
  search.value = ''
  status.value = 'all'
  for (const key of Object.keys(filters) as (keyof typeof filters)[]) filters[key] = ''
  history.value = false
}
function openDialog(year: number | null = null, seriesId: string | null = null, data?: ProjectInput) {
  initial.value = data ?? { name: '', description: '', business_year: year, series_id: seriesId }
  formError.value = ''
  dialog.value = true
}
watch(() => [route.query.create, route.query.copy], async ([create, copy]) => {
  if (create === '1') openDialog()
  else if (typeof copy === 'string') {
    try { openDialog(null, null, copyProjectSettings(await getProject(copy, AbortSignal.timeout(10000)))) }
    catch (cause) { ElMessage.error(message(cause)) }
  } else return
  void router.replace({ path: '/projects' })
}, { immediate: true })

async function saveProject(data: ProjectInput) {
  if (saving.value) return
  saving.value = true
  formError.value = ''
  try {
    const project = await createProject(data)
    dialog.value = false
    ElMessage.success('项目已创建')
    await router.push('/projects/' + project.id)
  } catch (cause) { formError.value = message(cause) }
  finally { saving.value = false }
}
</script>

<template>
  <header class="page-heading">
    <h1>项目管理</h1>
    <div class="reference-actions">
      <RouterLink class="text-link" to="/reference/series">管理项目分类</RouterLink>
      <el-button type="primary" @click="openDialog()">新建项目</el-button>
    </div>
  </header>
  <section class="panel workflow-panel" aria-label="项目查询">
    <div class="workflow-filters">
      <label>项目名称<input v-model="search" class="entry-input" maxlength="100" /></label>
      <label>业务年度<input v-model="filters.business_year" class="entry-input" type="number" min="1900" max="9999" /></label>
      <label>项目分类<select v-model="filters.series_id" class="entry-input"><option value="">全部分类</option><option
        v-for="item in series" :key="item.id" :value="item.id">{{ recordLabel(item) }}</option></select></label>
      <label>项目状态<select v-model="status" class="entry-input"><option value="all">全部状态</option>
        <option v-for="item in projectStatuses" :key="item">{{ item }}</option></select></label>
    </div>
    <div class="reference-actions">
      <el-button text :aria-expanded="more" @click="more = !more">更多筛选</el-button>
      <el-button text @click="reset">重置筛选</el-button>
      <el-button text @click="directory = !directory">{{ directory ? '切换列表' : '切换目录' }}</el-button>
    </div>
    <div v-if="more" class="workflow-filters">
      <label>月份<select v-model="filters.period_month" class="entry-input" @change="filters.period_month && (filters.period_quarter = '')">
        <option value="">全部月份</option><option v-for="n in months" :key="n" :value="String(n)">{{ n }} 月</option></select></label>
      <label>季度<select v-model="filters.period_quarter" class="entry-input" @change="filters.period_quarter && (filters.period_month = '')">
        <option value="">全部季度</option><option v-for="n in quarters" :key="n" :value="String(n)">第 {{ n }} 季度</option></select></label>
      <label>业务类型<select v-model="filters.business_type" class="entry-input"><option value="">全部类型</option>
        <option v-for="item in businessTypes" :key="item">{{ item }}</option></select></label>
      <label class="task-check"><input v-model="history" type="checkbox" /> 查看已撤销项目</label>
    </div>
  </section>
  <section class="panel workflow-panel project-directory" aria-label="项目目录">
    <p v-if="listError" class="reference-error" role="alert">{{ listError }} <el-button text @click="retry++">重试</el-button></p>
    <p v-else-if="loading" role="status">正在加载项目…</p>
    <p v-else-if="!rows.length">没有符合条件的项目。</p>
    <ProjectTable v-else-if="!directory" :rows="rows" empty-text="暂无项目" />
    <template v-else>
      <section v-for="group in grouped" :key="group.year ?? 'unknown'" class="directory-year">
        <button class="directory-toggle" :aria-expanded="openYears.has(group.year)" @click="toggle(openYears, group.year)">
          {{ group.year ? group.year + ' 年度' : '未归类项目' }}
        </button>
        <div v-if="openYears.has(group.year)">
          <section v-for="category in group.categories" :key="category.id" class="directory-class">
            <div class="task-row-heading">
              <button class="directory-toggle" :aria-expanded="openClasses.has(classKey(group.year, category.id))"
                @click="toggle(openClasses, classKey(group.year, category.id))">{{ category.label }} · {{ category.rows.length }} 个项目</button>
              <el-button v-if="!history && group.year" text @click="openDialog(group.year, category.id || null)">在此新建</el-button>
            </div>
            <ProjectTable v-if="openClasses.has(classKey(group.year, category.id))" :rows="category.rows" empty-text="暂无项目" />
          </section>
        </div>
      </section>
    </template>
  </section>
  <ProjectFormDialog v-model="dialog" :initial="initial" :saving="saving" :error="formError" @submit="saveProject" />
</template>
