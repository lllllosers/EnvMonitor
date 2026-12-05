<script setup lang="ts">
import { onMounted, onUnmounted, ref } from 'vue'
import { ArrowDown, Expand, Fold } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import { useRouter } from 'vue-router'
import { account, connection, logout, message, request } from '../api'
import { navigation } from '../navigation'
import PasswordDialog from './PasswordDialog.vue'

const router = useRouter()
const collapsed = ref(false)
const exiting = ref(false)
const passwordOpen = ref(false)

function accountAction(command: string) {
  if (command === 'profile') void router.push('/profile')
  if (command === 'password') passwordOpen.value = true
  if (command === 'logout') void exit()
}

function checkService() {
  void request('/health/database').catch(() => undefined)
}

onMounted(() => {
  checkService()
  window.addEventListener('focus', checkService)
})
onUnmounted(() => window.removeEventListener('focus', checkService))

async function exit() {
  if (exiting.value) return
  exiting.value = true
  try {
    await logout()
    await router.replace('/login')
  } catch (error) {
    ElMessage.error(message(error))
  } finally {
    exiting.value = false
  }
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
          :class="{ selected: $route.path === item.path || $route.path.startsWith(item.path + '/') }"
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
            <i :class="{ connected: connection === '服务已连接' }"></i>{{ connection }}
          </span>
          <el-dropdown v-if="account" trigger="click" :disabled="exiting" @command="accountAction">
            <el-button plain aria-label="用户菜单">
              <span class="account-label" :title="account.username">{{ account.username }}</span>
              <el-icon class="el-icon--right"><ArrowDown /></el-icon>
            </el-button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item command="profile">个人资料</el-dropdown-item>
                <el-dropdown-item command="password">修改密码</el-dropdown-item>
                <el-dropdown-item command="logout" divided>退出登录</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
      </header>
      <main class="workspace">
        <RouterView v-slot="{ Component, route }">
          <component :is="Component" :key="route.path.startsWith('/reference/') ? route.path : undefined" />
        </RouterView>
      </main>
    </div>
    <PasswordDialog v-model="passwordOpen" />
  </div>
</template>
