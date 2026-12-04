<script setup lang="ts">
import { ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { accountError, login, message } from '../api'

const route = useRoute()
const router = useRouter()
const username = ref('')
const password = ref('')
const error = ref('')
const saving = ref(false)

async function submit() {
  if (saving.value) return
  error.value = ''
  accountError.value = ''
  if (!username.value.trim() || !password.value) {
    error.value = '请输入用户名和密码。'
    return
  }
  saving.value = true
  try {
    await login(username.value.trim(), password.value)
    password.value = ''
    const next = route.query.next
    const target = typeof next === 'string' && /^\/(?![\\/])/.test(next) ? router.resolve(next) : null
    await router.replace(target && target.path !== '/login' ? target.fullPath : '/')
  } catch (exception) {
    error.value = message(exception)
  } finally {
    saving.value = false
  }
}
</script>

<template>
  <main class="login">
    <svg class="login-contours" viewBox="0 0 1440 950" preserveAspectRatio="xMidYMid slice" aria-hidden="true">
      <g fill="none" stroke="currentColor" stroke-width="1.15">
        <path d="M-70 648C124 529 157 790 332 766S467 517 659 557s269 267 441 193 215-282 405-243"/>
        <path d="M-70 673C123 548 166 818 338 792s145-251 328-209 267 265 442 193 224-278 407-240"/>
        <path d="M-70 698C122 569 171 844 344 817s153-249 329-208 265 263 443 192 234-272 409-235"/>
        <path d="M-70 724C122 589 176 868 350 843s159-245 330-207 263 259 444 190 244-266 411-232"/>
        <path d="M-70 750C121 610 181 894 356 869s166-241 331-206 261 255 445 188 254-260 413-230"/>
        <path d="M-70 776C120 631 186 922 362 894s173-237 332-204 259 251 446 186 264-254 415-226"/>
        <path d="M-70 803C120 652 191 946 368 920s180-233 333-203 257 247 447 184 274-248 417-222"/>
      </g>
      <g class="login-markers" fill="#f7fafb" stroke="#5da39b" stroke-width="1.5">
        <circle cx="258" cy="763" r="6"/><circle cx="1093" cy="778" r="6"/><circle cx="1287" cy="650" r="5"/>
      </g>
    </svg>
    <div class="login-content">
      <div class="login-brand">
        <span class="brand-mark" aria-hidden="true">E</span>
        <div><strong>EnvMonitor</strong><span>环境监测实验管理系统</span></div>
      </div>
      <section class="login-card" aria-labelledby="login-title">
        <h1 id="login-title">登录工作台</h1>
        <form class="login-form" @submit.prevent="submit">
          <label for="login-account">用户名</label>
          <el-input
            id="login-account" v-model="username" autocomplete="username"
            placeholder="输入用户名" size="large" maxlength="80"
          />
          <label for="login-password">密码</label>
          <el-input
            id="login-password" v-model="password" type="password" autocomplete="current-password"
            placeholder="输入密码" size="large" maxlength="256" show-password
          />
          <p v-if="error || accountError" class="feedback-error login-error" role="alert">{{ error || accountError }}</p>
          <el-button type="primary" native-type="submit" size="large" class="login-enter" :loading="saving">
            登录
          </el-button>
        </form>
      </section>
    </div>
  </main>
</template>
