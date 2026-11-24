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
  Award,
  ArrowRight,
  Sparkles,
} from 'lucide-vue-next'
import { api, type MiniAgentLab, type LabRunResult } from '../api'

const props = defineProps<{
  missionId: string
  passedLabIds: string[]
}>()

const emit = defineEmits<{
  (e: 'state-updated'): void
  (e: 'navigate', tab: string): void
}>()

const labs = ref<MiniAgentLab[]>([])
const activeFamily = ref<string>('all')
const activeLabId = ref('')
const code = ref('')
const showHint = ref(false)
const usedHintForCurrent = ref(false)
const running = ref(false)
const runResult = ref<LabRunResult | null>(null)
const runError = ref('')

const familyTabs = [
  { id: 'all', label: '全部 16 题' },
  { id: 'tool_calling', label: 'Tool Router' },
  { id: 'rag', label: 'RAG 引用闭环' },
  { id: 'worker_reliability', label: '幂等与并发' },
  { id: 'eval_safety', label: 'Eval 评测安全' },
]

onMounted(async () => {
  const res = await api.listLabs()
  labs.value = res.labs
  if (labs.value.length > 0) {
    selectLab(labs.value[0])
  }
})

const filteredLabs = computed(() => {
  if (activeFamily.value === 'all') return labs.value
  return labs.value.filter((l) => l.skill_id === activeFamily.value)
})

const currentLab = computed(() => labs.value.find((l) => l.id === activeLabId.value) || null)

function isPassed(labId: string) {
  return props.passedLabIds.includes(labId)
}

function selectLab(lab: MiniAgentLab) {
  activeLabId.value = lab.id
  code.value = lab.starter
  showHint.value = false
  usedHintForCurrent.value = false
  runResult.value = null
  runError.value = ''
}

function toggleHint() {
  showHint.value = !showHint.value
  if (showHint.value) {
    usedHintForCurrent.value = true
  }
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
    runResult.value = await api.runLab(
      currentLab.value.id,
      code.value,
      props.missionId || null,
      usedHintForCurrent.value,
    )
    emit('state-updated')
  } catch (err: any) {
    runError.value = err?.message || '沙盒执行失败'
  } finally {
    running.value = false
  }
}

function trackStatusLabel(status: string) {
  if (status === 'certified') return '独立认证已通过 (SPRT Certified)'
  if (status === 'needs_remediation') return '建议回到故障训练巩固'
  if (status === 'in_progress') return '认证样本累积中'
  return '待独立复测'
}
</script>

<template>
  <div class="grid gap-5 lg:grid-cols-12">
    <!-- Left Sidebar: Lab Catalog -->
    <div class="lg:col-span-4 space-y-3">
      <div class="rounded-2xl border border-slate-800 bg-[#101521] p-4 space-y-3">
        <div class="flex items-center justify-between gap-2">
          <div class="flex items-center gap-2 text-sm font-bold text-white">
            <FlaskConical class="h-4 w-4 text-emerald-400" />
            <span>Mini-Agent 4×4 真沙盒实验台</span>
          </div>
          <span class="rounded-full border border-emerald-500/30 bg-emerald-500/10 px-2 py-0.5 font-mono text-[10px] text-emerald-300">
            已通 {{ passedLabIds.length }}/{{ labs.length }}
          </span>
        </div>
        <p class="text-xs text-slate-400 leading-relaxed">
          覆盖 4 大核心工程域 ×（1 道带 Bug 训练题 + 3 道零提示独立复测），通过即实时写入 SQLite 并推进 BORA 3.0 SPRT 认证轨。
        </p>
        <div class="flex flex-wrap gap-1.5">
          <button
            v-for="tab in familyTabs"
            :key="tab.id"
            @click="activeFamily = tab.id"
            class="rounded-lg border px-2 py-1 text-[11px] font-medium transition cursor-pointer"
            :class="
              activeFamily === tab.id
                ? 'border-emerald-400/50 bg-emerald-500/15 text-emerald-200'
                : 'border-slate-800 bg-[#090C12] text-slate-400 hover:text-slate-200'
            "
          >
            {{ tab.label }}
          </button>
        </div>
      </div>

      <div class="space-y-2 max-h-[600px] overflow-y-auto pr-1">
        <button
          v-for="lab in filteredLabs"
          :key="lab.id"
          @click="selectLab(lab)"
          class="w-full text-left rounded-xl border p-3.5 transition cursor-pointer"
          :class="
            activeLabId === lab.id
              ? 'border-emerald-400/60 bg-emerald-500/10'
              : isPassed(lab.id)
                ? 'border-emerald-500/25 bg-[#101521] hover:border-emerald-500/40'
                : 'border-slate-800/90 bg-[#101521] hover:border-slate-700'
          "
        >
          <div class="flex items-center justify-between gap-2">
            <div class="flex items-center gap-1.5">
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
              <span
                v-if="isPassed(lab.id)"
                class="inline-flex items-center gap-0.5 rounded bg-emerald-500/15 border border-emerald-500/30 px-1.5 py-0.5 text-[10px] font-semibold text-emerald-300"
              >
                <CheckCircle2 class="h-3 w-3" />
                已通过
              </span>
            </div>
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
          <div class="flex items-center gap-2">
            <h3 class="text-base font-bold text-white">{{ currentLab.title }}</h3>
            <span
              v-if="isPassed(currentLab.id)"
              class="inline-flex items-center gap-1 rounded-full bg-emerald-500/15 border border-emerald-500/30 px-2 py-0.5 text-[11px] font-semibold text-emerald-300"
            >
              <CheckCircle2 class="h-3 w-3" />
              已存档通过
            </span>
          </div>
          <div class="flex items-center gap-2">
            <button
              v-if="currentLab.hint && !currentLab.independent_retest"
              @click="toggleHint"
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
              <span>零提示独立认证模式 · 记入 SPRT</span>
            </span>
          </div>
        </div>
        <p class="whitespace-pre-line text-xs leading-relaxed text-slate-300">{{ currentLab.prompt }}</p>
        <div v-if="showHint && currentLab.hint" class="rounded-xl border border-amber-500/30 bg-amber-500/10 p-3 text-xs text-amber-200">
          提示（已标记为辅导辅助，仅更新辅导轨不污染认证轨）：{{ currentLab.hint }}
        </div>
      </div>

      <!-- Code Editor Card -->
      <div class="rounded-2xl border border-slate-800 bg-[#0B0F17] overflow-hidden shadow-xl">
        <div class="flex items-center justify-between border-b border-slate-800 bg-slate-900/70 px-4 py-2.5">
          <span class="font-mono text-xs text-slate-300">solution.py · Python 受限隔离沙盒 (无网络/无文件逃逸)</span>
          <div class="flex items-center gap-2">
            <button
              @click="code = currentLab.starter; runResult = null"
              class="inline-flex items-center gap-1 rounded-lg border border-slate-700 px-2.5 py-1 text-xs text-slate-300 hover:bg-slate-800 cursor-pointer"
            >
              <RotateCcw class="h-3.5 w-3.5" />
              <span>重置初始代码</span>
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
          rows="14"
          class="code-editor w-full bg-[#090C12] p-4 text-xs leading-6 text-emerald-100 focus:outline-none resize-y"
        />
      </div>

      <!-- Live BORA 3.0 SPRT Update Banner -->
      <div
        v-if="runResult?.skill_track_update"
        class="rounded-2xl border p-4 flex flex-wrap items-center justify-between gap-3"
        :class="
          runResult.skill_track_update.status === 'certified'
            ? 'border-emerald-400/50 bg-emerald-500/15'
            : 'border-cyan-500/35 bg-cyan-500/10'
        "
      >
        <div class="flex items-start gap-3">
          <Award
            class="h-5 w-5 shrink-0 mt-0.5"
            :class="runResult.skill_track_update.status === 'certified' ? 'text-emerald-300' : 'text-cyan-300'"
          />
          <div class="space-y-1">
            <div class="flex flex-wrap items-center gap-2 text-xs font-bold text-white">
              <span>BORA 3.0 实时同步 · {{ runResult.skill_track_update.label }}</span>
              <span
                class="rounded-full px-2 py-0.5 text-[10px] font-semibold"
                :class="
                  runResult.skill_track_update.status === 'certified'
                    ? 'bg-emerald-500/25 text-emerald-200'
                    : 'bg-cyan-500/20 text-cyan-200'
                "
              >
                {{ trackStatusLabel(runResult.skill_track_update.status) }}
              </span>
            </div>
            <div class="font-mono text-[11px] text-slate-300">
              洁净认证通过 {{ runResult.skill_track_update.clean_correct }}/{{
                runResult.skill_track_update.clean_correct + runResult.skill_track_update.clean_incorrect
              }}
              · SPRT LLR {{ runResult.skill_track_update.sprt_llr > 0 ? '+' : '' }}{{ runResult.skill_track_update.sprt_llr }}
              (阈值 +{{ runResult.skill_track_update.sprt_bounds[1] }})
              · 污染拦截 {{ runResult.skill_track_update.contaminated_count }} 次
            </div>
          </div>
        </div>
        <button
          @click="emit('navigate', 'bora')"
          class="inline-flex items-center gap-1 rounded-xl border border-white/15 bg-white/10 px-3 py-1.5 text-xs font-semibold text-white hover:bg-white/20 cursor-pointer"
        >
          <Sparkles class="h-3.5 w-3.5" />
          <span>查看 BORA 驾驶舱</span>
          <ArrowRight class="h-3.5 w-3.5" />
        </button>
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
