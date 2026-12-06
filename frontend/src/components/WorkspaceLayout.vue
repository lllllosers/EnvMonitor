<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { ArrowDown, Expand, Fold } from '@element-plus/icons-vue'
import { ElMessage } from 'element-plus'
import { useRoute, useRouter } from 'vue-router'
import { account, connection, logout, message, request } from '../api'
import { navigation } from '../navigation'
import PasswordDialog from './PasswordDialog.vue'

const router = useRouter()
const route = useRoute()
const collapsed = ref(false)
const narrowScreen = window.matchMedia('(max-width: 720px)')
const narrow = ref(narrowScreen.matches)
const navOpen = ref(false)
const navToggle = ref<HTMLButtonElement>()
const navPanel = ref<HTMLElement>()
const navExpanded = computed(() => narrow.value ? navOpen.value : !collapsed.value)
const exiting = ref(false)
const passwordOpen = ref(false)

function accountAction(command: string) {
  if (command === 'profile') void router.push('/profile')
  if (command === 'about') void router.push('/about')
  if (command === 'password') passwordOpen.value = true
  if (command === 'logout') void exit()
}

function checkService() {
  void request('/health/database').catch(() => undefined)
}

function updateScreen() {
  narrow.value = narrowScreen.matches
  navOpen.value = false
}

function closeNav(restoreFocus = false) {
  navOpen.value = false
  if (restoreFocus) navToggle.value?.focus()
}

async function toggleNav() {
  if (!narrow.value) { collapsed.value = !collapsed.value; return }
  if (navOpen.value) { closeNav(true); return }
  navOpen.value = true
  await nextTick()
  navPanel.value?.querySelector<HTMLElement>('nav a.selected, nav a')?.focus()
}

watch(() => route.fullPath, () => closeNav(navOpen.value))

onMounted(() => {
  checkService()
  window.addEventListener('focus', checkService)
  narrowScreen.addEventListener('change', updateScreen)
})
onUnmounted(() => {
  window.removeEventListener('focus', checkService)
  narrowScreen.removeEventListener('change', updateScreen)
})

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
  <div class="shell" :class="{ 'shell-collapsed': collapsed && !narrow }" @keydown.esc="navOpen && closeNav(true)">
    <button v-if="narrow && navOpen" class="mobile-nav-background" type="button" aria-label="收起导航" @click="closeNav(true)" />
    <aside id="main-sidebar" ref="navPanel" class="sidebar" :class="{ 'sidebar-open': navOpen }" :inert="narrow && !navOpen">
      <RouterLink class="brand" to="/" aria-label="EnvMonitor 工作台">
        <span class="brand-mark" aria-hidden="true">E</span>
        <span v-if="narrow || !collapsed" class="brand-copy">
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
          <span v-if="narrow || !collapsed">{{ item.title }}</span>
        </RouterLink>
      </nav>
      <div class="sidebar-foot" v-if="narrow || !collapsed">本地实验工作台</div>
    </aside>
    <div class="shell-content">
      <header class="topbar">
        <div class="topbar-context">
          <button
            ref="navToggle"
            class="icon-button"
            type="button"
            :aria-label="navExpanded ? '折叠导航' : '展开导航'"
            :aria-expanded="navExpanded"
            aria-controls="main-sidebar"
            @click="toggleNav"
          >
            <el-icon :size="20"><Expand v-if="!navExpanded" /><Fold v-else /></el-icon>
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
                <el-dropdown-item command="about">关于 EnvMonitor</el-dropdown-item>
                <el-dropdown-item command="logout" divided>退出登录</el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
      </header>
      <main class="workspace">
        <RouterView v-slot="{ Component, route }">
          <component :is="Component" :key="route.path.startsWith('/reference/') || route.path.endsWith('/receive') ? route.path : undefined" />
        </RouterView>
      </main>
    </div>
    <PasswordDialog v-model="passwordOpen" />
  </div>
</template>
