<script setup lang="ts">
import { Folder, View } from '@element-plus/icons-vue'
import { projects, statusStyles } from '../projects'

defineProps<{
  rows: typeof projects
  emptyText: string
}>()
</script>

<template>
  <el-table :data="rows" row-key="id" class="project-table">
    <el-table-column label="项目名称" min-width="260">
      <template #default="{ row }">
        <RouterLink class="table-project" :to="`/projects/${row.id}`">
          <el-icon :size="17"><Folder /></el-icon>
          {{ row.name }}
        </RouterLink>
      </template>
    </el-table-column>
    <el-table-column label="状态" width="118">
      <template #default="{ row }">
        <span class="status-pill" :class="statusStyles[row.status as keyof typeof statusStyles]">{{ row.status }}</span>
      </template>
    </el-table-column>
    <el-table-column prop="samples" label="样品数" width="105" />
    <el-table-column prop="createdOn" label="建立日期" width="146" />
    <el-table-column label="操作" width="108" align="right">
      <template #default="{ row }">
        <RouterLink class="table-action" :to="`/projects/${row.id}`" :aria-label="`查看 ${row.name}`">
          <el-icon :size="16"><View /></el-icon>查看
        </RouterLink>
      </template>
    </el-table-column>
    <template #empty><el-empty :description="emptyText" :image-size="70" /></template>
  </el-table>
</template>
