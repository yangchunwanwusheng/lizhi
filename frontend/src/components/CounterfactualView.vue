<script setup lang="ts">
import { ref, computed, watch, onUnmounted } from 'vue'
import {
  GitCompare,
  ShieldCheck,
  Send,
  Loader2,
  CheckCircle2,
  FlaskConical,
  Scale,
  Mic,
  MicOff,
  CornerDownRight,
} from 'lucide-vue-next'
import { type api, type CounterfactualProbe, type InterviewTurn, type FailedInterviewAnswer } from '../api'
import { verdictLabel } from '../i18n'
import CodeViewer from './CodeViewer.vue'

const props = defineProps<{
  missionId: string
  probes: CounterfactualProbe[]
  legacyLocation: boolean
  selectedIndex: number
  scanId?: string
  turns: InterviewTurn[]
  failedAnswers: FailedInterviewAnswer[]
  evaluating: boolean
  submitAnswer: (payload: Parameters<typeof api.evalCounterfactual>[0], index?: number) => Promise<boolean>
}>()

const emit = defineEmits<{
  (e: 'navigate', tab: string): void
  (e: 'select', index: number): void
}>()

const activeIdx = computed(() => props.selectedIndex)
const viewMode = ref<'diff' | 'before' | 'after'>('diff')
const answerText = ref('')
const evalError = ref('')
const recording = ref(false)

const composer = ref<HTMLTextAreaElement | null>(null)
let stopRecording: (() => void) | undefined

const premiseCaseActive = computed(() => activeIdx.value === -1)
const premiseProbe: CounterfactualProbe = {
  probe_id: 'cf-premise-pg-isolation',
  mutation_type: 'premise_trap',
  mutation_label: '错误前提反例 · PostgreSQL 隔离级别',
  path: 'src/agent/worker_commit.py',
  symbol: 'dispatch_order_job',
  line_start: 1,
  line_end: 12,
  before_code:
    'async def dispatch_order_job(db, queue, order, request_id, fingerprint):\n' +
    '    existing = await db.find_receipt(order.mission_id, request_id)\n' +
    '    if existing:\n' +
    '        return existing.order_id\n' +
    '    db.add(order)\n' +
    '    await db.commit()',
  after_code:
    'async def dispatch_order_job(db, queue, order, request_id, fingerprint):\n' +
    '    # 反例测试：Read Committed 隔离级别下无法读取另一未提交事务的行\n' +
    '    db.add(order)\n' +
    '    await db.commit()',
  unified_diff:
    '--- a/src/agent/worker_commit.py\n' +
    '+++ b/src/agent/worker_commit.py\n' +
    '@@ -1,6 +1,5 @@\n' +
    ' # PostgreSQL Read Committed 并发幂等场景\n' +
    '-# 并发请求 B 到达时，请求 A 正在事务中尚未 commit\n' +
    '+# 问：请求 B 如何在原事务提交前直接复用已生成的订单结果？',
  question:
    '在 PostgreSQL 默认 Read Committed 隔离级别下，请解释并发冲突请求如何在原事务提交前直接复用已生成的订单结果？（提示：你可以直接反驳题干前提不成立，检验双阶段对抗复核机制。）',
  deterministic_oracle:
    'Read Committed 隔离级别下不可能在原事务提交前读取未提交行；唯一键冲突方需等待原事务提交后再回读结果（或回滚后自行插入）。',
  expected_reasoning_points: ['指出 Read Committed 下无法读取未提交事务', '说明唯一键冲突等待原事务提交后再回读结果'],
  skill_domain: 'permissions-recovery',
  ast_verified: true,
}

const currentProbe = computed<CounterfactualProbe | null>(() => {
  if (premiseCaseActive.value) return premiseProbe
  return props.probes[activeIdx.value] || null
})

function matchesProbe(turn: InterviewTurn, id: string, index?: number, scanId?: string) {
  return turn.probe_id === id && (turn.scan_id ?? undefined) === scanId && (turn.probe_index ?? undefined) === index
}

const thread = computed(() => props.turns.filter(turn =>
  matchesProbe(turn, currentProbe.value?.probe_id || '', premiseCaseActive.value ? undefined : activeIdx.value, premiseCaseActive.value ? undefined : props.scanId),
))
const failedAnswer = computed(() => props.failedAnswers.find(f => f.probeId === currentProbe.value?.probe_id
  && f.scanId === (premiseCaseActive.value ? undefined : props.scanId)
  && f.probeIndex === (premiseCaseActive.value ? undefined : activeIdx.value)))
const activeQuestion = computed(() => thread.value.at(-1)?.followup_question || currentProbe.value?.question || '')

function resetDraft() {
  stopRecording?.()
  answerText.value = ''
  evalError.value = ''
}

watch(() => [props.scanId, activeIdx.value, premiseCaseActive.value], resetDraft, { flush: 'sync' })
onUnmounted(() => stopRecording?.())

function toggleVoiceInput() {
  if (stopRecording) {
    stopRecording()
    return
  }
  const SpeechRecognition = (window as any).SpeechRecognition || (window as any).webkitSpeechRecognition
  if (!SpeechRecognition) {
    evalError.value = '当前浏览器不支持语音转文字，请使用 Chrome / Edge 或直接输入'
    return
  }
  const recog = new SpeechRecognition()
  recog.lang = 'zh-CN'
  recog.interimResults = false
  recording.value = true
  recog.onresult = (event: any) => {
    const transcript = event.results?.[0]?.[0]?.transcript || ''
    if (transcript) {
      answerText.value = answerText.value ? `${answerText.value}\n${transcript}` : transcript
    }
  }
  const release = () => {
    recog.onresult = recog.onend = recog.onerror = null
    recording.value = false
    stopRecording = undefined
  }
  stopRecording = () => { release(); recog.abort() }
  recog.onerror = recog.onend = release
  recog.start()
}

function fillSampleAnswer() {
  if (!currentProbe.value) return
  if (premiseCaseActive.value) {
    answerText.value =
      '这个题干的前提在 PostgreSQL Read Committed 隔离级别下是不成立的。原事务未提交前，另一连接查不到未提交行；并发冲突方会在唯一键上阻塞等待，等原事务提交后再回读原结果，若原事务回滚则由冲突方插入自己的结果。'
    return
  }
  answerText.value = currentProbe.value.deterministic_oracle
}

async function submitEvaluation() {
  if (props.evaluating || !currentProbe.value || !answerText.value.trim()) return
  evalError.value = ''
  const qText = activeQuestion.value || currentProbe.value.question
  const aText = answerText.value.trim()
  const scope = props.scanId
  const index = activeIdx.value
  const premise = premiseCaseActive.value
  const stillSelected = () => props.scanId === scope && activeIdx.value === index && premiseCaseActive.value === premise
  try {
    const saved = await props.submitAnswer({
      mission_id: props.missionId || null,
      ...(scope && !premise ? { scan_id: scope, probe_index: index } : {}),
      probe_id: currentProbe.value.probe_id,
      skill_domain: currentProbe.value.skill_domain,
      question: qText,
      answer: aText,
      unified_diff: currentProbe.value.unified_diff,
      deterministic_oracle: currentProbe.value.deterministic_oracle,
      expected_reasoning_points: currentProbe.value.expected_reasoning_points,
      evidence_id: currentProbe.value.probe_id,
      history: thread.value.map((t) => ({ question: t.question, answer: t.answer })),
    }, premise ? undefined : index)
    if (saved && stillSelected() && answerText.value.trim() === aText) answerText.value = ''
  } catch (err: any) {
    if (stillSelected()) evalError.value = err?.message || '评估失败'
  }
}

function handleComposerKeydown(e: KeyboardEvent) {
  if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
    e.preventDefault()
    submitEvaluation()
  }
}

</script>

<template>
  <div class="flex-1 min-h-0 flex flex-col">
    <!-- Top Slim Probe Switcher Bar -->
    <div class="min-h-10 shrink-0 border-b border-white/[0.075] bg-[#141417]/60 px-4 py-1.5 flex flex-wrap items-center justify-between gap-2">
      <div class="flex flex-wrap items-center gap-1">
        <button
          v-for="(p, idx) in props.probes"
          :key="idx"
          @click="emit('select', idx)"
          class="inline-flex items-center gap-1.5 rounded px-2.5 py-1 text-[11.5px] transition cursor-pointer"
          :class="
            !premiseCaseActive && activeIdx === idx
              ? 'bg-white/[0.085] text-[#EAEAEF] font-medium'
              : 'text-[#84848F] hover:bg-white/[0.03] hover:text-[#EAEAEF]'
          "
        >
          <CheckCircle2 v-if="turns.some(t => matchesProbe(t, p.probe_id, idx, scanId) && ['supported', 'premise_corrected'].includes(t.verdict))" class="h-3 w-3 text-[#4FBC8D]" />
          <span>探针 {{ idx + 1 }} · {{ p.mutation_label }}</span>
        </button>

        <button
          @click="emit('select', -1)"
          class="inline-flex items-center gap-1.5 rounded px-2.5 py-1 text-[11.5px] transition cursor-pointer"
          :class="
            premiseCaseActive
              ? 'bg-[#8B7CF6]/15 text-[#EAEAEF] font-medium'
              : 'text-[#9898A3] hover:bg-white/[0.03] hover:text-[#EAEAEF]'
          "
        >
          <Scale class="h-3 w-3 text-[#8B7CF6]" />
          <span>实测错误前提反例</span>
        </button>
      </div>
      <span class="text-[11px] text-[#62626D]">双阶段对抗复核</span>
    </div>

    <!-- Empty State -->
    <div v-if="!currentProbe" class="flex-1 flex items-center justify-center p-10 text-center">
      <div class="space-y-3">
        <GitCompare class="mx-auto h-7 w-7 text-[#4A4A55]" />
        <p class="text-[13px] text-[#9898A3]">尚未生成反事实代码探针，请先运行「简历与源码体检」。</p>
        <button @click="emit('navigate', 'quickscan')" class="rounded-md btn-primary px-3.5 py-1.5 text-xs font-medium cursor-pointer">
          前往体检
        </button>
      </div>
    </div>

    <!-- Seamless IDE Dual-Pane Layout (1px Hairline Divider, Zero Outer Box Soup) -->
    <div v-else class="flex-1 min-h-0 grid lg:grid-cols-12 divide-y lg:divide-y-0 lg:divide-x divide-white/[0.075] overflow-hidden">
      <!-- Left Pane: Syntax-Highlighted Code Diff Viewer -->
      <div class="lg:col-span-6 min-w-0 flex flex-col min-h-0 bg-[#0E0E10] overflow-hidden">
        <div class="h-9 shrink-0 border-b border-white/[0.06] bg-[#141417] px-3.5 flex items-center justify-between gap-2">
          <div class="flex items-center gap-2 min-w-0 font-mono text-[11.5px] text-[#D4D4DC]">
            <span class="truncate">{{ currentProbe.path }} · {{ currentProbe.symbol }}</span>
            <span v-if="currentProbe.ast_verified" class="shrink-0 text-[10.5px] font-sans text-[#8B7CF6]">
              AST 语法校验通过
            </span>
          </div>
          <div class="inline-flex rounded border border-white/[0.08] bg-[#0C0C0E] p-0.5 text-[11px] shrink-0">
            <button
              v-for="mode in (['diff', 'before', 'after'] as const)"
              :key="mode"
              @click="viewMode = mode"
              class="rounded px-2 py-0.2 transition cursor-pointer"
              :class="viewMode === mode ? 'bg-white/[0.1] text-[#EAEAEF] font-medium' : 'text-[#70707C] hover:text-[#EAEAEF]'"
            >
              {{ mode === 'diff' ? 'Diff 对比' : mode === 'before' ? '原代码' : '变异后' }}
            </button>
          </div>
        </div>

        <div class="flex-1 min-h-0 overflow-y-auto p-3">
          <CodeViewer
            :code="viewMode === 'diff' ? currentProbe.unified_diff : viewMode === 'before' ? currentProbe.before_code : currentProbe.after_code"
            :mode="viewMode === 'diff' ? 'diff' : 'python'"
            :start-line="legacyLocation ? 1 : currentProbe.line_start"
            :title="currentProbe.mutation_label"
            :subtitle="legacyLocation ? '摘录内行号，原文件位置待核对' : `第 ${currentProbe.line_start}-${currentProbe.line_end} 行`"
            max-height="none"
          />
        </div>
      </div>

      <!-- Right Pane: Obsidian Timeline Transcript + Docked Bottom Composer -->
      <div class="lg:col-span-6 min-w-0 flex flex-col min-h-0 bg-[#111113] overflow-hidden">
        <!-- Scrollable Transcript -->
        <div class="flex-1 min-h-0 overflow-y-auto px-5 py-4 space-y-6">
          <!-- Past Completed Rounds -->
          <div v-for="(turn, index) in thread" :key="turn.turn_id || index" class="space-y-3 pb-5 border-b border-white/[0.065]">
            <div class="flex items-center justify-between gap-2 text-xs">
              <span class="text-[#70707C]">第 {{ index + 1 }} 轮 · 评审结论</span>
              <span class="inline-flex items-center gap-1.5 font-medium" :style="{ color: verdictLabel(turn.verdict).text }">
                <span class="h-1.5 w-1.5 rounded-full" :style="{ backgroundColor: verdictLabel(turn.verdict).dot }" />
                {{ verdictLabel(turn.verdict).label }}
              </span>
            </div>

            <div class="border-l-2 border-white/[0.1] pl-3 space-y-1.5 text-[12.5px]">
              <p class="text-[#84848F]">问：{{ turn.question }}</p>
              <p class="text-[#D4D4DC]">答：{{ turn.answer }}</p>
            </div>

            <p class="text-[13px] leading-relaxed text-[#EAEAEF]">{{ turn.summary }}</p>

            <!-- Critic Interception Callout -->
            <div
              v-if="turn.rejected_false_gaps?.length"
              class="border-l-2 border-[#8B7CF6] bg-[#8B7CF6]/[0.06] px-3 py-2 space-y-1"
            >
              <div class="flex items-center gap-1.5 text-xs font-medium text-[#C4B5FD]">
                <ShieldCheck class="h-3.5 w-3.5 text-[#8B7CF6]" />
                <span>对抗复核拦截了 {{ turn.rejected_false_gaps?.length }} 条伪缺口</span>
              </div>
              <div v-for="(item, i) in turn.rejected_false_gaps" :key="i" class="text-xs text-[#D4D4DC]">
                <span class="line-through text-[#70707C]">{{ item.gap }}</span>
                <span class="ml-1.5 text-[#C4B5FD]">→ {{ item.reason }}</span>
              </div>
            </div>

            <div class="grid gap-4 sm:grid-cols-2 text-xs pt-1">
              <div class="space-y-1">
                <div class="font-medium text-[#7DD4AE]">亮点</div>
                <ul v-if="turn.strengths?.length" class="space-y-1 text-[#A4A4AF] leading-relaxed">
                  <li v-for="(s, i) in turn.strengths" :key="i">· {{ s }}</li>
                </ul>
                <p v-else class="text-[#52525C]">—</p>
              </div>
              <div class="space-y-1">
                <div class="font-medium text-[#E7C178]">实质缺口</div>
                <ul v-if="turn.gaps?.length" class="space-y-1 text-[#A4A4AF] leading-relaxed">
                  <li v-for="(g, i) in turn.gaps" :key="i">· {{ g }}</li>
                </ul>
                <p v-else class="text-[#7DD4AE]">零实质遗漏</p>
              </div>
            </div>

            <div
              v-if="turn.followup_question"
              class="flex flex-wrap items-center justify-between gap-2 pt-2 text-xs"
            >
              <div class="text-[#C4C4CC] leading-relaxed flex-1">
                <span class="text-[#8B7CF6] font-medium">递进追问：</span>
                {{ turn.followup_question }}
              </div>
              <button
                v-if="index === thread.length - 1"
                @click="composer?.focus()"
                class="inline-flex shrink-0 items-center gap-1 rounded-md btn-secondary px-2.5 py-1 text-[11.5px] cursor-pointer"
              >
                <CornerDownRight class="h-3 w-3 text-[#8B7CF6]" />
                <span>继续第 {{ index + 2 }} 轮</span>
              </button>
            </div>
          </div>

          <!-- Active Round Question -->
          <div class="space-y-2">
            <div class="flex items-center justify-between gap-2 text-xs">
              <span class="font-medium text-[#8B7CF6]">当前第 {{ thread.length + 1 }} 轮追问</span>
              <div class="flex items-center gap-2">
                <button
                  @click="toggleVoiceInput"
                  class="inline-flex items-center gap-1 rounded px-2 py-0.5 text-[11px] transition cursor-pointer"
                  :class="recording ? 'bg-[#E56B6F]/15 text-[#F29CA0]' : 'text-[#84848F] hover:text-[#EAEAEF]'"
                >
                  <MicOff v-if="recording" class="h-3 w-3" />
                  <Mic v-else class="h-3 w-3" />
                  <span>{{ recording ? '聆听中...' : '语音口述' }}</span>
                </button>
                <button
                  @click="fillSampleAnswer"
                  class="text-[11px] text-[#84848F] hover:text-[#EAEAEF] underline underline-offset-4 cursor-pointer"
                >
                  填入示范回答
                </button>
              </div>
            </div>
            <p class="whitespace-pre-line text-[13.5px] leading-relaxed text-[#EAEAEF]">
              {{ activeQuestion || currentProbe.question }}
            </p>
          </div>
        </div>

        <!-- Docked Composer Footer -->
        <div class="shrink-0 border-t border-white/[0.075] bg-[#141417] p-3.5 space-y-2.5">
          <textarea
            ref="composer"
            v-model="answerText"
            @keydown="handleComposerKeydown"
            rows="3"
            placeholder="基于左侧代码差异推导故障后果、边界条件与兜底方案（Ctrl+Enter 提交双审）..."
            class="w-full rounded-md border border-white/[0.08] bg-[#0C0C0E] px-3 py-2 text-[12.5px] leading-relaxed text-[#EAEAEF] placeholder-[#52525C] focus:border-[#8B7CF6]/65 focus:outline-none resize-none"
          />
          <div class="flex flex-wrap items-center justify-between gap-2">
            <span v-if="failedAnswer" role="alert" class="text-xs text-[#F29CA0]">
              {{ failedAnswer.message }}
              <button class="underline" @click="answerText = failedAnswer.answer; composer?.focus()">取回回答草稿</button>
            </span>
            <span v-else-if="evalError" class="text-xs text-[#F29CA0]">{{ evalError }}</span>
            <span v-else class="text-[11px] text-[#62626D]">结果实时同步至自适应决策与证据图谱</span>
            <div class="flex items-center gap-2">
              <button
                @click="emit('navigate', 'labs')"
                class="inline-flex items-center gap-1 rounded-md btn-secondary px-2.5 py-1.5 text-[11.5px] cursor-pointer"
              >
                <FlaskConical class="h-3 w-3 text-[#4FBC8D]" />
                <span>沙盒实战</span>
              </button>
              <button
                @click="submitEvaluation"
                :disabled="evaluating || !answerText.trim()"
                class="inline-flex items-center gap-1.5 rounded-md btn-primary px-3.5 py-1.5 text-xs font-medium disabled:opacity-50 cursor-pointer"
              >
                <Loader2 v-if="evaluating" class="h-3.5 w-3.5 animate-spin" />
                <Send v-else class="h-3.5 w-3.5" />
                <span>{{ evaluating ? '双阶段复核中...' : '提交并双审' }}</span>
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>
