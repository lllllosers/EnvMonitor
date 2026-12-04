<script setup lang="ts">
import { FolderOpened } from '@element-plus/icons-vue'
import type { Component } from 'vue'

defineProps<{ title: string; scope: string; icon?: Component }>()
</script>

<template>
  <div class="page-heading"><h1>{{ title }}</h1></div>
  <section class="empty-state panel">
    <span class="empty-icon"><el-icon :size="28"><component :is="icon ?? FolderOpened" /></el-icon></span>
    <h2 v-if="icon">功能待开发</h2>
    <p>{{ scope }}</p>
    <RouterLink class="text-link" to="/">返回工作台</RouterLink>
  </section>
</template>
