<script setup lang="ts">
import { ref, computed, onMounted } from 'vue'
import {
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
  { id: 'rag', label: 'RAG 引用' },
  { id: 'worker_reliability', label: '幂等并发' },
  { id: 'eval_safety', label: 'Eval 安全' },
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
  if (showHint.value) usedHintForCurrent.value = true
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
  <div class="space-y-4">
    <!-- Slim Header -->
    <div class="flex flex-wrap items-end justify-between gap-3 pb-3 border-b border-white/[0.07]">
      <div class="space-y-0.5">
        <h1 class="text-[18px] font-semibold tracking-tight text-[#ECECEF]">Mini-Agent 4×4 真沙盒实验台</h1>
        <p class="text-xs text-[#8E8E98]">
          4 大工程域 ×（1 道带 Bug 故障训练 + 3 道零提示独立复测），通过即写入账本并实时推进 BORA 3.0 SPRT 认证。
        </p>
      </div>
      <div class="flex flex-wrap items-center gap-1 rounded-md border border-white/[0.08] bg-[#141416] p-0.5">
        <button
          v-for="tab in familyTabs"
          :key="tab.id"
          @click="activeFamily = tab.id"
          class="rounded px-2.5 py-1 text-[11px] transition cursor-pointer"
          :class="
            activeFamily === tab.id
              ? 'bg-white/[0.09] text-[#ECECEF] font-medium'
              : 'text-[#8E8E98] hover:text-[#ECECEF]'
          "
        >
          {{ tab.label }}
        </button>
      </div>
    </div>

    <div class="grid gap-5 lg:grid-cols-12 items-start">
      <!-- Left Catalog Rail -->
      <div class="lg:col-span-4 rounded-lg border border-white/[0.08] bg-[#141416] overflow-hidden">
        <div class="flex items-center justify-between border-b border-white/[0.07] px-3.5 py-2 text-[11px] font-mono text-[#71717A]">
          <span>LAB CATALOG</span>
          <span class="tabular-nums text-[#34D399]">{{ passedLabIds.length }}/{{ labs.length }} passed</span>
        </div>

        <div class="divide-y divide-white/[0.05] max-h-[640px] overflow-y-auto">
          <button
            v-for="lab in filteredLabs"
            :key="lab.id"
            @click="selectLab(lab)"
            class="w-full text-left px-3.5 py-3 transition-colors cursor-pointer"
            :class="
              activeLabId === lab.id
                ? 'bg-white/[0.06] border-l-2 border-l-[#9D8DF8]'
                : 'hover:bg-white/[0.025]'
            "
          >
            <div class="flex items-center justify-between gap-2">
              <div class="flex items-center gap-1.5 text-[10px]">
                <span
                  class="rounded border border-white/[0.08] bg-[#1C1C20] px-1.5 py-0.2"
                  :class="lab.independent_retest ? 'text-[#C4B5FD]' : 'text-[#9A9AA3]'"
                >
                  {{ lab.independent_retest ? '独立复测 · SPRT' : '故障训练' }}
                </span>
                <span v-if="isPassed(lab.id)" class="inline-flex items-center gap-0.5 text-[#34D399]">
                  <CheckCircle2 class="h-3 w-3" /> 已通
                </span>
              </div>
              <span class="font-mono text-[10px] tabular-nums text-[#63636C]">{{ lab.test_count }}t · {{ lab.expected_minutes }}m</span>
            </div>
            <div class="mt-1.5 text-[12.5px] font-medium text-[#ECECEF]">{{ lab.title }}</div>
            <div class="mt-0.5 text-[11px] text-[#71717A]">{{ lab.skill }}</div>
          </button>
        </div>
      </div>

      <!-- Right Editor & Sandbox Terminal -->
      <div v-if="currentLab" class="lg:col-span-8 space-y-4">
        <div class="rounded-lg border border-white/[0.08] bg-[#161618] p-4 space-y-3">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <div class="flex items-center gap-2">
              <h3 class="text-[15px] font-semibold text-[#ECECEF]">{{ currentLab.title }}</h3>
              <span
                v-if="isPassed(currentLab.id)"
                class="inline-flex items-center gap-1 rounded border border-[#34D399]/30 bg-[#34D399]/10 px-2 py-0.5 text-[10px] font-medium text-[#6EE7B7]"
              >
                <CheckCircle2 class="h-3 w-3" /> 已通过
              </span>
            </div>
            <div class="flex items-center gap-2">
              <button
                v-if="currentLab.hint && !currentLab.independent_retest"
                @click="toggleHint"
                class="inline-flex items-center gap-1 rounded-md border border-white/[0.09] bg-[#1C1C20] px-2.5 py-1 text-[11px] text-[#EAB308] hover:border-white/[0.18] cursor-pointer"
              >
                <Lightbulb class="h-3 w-3" />
                <span>{{ showHint ? '收起提示' : '查看提示 (标记训练辅助)' }}</span>
              </button>
              <span
                v-else-if="currentLab.independent_retest"
                class="inline-flex items-center gap-1 rounded-md border border-white/[0.08] bg-[#1C1C20] px-2.5 py-1 text-[11px] text-[#C4B5FD]"
              >
                <Shield class="h-3 w-3 text-[#9D8DF8]" />
                <span>零提示独立认证 · 记入 SPRT</span>
              </span>
            </div>
          </div>
          <p class="whitespace-pre-line text-xs leading-relaxed text-[#A1A1AA]">{{ currentLab.prompt }}</p>
          <div v-if="showHint && currentLab.hint" class="rounded-md border border-[#EAB308]/30 bg-[#EAB308]/[0.06] p-3 text-xs text-[#FDE047]">
            提示（已标记辅导辅助，不污染认证轨）：{{ currentLab.hint }}
          </div>
        </div>

        <!-- Code Editor -->
        <div class="rounded-lg border border-white/[0.08] bg-[#0B0B0D] overflow-hidden">
          <div class="flex items-center justify-between border-b border-white/[0.07] bg-[#161618] px-3.5 py-2">
            <span class="font-mono text-xs text-[#A1A1AA]">solution.py <span class="text-[#52525B]">·</span> Python 隔离沙盒</span>
            <div class="flex items-center gap-2">
              <button
                @click="code = currentLab.starter; runResult = null"
                class="inline-flex items-center gap-1 rounded-md border border-white/[0.09] bg-[#1C1C20] px-2.5 py-1 text-xs text-[#A1A1AA] hover:text-[#ECECEF] cursor-pointer"
              >
                <RotateCcw class="h-3 w-3" />
                <span>重置</span>
              </button>
              <button
                @click="runSandbox"
                :disabled="running"
                class="inline-flex items-center gap-1.5 rounded-md bg-[#ECECEF] px-3.5 py-1 text-xs font-semibold text-[#0E0E10] hover:bg-white disabled:opacity-50 cursor-pointer"
              >
                <Loader2 v-if="running" class="h-3.5 w-3.5 animate-spin" />
                <Play v-else class="h-3.5 w-3.5" />
                <span>{{ running ? '运行中...' : '运行隔离测试' }}</span>
              </button>
            </div>
          </div>

          <textarea
            v-model="code"
            @keydown="handleTabKey"
            spellcheck="false"
            rows="14"
            class="code-editor w-full bg-[#0B0B0D] p-4 text-xs leading-6 text-[#E4E4E7] focus:outline-none resize-y"
          />
        </div>

        <!-- Live BORA 3.0 SPRT Update Strip -->
        <div
          v-if="runResult?.skill_track_update"
          class="rounded-lg border border-white/[0.09] border-l-2 bg-[#161618] p-4 flex flex-wrap items-center justify-between gap-3"
          :class="runResult.skill_track_update.status === 'certified' ? 'border-l-[#34D399]' : 'border-l-[#9D8DF8]'"
        >
          <div class="flex items-start gap-2.5">
            <Award
              class="h-4 w-4 shrink-0 mt-0.5"
              :class="runResult.skill_track_update.status === 'certified' ? 'text-[#34D399]' : 'text-[#9D8DF8]'"
            />
            <div class="space-y-1">
              <div class="flex flex-wrap items-center gap-2 text-xs font-medium text-[#ECECEF]">
                <span>BORA 3.0 实时同步 · {{ runResult.skill_track_update.label }}</span>
                <span class="rounded border border-white/[0.08] bg-[#1C1C20] px-1.5 py-0.2 text-[10px] text-[#C4B5FD]">
                  {{ trackStatusLabel(runResult.skill_track_update.status) }}
                </span>
              </div>
              <div class="font-mono text-[11px] tabular-nums text-[#8E8E98]">
                洁净 {{ runResult.skill_track_update.clean_correct }}/{{
                  runResult.skill_track_update.clean_correct + runResult.skill_track_update.clean_incorrect
                }}
                · SPRT LLR {{ runResult.skill_track_update.sprt_llr > 0 ? '+' : '' }}{{ runResult.skill_track_update.sprt_llr }}
                (阈值 +{{ runResult.skill_track_update.sprt_bounds[1] }})
                · 污染拦截 {{ runResult.skill_track_update.contaminated_count }}
              </div>
            </div>
          </div>
          <button
            @click="emit('navigate', 'bora')"
            class="inline-flex items-center gap-1 rounded-md border border-white/[0.1] bg-[#1C1C20] px-2.5 py-1.5 text-xs text-[#ECECEF] hover:bg-white/[0.09] cursor-pointer"
          >
            <span>查看 BORA</span>
            <ArrowRight class="h-3 w-3" />
          </button>
        </div>

        <!-- Terminal Output -->
        <div v-if="runResult || runError" class="rounded-lg border border-white/[0.08] bg-[#111113] p-4 space-y-3">
          <div class="flex items-center justify-between">
            <div class="flex items-center gap-2 text-xs font-mono">
              <Terminal class="h-3.5 w-3.5 text-[#71717A]" />
              <span v-if="runError" class="text-[#FDA4AF]">{{ runError }}</span>
              <span v-else-if="runResult?.passed" class="text-[#34D399]">PASS · {{ runResult.feedback }}</span>
              <span v-else class="text-[#FDA4AF]">FAIL · {{ runResult?.feedback }}</span>
            </div>
            <span v-if="runResult" class="font-mono text-[10px] text-[#63636C]">{{ runResult.execution }}</span>
          </div>

          <div v-if="runResult?.tests?.length" class="divide-y divide-white/[0.05] rounded-md border border-white/[0.07] bg-[#0B0B0D]">
            <div v-for="(t, i) in runResult.tests" :key="i" class="px-3 py-2 text-xs">
              <div class="flex items-center gap-2 font-medium">
                <CheckCircle2 v-if="t.passed" class="h-3.5 w-3.5 text-[#34D399]" />
                <XCircle v-else class="h-3.5 w-3.5 text-[#F43F5E]" />
                <span :class="t.passed ? 'text-[#D4D4D8]' : 'text-[#FECDD3]'">{{ t.name }}</span>
              </div>
              <div v-if="!t.passed && t.expected_preview" class="mt-1.5 font-mono text-[11px] space-y-0.5 pl-5">
                <div class="text-[#6EE7B7]">Expected: {{ t.expected_preview }}</div>
                <div class="text-[#FDA4AF]">Actual:   {{ t.actual_preview }}</div>
              </div>
            </div>
          </div>
          <pre v-if="runResult?.output" class="overflow-x-auto rounded-md bg-[#0B0B0D] border border-white/[0.06] p-3 font-mono text-[11px] text-[#FDA4AF]">{{ runResult.output }}</pre>
        </div>
      </div>
    </div>
  </div>
</template>
