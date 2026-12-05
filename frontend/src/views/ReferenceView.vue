<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { Plus } from '@element-plus/icons-vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { account, message, request } from '../api'
import {
  catalogs, groundwaterStandard, groundwaterStandardUrl, isGroundwaterStandard, recordLabel,
  surfaceStandard, type ReferenceRecord, type WaterOptions,
} from '../reference'
import SiteImportDialog from '../components/SiteImportDialog.vue'
import ReferenceActions from '../components/ReferenceActions.vue'

const props = defineProps<{ catalogKey: string }>()
const catalog = computed(() => catalogs.find((entry) => entry.key === props.catalogKey) ?? catalogs[0]!)
const path = computed(() => '/reference/' + catalog.value.key)
const admin = computed(() => account.value?.role === 'admin')
const method = computed(() => catalog.value.key === 'methods')
const sites = computed(() => catalog.value.key === 'sites')
const bottles = computed(() => catalog.value.key === 'bottles')
const equipment = computed(() => catalog.value.key === 'equipment')
const indicatorCatalog = computed(() => catalog.value.key === 'indicators')
const tableLayout = computed(() => sites.value || equipment.value || catalog.value.key === 'departments')
const tableFields = computed<[string, string][]>(() => sites.value
  ? [['display_code', '点位代码'], ['name', '点位名称'], ['category', '水样类别'], ['region', '所属地区'], ['quality_target', '评价要求']]
  : equipment.value
    ? [['name', '设备名称'], ['code', '管理编号'], ['model', '型号'], ['category', '设备类别']]
    : [['name', '科室名称'], ['notes', '备注']])

const records = ref<ReferenceRecord[]>([])
const indicators = ref<ReferenceRecord[]>([])
const loading = ref(false)
const loadError = ref('')
const actionError = ref('')
const query = ref('')
const status = ref('all')
const category = ref<string>()
const favoritesOnly = ref(false)
const waterOptions = ref<WaterOptions>({ codes: {}, surface_targets: [], groundwater_targets: [], site_import_headers: [] })
const waterCategories = computed(() => Object.keys(waterOptions.value.codes))
const equipmentChoices = ref<string[]>([])
const page = ref(1)
const pageSize = 20
const siteSort = ref({ key: 'category', descending: false })
const codeOrder = new Intl.Collator('zh-CN', { numeric: true })
const visible = computed(() => {
  const ordered = sites.value ? [...records.value].sort((first, second) => {
    const key = siteSort.value.key
    const difference = codeOrder.compare(String(first[key]), String(second[key])) ||
      codeOrder.compare(String(first.display_code), String(second.display_code)) ||
      first.id.localeCompare(second.id)
    return siteSort.value.descending ? -difference : difference
  }) : records.value
  return ordered.slice((page.value - 1) * pageSize, page.value * pageSize)
})
let pending: AbortController | undefined

const editing = ref<ReferenceRecord>()
const formOpen = ref(false)
const importOpen = ref(false)
const form = ref<Record<string, string>>({})
const targetOptions = computed(() => {
  if (form.value.category === '地表水') return waterOptions.value.surface_targets
  if (form.value.category !== '地下水' || !isGroundwaterStandard(form.value.evaluation_basis ?? '')) return []
  const grades = waterOptions.value.groundwater_targets
  const current = form.value.quality_target
  return current && !grades.includes(current) ? [...grades, current] : grades
})
const chosen = ref<string[]>([])
const methodCategories = ref<string[]>([])
const inspecting = ref<ReferenceRecord>()
const detailOpen = ref(false)
const changedCategory = ref(false)
const confirmedCorrection = ref(false)
const siteCorrection = ref('')
const saving = ref(false)
const changing = ref(false)
const saveError = ref('')
const labelById = computed(() => new Map(indicators.value.map((row) => [row.id, recordLabel(row)])))
const changesMethodIdentity = computed(() => method.value && editing.value &&
  ['name', 'indicator_id', 'standard_no', 'version'].some((key) => form.value[key]?.trim() !== editing.value?.[key]))

async function load() {
  pending?.abort()
  const controller = new AbortController()
  pending = controller
  const options = { signal: AbortSignal.any([controller.signal, AbortSignal.timeout(12000)]) }
  const params = new URLSearchParams({ search: query.value.trim() })
  if (status.value !== 'all') params.set('active', status.value)
  if ((sites.value || equipment.value) && category.value) params.set('category', category.value)
  if (favoritesOnly.value) params.set('favorites', 'true')
  loading.value = true
  loadError.value = ''
  try {
    const [data, choices, water, devices] = await Promise.all([
      request<ReferenceRecord[]>(path.value + '?' + params, options),
      method.value || bottles.value ? request<ReferenceRecord[]>('/reference/indicators', options) : Promise.resolve([]),
      method.value || sites.value ? request<WaterOptions>('/reference/water-categories', options) : undefined,
      equipment.value ? request<string[]>('/reference/equipment/categories', options) : [],
    ])
    if (controller.signal.aborted) return
    records.value = data
    indicators.value = choices
    if (water) waterOptions.value = water
    equipmentChoices.value = devices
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

function sortSites(key: string) {
  siteSort.value = { key, descending: siteSort.value.key === key && !siteSort.value.descending }
  page.value = 1
}

watch([status, favoritesOnly], filter)
onMounted(load)
onUnmounted(() => pending?.abort())

function openForm(row?: ReferenceRecord, newVersion = false) {
  editing.value = newVersion ? undefined : row
  form.value = Object.fromEntries(catalog.value.fields.map(({ key }) => [key, String(row?.[key] ?? '')]))
  if (newVersion) form.value.version = ''
  chosen.value = Array.isArray(row?.indicator_ids) ? [...row.indicator_ids] : []
  methodCategories.value = Array.isArray(row?.sample_categories) ? [...row.sample_categories] : []
  changedCategory.value = false
  confirmedCorrection.value = false
  siteCorrection.value = ''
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
  if (key === 'sample_categories' && Array.isArray(row[key])) return row[key].join('、') || '待确认'
  if (key === 'quality_target' && sites.value) return row.quality_target || row.evaluation_basis || '待确认'
  return row[key]
}

function changeWaterCategory() {
  if (!sites.value) return
  changedCategory.value = !!editing.value && editing.value.category !== form.value.category
  form.value.evaluation_basis = ''
  form.value.quality_target = ''
}

function showDetail(row: ReferenceRecord) {
  inspecting.value = row
  detailOpen.value = true
}

async function save() {
  if (saving.value) return
  saveError.value = ''
  const existing = editing.value
  const values: Record<string, string | string[] | boolean> = {}
  for (const field of catalog.value.fields) {
    const value = field.kind === 'indicators' ? chosen.value
      : field.kind === 'waters' ? methodCategories.value : (form.value[field.key] ?? '').trim()
    if (field.required && !value.length) {
      saveError.value = '请填写或选择' + field.label + '。'
      return
    }
    values[field.key] = value
  }
  if (changedCategory.value) values.confirm_evaluation_change = true
  if (sites.value && editing.value && siteCorrection.value.trim()) values.correction_reason = siteCorrection.value.trim()
  if (changesMethodIdentity.value) {
    if (!confirmedCorrection.value) {
      saveError.value = '请确认本次是录入纠错。'
      return
    }
    values.confirm_identity_correction = true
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

async function removeRecord(row: ReferenceRecord) {
  if (changing.value || !await confirmAction('删除' + catalog.value.label,
    '将永久删除「' + row.name + '」，操作无法撤销。已被引用的记录请使用停用。')) return
  changing.value = true
  actionError.value = ''
  try {
    await request(path.value + '/' + row.id, { method: 'DELETE' })
    ElMessage.success('已删除。')
    await load()
  } catch (cause) {
    actionError.value = message(cause)
  } finally {
    changing.value = false
  }
}

async function setFavorite(row: ReferenceRecord) {
  if (changing.value) return
  changing.value = true
  actionError.value = ''
  try {
    await request('/auth/profile/favorite-indicators/' + row.id, {
      method: 'PUT', body: JSON.stringify({ active: !row.favorite }),
    })
    await load()
  } catch (cause) {
    actionError.value = message(cause)
  } finally {
    changing.value = false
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
        <el-button v-if="sites" :disabled="loading || !!loadError" @click="importOpen = true">批量粘贴</el-button>
        <el-button v-if="bottles" :loading="changing" @click="applyTemplates">应用常用模板</el-button>
        <el-button type="primary" :icon="Plus" :disabled="loading || !!loadError" @click="openForm()">新增</el-button>
      </div>
    </div>
    <div class="panel reference-panel">
      <form class="filters reference-filters" role="search" @submit.prevent="filter">
        <el-input v-model="query" :placeholder="catalog.search" :aria-label="catalog.search" maxlength="160" clearable @clear="filter" />
        <el-button native-type="submit">查询</el-button>
        <el-select v-if="sites" v-model="category" aria-label="筛选水样类别" placeholder="全部水样类别" clearable @change="filter">
          <el-option v-for="water in waterCategories" :key="water" :label="water" :value="water" />
        </el-select>
        <el-select v-if="equipment" v-model="category" aria-label="按设备类别筛选"
          placeholder="全部设备类别" clearable @change="filter">
          <el-option v-for="option in equipmentChoices" :key="option" :label="option" :value="option" />
        </el-select>
        <el-select v-model="status" aria-label="筛选状态">
          <el-option label="全部状态" value="all" />
          <el-option label="启用" value="true" />
          <el-option label="停用" value="false" />
        </el-select>
        <div v-if="indicatorCatalog" class="reference-actions favorite-filter" role="group" aria-label="指标范围">
          <el-button :type="favoritesOnly ? '' : 'primary'" :aria-pressed="!favoritesOnly" @click="favoritesOnly = false">全部指标</el-button>
          <el-button :type="favoritesOnly ? 'primary' : ''" :aria-pressed="favoritesOnly" @click="favoritesOnly = true">我的常用指标</el-button>
        </div>
        <span v-if="!loading && !loadError" class="filter-count" aria-live="polite">共 {{ records.length }} 条</span>
      </form>
      <p v-if="actionError" class="reference-error reference-feedback" role="alert">{{ actionError }}</p>
      <div :aria-busy="loading">
        <p v-if="loading" class="reference-feedback" role="status">正在加载…</p>
        <div v-else-if="loadError" class="reference-feedback">
          <p class="reference-error" role="alert">{{ loadError }}</p>
          <el-button @click="load">重试</el-button>
        </div>
        <el-empty v-else-if="!visible.length" :description="query || category || status !== 'all' || favoritesOnly ? '没有符合筛选条件的资料' : '暂无资料'" />
        <table v-else-if="tableLayout" class="reference-table" :aria-label="catalog.title">
          <thead><tr>
            <th v-for="[key, label] in tableFields" :key="key" scope="col"
              :aria-sort="sites && siteSort.key === key ? (siteSort.descending ? 'descending' : 'ascending') : undefined">
              <button v-if="sites && (key === 'display_code' || key === 'category')" type="button"
                class="reference-sort" @click="sortSites(key)">
                {{ label }} <span v-if="siteSort.key === key" aria-hidden="true">{{ siteSort.descending ? '↓' : '↑' }}</span>
              </button>
              <template v-else>{{ label }}</template>
            </th>
            <th scope="col">状态</th><th scope="col">操作</th>
          </tr></thead>
          <tbody>
            <tr v-for="row in visible" :key="row.id">
              <td v-for="[key, label] in tableFields" :key="key" :data-label="label" :class="{ 'reference-code': key === 'display_code' || key === 'code' }">
                <button v-if="key === 'display_code'" type="button" class="reference-detail-link" @click="showDetail(row)">{{ row.display_code }}</button>
                <span v-else>{{ fieldText(row, key) || '—' }}</span>
              </td>
              <td data-label="状态"><el-tag :type="row.active ? 'success' : 'info'">{{ row.active ? '启用' : '停用' }}</el-tag></td>
              <td data-label="操作">
                <ReferenceActions :row="row" :admin="admin" :busy="changing" detail
                  @detail="showDetail(row)" @edit="openForm(row)" @status="changeStatus(row)" @remove="removeRecord(row)" />
              </td>
            </tr>
          </tbody>
        </table>
        <ul v-else class="reference-records" :class="{ 'reference-card-grid': indicatorCatalog || bottles }">
          <li v-for="row in visible" :key="row.id" class="reference-row">
            <div class="reference-row-content">
              <div class="reference-row-title">
                <h2><RouterLink v-if="method" :to="'/reference/methods/' + row.id">{{ row.name }}</RouterLink><template v-else>{{ row.name }}</template></h2>
                <span class="reference-state" :class="{ 'reference-state-active': row.active }">{{ row.active ? '启用' : '停用' }}</span>
                <span v-if="indicatorCatalog && row.favorite" class="reference-state reference-state-favorite">常用</span>
              </div>
              <p v-if="indicatorCatalog" class="reference-notes">{{ row.method_count }} 个方法版本</p>
              <template v-else-if="bottles && Array.isArray(row.indicator_ids)">
                <p class="reference-notes">{{ row.indicator_ids.length }} 项指标</p>
                <div class="reference-tags">
                  <el-tag v-for="id in row.indicator_ids" :key="id" type="info" effect="plain">{{ labelById.get(id) }}</el-tag>
                </div>
              </template>
              <dl v-else class="reference-details">
                <template v-for="field in catalog.fields.filter((item) => !['name', 'notes', 'official_url', 'scope'].includes(item.key))" :key="field.key">
                  <div v-if="fieldText(row, field.key)"><dt>{{ field.label }}</dt><dd>{{ fieldText(row, field.key) }}</dd></div>
                </template>
              </dl>
              <p v-if="row.notes" class="reference-notes">{{ row.notes }}</p>
            </div>
            <div class="reference-row-controls">
              <el-button v-if="indicatorCatalog" text type="primary" :aria-pressed="!!row.favorite"
                :disabled="changing || (!row.active && !row.favorite)" @click="setFavorite(row)">
                {{ row.favorite ? '取消常用' : '设为常用' }}
              </el-button>
              <ReferenceActions v-if="admin || method" :row="row" :admin="admin" :busy="changing" :method="method"
                @version="openForm(row, true)" @edit="openForm(row)" @status="changeStatus(row)" @remove="removeRecord(row)" />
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
        <p v-if="method && editing" class="dialog-note">本表单用于录入纠错。正式换版或方法实质变更请使用「新增版本」。</p>
        <p v-if="changedCategory" class="dialog-note" role="status">原评价信息已清除，请按新水样类别重新填写或留空。</p>
        <el-button v-if="equipment && !editing" class="reference-quickfill" @click="fillV1850">填入 V1850 型号</el-button>
        <div class="reference-form-grid">
          <el-form-item v-for="field in catalog.fields" :key="field.key" :label="field.label"
            :required="field.required" :class="{ 'reference-full-field': field.kind === 'textarea' || field.kind === 'indicators' }">
            <el-select v-if="field.kind === 'water'" v-model="form[field.key]" :clearable="!field.required"
              :aria-label="field.label" value-on-clear="" placeholder="选择水样类别" @change="changeWaterCategory">
              <el-option v-for="water in waterCategories" :key="water" :label="water" :value="water" />
            </el-select>
            <el-select v-else-if="field.kind === 'waters'" v-model="methodCategories" :aria-label="field.label" multiple placeholder="待确认">
              <el-option v-for="water in waterCategories" :key="water" :label="water" :value="water" />
            </el-select>
            <el-select v-else-if="field.kind === 'target' && targetOptions.length" v-model="form[field.key]"
              :aria-label="field.label" :empty-values="form.category === '地下水' ? [null, undefined] : undefined"
              :filterable="form.category === '地下水'" :allow-create="form.category === '地下水'"
              clearable value-on-clear="" placeholder="选择水质目标">
              <el-option v-if="form.category === '地下水'" label="留空" value="" />
              <el-option v-for="target in targetOptions" :key="target" :label="target" :value="target" />
            </el-select>
            <el-select v-else-if="field.kind === 'indicator'" v-model="form[field.key]" filterable
              :aria-label="field.label" placeholder="选择检测指标">
              <el-option v-for="row in indicators.filter(selectable)" :key="row.id" :label="recordLabel(row)" :value="row.id" />
            </el-select>
            <el-select v-else-if="field.kind === 'indicators'" v-model="chosen" :aria-label="field.label"
              multiple :multiple-limit="200" filterable placeholder="选择检测指标">
              <el-option v-for="row in indicators.filter(selectable)" :key="row.id" :label="recordLabel(row)" :value="row.id" />
            </el-select>
            <el-input v-else v-model="form[field.key]" :aria-label="field.label" :type="field.kind === 'textarea' ? 'textarea' : 'text'"
              :maxlength="field.max" :placeholder="field.kind === 'target' && form.category === '污水' ? '填写实际排放级别或限值类别' : undefined" />
            <el-button v-if="field.kind === 'basis' && form.category === '地表水'" text
              @click="form.evaluation_basis = surfaceStandard">填入 GB 3838—2002</el-button>
            <el-button v-else-if="field.kind === 'basis' && form.category === '地下水'" text
              @click="form.evaluation_basis = groundwaterStandard">填入 GB/T 14848—2017</el-button>
          </el-form-item>
        </div>
        <label v-if="changesMethodIdentity" class="reference-correction">
          <input v-model="confirmedCorrection" type="checkbox" :disabled="saving" /> 确认这是录入纠错
        </label>
        <el-form-item v-if="sites && editing" label="原点位资料纠错原因">
          <el-input v-model="siteCorrection" maxlength="500" placeholder="有样品引用且需纠正原点位资料时填写，新位置请另建点位" />
        </el-form-item>
        <p v-if="saveError" class="reference-error" role="alert">{{ saveError }}</p>
        <div class="dialog-actions">
          <el-button :disabled="saving" @click="formOpen = false">取消</el-button>
          <el-button native-type="submit" type="primary" :loading="saving">保存</el-button>
        </div>
      </el-form>
    </el-dialog>
    <el-dialog v-model="detailOpen" :title="catalog.label + '详情'" class="reference-dialog">
      <template v-if="inspecting">
        <p v-if="sites" class="reference-code">{{ inspecting.display_code }}</p>
        <dl class="reference-detail-fields">
          <template v-for="field in catalog.fields" :key="field.key">
            <dt>{{ field.label }}</dt><dd>{{ inspecting[field.key] || '—' }}</dd>
          </template>
          <dt>状态</dt><dd>{{ inspecting.active ? '启用' : '停用' }}</dd>
        </dl>
        <p v-if="sites && inspecting.category === '地下水' && isGroundwaterStandard(String(inspecting.evaluation_basis))">
          <a class="text-link" :href="groundwaterStandardUrl" target="_blank" rel="noopener noreferrer">查看地下水质量标准（新窗口）</a>
        </p>
        <RouterLink v-if="sites" class="reference-detail-link" :to="{ path: '/samples', query: { site_id: inspecting.id } }">
          查看此点位历史样品
        </RouterLink>
      </template>
    </el-dialog>
    <SiteImportDialog v-if="sites" v-model="importOpen" :headers="waterOptions.site_import_headers" @imported="load" />
  </section>
</template>
