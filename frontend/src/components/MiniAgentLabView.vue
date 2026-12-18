<script setup lang="ts">
import { ref, computed, onMounted, watch } from 'vue'
import InterviewPractice from './InterviewPractice.vue'
import type { InterviewSession } from '../api'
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
  interview?: InterviewSession | null
  missionId: string
  refresh: () => Promise<void>
  leaveInterviewLab: () => Promise<void>
  passedLabIds: string[]
  attemptedLabIds: string[]
  initialLabId?: string
  challengeLabId?: string
  challengeSource?: string
  challengeGoal?: string
  projectLab?: MiniAgentLab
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
const executing = ref(false)
const consulting = ref(false)
const running = computed(() => executing.value || consulting.value)
const practiceKey = computed(() => props.interview?.challenge ? 'pp_interview_draft:lab:' + props.interview.challenge.id : '')
watch([code, usedHintForCurrent], () => {
  if (!practiceKey.value || activeLabId.value !== props.challengeLabId) return
  sessionStorage.setItem(practiceKey.value, JSON.stringify({source:code.value,hinted:usedHintForCurrent.value}))
})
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
  labs.value = props.projectLab ? [props.projectLab, ...res.labs] : res.labs
  const chosen = props.challengeLabId || props.initialLabId
  if (practiceKey.value && props.challengeLabId) {
    const saved = sessionStorage.getItem(practiceKey.value)
    if (saved) drafts.set(props.challengeLabId, JSON.parse(saved))
  }
  const initial = chosen ? labs.value.find(lab => lab.id === chosen) : labs.value[0]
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
  code.value = draft?.source ?? (lab.id === props.challengeLabId ? props.challengeSource : undefined) ?? lab.starter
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
  executing.value = true
  const key = practiceKey.value
  runResult.value = null
  runError.value = ''
  try {
    runResult.value = await props.submitLab(
      currentLab.value.id,
      code.value,
      usedHintForCurrent.value,
      complete,
    )
    if (key && complete) sessionStorage.removeItem(key)
  } catch (err: any) {
    runError.value = err?.message || '沙盒执行失败'
  } finally {
    executing.value = false
  }
}
</script>

<template>
  <!-- True Lightweight Web IDE 3-Pane Layout -->
  <div class="lab-layout">
    <InterviewPractice v-if="interview?.challenge && challengeLabId" :session="interview" :mission-id="missionId"
      :source="code" :running="running" :refresh="refresh" :leave="leaveInterviewLab"
      @apply="code=$event;runResult=null" @busy="consulting=$event" @assisted="usedHintForCurrent=true"/>
    <aside v-else class="sheet lab-rail">
      <div class="px-3 py-2 border-b border-line flex items-center justify-between text-sm shrink-0">
        <span class="font-medium text-ink">实验目录</span>
        <span class="font-mono text-xs tabular-nums text-success">已通过 {{ passedLabIds.length }}/{{ labs.length }}</span>
      </div>

      <div class="px-3 pb-3 pt-2 border-b border-line">
        <select :value="activeFamily" :disabled="running" aria-label="筛选实战方向"
                class="w-full rounded-lg border border-edge bg-well p-2 text-sm"
                @change="selectFamily(($event.target as HTMLSelectElement).value)">
          <option v-for="tab in familyTabs" :key="tab.id" :value="tab.id">{{ tab.id === 'all' ? '全部方向' : tab.label }}</option>
        </select>
      </div>

      <div class="flex-1 overflow-y-auto divide-y divide-line">
        <button
          v-for="lab in filteredLabs"
          :key="lab.id"
          @click="selectLab(lab)"
          :disabled="running"
          class="w-full text-left px-3 py-2.5 transition-colors cursor-pointer relative"
          :class="activeLabId === lab.id ? 'bg-soft' : 'hover:bg-soft'"
        >
          <span
            v-if="activeLabId === lab.id"
            class="absolute left-0 top-1.5 bottom-1.5 w-[2px] bg-brand"
          />
          <div class="flex items-center justify-between gap-2 text-xs min-w-0">
            <span class="flex items-center gap-1.5 min-w-0 truncate">
              <span class="truncate" :class="lab.independent_retest ? 'text-brand' : 'text-muted'">
                {{ lab.id === projectLab?.id ? '本场指定核对' : lab.independent_retest ? '独立认证复测' : '故障修复训练' }}
              </span>
              <CheckCircle2 v-if="isPassed(lab.id)" class="h-3 w-3 shrink-0 text-success" />
            </span>
            <span class="shrink-0 text-muted tabular-nums whitespace-nowrap">{{ lab.test_count }} 用例 · {{ lab.expected_minutes }} 分钟</span>
          </div>
          <div class="mt-1 text-sm font-medium text-ink leading-snug break-words">{{ lab.title }}</div>
          <div class="mt-0.5 text-xs text-muted truncate">{{ lab.skill }}</div>
        </button>
      </div>
    </aside>

    <!-- Right Workspace: Prompt + Line-Numbered CodeEditor + Docked Terminal -->
    <p v-if="initialLabId && !currentLab && labs.length" class="p-4 text-sm">推荐的练习已不在当前目录，请重新选择。</p>
    <div v-if="currentLab" class="sheet lab-body">
      <!-- Top Problem Brief -->
      <div class="shrink-0 border-b border-line bg-paper px-5 py-4 space-y-3 max-h-[32vh] overflow-y-auto">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <div class="flex items-center gap-2">
            <h2 class="text-base font-semibold text-ink">{{ currentLab.title }}</h2>
            <span v-if="isPassed(currentLab.id)" class="inline-flex items-center gap-1 text-xs text-success">
              <CheckCircle2 class="h-3 w-3" /> 已通过
            </span>
          </div>
          <div class="flex items-center gap-2 text-xs">
            <button
              v-if="currentLab.hint && !currentLab.independent_retest"
              @click="toggleHint"
              class="inline-flex items-center gap-1 rounded-md btn-secondary px-2 py-0.5 text-amberink cursor-pointer"
            >
              <Lightbulb class="h-3 w-3" />
              <span>{{ showHint ? '收起提示' : '查看提示（记入训练辅助）' }}</span>
            </button>
            <span
              v-else-if="currentLab.independent_retest"
              class="inline-flex items-center gap-1 text-brand"
            >
              <Shield class="h-3 w-3 text-brand" />
              <span>零提示独立认证模式</span>
            </span>
          </div>
        </div>
        <p v-if="currentLab.id === challengeLabId" class="text-xs text-brand rounded-lg bg-mint p-3">
          {{ challengeGoal }}
          <span v-if="challengeSource">{{ code === challengeSource ? '已载入原文件，修改后将单独评价。' : '已修改，提交后不能用它裁决原判。' }}</span>
        </p>
        <p class="whitespace-pre-line text-sm leading-relaxed text-subtle"><template v-for="(part,i) in currentLab.prompt.split(/\x60([^\x60\n]+)\x60/g)" :key="i"><code v-if="i % 2" class="text-brand text-xs">{{ part }}</code><template v-else>{{ part }}</template></template></p>
        <div v-if="showHint && currentLab.hint" class="border-l-2 border-amberink bg-amberink/[0.06] px-3 py-1.5 text-xs text-amberink">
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
            <span class="hidden sm:inline text-xs text-muted">Ctrl+Enter 运行</span>
            <button
              @click="code = (currentLab.id === challengeLabId ? challengeSource : undefined) ?? currentLab.starter; runResult = null"
              :disabled="running"
              class="inline-flex items-center gap-1 rounded btn-secondary px-2 py-0.5 text-xs cursor-pointer"
            >
              <RotateCcw class="h-3 w-3" />
              <span>重置代码</span>
            </button>
            <button
              @click="runSandbox()"
              :disabled="running"
              :class="currentLab.id === challengeLabId ? 'btn-secondary' : 'btn-primary'"
              class="text-xs disabled:opacity-50"
            >
              <Loader2 v-if="running" class="h-3 w-3 animate-spin" />
              <Play v-else class="h-3 w-3" />
              <span>{{ running ? '运行中...' : '运行测试' }}</span>
            </button>
            <button v-if="currentLab.id === challengeLabId" :disabled="running" class="rounded btn-primary px-2 py-1 text-xs" @click="runSandbox(true)">提交实战并回到面试</button>
          </template>
        </CodeEditor>
      </div>

      <!-- Bottom Docked Test Terminal + Live BORA Sync -->
      <div
        v-if="runResult || runError"
        class="shrink-0 max-h-[240px] overflow-y-auto border-t border-line bg-canvas px-4 py-3 space-y-2.5"
      >
        <!-- BORA 3.0 Real-time Certification Sync Bar -->
        <div
          v-if="runResult?.skill_track_update"
          class="flex flex-wrap items-center justify-between gap-2 border-l-2 pl-3 py-1 text-xs"
          :style="{ borderColor: trackStatusLabel(runResult.skill_track_update.status).dot }"
        >
          <div class="flex flex-wrap items-center gap-2">
            <Award class="h-3.5 w-3.5 text-brand" />
            <span class="text-ink font-medium">BORA 3.0 同步 · {{ runResult.skill_track_update.label }}</span>
            <span :style="{ color: trackStatusLabel(runResult.skill_track_update.status).text }">
              {{ trackStatusLabel(runResult.skill_track_update.status).label }}
            </span>
            <span class="font-mono text-xs tabular-nums text-muted">
              洁净 {{ runResult.skill_track_update.clean_correct }}/{{
                runResult.skill_track_update.clean_correct + runResult.skill_track_update.clean_incorrect
              }} · 检验值 {{ runResult.skill_track_update.sprt_llr > 0 ? '+' : '' }}{{ runResult.skill_track_update.sprt_llr }}
            </span>
          </div>
          <button
            @click="emit('navigate', 'bora')"
            class="inline-flex items-center gap-1 text-xs text-subtle hover:text-ink cursor-pointer"
          >
            <span>查看决策面板</span>
            <ArrowRight class="h-3 w-3" />
          </button>
        </div>

        <div class="flex items-center justify-between text-xs">
          <div class="flex items-center gap-2 font-medium">
            <Terminal class="h-3.5 w-3.5 text-muted" />
            <span v-if="runError" class="text-warning">{{ runError }}</span>
            <span v-else-if="runResult?.passed" class="text-success">测试全部通过 · {{ runResult.feedback }}</span>
            <span v-else class="text-warning">测试未通过 · {{ runResult?.feedback }}</span>
          </div>
          <span v-if="runResult" class="text-xs text-muted">沙盒状态：{{ executionModeLabel(runResult.execution) }}</span>
        </div>

        <div v-if="!challengeLabId && runResult?.execution === 'completed'" class="flex flex-wrap items-center gap-3 text-xs">
          <button v-if="nextRetest" class="rounded btn-secondary px-3 py-1.5"
            @click="selectLab(nextRetest)">开始本组下一道复测</button>
          <span v-else>本组复测均已提交。</span>
          <button class="text-brand underline" @click="emit('navigate', 'report')">查看复测记录</button>
        </div>

        <div v-if="runResult?.tests?.length" class="divide-y divide-line border-t border-line">
          <div v-for="(t, i) in runResult.tests" :key="i" class="py-2 text-xs">
            <div class="flex items-center gap-2">
              <CheckCircle2 v-if="t.passed" class="h-3.5 w-3.5 text-success shrink-0" />
              <XCircle v-else class="h-3.5 w-3.5 text-warning shrink-0" />
              <span :class="t.passed ? 'text-body' : 'text-warning'">{{ t.name }}</span>
            </div>
            <div v-if="t.expected_preview" class="mt-1 pl-5 font-mono text-xs space-y-0.5">
              <div class="text-success">预期输出：{{ t.expected_preview }}</div>
              <div :class="t.passed ? 'text-success' : 'text-warning'">实际输出：{{ t.actual_preview }}</div>
            </div>
          </div>
        </div>
        <pre v-if="runResult?.output" class="overflow-x-auto bg-well border border-line rounded p-2.5 font-mono text-xs text-warning">{{ runResult.output }}</pre>
      </div>
    </div>
  </div>
</template>

<style scoped>
.lab-layout{display:grid;gap:16px;grid-template-columns:minmax(224px,24%) minmax(0,1fr);grid-template-rows:minmax(0,1fr);padding:18px;min-height:0;flex:1}
.lab-rail,.lab-body{display:flex;min-width:0;min-height:0;flex-direction:column;overflow:hidden}
.lab-rail button{padding:15px}
.lab-body{overflow-y:auto;overflow-wrap:anywhere}
@media(max-width:1000px),(max-height:620px){
  .lab-layout{display:flex;flex-direction:column;padding:12px;gap:12px;overflow-y:auto}
  .lab-rail{flex:none;max-height:224px}.lab-body{flex:none;min-height:560px}
  .lab-body>div:nth-child(2){flex:none;min-height:340px}
}
</style>
