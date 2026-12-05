<script setup lang="ts">
import type { ReferenceRecord } from '../reference'
defineProps<{ row: ReferenceRecord; admin: boolean; busy: boolean; detail?: boolean; method?: boolean }>()
defineEmits<{ detail: []; edit: []; status: []; remove: []; version: [] }>()
</script>

<template>
  <div class="reference-actions">
    <el-button v-if="detail" text type="primary" @click="$emit('detail')">详情</el-button>
    <RouterLink v-if="method" class="reference-detail-link" :to="'/reference/methods/' + row.id">详情</RouterLink>
    <template v-if="admin">
      <el-button v-if="method" text @click="$emit('version')">新增版本</el-button>
      <el-button text type="primary" @click="$emit('edit')">编辑</el-button>
      <el-button text :disabled="busy" @click="$emit('status')">{{ row.active ? '停用' : '启用' }}</el-button>
      <el-button text type="danger" :disabled="busy" @click="$emit('remove')">删除</el-button>
    </template>
  </div>
</template>
