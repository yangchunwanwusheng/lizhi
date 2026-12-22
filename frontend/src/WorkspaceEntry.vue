<script setup lang="ts">
import { ArrowRight, Eye, EyeOff, Loader2 } from 'lucide-vue-next'

import { onMounted, onUnmounted, ref } from 'vue'
import App from './App.vue'
import InterviewBrand from './components/InterviewBrand.vue'
import PracticeRibbon from './components/PracticeRibbon.vue'
import { clearSession, restoreUser, signIn, tokenKey, type StudioUser } from './api'

const user = ref<StudioUser | null>(null)
const busy = ref(true)
const mode = ref<'login' | 'register'>('login')
const username = ref('')
const reveal = ref(false)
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
  <main v-else class="entry">
    <div class="entry-shell">
      <section class="entry-scene">
        <a href="/" class="signature" aria-label="返回砺知首页"><InterviewBrand section="旧版工作区 · 返回砺知2.0"/></a>
        <div class="entry-ribbon" aria-hidden="true"><PracticeRibbon/></div>
        <div class="scene-heading">
          <p>技术面试工作台</p>
          <h1>从一段代码，<br>开始一场面试。</h1>
          <p>结合真实项目追问，用运行结果核对你的判断。</p>
        </div>
      </section>
      <section class="access" aria-labelledby="entry-title">
        <div>
          <h2 id="entry-title">{{ restoreFailed ? '连接暂时中断' : mode === 'login' ? '登录工作台' : '创建账号' }}</h2>
          <p v-if="error" role="alert" class="mt-3 text-sm text-warning">{{ error }}</p>
          <button v-if="restoreFailed" class="btn-secondary mt-6" :disabled="busy" @click="restore">重新连接</button>
          <form v-else @submit.prevent="enter(mode)">
            <p class="mb-7 mt-2 text-sm text-subtle">
              {{ mode === 'login' ? '还没有账号？' : '已有账号？' }}
              <button type="button" class="text-brand font-semibold hover:underline" :disabled="busy"
                @click="mode = mode === 'login' ? 'register' : 'login'; error = ''; reveal = false">{{ mode === 'login' ? '注册账号' : '使用已有账号' }}</button>
            </p>
            <label for="username">用户名</label>
            <input id="username" v-model="username" required :minlength="mode === 'register' ? 2 : 1" :maxlength="mode === 'register' ? 40 : 64"
              :pattern="mode === 'register' ? '(?:[A-Za-z0-9_.]|-)+' : undefined" autocomplete="username"
              :placeholder="mode === 'login' ? '输入用户名' : '2–40位，支持英文字母、数字、_、. 和 -'"/>
            <label for="password">密码</label>
            <div class="relative">
              <input id="password" v-model="password" :type="reveal ? 'text' : 'password'" required :minlength="mode === 'register' ? 6 : 1" maxlength="128"
                :autocomplete="mode === 'register' ? 'new-password' : 'current-password'" :placeholder="mode === 'login' ? '输入密码' : '至少6位字符'" />
              <button class="absolute right-1 top-1 grid place-items-center size-10 text-muted hover:text-brand" type="button"
                :aria-label="reveal ? '隐藏密码' : '显示密码'" @click="reveal = !reveal"><EyeOff v-if="reveal" :size="17"/><Eye v-else :size="17"/></button>
            </div>
            <button :disabled="busy" class="btn-primary w-full mt-7">
              {{ mode === 'login' ? '登录' : '注册并进入' }}<Loader2 v-if="busy" class="animate-spin" :size="16"/><ArrowRight v-else :size="16"/>
            </button>
            <div class="or">或</div>
            <button type="button" :disabled="busy" class="btn-secondary w-full" @click="enter('demo')">先用示例体验</button>
            <p class="mt-3 text-xs text-muted">体验记录仅限临时账号。退出登录、清除浏览器数据或登录过期后无法找回。</p>
          </form>
        </div>
      </section>
    </div>
  </main>
</template>

<style scoped>
.entry{min-height:100dvh;display:grid;place-items:center;padding:clamp(16px,4vw,68px);background:var(--lz-page)}
.entry-shell{width:min(1090px,100%);display:grid;grid-template-columns:1.08fr 1fr;border-radius:var(--lz-panel);border:1px solid white;overflow:hidden;background:var(--lz-surface);box-shadow:var(--lz-elevation)}
.entry-scene{padding:48px clamp(30px,4vw,65px);background:linear-gradient(155deg,#f8faff,#e9f1ff 65%,#faedf1);min-height:638px;position:relative;overflow:hidden}
.signature{display:flex;align-items:center;gap:11px;font-size:22px;font-weight:700;letter-spacing:2px}
.entry-ribbon{position:absolute;bottom:-6%;left:-14%;width:144%;pointer-events:none}
.entry-ribbon :deep(svg){width:100%;height:auto}
.scene-heading{margin-top:48px;color:var(--lz-ink)}
.scene-heading h1{font:600 clamp(32px,3.2vw,47px)/1.38 var(--lz-sans);letter-spacing:-.04em;margin:14px 0}
.scene-heading p{font-size:14px;color:var(--lz-sub);line-height:1.8}
.scene-heading p:first-child{color:var(--color-brand);font-size:12px;font-weight:600;letter-spacing:.12em}
.access{display:grid;align-items:center;padding:clamp(36px,5vw,70px)}
.access h2{font-size:26px;font-weight:650}
.access label{display:block;font-size:14px;font-weight:550;margin:18px 0 7px}
.access input{font-size:15px;border:1px solid var(--color-edge);border-radius:var(--lz-control);width:100%;height:48px;padding:0 14px}
#password{padding-right:48px}
.access input:focus{outline:none;border-color:var(--color-brand);box-shadow:0 0 0 3px #305bd818}
.access .btn-primary,.access .btn-secondary{min-height:45px;font-size:15px}
.or{display:flex;align-items:center;gap:14px;color:var(--color-muted);font-size:12px;margin:18px 0}
.or:before,.or:after{content:'';height:1px;background:var(--color-line);flex:1}
@media(max-width:810px){
 .entry{padding:0;background:white;align-items:start}
 .entry-shell{grid-template-columns:1fr;border:none;border-radius:0;box-shadow:none}
 .entry-scene{min-height:0;padding:25px 7vw 74px;background:radial-gradient(ellipse 75% 79% at 0 0,#ecf2e9 78%,#ecf2e900 100%),#ecf2e9 url('/ranges.svg') center 12% / 100% auto no-repeat}
 .scene-heading{display:none}
 .access{width:min(100%,495px);margin:auto;padding:34px 7vw}
}
@media(max-width:780px){.entry-ribbon{display:none}}
</style>
