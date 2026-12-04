<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { Back, Collection, Document, List, Operation, Tickets } from '@element-plus/icons-vue'
import { useRoute } from 'vue-router'
import { projects, statusStyles } from '../projects'

const route = useRoute()
const project = computed(() => projects.find((item) => item.id === route.params.id))
const tabs = [
  { title: '样品', icon: Collection, description: '样品接收功能将在 M1 开放。' },
  { title: '检测任务', icon: List, description: '检测任务将在实验业务阶段开放。' },
  { title: '实验记录', icon: Operation, description: '实验记录将在实验业务阶段开放。' },
  { title: '检测结果', icon: Tickets, description: '检测结果将在实验业务阶段开放。' },
  { title: '项目资料', icon: Document, description: '项目资料管理待开发。' },
]
const activeTab = ref(tabs[0].title)
watch(() => route.params.id, () => { activeTab.value = tabs[0].title })
</script>

<template>
  <RouterLink class="back-link text-link" to="/projects">
    <el-icon :size="15"><Back /></el-icon>返回项目列表
  </RouterLink>
  <template v-if="project">
    <div class="page-heading detail-heading">
      <div>
        <div class="detail-title">
          <h1>{{ project.name }}</h1>
          <span class="status-pill" :class="statusStyles[project.status]">{{ project.status }}</span>
        </div>
        <p>{{ project.description || '暂无项目说明' }}</p>
      </div>
      <span class="detail-date">建立于 {{ project.createdOn }}</span>
    </div>
    <section class="panel detail-panel" aria-label="项目工作区">
      <el-tabs v-model="activeTab">
        <el-tab-pane v-for="tab in tabs" :key="tab.title" :label="tab.title" :name="tab.title">
          <div class="empty-state">
            <span class="empty-icon"><el-icon :size="28"><component :is="tab.icon" /></el-icon></span>
            <h2>{{ tab.title }}</h2>
            <p>{{ tab.description }}</p>
          </div>
        </el-tab-pane>
      </el-tabs>
    </section>
  </template>
  <div v-else class="panel empty-state">
    <h1>项目不存在</h1>
    <p>演示中新增的项目在刷新页面后会清除。</p>
  </div>
</template>
