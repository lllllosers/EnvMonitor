<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import { account, message } from '../api'
import { bottleLabel, matchingMethods, methodLabel, methodNeedsReview, taskRequest, type TaskOptions, type TaskRow } from '../tasks'

const props = defineProps<{ rows: TaskRow[]; options: TaskOptions; batch: boolean }>()
const emit = defineEmits<{ saved: [] }>()
const open = defineModel<boolean>({ required: true })
const mode = ref<'detail' | 'edit' | 'cancel' | 'restore'>('detail')
const reason = ref('')
const notes = ref('')
const method = ref('')
const assignee = ref('')
const editMethod = ref(false)
const editAssignee = ref(false)
const editNotes = ref(false)
const busy = ref(false)
const error = ref('')
type History = { action: string; at: string; actor: string; changes: Record<string, { from: unknown; to: unknown }> }
const history = ref<History[]>([])
const historyError = ref('')

const row = computed(() => !props.batch ? props.rows[0] : undefined)
const sameIndicator = computed(() => new Set(props.rows.map(item => item.indicator_id)).size === 1)
const methodChoices = computed(() => sameIndicator.value ? props.options.methods.filter(method =>
  props.rows.every(item => matchingMethods([method], item.indicator_id, item.category).length)) : [])
const chosenMethod = computed(() => props.options.methods.find(item => item.id === method.value))
const people = computed(() => props.options.users.filter(user =>
  account.value?.role === 'admin' || user.id === props.options.current_user_id))
const actionLabels: Record<string, string> = { create: '建立任务', adjust: '调整任务', cancel: '取消任务', restore: '恢复任务' }

watch(open, async (visible, _, onCleanup) => {
  if (!visible) return
  mode.value = row.value ? 'detail' : 'edit'
  error.value = reason.value = historyError.value = ''
  history.value = []
  editMethod.value = editNotes.value = editAssignee.value = false
  notes.value = row.value?.notes ?? ''
  method.value = row.value?.method_id ?? ''
  assignee.value = row.value?.assignee_id ?? ''
  if (!row.value) return
  const controller = new AbortController()
  onCleanup(() => controller.abort())
  try {
    history.value = await taskRequest<History[]>('/' + row.value.id + '/history', 'GET', undefined, controller.signal)
  } catch (cause) {
    if (!controller.signal.aborted) historyError.value = message(cause)
  }
})

async function save() {
  if (!reason.value.trim() || busy.value) return
  busy.value = true
  error.value = ''
  try {
    if (mode.value === 'edit') {
      const data: Record<string, unknown> = { ids: props.rows.map(item => item.id), reason: reason.value }
      if (editMethod.value) data.method_id = method.value || null
      if (editAssignee.value) data.assignee_id = assignee.value || null
      if (editNotes.value) data.notes = notes.value
      const result = await taskRequest<{ updated: number }>('/adjust', 'PATCH', data)
      ElMessage.success(`已调整 ${result.updated} 项检测任务`)
    } else if (row.value && (mode.value === 'cancel' || mode.value === 'restore')) {
      await taskRequest('/' + row.value.id + '/' + mode.value, 'PATCH', {
        reason: reason.value, ...(mode.value === 'restore' && editMethod.value ? { method_id: method.value || null } : {}),
      })
      ElMessage.success(mode.value === 'cancel' ? '已取消检测任务' : '已恢复检测任务')
    }
    open.value = false
    emit('saved')
  } catch (cause) {
    error.value = message(cause)
  } finally {
    busy.value = false
  }
}

function changeMode(next: typeof mode.value) {
  mode.value = next
  reason.value = error.value = ''
  editMethod.value = false
  method.value = row.value?.method_id ?? ''
}

function date(value: string) {
  return new Intl.DateTimeFormat('zh-CN', { dateStyle: 'short', timeStyle: 'short' }).format(new Date(value))
}
</script>

<template>
  <el-dialog v-model="open" :title="row ? '检测任务详情' : '批量调整检测任务'" class="reference-dialog"
    :show-close="!busy" :close-on-click-modal="false" :close-on-press-escape="!busy">
    <p v-if="row"><strong>{{ bottleLabel(row) }} · {{ row.indicator_name }}</strong> · {{ row.category || '类别待确认' }}</p>
    <p v-else role="status">本次操作共选 {{ rows.length }} 项。仅修改勾选的字段。</p>
    <template v-if="mode === 'detail' && row">
      <dl class="reference-detail-fields">
        <dt>任务状态</dt><dd>{{ row.states.join(' · ') }}</dd>
        <dt>样品状态</dt><dd>{{ row.sample_status }}{{ row.blind ? ' · 盲样' : '' }}</dd>
        <dt>接收信息</dt><dd>{{ date(row.received_at) }} · {{ row.bottle_name || '未指定组合' }} · 采样 {{ row.sampled_on || '待确认' }}</dd>
        <dt>接收时拟检</dt><dd>{{ row.planned.map(item => item.name).join('、') || '无' }}</dd>
        <dt>交接清单</dt><dd>{{ row.checklist_status }}</dd>
        <dt>来源</dt><dd>{{ row.source === 'planned' ? '接收拟检' : '补充或追加' }}</dd>
        <dt>负责人</dt><dd>{{ row.assignee_name || '暂未分配' }}</dd>
        <dt>方法版本</dt><dd>
          <RouterLink v-if="row.method_id && row.method_snapshot" :to="'/reference/methods/' + row.method_id" class="text-link">
            {{ methodLabel(row.method_snapshot) }}
          </RouterLink>
          <span v-else>暂未确定</span>
        </dd>
        <dt>适用范围</dt><dd>{{ row.method_snapshot?.scope || '待核对' }}</dd>
        <template v-if="row.method_snapshot?.official_url">
          <dt>官方资料</dt><dd><a class="text-link" :href="row.method_snapshot.official_url" target="_blank" rel="noopener noreferrer">查看官方原文</a></dd>
        </template>
        <dt>备注</dt><dd>{{ row.notes || '—' }}</dd>
        <template v-if="row.cancelled"><dt>取消原因</dt><dd>{{ row.cancel_reason }}</dd></template>
      </dl>
      <div v-if="row.can_edit" class="reference-actions">
        <el-button v-if="!row.cancelled" @click="changeMode('edit')">调整任务</el-button>
        <el-button v-if="row.can_manage && !row.cancelled" type="danger" plain @click="changeMode('cancel')">取消任务</el-button>
        <el-button v-if="row.can_manage && row.cancelled" @click="changeMode('restore')">恢复任务</el-button>
      </div>
      <h3 class="task-audit-heading">调整记录</h3>
      <p v-if="historyError" class="reference-error">{{ historyError }}</p>
      <ul v-else class="task-plan-rows">
        <li v-for="(entry, index) in history" :key="index">
          <strong>{{ actionLabels[entry.action] || entry.action }}</strong> · {{ entry.actor }} · {{ date(entry.at) }}
          <p v-if="entry.changes.reason?.to">{{ entry.changes.reason.to }}</p>
        </li>
      </ul>
    </template>
    <fieldset v-else class="task-fieldset" :disabled="busy">
      <div v-if="mode === 'edit' || mode === 'restore'" class="task-fields">
        <label class="task-check"><input v-model="editMethod" type="checkbox" :disabled="!sameIndicator" /> 修改方法</label>
        <label v-if="editMethod">方法版本<select v-model="method" class="entry-input">
          <option value="">暂未确定</option>
          <option v-if="row?.method_id && row.method_snapshot && !methodChoices.some(item => item.id === row?.method_id)"
            :value="row.method_id">{{ methodLabel(row.method_snapshot) }}（当前历史引用）</option>
          <option v-for="item in methodChoices" :key="item.id" :value="item.id">{{ methodLabel(item) }}</option>
        </select></label>
        <p v-if="editMethod && rows.some(item => methodNeedsReview(chosenMethod, item.category))">所选方法适用性待核对。</p>
        <template v-if="mode === 'edit'">
          <label class="task-check"><input v-model="editAssignee" type="checkbox" /> 修改负责人</label>
          <label v-if="editAssignee">负责人<select v-model="assignee" class="entry-input">
            <option value="">暂未分配</option><option v-for="user in people" :key="user.id" :value="user.id">{{ user.id === options.current_user_id ? '分配给本人' : user.name }}</option>
          </select></label>
          <label class="task-check"><input v-model="editNotes" type="checkbox" /> 修改备注</label>
          <label v-if="editNotes">任务备注<input v-model="notes" class="entry-input" maxlength="500" /></label>
        </template>
      </div>
      <label>{{ mode === 'cancel' ? '取消原因' : mode === 'restore' ? '恢复原因' : '调整原因' }}
        <textarea v-model="reason" class="entry-input" rows="2" maxlength="500" />
      </label>
    </fieldset>
    <p v-if="error" class="reference-error" role="alert">{{ error }}</p>
    <template v-if="mode !== 'detail'" #footer>
      <el-button :disabled="busy" @click="row ? changeMode('detail') : open = false">{{ row ? '返回详情' : '关闭' }}</el-button>
      <el-button :type="mode === 'cancel' ? 'danger' : 'primary'" :loading="busy"
        :disabled="!reason.trim() || (mode === 'edit' && !editMethod && !editAssignee && !editNotes)" @click="save">
        {{ mode === 'cancel' ? '确认取消任务' : mode === 'restore' ? '确认恢复任务' : '保存调整' }}
      </el-button>
    </template>
  </el-dialog>
</template>
