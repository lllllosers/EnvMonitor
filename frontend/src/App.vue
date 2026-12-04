<script setup lang="ts">
import { watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import { account } from './api'

const route = useRoute()
const router = useRouter()
watch(account, (user) => {
  if (!user && route.path !== '/login') {
    void router.replace({ path: '/login', query: { next: route.fullPath } })
  }
})
</script>

<template>
  <ElConfigProvider :locale="zhCn">
    <RouterView />
  </ElConfigProvider>
</template>
