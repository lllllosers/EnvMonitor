<script setup lang="ts">
import { Folder, View } from '@element-plus/icons-vue'
import { formatDate, periodLabel, statusStyles } from '../projects'
import type { Project, ProjectStatus } from '../projects'

defineProps<{ rows: Project[]; emptyText: string }>()
</script>

<template>
  <el-table :data="rows" row-key="id" class="project-table">
    <el-table-column label="项目名称" min-width="220">
      <template #default="{ row }">
        <RouterLink class="table-project" :to="`/projects/${row.id}`">
          <el-icon :size="17"><Folder /></el-icon>
          {{ row.name }}
        </RouterLink>
        <div v-if="row.series_name || periodLabel(row)" class="project-period">
          {{ [row.series_name, periodLabel(row)].filter(Boolean).join(' · ') }}
        </div>
      </template>
    </el-table-column>
    <el-table-column label="状态" width="115">
      <template #default="{ row }">
        <span class="status-pill" :class="statusStyles[(row.revoked_at ? '已归档' : row.status) as ProjectStatus]">{{ row.revoked_at ? '已撤销' : row.status }}</span>
      </template>
    </el-table-column>
    <el-table-column label="建立日期" width="130">
      <template #default="{ row }">{{ formatDate(row.created_at) }}</template>
    </el-table-column>
    <el-table-column label="操作" width="102" align="right">
      <template #default="{ row }">
        <RouterLink class="table-action" :to="`/projects/${row.id}`" :aria-label="`查看 ${row.name}`">
          <el-icon :size="16"><View /></el-icon>查看
        </RouterLink>
      </template>
    </el-table-column>
    <template #empty><el-empty :description="emptyText" :image-size="70" /></template>
  </el-table>
</template>
