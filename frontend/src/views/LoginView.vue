<script setup lang="ts">
import { Collection, FolderOpened, Operation } from '@element-plus/icons-vue'
import { useRoute, useRouter } from 'vue-router'

const route = useRoute()
const router = useRouter()

function enterDemo() {
  const next = route.query.next
  const destination = typeof next === 'string' && next.startsWith('/') && !next.startsWith('//')
    ? next
    : '/'
  sessionStorage.setItem('envmonitor-demo', 'entered')
  void router.replace(destination)
}
</script>

<template>
  <main class="login">
    <section class="login-intro" aria-labelledby="product-name">
      <div class="login-brand">
        <span class="brand-mark">E</span>
        <strong>EnvMonitor</strong>
      </div>
      <div class="login-intro-content">
        <h1 id="product-name">环境监测<br />实验管理系统</h1>
        <p>从项目建立到结果归档，集中管理实验工作。</p>
        <div class="login-flow">
          <span><el-icon><FolderOpened /></el-icon>项目</span>
          <span><el-icon><Collection /></el-icon>样品</span>
          <span><el-icon><Operation /></el-icon>检测</span>
        </div>
      </div>
      <span class="login-foot">本地实验工作台</span>
    </section>
    <section class="login-form" aria-labelledby="login-title">
      <div class="login-form-content">
        <span class="demo-label">演示模式</span>
        <h2 id="login-title">登录工作台</h2>
        <p>账号登录将在后续阶段开放。可直接进入演示，浏览和操作虚拟项目。</p>
        <label for="login-account">账号</label>
        <el-input id="login-account" disabled placeholder="账号登录暂未开放" size="large" />
        <label for="login-password">密码</label>
        <el-input id="login-password" disabled type="password" placeholder="演示无需密码" size="large" />
        <el-button type="primary" size="large" class="login-enter" @click="enterDemo">
          进入演示工作台
        </el-button>
        <p class="login-hint">演示数据为人工构造，刷新页面会清除本次新增项目。</p>
      </div>
    </section>
  </main>
</template>
