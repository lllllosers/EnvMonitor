<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { Expand, Fold, SwitchButton } from '@element-plus/icons-vue'
import { useRouter } from 'vue-router'
import { navigation } from '../navigation'

const router = useRouter()
const collapsed = ref(false)
const service = ref('正在连接')

onMounted(async () => {
  try {
    const response = await fetch('/api/v1/info', { signal: AbortSignal.timeout(5000) })
    if (!response.ok) throw new Error('服务响应异常')
    const info = await response.json()
    if (info.name !== 'EnvMonitor' || info.mode !== 'demo') throw new Error('服务信息异常')
    service.value = '服务已连接'
  } catch {
    service.value = '服务未连接'
  }
})

function exitDemo() {
  sessionStorage.removeItem('envmonitor-demo')
  void router.replace('/login')
}
</script>

<template>
  <div class="shell" :class="{ 'shell-collapsed': collapsed }">
    <aside class="sidebar">
      <RouterLink class="brand" to="/" aria-label="EnvMonitor 工作台">
        <span class="brand-mark" aria-hidden="true">E</span>
        <span v-if="!collapsed" class="brand-copy">
          <strong>EnvMonitor</strong>
          <small>环境监测实验管理系统</small>
        </span>
      </RouterLink>
      <nav class="navigation" aria-label="主导航">
        <RouterLink
          v-for="item in navigation"
          :key="item.path"
          :to="item.path"
          :title="item.title"
          :aria-label="item.title"
          :class="{ selected: item.path === '/' ? $route.path === '/' : $route.path.startsWith(item.path) }"
        >
          <el-icon :size="19"><component :is="item.icon" /></el-icon>
          <span v-if="!collapsed">{{ item.title }}</span>
        </RouterLink>
      </nav>
      <div class="sidebar-foot" v-if="!collapsed">本地实验工作台</div>
    </aside>
    <div class="shell-content">
      <header class="topbar">
        <div class="topbar-context">
          <button
            class="icon-button"
            type="button"
            :aria-label="collapsed ? '展开导航' : '折叠导航'"
            :aria-expanded="!collapsed"
            @click="collapsed = !collapsed"
          >
            <el-icon :size="20"><Expand v-if="collapsed" /><Fold v-else /></el-icon>
          </button>
          <span class="topbar-divider" aria-hidden="true"></span>
          <span class="topbar-title">{{ $route.meta.title }}</span>
        </div>
        <div class="topbar-tools">
          <span class="service" role="status">
            <i :class="{ connected: service === '服务已连接' }"></i>{{ service }}
          </span>
          <span class="demo-label">演示模式</span>
          <button class="icon-button" type="button" title="退出演示" aria-label="退出演示" @click="exitDemo">
            <el-icon :size="18"><SwitchButton /></el-icon>
          </button>
        </div>
      </header>
      <main class="workspace">
        <RouterView />
      </main>
    </div>
  </div>
</template>
