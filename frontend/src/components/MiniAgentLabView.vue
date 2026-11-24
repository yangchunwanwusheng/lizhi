<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import {
  FlaskConical,
  Play,
  RotateCcw,
  CheckCircle2,
  XCircle,
  Lightbulb,
  Terminal,
  Loader2,
  Shield,
} from 'lucide-vue-next'
import { api, type MiniAgentLab, type LabRunResult } from '../api'

const labs = ref<MiniAgentLab[]>([])
const activeLabId = ref('')
const code = ref('')
const showHint = ref(false)
const running = ref(false)
const runResult = ref<LabRunResult | null>(null)
const runError = ref('')

onMounted(async () => {
  const res = await api.listLabs()
  labs.value = res.labs
  if (labs.value.length > 0) {
    selectLab(labs.value[0])
  }
})

const currentLab = computed(() => labs.value.find((l) => l.id === activeLabId.value) || null)

function selectLab(lab: MiniAgentLab) {
  activeLabId.value = lab.id
  code.value = lab.starter
  showHint.value = false
  runResult.value = null
  runError.value = ''
}

function handleTabKey(e: KeyboardEvent) {
  if (e.key === 'Tab') {
    e.preventDefault()
    const el = e.target as HTMLTextAreaElement
    const start = el.selectionStart
    const end = el.selectionEnd
    code.value = code.value.substring(0, start) + '    ' + code.value.substring(end)
    requestAnimationFrame(() => {
      el.selectionStart = el.selectionEnd = start + 4
    })
  }
}

async function runSandbox() {
  if (!currentLab.value || !code.value.trim()) return
  running.value = true
  runError.value = ''
  try {
    runResult.value = await api.runLab(currentLab.value.id, code.value)
  } catch (err: any) {
    runError.value = err?.message || '沙盒执行失败'
  } finally {
    running.value = false
  }
}
</script>

<template>
  <div class="grid gap-5 lg:grid-cols-12">
    <!-- Left Sidebar: Lab Catalog -->
    <div class="lg:col-span-4 space-y-3">
      <div class="rounded-2xl border border-slate-800 bg-[#101521] p-4 space-y-1">
        <div class="flex items-center gap-2 text-sm font-bold text-white">
          <FlaskConical class="h-4 w-4 text-emerald-400" />
          <span>Mini-Agent 真实故障修复实验台</span>
        </div>
        <p class="text-xs text-slate-400">在无网络隔离沙盒里直接修复 Tool Router、RAG 引用、Worker 幂等与 Eval 审计漏洞。</p>
      </div>

      <div class="space-y-2 max-h-[620px] overflow-y-auto pr-1">
        <button
          v-for="lab in labs"
          :key="lab.id"
          @click="selectLab(lab)"
          class="w-full text-left rounded-xl border p-3.5 transition cursor-pointer"
          :class="
            activeLabId === lab.id
              ? 'border-emerald-400/50 bg-emerald-500/10'
              : 'border-slate-800/90 bg-[#101521] hover:border-slate-700'
          "
        >
          <div class="flex items-center justify-between gap-2">
            <span
              class="rounded px-1.5 py-0.5 text-[10px] font-semibold"
              :class="
                lab.independent_retest
                  ? 'bg-cyan-500/15 text-cyan-300 border border-cyan-500/30'
                  : 'bg-indigo-500/15 text-indigo-300 border border-indigo-500/30'
              "
            >
              {{ lab.independent_retest ? '独立复测 · 进认证轨' : '故障修复训练' }}
            </span>
            <span class="text-[11px] font-mono text-slate-500">{{ lab.test_count }} tests · {{ lab.expected_minutes }}m</span>
          </div>
          <div class="mt-2 text-xs font-semibold text-white">{{ lab.title }}</div>
          <div class="mt-1 text-[11px] text-slate-400">{{ lab.skill }}</div>
        </button>
      </div>
    </div>

    <!-- Right Workspace: Prompt + Code Editor + Sandbox Terminal -->
    <div v-if="currentLab" class="lg:col-span-8 space-y-4">
      <div class="rounded-2xl border border-slate-800 bg-[#101521] p-5 space-y-3">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <h3 class="text-base font-bold text-white">{{ currentLab.title }}</h3>
          <div class="flex items-center gap-2">
            <button
              v-if="currentLab.hint && !currentLab.independent_retest"
              @click="showHint = !showHint"
              class="inline-flex items-center gap-1 rounded-lg border border-amber-500/30 bg-amber-500/10 px-2.5 py-1 text-xs font-medium text-amber-300 hover:bg-amber-500/20 cursor-pointer"
            >
              <Lightbulb class="h-3.5 w-3.5" />
              <span>{{ showHint ? '收起提示' : '查看提示 (标记训练辅助)' }}</span>
            </button>
            <span
              v-else-if="currentLab.independent_retest"
              class="inline-flex items-center gap-1 rounded-lg border border-cyan-500/30 bg-cyan-500/10 px-2.5 py-1 text-xs font-medium text-cyan-300"
            >
              <Shield class="h-3.5 w-3.5" />
              <span>零提示独立认证模式</span>
            </span>
          </div>
        </div>
        <p class="whitespace-pre-line text-xs leading-relaxed text-slate-300">{{ currentLab.prompt }}</p>
        <div v-if="showHint && currentLab.hint" class="rounded-xl border border-amber-500/30 bg-amber-500/10 p-3 text-xs text-amber-200">
          提示：{{ currentLab.hint }}
        </div>
      </div>

      <!-- Code Editor Card -->
      <div class="rounded-2xl border border-slate-800 bg-[#0B0F17] overflow-hidden shadow-xl">
        <div class="flex items-center justify-between border-b border-slate-800 bg-slate-900/70 px-4 py-2.5">
          <span class="font-mono text-xs text-slate-300">solution.py · Python 3.12 受限隔离沙盒</span>
          <div class="flex items-center gap-2">
            <button
              @click="code = currentLab.starter; runResult = null"
              class="inline-flex items-center gap-1 rounded-lg border border-slate-700 px-2.5 py-1 text-xs text-slate-300 hover:bg-slate-800 cursor-pointer"
            >
              <RotateCcw class="h-3.5 w-3.5" />
              <span>重置 Buggy 初始代码</span>
            </button>
            <button
              @click="runSandbox"
              :disabled="running"
              class="inline-flex items-center gap-1.5 rounded-lg bg-emerald-500 px-4 py-1.5 text-xs font-semibold text-slate-950 hover:bg-emerald-400 disabled:opacity-50 cursor-pointer"
            >
              <Loader2 v-if="running" class="h-3.5 w-3.5 animate-spin" />
              <Play v-else class="h-3.5 w-3.5" />
              <span>{{ running ? '沙盒运行中...' : '运行隔离测试' }}</span>
            </button>
          </div>
        </div>

        <textarea
          v-model="code"
          @keydown="handleTabKey"
          spellcheck="false"
          rows="13"
          class="code-editor w-full bg-[#090C12] p-4 text-xs leading-6 text-emerald-100 focus:outline-none resize-y"
        />
      </div>

      <!-- Terminal Result Output -->
      <div v-if="runResult || runError" class="rounded-2xl border border-slate-800 bg-[#0D111A] p-4 space-y-3">
        <div class="flex items-center justify-between">
          <div class="flex items-center gap-2 text-xs font-semibold">
            <Terminal class="h-4 w-4 text-slate-400" />
            <span v-if="runError" class="text-rose-400">{{ runError }}</span>
            <span v-else-if="runResult?.passed" class="text-emerald-300">ALL TESTS PASSED · {{ runResult.feedback }}</span>
            <span v-else class="text-rose-300">TESTS FAILED · {{ runResult?.feedback }}</span>
          </div>
          <span v-if="runResult" class="font-mono text-[11px] text-slate-500">execution: {{ runResult.execution }}</span>
        </div>

        <div v-if="runResult?.tests?.length" class="space-y-2">
          <div
            v-for="(t, i) in runResult.tests"
            :key="i"
            class="rounded-xl border px-3 py-2 text-xs"
            :class="t.passed ? 'border-emerald-500/25 bg-emerald-500/5' : 'border-rose-500/30 bg-rose-500/10'"
          >
            <div class="flex items-center gap-2 font-medium">
              <CheckCircle2 v-if="t.passed" class="h-3.5 w-3.5 text-emerald-400" />
              <XCircle v-else class="h-3.5 w-3.5 text-rose-400" />
              <span :class="t.passed ? 'text-emerald-200' : 'text-rose-200'">{{ t.name }}</span>
            </div>
            <div v-if="!t.passed && t.expected_preview" class="mt-1.5 font-mono text-[11px] space-y-0.5 pl-5">
              <div class="text-emerald-300/90">Expected: {{ t.expected_preview }}</div>
              <div class="text-rose-300/90">Actual:   {{ t.actual_preview }}</div>
            </div>
          </div>
        </div>
        <pre v-if="runResult?.output" class="overflow-x-auto rounded-lg bg-black/50 p-3 font-mono text-[11px] text-rose-300">{{ runResult.output }}</pre>
      </div>
    </div>
  </div>
</template>
