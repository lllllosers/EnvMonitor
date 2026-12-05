<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { Plus } from '@element-plus/icons-vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { account, message, request } from '../api'
import { catalogs, recordLabel, waterCategories, type ReferenceRecord } from '../reference'
import SiteImportDialog from '../components/SiteImportDialog.vue'

const props = defineProps<{ catalogKey: string }>()
const catalog = computed(() => catalogs.find((entry) => entry.key === props.catalogKey) ?? catalogs[0]!)
const path = computed(() => '/reference/' + catalog.value.key)
const admin = computed(() => account.value?.role === 'admin')
const method = computed(() => catalog.value.key === 'methods')
const sites = computed(() => catalog.value.key === 'sites')
const bottles = computed(() => catalog.value.key === 'bottles')
const equipment = computed(() => catalog.value.key === 'equipment')

const records = ref<ReferenceRecord[]>([])
const indicators = ref<ReferenceRecord[]>([])
const loading = ref(false)
const loadError = ref('')
const actionError = ref('')
const query = ref('')
const status = ref('')
const category = ref('')
const page = ref(1)
const pageSize = 20
const visible = computed(() => records.value.slice((page.value - 1) * pageSize, page.value * pageSize))
let pending: AbortController | undefined

const editing = ref<ReferenceRecord>()
const formOpen = ref(false)
const importOpen = ref(false)
const form = ref<Record<string, string>>({})
const chosen = ref<string[]>([])
const saving = ref(false)
const changing = ref(false)
const saveError = ref('')
const fixedMethodFields = ['name', 'indicator_id', 'standard_no', 'version']
const labelById = computed(() => new Map(indicators.value.map((row) => [row.id, recordLabel(row)])))

async function load() {
  pending?.abort()
  const controller = new AbortController()
  pending = controller
  const options = { signal: AbortSignal.any([controller.signal, AbortSignal.timeout(12000)]) }
  const params = new URLSearchParams({ search: query.value.trim() })
  if (status.value) params.set('active', status.value)
  if ((sites.value || equipment.value) && category.value.trim()) params.set('category', category.value.trim())
  loading.value = true
  loadError.value = ''
  try {
    const [data, choices] = await Promise.all([
      request<ReferenceRecord[]>(path.value + '?' + params, options),
      method.value || bottles.value ? request<ReferenceRecord[]>('/reference/indicators', options) : Promise.resolve([]),
    ])
    if (controller.signal.aborted) return
    records.value = data
    indicators.value = choices
    page.value = Math.min(page.value, Math.max(1, Math.ceil(data.length / pageSize)))
  } catch (cause) {
    if (!controller.signal.aborted) loadError.value = message(cause)
  } finally {
    if (!controller.signal.aborted) loading.value = false
  }
}

function filter() {
  page.value = 1
  void load()
}

watch(status, filter)
onMounted(load)
onUnmounted(() => pending?.abort())

function openForm(row?: ReferenceRecord, newVersion = false) {
  editing.value = newVersion ? undefined : row
  form.value = Object.fromEntries(catalog.value.fields.map(({ key }) => [key, String(row?.[key] ?? '')]))
  if (newVersion) form.value.version = ''
  chosen.value = Array.isArray(row?.indicator_ids) ? [...row.indicator_ids] : []
  saveError.value = ''
  formOpen.value = true
}

function selectable(row: ReferenceRecord) {
  return row.active || chosen.value.includes(row.id) || form.value.indicator_id === row.id
}

function fieldText(row: ReferenceRecord, key: string) {
  if (key === 'indicator_id') return labelById.value.get(String(row[key])) ?? '—'
  if (key === 'indicator_ids' && Array.isArray(row[key])) {
    return row[key].map((id) => labelById.value.get(id) ?? '—').join('、')
  }
  return row[key]
}

async function save() {
  if (saving.value) return
  saveError.value = ''
  const existing = editing.value
  const fields = catalog.value.fields.filter(({ key }) => !(method.value && existing && fixedMethodFields.includes(key)))
  const values: Record<string, string | string[]> = {}
  for (const field of fields) {
    const value = field.kind === 'indicators' ? chosen.value : (form.value[field.key] ?? '').trim()
    if (field.required && !value.length) {
      saveError.value = '请填写或选择' + field.label + '。'
      return
    }
    values[field.key] = value
  }
  saving.value = true
  try {
    await request(path.value + (existing ? '/' + existing.id : ''), {
      method: existing ? 'PUT' : 'POST', body: JSON.stringify(values),
    })
    formOpen.value = false
    ElMessage.success('已保存。')
    await load()
  } catch (cause) {
    saveError.value = message(cause)
  } finally {
    saving.value = false
  }
}

async function confirmAction(title: string, detail: string) {
  try {
    await ElMessageBox.confirm(detail, title, { confirmButtonText: '确认', cancelButtonText: '取消' })
    return true
  } catch {
    return false
  }
}

async function changeStatus(row: ReferenceRecord) {
  if (changing.value) return
  const verb = row.active ? '停用' : '启用'
  if (!await confirmAction(verb + row.name, row.active
    ? '停用后仍可查询，已有引用会保留。停用资料通常不会出现在录入新业务的选项中。'
    : '启用后可在录入新业务时选择这条资料。')) return
  changing.value = true
  actionError.value = ''
  try {
    await request(path.value + '/' + row.id + '/status', {
      method: 'PATCH', body: JSON.stringify({ active: !row.active }),
    })
    ElMessage.success('已' + verb + '。')
    await load()
  } catch (cause) {
    actionError.value = message(cause)
  } finally {
    changing.value = false
  }
}

async function applyTemplates() {
  if (changing.value || !await confirmAction('应用常用分瓶模板',
    '补充尚未应用的常用组合，保留已维护的组合。保存后可以按实际需要编辑或停用。')) return
  changing.value = true
  actionError.value = ''
  try {
    const result = await request<{ created: number; skipped: number }>(path.value + '/apply-templates', { method: 'POST' })
    ElMessage.success('新增 ' + result.created + ' 项，跳过 ' + result.skipped + ' 项。')
    await load()
  } catch (cause) {
    actionError.value = message(cause)
  } finally {
    changing.value = false
  }
}

function fillV1850() {
  form.value.name ||= '可见分光光度计'
  form.value.category ||= '分光光度计'
  form.value.model = 'V1850'
}
</script>

<template>
  <section>
    <nav class="reference-tabs" aria-label="基础资料分类">
      <RouterLink v-for="item in catalogs" :key="item.key" :to="'/reference/' + item.key">{{ item.label }}</RouterLink>
    </nav>
    <div class="page-heading reference-heading">
      <h1>{{ catalog.title }}</h1>
      <div v-if="admin" class="reference-actions">
        <el-button v-if="sites" @click="importOpen = true">批量粘贴</el-button>
        <el-button v-if="bottles" :loading="changing" @click="applyTemplates">应用常用模板</el-button>
        <el-button type="primary" :icon="Plus" :disabled="loading || !!loadError" @click="openForm()">新增</el-button>
      </div>
    </div>
    <div class="panel reference-panel">
      <form class="filters reference-filters" role="search" @submit.prevent="filter">
        <el-input v-model="query" :placeholder="catalog.search" :aria-label="catalog.search" maxlength="160" clearable @clear="filter" />
        <el-button native-type="submit">查询</el-button>
        <el-select v-if="sites" v-model="category" aria-label="筛选水样类别" @change="filter">
          <el-option label="全部水样类别" value="" />
          <el-option v-for="water in waterCategories" :key="water" :label="water" :value="water" />
        </el-select>
        <el-input v-if="equipment" v-model="category" class="equipment-category-filter"
          aria-label="按设备类别筛选" placeholder="设备类别（完整名称）" maxlength="100" clearable @clear="filter" />
        <el-select v-model="status" aria-label="筛选状态">
          <el-option label="全部状态" value="" />
          <el-option label="启用" value="true" />
          <el-option label="停用" value="false" />
        </el-select>
      </form>
      <p v-if="actionError" class="reference-error reference-feedback" role="alert">{{ actionError }}</p>
      <div :aria-busy="loading">
        <p v-if="loading" class="reference-feedback" role="status">正在加载…</p>
        <div v-else-if="loadError" class="reference-feedback">
          <p class="reference-error" role="alert">{{ loadError }}</p>
          <el-button @click="load">重试</el-button>
        </div>
        <el-empty v-else-if="!visible.length" :description="query || category || status ? '没有符合筛选条件的资料' : '暂无资料'" />
        <ul v-else class="reference-records">
          <li v-for="row in visible" :key="row.id" class="reference-row">
            <div class="reference-row-content">
              <div class="reference-row-title">
                <h2>{{ row.name }}</h2>
                <el-tag :type="row.active ? 'success' : 'info'" effect="light">{{ row.active ? '启用' : '停用' }}</el-tag>
              </div>
              <dl class="reference-details">
                <template v-for="field in catalog.fields.filter((item) => item.key !== 'name' && item.key !== 'notes')" :key="field.key">
                  <div v-if="fieldText(row, field.key)"><dt>{{ field.label }}</dt><dd>{{ fieldText(row, field.key) }}</dd></div>
                </template>
              </dl>
              <p v-if="row.notes" class="reference-notes">{{ row.notes }}</p>
            </div>
            <div v-if="admin" class="reference-actions">
              <el-button v-if="method" text @click="openForm(row, true)">新增版本</el-button>
              <el-button text type="primary" @click="openForm(row)">编辑</el-button>
              <el-button text :type="row.active ? 'danger' : 'primary'" :disabled="changing" @click="changeStatus(row)">
                {{ row.active ? '停用' : '启用' }}
              </el-button>
            </div>
          </li>
        </ul>
      </div>
      <div v-if="!loading && !loadError && records.length > pageSize" class="reference-feedback">
        <el-pagination v-model:current-page="page" :page-size="pageSize" :total="records.length" layout="prev, pager, next" :pager-count="5" />
      </div>
    </div>

    <el-dialog v-model="formOpen" :title="(editing ? '编辑' : '新增') + catalog.label" class="reference-dialog"
      :close-on-click-modal="false" :close-on-press-escape="!saving" :show-close="!saving">
      <el-form label-position="top" :disabled="saving" @submit.prevent="save">
        <p v-if="method && editing" class="dialog-note">已保存的方法名称、指标、标准编号和版本标识固定。采用新版本时，请新增版本。</p>
        <el-button v-if="equipment && !editing" class="reference-quickfill" @click="fillV1850">填入 V1850 型号</el-button>
        <div class="reference-form-grid">
          <el-form-item v-for="field in catalog.fields" :key="field.key" :label="field.label"
            :required="field.required" :class="{ 'reference-full-field': field.kind === 'textarea' || field.kind === 'indicators' }">
            <el-select v-if="field.kind === 'water'" v-model="form[field.key]" :clearable="!field.required"
              value-on-clear="" placeholder="选择水样类别">
              <el-option v-for="water in waterCategories" :key="water" :label="water" :value="water" />
            </el-select>
            <el-select v-else-if="field.kind === 'indicator'" v-model="form[field.key]" filterable
              :disabled="!!editing" placeholder="选择检测指标">
              <el-option v-for="row in indicators.filter(selectable)" :key="row.id" :label="recordLabel(row)" :value="row.id" />
            </el-select>
            <el-select v-else-if="field.kind === 'indicators'" v-model="chosen" multiple :multiple-limit="200" filterable placeholder="选择检测指标">
              <el-option v-for="row in indicators.filter(selectable)" :key="row.id" :label="recordLabel(row)" :value="row.id" />
            </el-select>
            <el-input v-else v-model="form[field.key]" :type="field.kind === 'textarea' ? 'textarea' : 'text'"
              :maxlength="field.max" :disabled="method && !!editing && fixedMethodFields.includes(field.key)" />
          </el-form-item>
        </div>
        <p v-if="saveError" class="reference-error" role="alert">{{ saveError }}</p>
        <div class="dialog-actions">
          <el-button :disabled="saving" @click="formOpen = false">取消</el-button>
          <el-button native-type="submit" type="primary" :loading="saving">保存</el-button>
        </div>
      </el-form>
    </el-dialog>
    <SiteImportDialog v-if="sites" v-model="importOpen" @imported="load" />
  </section>
</template>
