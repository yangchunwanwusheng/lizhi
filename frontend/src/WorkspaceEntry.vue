<script setup lang="ts">
import { onMounted, onUnmounted, ref } from 'vue'
import App from './App.vue'
import { clearSession, restoreUser, signIn, tokenKey, type StudioUser } from './api'

const user = ref<StudioUser | null>(null)
const busy = ref(true)
const mode = ref<'login' | 'register'>('login')
const username = ref('')
const password = ref('')
const error = ref('')
const restoreFailed = ref(false)

async function restore() {
  busy.value = true
  error.value = ''
  try {
    user.value = await restoreUser()
    restoreFailed.value = false
  } catch {
    restoreFailed.value = true
    error.value = '暂时无法读取账号，请重试。'
  } finally {
    busy.value = false
  }
}

async function enter(method: 'login' | 'register' | 'demo') {
  if (busy.value) return
  busy.value = true
  error.value = ''
  try {
    user.value = await signIn(method, method === 'demo' ? undefined : { username: username.value, password: password.value })
    password.value = ''
  } catch (failure) {
    error.value = failure instanceof Error ? failure.message : '连接失败，请重试。'
  } finally {
    busy.value = false
  }
}

function logout() {
  for (const key of Object.keys(sessionStorage)) {
    if (key === 'pp_interview_position' || key.startsWith('pp_interview_draft:')) sessionStorage.removeItem(key)
  }
  clearSession()
  window.location.reload()
}

function accountChanged(event: StorageEvent) {
  if (event.storageArea === localStorage && (event.key === tokenKey || event.key === null)) window.location.reload()
}

onMounted(() => {
  window.addEventListener('storage', accountChanged)
  void restore()
})
onUnmounted(() => window.removeEventListener('storage', accountChanged))
</script>

<template>
  <App v-if="user" :display-name="user.display_name" @logout="logout" />
  <main v-else class="min-h-screen bg-[#111113] text-[#EAEAEF] grid place-items-center px-6">
    <section class="w-full max-w-sm space-y-5" aria-labelledby="entry-title">
      <h1 id="entry-title" class="text-2xl font-semibold tracking-tight">砺知 · 面试工作台</h1>
      <p v-if="error" role="alert" class="text-sm text-amber-300">{{ error }}</p>
      <button v-if="restoreFailed" class="btn-secondary rounded px-4 py-2" :disabled="busy" @click="restore">重新连接</button>
      <form v-else class="space-y-4" @submit.prevent="enter(mode)">
        <label class="block text-sm">用户名
          <input v-model="username" required :minlength="mode === 'register' ? 2 : 1" :maxlength="mode === 'register' ? 40 : 64"
            :pattern="mode === 'register' ? '[A-Za-z0-9_.\\-]+' : undefined" autocomplete="username"
            class="mt-1 block w-full rounded border border-white/20 bg-[#19191D] px-3 py-2" />
        </label>
        <label class="block text-sm">密码
          <input v-model="password" type="password" required :minlength="mode === 'register' ? 6 : 1" maxlength="128"
            :autocomplete="mode === 'register' ? 'new-password' : 'current-password'"
            class="mt-1 block w-full rounded border border-white/20 bg-[#19191D] px-3 py-2" />
        </label>
        <div class="flex items-center gap-4">
          <button :disabled="busy" class="rounded bg-[#6B58CC] px-4 py-2 text-sm text-white">{{ mode === 'login' ? '登录' : '注册并进入' }}</button>
          <button type="button" :disabled="busy" class="text-sm text-[#C0B8F3]"
            @click="mode = mode === 'login' ? 'register' : 'login'; error = ''">{{ mode === 'login' ? '注册账号' : '使用已有账号' }}</button>
        </div>
        <div class="border-t border-white/10 pt-4">
          <button type="button" :disabled="busy" class="btn-secondary rounded px-3 py-2 text-sm" @click="enter('demo')">先用示例体验</button>
          <p class="mt-2 text-xs text-[#9898A3]">体验使用临时账号，退出、清除浏览器数据或登录过期后无法找回。要长期练习，请先注册。</p>
        </div>
      </form>
    </section>
  </main>
</template>
