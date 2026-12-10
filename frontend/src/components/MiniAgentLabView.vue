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
import { executionModeLabel, trackStatusLabel } from '../i18n'
import CodeEditor from './CodeEditor.vue'

const props = defineProps<{
  passedLabIds: string[]
  attemptedLabIds: string[]
  initialLabId?: string
  challengeLabId?: string
  submitLab: (id: string, source: string, hinted: boolean, complete: boolean) => Promise<LabRunResult>
}>()

const emit = defineEmits<{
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
const drafts = new Map<string, { source: string; hinted: boolean }>()

const familyTabs = computed(() => {
  const names = new Map<string, string>()
  for (const lab of labs.value) {
    if (!names.has(lab.skill_id)) names.set(lab.skill_id, lab.skill)
  }
  return [{ id: 'all', label: '全部' }, ...Array.from(names, ([id, label]) => ({ id, label }))]
})

onMounted(async () => {
  const res = await api.listLabs()
  labs.value = res.labs
  const initial = props.initialLabId ? labs.value.find(lab => lab.id === props.initialLabId) : labs.value[0]
  if (initial) {
    if (props.initialLabId) activeFamily.value = initial.skill_id
    selectLab(initial)
  }
})

const filteredLabs = computed(() => {
  if (activeFamily.value === 'all') return labs.value
  return labs.value.filter((l) => l.skill_id === activeFamily.value)
})

const currentLab = computed(() => labs.value.find((l) => l.id === activeLabId.value) || null)
const nextRetest = computed(() => labs.value.find(l => l.independent_retest &&
  l.family_id === currentLab.value?.family_id && l.id !== activeLabId.value && !props.attemptedLabIds.includes(l.id)))

function selectFamily(id: string) {
  activeFamily.value = id
  if (filteredLabs.value.length && !filteredLabs.value.some(lab => lab.id === activeLabId.value)) {
    selectLab(filteredLabs.value[0])
  }
}

function isPassed(labId: string) {
  return props.passedLabIds.includes(labId)
}

function selectLab(lab: MiniAgentLab) {
  if (running.value || lab.id === activeLabId.value) return
  if (activeLabId.value) drafts.set(activeLabId.value, { source: code.value, hinted: usedHintForCurrent.value })
  const draft = drafts.get(lab.id)
  activeLabId.value = lab.id
  code.value = draft?.source ?? lab.starter
  showHint.value = false
  usedHintForCurrent.value = draft?.hinted ?? false
  runResult.value = null
  runError.value = ''
}

function toggleHint() {
  showHint.value = !showHint.value
  if (showHint.value) usedHintForCurrent.value = true
}

async function runSandbox(complete = false) {
  if (running.value || !currentLab.value || !code.value.trim()) return
  running.value = true
  runResult.value = null
  runError.value = ''
  try {
    runResult.value = await props.submitLab(
      currentLab.value.id,
      code.value,
      usedHintForCurrent.value,
      complete,
    )
  } catch (err: any) {
    runError.value = err?.message || '沙盒执行失败'
  } finally {
    running.value = false
  }
}
</script>

<template>
  <!-- True Lightweight Web IDE 3-Pane Layout -->
  <div class="flex-1 min-h-0 flex flex-col lg:flex-row overflow-hidden">
    <!-- Left Pane: Compact Lab Catalog Rail (292px so all 5 filter tabs sit cleanly on 1 line) -->
    <aside class="lg:w-[292px] shrink-0 border-b lg:border-b-0 lg:border-r border-white/[0.075] bg-[#141417] flex flex-col max-h-[260px] lg:max-h-none overflow-hidden">
      <div class="px-3 py-2 border-b border-white/[0.06] flex items-center justify-between text-[11.5px] shrink-0">
        <span class="font-medium text-[#EAEAEF]">实验目录</span>
        <span class="font-mono text-[11px] tabular-nums text-[#7DD4AE]">已通过 {{ passedLabIds.length }}/{{ labs.length }}</span>
      </div>

      <div class="px-2 py-1.5 border-b border-white/[0.06] flex items-center gap-0.5 overflow-x-auto shrink-0">
        <button
          v-for="tab in familyTabs"
          :key="tab.id"
          @click="selectFamily(tab.id)"
          :disabled="running"
          class="rounded px-1.5 py-0.5 text-[11px] whitespace-nowrap transition cursor-pointer"
          :class="
            activeFamily === tab.id
              ? 'bg-white/[0.09] text-[#EAEAEF] font-medium'
              : 'text-[#70707C] hover:text-[#EAEAEF]'
          "
        >
          {{ tab.label }}
        </button>
      </div>

      <div class="flex-1 overflow-y-auto divide-y divide-white/[0.045]">
        <button
          v-for="lab in filteredLabs"
          :key="lab.id"
          @click="selectLab(lab)"
          :disabled="running"
          class="w-full text-left px-3 py-2.5 transition-colors cursor-pointer relative"
          :class="activeLabId === lab.id ? 'bg-white/[0.065]' : 'hover:bg-white/[0.025]'"
        >
          <span
            v-if="activeLabId === lab.id"
            class="absolute left-0 top-1.5 bottom-1.5 w-[2px] bg-[#8B7CF6]"
          />
          <div class="flex items-center justify-between gap-2 text-[10.5px] min-w-0">
            <span class="flex items-center gap-1.5 min-w-0 truncate">
              <span class="truncate" :class="lab.independent_retest ? 'text-[#B6A8FA]' : 'text-[#70707C]'">
                {{ lab.independent_retest ? '独立认证复测' : '故障修复训练' }}
              </span>
              <CheckCircle2 v-if="isPassed(lab.id)" class="h-3 w-3 shrink-0 text-[#4FBC8D]" />
            </span>
            <span class="shrink-0 text-[#52525C] tabular-nums whitespace-nowrap">{{ lab.test_count }} 用例 · {{ lab.expected_minutes }} 分钟</span>
          </div>
          <div class="mt-1 text-[12px] font-medium text-[#EAEAEF] leading-snug break-words">{{ lab.title }}</div>
          <div class="mt-0.5 text-[11px] text-[#62626D] truncate">{{ lab.skill }}</div>
        </button>
      </div>
    </aside>

    <!-- Right Workspace: Prompt + Line-Numbered CodeEditor + Docked Terminal -->
    <p v-if="initialLabId && !currentLab && labs.length" class="p-4 text-sm">推荐的练习已不在当前目录，请重新选择。</p>
    <div v-if="currentLab" class="flex-1 min-w-0 min-h-0 flex flex-col overflow-hidden bg-[#111113]">
      <!-- Top Problem Brief -->
      <div class="shrink-0 border-b border-white/[0.07] bg-[#141417]/50 px-5 py-3.5 space-y-2 max-h-[210px] overflow-y-auto">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <div class="flex items-center gap-2">
            <h2 class="text-[14px] font-semibold text-[#EAEAEF]">{{ currentLab.title }}</h2>
            <span v-if="isPassed(currentLab.id)" class="inline-flex items-center gap-1 text-[11px] text-[#7DD4AE]">
              <CheckCircle2 class="h-3 w-3" /> 已通过
            </span>
          </div>
          <div class="flex items-center gap-2 text-[11px]">
            <button
              v-if="currentLab.hint && !currentLab.independent_retest"
              @click="toggleHint"
              class="inline-flex items-center gap-1 rounded-md btn-secondary px-2 py-0.5 text-[#E7C178] cursor-pointer"
            >
              <Lightbulb class="h-3 w-3" />
              <span>{{ showHint ? '收起提示' : '查看提示（记入训练辅助）' }}</span>
            </button>
            <span
              v-else-if="currentLab.independent_retest"
              class="inline-flex items-center gap-1 text-[#C4B5FD]"
            >
              <Shield class="h-3 w-3 text-[#8B7CF6]" />
              <span>零提示独立认证模式</span>
            </span>
          </div>
        </div>
        <p class="whitespace-pre-line text-[12.5px] leading-relaxed text-[#A4A4AF]">{{ currentLab.prompt }}</p>
        <div v-if="showHint && currentLab.hint" class="border-l-2 border-[#D9A74A] bg-[#D9A74A]/[0.06] px-3 py-1.5 text-xs text-[#E7C178]">
          提示（已标记辅导辅助，不污染独立认证轨）：{{ currentLab.hint }}
        </div>
      </div>

      <!-- Middle Real Line-Numbered Code Editor -->
      <div class="flex-1 min-h-[220px] flex flex-col overflow-hidden">
        <CodeEditor
          v-model="code"
          filename="solution.py"
          language-label="Python 隔离沙盒"
          @run="runSandbox()"
        >
          <template #actions>
            <span class="hidden sm:inline text-[10.5px] text-[#62626D]">Ctrl+Enter 运行</span>
            <button
              @click="code = currentLab.starter; runResult = null"
              :disabled="running"
              class="inline-flex items-center gap-1 rounded btn-secondary px-2 py-0.5 text-[11px] cursor-pointer"
            >
              <RotateCcw class="h-3 w-3" />
              <span>重置代码</span>
            </button>
            <button
              @click="runSandbox()"
              :disabled="running"
              class="inline-flex items-center gap-1 rounded btn-primary px-3 py-0.5 text-[11px] font-medium disabled:opacity-50 cursor-pointer"
            >
              <Loader2 v-if="running" class="h-3 w-3 animate-spin" />
              <Play v-else class="h-3 w-3" />
              <span>{{ running ? '运行中...' : '运行测试' }}</span>
            </button>
            <button v-if="currentLab.id === challengeLabId" :disabled="running" class="rounded btn-primary px-2 py-1 text-[11px]" @click="runSandbox(true)">提交实战并回到面试</button>
          </template>
        </CodeEditor>
      </div>

      <!-- Bottom Docked Test Terminal + Live BORA Sync -->
      <div
        v-if="runResult || runError"
        class="shrink-0 max-h-[240px] overflow-y-auto border-t border-white/[0.08] bg-[#0E0E10] px-4 py-3 space-y-2.5"
      >
        <!-- BORA 3.0 Real-time Certification Sync Bar -->
        <div
          v-if="runResult?.skill_track_update"
          class="flex flex-wrap items-center justify-between gap-2 border-l-2 pl-3 py-1 text-xs"
          :style="{ borderColor: trackStatusLabel(runResult.skill_track_update.status).dot }"
        >
          <div class="flex flex-wrap items-center gap-2">
            <Award class="h-3.5 w-3.5 text-[#8B7CF6]" />
            <span class="text-[#EAEAEF] font-medium">BORA 3.0 同步 · {{ runResult.skill_track_update.label }}</span>
            <span :style="{ color: trackStatusLabel(runResult.skill_track_update.status).text }">
              {{ trackStatusLabel(runResult.skill_track_update.status).label }}
            </span>
            <span class="font-mono text-[11px] tabular-nums text-[#70707C]">
              洁净 {{ runResult.skill_track_update.clean_correct }}/{{
                runResult.skill_track_update.clean_correct + runResult.skill_track_update.clean_incorrect
              }} · 检验值 {{ runResult.skill_track_update.sprt_llr > 0 ? '+' : '' }}{{ runResult.skill_track_update.sprt_llr }}
            </span>
          </div>
          <button
            @click="emit('navigate', 'bora')"
            class="inline-flex items-center gap-1 text-[11px] text-[#9898A3] hover:text-[#EAEAEF] cursor-pointer"
          >
            <span>查看决策面板</span>
            <ArrowRight class="h-3 w-3" />
          </button>
        </div>

        <div class="flex items-center justify-between text-xs">
          <div class="flex items-center gap-2 font-medium">
            <Terminal class="h-3.5 w-3.5 text-[#62626D]" />
            <span v-if="runError" class="text-[#F29CA0]">{{ runError }}</span>
            <span v-else-if="runResult?.passed" class="text-[#7DD4AE]">测试全部通过 · {{ runResult.feedback }}</span>
            <span v-else class="text-[#F29CA0]">测试未通过 · {{ runResult?.feedback }}</span>
          </div>
          <span v-if="runResult" class="text-[11px] text-[#62626D]">沙盒状态：{{ executionModeLabel(runResult.execution) }}</span>
        </div>

        <div v-if="runResult?.execution === 'completed'" class="flex flex-wrap items-center gap-3 text-xs">
          <button v-if="nextRetest" class="rounded btn-secondary px-3 py-1.5"
            @click="selectLab(nextRetest)">开始本组下一道复测</button>
          <span v-else>本组复测均已提交。</span>
          <button class="text-[#C4B5FD] underline" @click="emit('navigate', 'report')">查看复测记录</button>
        </div>

        <div v-if="runResult?.tests?.length" class="divide-y divide-white/[0.05] border-t border-white/[0.06]">
          <div v-for="(t, i) in runResult.tests" :key="i" class="py-2 text-xs">
            <div class="flex items-center gap-2">
              <CheckCircle2 v-if="t.passed" class="h-3.5 w-3.5 text-[#4FBC8D] shrink-0" />
              <XCircle v-else class="h-3.5 w-3.5 text-[#E56B6F] shrink-0" />
              <span :class="t.passed ? 'text-[#D4D4DC]' : 'text-[#F29CA0]'">{{ t.name }}</span>
            </div>
            <div v-if="!t.passed && t.expected_preview" class="mt-1 pl-5 font-mono text-[11px] space-y-0.5">
              <div class="text-[#7DD4AE]">预期输出：{{ t.expected_preview }}</div>
              <div class="text-[#F29CA0]">实际输出：{{ t.actual_preview }}</div>
            </div>
          </div>
        </div>
        <pre v-if="runResult?.output" class="overflow-x-auto bg-[#0C0C0E] border border-white/[0.06] rounded p-2.5 font-mono text-[11px] text-[#F29CA0]">{{ runResult.output }}</pre>
      </div>
    </div>
  </div>
</template>
