<script setup lang="ts">
import { ref, computed, watch, nextTick, onMounted, onUnmounted } from 'vue'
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
import { type api, type CounterfactualProbe, type InterviewTurn, type FailedInterviewAnswer, type InterviewSession } from '../api'
import { verdictLabel } from '../i18n'
import CodeViewer from './CodeViewer.vue'
import VoiceInterview from './VoiceInterview.vue'
import type { PlaybackTrace } from '../voiceFloor'
import { awaitingCorrection, reviseSpokenDraft } from '../voiceRevision'
import { suggestVoiceTerms, type VoiceTermSuggestion } from '../voiceTerms'

const props = defineProps<{
  missionId: string
  probes: CounterfactualProbe[]
  legacyLocation: boolean
  fileSource: boolean
  selectedIndex: number
  scanId?: string
  turns: InterviewTurn[]
  session: InterviewSession | null
  sessionSampleAt: number
  enterChallenge: (turnId: string) => Promise<void>
  refreshSession: () => Promise<void>
  updateSession: (operation: 'start' | 'pause' | 'resume' | 'resize' | 'finish', duration?: number) => Promise<void>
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
const undoRevision = ref<{ before: string; after: string } | null>(null)
const voiceTerms = ref<{ draft: string; suggestions: VoiceTermSuggestion[] } | null>(null)
function acceptVoiceTerm(item: VoiceTermSuggestion) {
  if (voiceTerms.value?.draft !== answerText.value) return
  const before = answerText.value
  answerText.value = before.slice(0, item.start) + item.term + before.slice(item.start + item.heard.length)
  undoRevision.value = { before, after: answerText.value }
  voiceTerms.value = null
}
const speechHints = ref<string[]>([])
type SpokenEdit = { original: string; before: string; after: string }
let spokenEdits: SpokenEdit[] = []
let reviewAnchor: SpokenEdit | undefined
function startReview(segments: string[]) {
  const edits = spokenEdits.slice(-segments.length)
  const contiguous = edits.length === segments.length && edits.every((e, i) =>
    e.original === segments[i] && (!i || e.before === edits[i - 1].after))
  reviewAnchor = contiguous ? { original: segments.join('\n'), before: edits[0].before, after: edits[edits.length - 1].after } : undefined
}
function replaceHeard(original: string, revised: string) {
  const prior = reviewAnchor
  const draft = answerText.value
  if (!prior || prior.original !== original || (draft !== prior.after && !draft.startsWith(prior.after + '\n'))) {
    evalError.value = '草稿已经编辑，请手动合并复听文稿。'
    return
  }
  const after = reviseSpokenDraft(prior.before, revised).text + draft.slice(prior.after.length)
  answerText.value = after
  undoRevision.value = { before: draft, after }
  reviewAnchor = undefined
}
function appendSpeech(segment: string, uncertain: string[] = []) {
  const before = answerText.value
  const updated = reviseSpokenDraft(before, segment)
  undoRevision.value = updated.revised ? { before, after: updated.text } : null
  const hints = updated.revised ? [] : speechHints.value
  const recent = spokenEdits.slice(-31)
  answerText.value = updated.text
  spokenEdits = [...recent, { original: segment, before, after: updated.text }]
  speechHints.value = [...new Set([...hints, ...uncertain])].filter(w => updated.text.includes(w)).slice(-6)
  voiceTerms.value = { draft: updated.text, suggestions: suggestVoiceTerms(updated.text.slice(-1200), activeQuestion.value,
    activeVerifyPrompt.value?.choices.map(choice => choice.label)).map(item => ({
      ...item, start: item.start + Math.max(0, updated.text.length - 1200),
    })) }
}
async function challengeCurrentTurn() {
  const turn = thread.value.at(-1)
  if (!turn?.turn_id) return
  sessionBusy.value = true
  try { await props.enterChallenge(turn.turn_id) }
  catch (error) { evalError.value = error instanceof Error ? error.message : '实战未打开' }
  finally { sessionBusy.value = false }
}
const recording = ref(false)
const voiceOpen = ref(false)
const voiceInterview = ref<InstanceType<typeof VoiceInterview> | null>(null)
const legacyMode = ref(false)
const duration = ref(60)
const sessionBusy = ref(false)
const sessionError = ref('')
const now = ref(performance.now())
let timer: ReturnType<typeof setInterval>
onMounted(() => { timer = setInterval(() => { now.value = performance.now() }, 1000) })
const displayedElapsed = computed(() => {
  const session = props.session
  if (!session) return 0
  return Math.max(0, Math.floor(session.elapsed_seconds + (session.status === 'running' ? Math.max(0, now.value - props.sessionSampleAt) / 1000 : 0)))
})
function formatTime(seconds: number) {
  const value = Math.abs(seconds)
  return `${Math.floor(value / 3600).toString().padStart(2, '0')}:${Math.floor(value % 3600 / 60).toString().padStart(2, '0')}:${(value % 60).toString().padStart(2, '0')}`
}
const remaining = computed(() => (props.session?.duration_minutes ?? 0) * 60 - displayedElapsed.value)
const selectedSession = computed(() => legacyMode.value ? null : props.session)
const refreshedBoundaries = new Set<string>()
watch([displayedElapsed, () => props.session], ([elapsed, session]) => {
  if (!session || session.status !== 'running' || elapsed < session.duration_minutes * 60 * 0.9) return
  const phase = elapsed >= session.duration_minutes * 60 ? 'target' : 'closing'
  const key = `${session.session_id}:${session.duration_minutes}:${phase}`
  if (refreshedBoundaries.has(key)) return
  refreshedBoundaries.add(key)
  void props.refreshSession()
})
async function sessionAction(operation: 'start' | 'pause' | 'resume' | 'resize' | 'finish') {
  if (sessionBusy.value) return
  if ((operation === 'start' || operation === 'resize') && (!Number.isInteger(duration.value) || duration.value < 1)) {
    sessionError.value = '请输入大于0的整数分钟'
    return
  }
  sessionBusy.value = true
  sessionError.value = ''
  try {
    await props.updateSession(operation, operation === 'start' || operation === 'resize' ? duration.value : undefined)
    legacyMode.value = false
  } catch (error) {
    sessionError.value = error instanceof Error ? error.message : '操作失败，请重试'
  } finally { sessionBusy.value = false }
}
watch(() => props.session?.duration_minutes, value => { if (value) duration.value = value }, { immediate: true })

const composer = ref<HTMLTextAreaElement | null>(null)
let stopRecording: (() => void) | undefined
watch(voiceOpen, open => { if (open) stopRecording?.() })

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
    '在 PostgreSQL 默认 Read Committed 隔离级别下，请解释并发冲突请求如何在原事务提交前直接复用已生成的订单结果？（提示：你可以直接反驳题干前提不成立，检验前提核验机制。）',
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
  matchesProbe(turn, currentProbe.value?.probe_id || '', premiseCaseActive.value ? undefined : activeIdx.value, premiseCaseActive.value ? undefined : props.scanId) && (turn.session_id ?? null) === (selectedSession.value?.session_id ?? null),
))
const failedAnswer = computed(() => props.failedAnswers.find(f => (f.sessionId ?? null) === (selectedSession.value?.session_id ?? null) && f.probeId === currentProbe.value?.probe_id
  && f.scanId === (premiseCaseActive.value ? undefined : props.scanId)
  && f.probeIndex === (premiseCaseActive.value ? undefined : activeIdx.value)))
const activeQuestion = computed(() => thread.value.at(-1)?.followup_question || currentProbe.value?.question || '')
const activeVerifyPrompt = computed(() => {
  const last = thread.value.at(-1)
  return last?.followup_question && last.verify_prompt?.question === last.followup_question && last.followup_question === activeQuestion.value ? last.verify_prompt : null
})
const pendingPrediction = ref('')
function choosePrediction(label: string) {
  const current = answerText.value.trim()
  if (current && !activeVerifyPrompt.value?.choices.some(choice => choice.label.trim() === current)) {
    pendingPrediction.value = label
    return
  }
  pendingPrediction.value = ''
  answerText.value = label
  composer.value?.focus()
}
function usePendingPrediction() {
  const label = pendingPrediction.value
  pendingPrediction.value = ''
  answerText.value = label
  composer.value?.focus()
}

const draftScope = computed(() => {
  return JSON.stringify([props.missionId, selectedSession.value?.session_id, props.scanId, activeIdx.value, currentProbe.value?.probe_id])
})
const draftKey = computed(() => props.missionId && selectedSession.value && currentProbe.value && activeQuestion.value
  ? `pp_interview_draft:${JSON.stringify([draftScope.value, activeQuestion.value])}` : '')
let sending: { scope: string; text: string } | undefined
let playbacks: PlaybackTrace[] = []
watch([draftScope, activeQuestion], () => { playbacks = [] }, { flush: 'sync' })
function recordPlayback(scope: string, question: string, trace: PlaybackTrace) {
  if (scope === draftScope.value && question === activeQuestion.value) playbacks = [...playbacks.slice(-5), trace]
}
const transcriptPane = ref<HTMLElement | null>(null)
watch([draftScope, activeQuestion], async () => {
  await nextTick()
  if (transcriptPane.value) transcriptPane.value.scrollTop = transcriptPane.value.scrollHeight
}, { immediate: true })
watch([draftScope, activeQuestion], ([scope], [previousScope]) => {
  pendingPrediction.value = ''
  stopRecording?.()
  const key = draftKey.value
  const editing = answerText.value
  speechHints.value = []
  spokenEdits = []
  reviewAnchor = undefined
  const keepEditing = scope === previousScope && sending?.scope === scope && sending.text !== editing
  answerText.value = keepEditing ? editing : (key ? sessionStorage.getItem(key) || '' : '')
  if (key && keepEditing && editing) sessionStorage.setItem(key, editing)
  evalError.value = ''
}, { immediate: true, flush: 'sync' })
watch(answerText, (value) => {
  spokenEdits = []
  speechHints.value = []
  pendingPrediction.value = ''
  if (!draftKey.value) return
  if (value) sessionStorage.setItem(draftKey.value, value)
  else sessionStorage.removeItem(draftKey.value)
}, { flush: 'sync' })
onUnmounted(() => { stopRecording?.(); clearInterval(timer) })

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
  if (awaitingCorrection(answerText.value)) { evalError.value = '请说完更正后的内容，或编辑草稿后提交。'; return }
  if (sessionBusy.value || props.evaluating || !currentProbe.value || (selectedSession.value && selectedSession.value.status !== 'running')) return
  if (!voiceInterview.value && sessionStorage.getItem(`pp_interview_draft:voice-pending:${JSON.stringify([draftScope.value, activeQuestion.value])}`)) {
    voiceOpen.value = true
    evalError.value = '当前题有待确认的语音片段，请处理后再提交。'
    return
  }
  if (voiceInterview.value && !voiceInterview.value.prepareSubmit()) return
  if (!answerText.value.trim()) return
  evalError.value = ''
  const qText = activeQuestion.value || currentProbe.value.question
  const rawAnswer = answerText.value
  const aText = rawAnswer.trim()
  const submittedDraftKey = draftKey.value
  const submittedScope = draftScope.value
  const submittedPlaybacks = playbacks
  sending = { scope: submittedScope, text: rawAnswer }
  const scope = props.scanId
  const index = activeIdx.value
  const premise = premiseCaseActive.value
  const stillSelected = () => props.scanId === scope && activeIdx.value === index && premiseCaseActive.value === premise
  try {
    const saved = await props.submitAnswer({
      mission_id: props.missionId || null,
      ...(scope && !premise ? { scan_id: scope, probe_index: index } : {}),
      ...(selectedSession.value ? { session_id: selectedSession.value.session_id } : {}),
      probe_id: currentProbe.value.probe_id,
      skill_domain: currentProbe.value.skill_domain,
      question: qText,
      answer: aText,
      ...(speechHints.value.length ? { speech_uncertain_words: speechHints.value } : {}),
      interaction_mode: voiceOpen.value || submittedPlaybacks.length ? 'voice' : 'text',
      ...(submittedPlaybacks.length ? { voice_playbacks: submittedPlaybacks } : {}),
      unified_diff: currentProbe.value.unified_diff,
      deterministic_oracle: currentProbe.value.deterministic_oracle,
      expected_reasoning_points: currentProbe.value.expected_reasoning_points,
      evidence_id: currentProbe.value.probe_id,
      history: thread.value.map((t) => ({ question: t.question, answer: t.answer })),
    }, premise ? undefined : index)
    if (saved) {
      playbacks = playbacks.filter(trace => !submittedPlaybacks.includes(trace))
      if (submittedDraftKey && (draftKey.value !== submittedDraftKey && draftScope.value === submittedScope || sessionStorage.getItem(submittedDraftKey) === rawAnswer)) {
        sessionStorage.removeItem(submittedDraftKey)
      }
      if (stillSelected() && draftScope.value === submittedScope && answerText.value === rawAnswer) answerText.value = ''
    }
  } catch (err: any) {
    if (stillSelected()) evalError.value = err?.message || '评估失败'
  } finally {
    sending = undefined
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
    <div class="shrink-0 max-h-[38vh] overflow-y-auto border-b border-white/[0.075] bg-[#141417] px-4 py-2 text-xs space-y-2">
      <div class="flex flex-wrap items-center gap-2">
        <span class="font-medium text-[#EAEAEF]">源码反事实面试</span>
        <span v-if="!missionId" class="text-[#9898A3]">任务尚未就绪</span>
        <template v-if="missionId && (!session || session.status === 'finished')">
          <span class="text-[#9898A3]">选择时长</span>
          <button class="rounded px-2 py-1 btn-secondary" @click="duration = 60">1小时</button>
          <button class="rounded px-2 py-1 btn-secondary" @click="duration = 180">3小时</button>
          <label class="flex items-center gap-1 text-[#9898A3]">自定 <input v-model.number="duration" type="number" min="1" step="1" aria-label="自定时长（分钟）" class="w-16 rounded border border-white/15 bg-[#0C0C0E] px-1.5 py-1 text-[#EAEAEF]"> 分钟</label>
          <button class="rounded btn-primary px-2.5 py-1 disabled:opacity-50" :disabled="sessionBusy || !probes.length || evaluating" @click="sessionAction('start')">开始面试</button>
        </template>
        <button v-if="missionId && !legacyMode" class="text-[#9898A3] underline disabled:opacity-50" :disabled="sessionBusy || evaluating" @click="legacyMode = true">不限时练习</button>
        <button v-else-if="missionId && session && legacyMode" class="text-[#9898A3] underline disabled:opacity-50" :disabled="sessionBusy || evaluating" @click="legacyMode = false">返回本场面试</button>
      </div>
      <template v-if="selectedSession">
        <div class="flex flex-wrap items-center gap-x-3 gap-y-2 text-[#B4B4BF]">
          <span>{{ selectedSession.status === 'running' ? '进行中' : selectedSession.status === 'paused' ? '已暂停' : '已结束' }}</span>
          <span>活动 {{ formatTime(displayedElapsed) }}</span>
          <span>{{ remaining >= 0 ? '剩余' : '超时' }} {{ formatTime(remaining) }}</span>
          <template v-if="selectedSession.status !== 'finished'">
            <button class="rounded btn-secondary px-2 py-1 disabled:opacity-50" :disabled="sessionBusy || evaluating" @click="sessionAction(selectedSession.status === 'running' ? 'pause' : 'resume')">{{ selectedSession.status === 'running' ? '暂停' : '恢复' }}</button>
            <label class="flex items-center gap-1">调整为 <input v-model.number="duration" type="number" min="1" step="1" aria-label="调整面试时长（分钟）" class="w-16 rounded border border-white/15 bg-[#0C0C0E] px-1.5 py-1 text-[#EAEAEF]"> 分钟</label>
            <button class="rounded btn-secondary px-2 py-1 disabled:opacity-50" :disabled="sessionBusy || evaluating" @click="sessionAction('resize')">调整时长</button>
            <button class="rounded btn-secondary px-2 py-1 disabled:opacity-50" :disabled="sessionBusy || evaluating" @click="sessionAction('finish')">结束面试</button>
          </template>
        </div>
        <div v-if="selectedSession.status !== 'finished'" class="flex flex-wrap items-center gap-2 text-[#B4B4BF]">
          <span>节奏建议：{{ selectedSession.pacing.label }}</span>
          <button v-if="selectedSession.pacing.probe_index !== null && probes[selectedSession.pacing.probe_index] && selectedSession.pacing.probe_index !== activeIdx" class="underline text-[#C4B5FD]" @click="emit('select', selectedSession.pacing.probe_index)">下一题 · {{ probes[selectedSession.pacing.probe_index].symbol }}</button>
        </div>
      </template>
      <p v-if="sessionError" role="alert" class="text-[#F29CA0]">{{ sessionError }}</p>
    </div>
    <!-- Top Slim Probe Switcher Bar -->
    <div v-if="missionId" class="min-h-10 max-h-[20vh] overflow-y-auto shrink-0 border-b border-white/[0.075] bg-[#141417]/60 px-4 py-1.5 flex flex-wrap items-center justify-between gap-2">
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
          <CheckCircle2 v-if="turns.some(t => (t.session_id ?? null) === (selectedSession?.session_id ?? null) && matchesProbe(t, p.probe_id, idx, scanId) && ['supported', 'premise_corrected'].includes(t.verdict))" class="h-3 w-3 text-[#4FBC8D]" />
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
      <span class="text-[11px] text-[#62626D]">源码反事实练习</span>
    </div>

    <!-- Empty State -->
    <div v-if="missionId && !currentProbe" class="flex-1 flex items-center justify-center p-10 text-center">
      <div class="space-y-3">
        <GitCompare class="mx-auto h-7 w-7 text-[#4A4A55]" />
        <p class="text-[13px] text-[#9898A3]">尚未生成反事实代码探针，请先运行「简历与源码体检」。</p>
        <button @click="emit('navigate', 'quickscan')" class="rounded-md btn-primary px-3.5 py-1.5 text-xs font-medium cursor-pointer">
          前往体检
        </button>
      </div>
    </div>

    <!-- Seamless IDE Dual-Pane Layout (1px Hairline Divider, Zero Outer Box Soup) -->
    <div v-else-if="missionId && currentProbe" class="flex-1 min-h-0 grid grid-rows-[minmax(100px,35%)_minmax(0,65%)] lg:grid-rows-1 lg:grid-cols-12 divide-y lg:divide-y-0 lg:divide-x divide-white/[0.075] overflow-hidden">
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
        <div ref="transcriptPane" class="flex-1 min-h-0 overflow-y-auto px-5 py-4 space-y-6">
          <!-- Past Completed Rounds -->
          <div v-for="(turn, index) in thread" :key="turn.turn_id || index" class="space-y-3 pb-5 border-b border-white/[0.065]">
            <div class="flex items-center justify-between gap-2 text-xs">
              <span class="text-[#70707C]">第 {{ index + 1 }} 轮 · {{ turn.verdict === 'ungraded' ? '回答记录' : '反馈' }}</span>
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
            <p v-if="turn.retained_quote" class="text-xs text-[#B4B4BF]">本轮保留的说法：{{ turn.retained_quote }}</p>
            <p v-if="turn.previous_assessment_review" class="text-xs text-[#C4B5FD]">
              {{ { retract: '撤回原判', confirm: '确认原判', unresolved: '回执尚不能决定原判' }[turn.previous_assessment_review.change] }} · {{ turn.previous_assessment_review.reason }}
            </p>
            <p v-if="turn.evidence_decision" class="text-xs text-[#B4B4BF]">{{ turn.evidence_decision.reason }}</p>
            <details v-if="turn.observation_receipt" class="text-xs text-[#B4B4BF]">
              <summary class="w-fit cursor-pointer text-[#C4B5FD]">查看三个故障条件的对照记录</summary>
              <table class="mt-2 w-full text-left">
                <caption class="pb-1 text-left">受控工单实验 · 请求键与最终工单数</caption>
                <thead><tr><th scope="col">条件</th><th scope="col">重用键</th><th scope="col">逐次换键</th></tr></thead>
                <tbody>
                  <tr v-for="run in turn.observation_receipt.runs" :key="run.condition" class="border-t border-white/10 align-top">
                    <th class="py-1 pr-2 font-normal" scope="row">{{ run.description }}{{ run.condition === turn.observation_receipt.selected_condition ? '（本次）' : '' }}</th>
                    <td class="p-1">{{ run.stable_keys.join(' → ') }} · {{ run.stable_count }}条</td>
                    <td class="p-1">{{ run.fresh_keys.join(' → ') }} · {{ run.fresh_count }}条</td>
                  </tr>
                </tbody>
              </table>
            </details>

            <!-- Critic Interception Callout -->
            <div
              v-if="turn.verdict !== 'ungraded' && turn.rejected_false_gaps?.length"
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

            <div v-if="turn.verdict === 'ungraded' && turn.reference_points?.length" class="space-y-1 text-xs">
              <div class="font-medium text-[#C4B5FD]">参考要点（自查）</div>
              <ul class="space-y-1 text-[#A4A4AF]"><li v-for="(point, i) in turn.reference_points" :key="i">· {{ point }}</li></ul>
            </div>
            <div v-if="!['ungraded', 'prediction_correct', 'prediction_incorrect'].includes(turn.verdict)" class="grid gap-4 sm:grid-cols-2 text-xs pt-1">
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
                <p v-if="turn.challenge_goal && !turn.challenge_receipt" class="text-[#7DD4AE]">建议实战核实 · {{ turn.challenge_goal }}</p>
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

          <div v-if="voiceOpen" class="space-y-2">
            <button class="text-xs text-[#9898A3] underline" @click="voiceOpen = false">收起语音面试</button>
            <VoiceInterview ref="voiceInterview" :mission-id="missionId" :session-id="selectedSession?.session_id" :question="activeQuestion" :scope="draftScope" :disabled="sessionBusy || (!!selectedSession && selectedSession.status !== 'running')" :busy="evaluating" :can-submit="!!answerText.trim()" @append="appendSpeech" @review-start="startReview" @replace-heard="replaceHeard" @playback="recordPlayback" @submit="submitEvaluation" />
            <button v-if="undoRevision && answerText === undoRevision.after" class="text-xs underline" @click="answerText = undoRevision.before; undoRevision = null">已按改口更新草稿 · 撤销</button>
            <p v-if="speechHints.length" class="text-xs text-[#D4D4DC]">请核对听写里的「{{ speechHints.join('」「') }}」，可直接在草稿中修正。</p>
            <template v-if="voiceTerms?.draft === answerText">
              <button v-for="item in voiceTerms.suggestions" :key="item.start" class="block text-xs text-[#C4B5FD] underline" @click="acceptVoiceTerm(item)">
                将听写的「{{ item.heard }}」改为题面用词「{{ item.term }}」
              </button>
            </template>
          </div>

          <!-- Active Round Question -->
          <div class="space-y-2">
            <div class="flex items-center justify-between gap-2 text-xs">
              <span class="font-medium text-[#8B7CF6]">当前第 {{ thread.length + 1 }} 轮追问</span>
              <div class="flex items-center gap-2">
                <button
                  @click="toggleVoiceInput"
                  :disabled="voiceOpen"
                  class="inline-flex items-center gap-1 rounded px-2 py-0.5 text-[11px] transition cursor-pointer"
                  :class="recording ? 'bg-[#E56B6F]/15 text-[#F29CA0]' : 'text-[#84848F] hover:text-[#EAEAEF]'"
                >
                  <MicOff v-if="recording" class="h-3 w-3" />
                  <Mic v-else class="h-3 w-3" />
                  <span>{{ recording ? '聆听中...' : '语音口述' }}</span>
                </button>
                <button class="text-[11px] text-[#C4B5FD] underline" @click="voiceOpen = !voiceOpen">{{ voiceOpen ? '收起语音面试' : '语音面试' }}</button>
                <button
                  v-if="!activeVerifyPrompt"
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
            <div v-if="activeVerifyPrompt" class="grid gap-2" role="group" aria-label="选择预测结果">
              <button v-for="choice in activeVerifyPrompt.choices" :key="choice.id" type="button" :disabled="evaluating || sessionBusy" class="rounded border border-white/10 px-3 py-2 text-left text-xs text-[#D4D4DC] hover:border-[#8B7CF6] disabled:opacity-50" @click="choosePrediction(choice.label)">{{ choice.label }}</button>
              <div v-if="pendingPrediction" role="group" aria-label="确认替换草稿" class="space-y-1 text-xs text-[#E7C178]">
                <p>当前已有自由回答。使用所选项将替换草稿。</p>
                <p class="text-[#D4D4DC]">所选：{{ pendingPrediction }}</p>
                <div class="flex gap-3"><button type="button" class="underline" @click="usePendingPrediction">使用所选项</button><button type="button" class="underline" @click="pendingPrediction = ''">保留草稿</button></div>
              </div>
              <p class="text-[11px] text-[#9898A3]">选择后填入回答，可编辑；请确认后提交。</p>
            </div>
          </div>
        </div>

        <!-- Docked Composer Footer -->
        <div class="shrink-0 border-t border-white/[0.075] bg-[#141417] p-3.5 space-y-2.5">
          <textarea
            ref="composer"
            v-model="answerText"
            @keydown="handleComposerKeydown"
            rows="3"
            placeholder="基于左侧代码差异推导故障后果、边界条件与兜底方案（Ctrl+Enter 提交）..."
            class="w-full rounded-md border border-white/[0.08] bg-[#0C0C0E] px-3 py-2 text-[12.5px] leading-relaxed text-[#EAEAEF] placeholder-[#52525C] focus:border-[#8B7CF6]/65 focus:outline-none resize-none"
          />
          <div class="flex flex-wrap items-center justify-between gap-2">
            <span v-if="failedAnswer" role="alert" class="text-xs text-[#F29CA0]">
              {{ failedAnswer.message }}
              <button class="underline" @click="answerText = failedAnswer.answer; composer?.focus()">取回回答草稿</button>
            </span>
            <span v-else-if="evalError" class="text-xs text-[#F29CA0]">{{ evalError }}</span>
            <span v-else-if="!fileSource" class="text-[11px] text-[#62626D]">回答可编辑，确认后提交</span>
            <span v-if="fileSource" class="text-[11px] text-[#9898A3]">提交评估时，代码差异与回答可能发送到已配置的模型服务。</span>
            <div class="flex items-center gap-2">
              <button
                v-if="!selectedSession || (selectedSession.status === 'running' && thread.at(-1)?.turn_id === turns.filter(t => t.session_id === selectedSession?.session_id).at(-1)?.turn_id && thread.at(-1)?.turn_id && !thread.at(-1)?.challenge_receipt && ['permissions-recovery', 'rag', 'tools-mcp', 'eval-evidence'].includes(currentProbe.skill_domain))"
                :disabled="sessionBusy || evaluating"
                @click="selectedSession ? challengeCurrentTurn() : emit('navigate', 'labs')"
                class="inline-flex items-center gap-1 rounded-md btn-secondary px-2.5 py-1.5 text-[11.5px] cursor-pointer"
              >
                <FlaskConical class="h-3 w-3 text-[#4FBC8D]" />
                <span>{{ selectedSession ? '用实战验证这轮回答' : '沙盒实战' }}</span>
              </button>
              <button
                @click="submitEvaluation"
                :disabled="sessionBusy || evaluating || !answerText.trim() || (!!selectedSession && selectedSession.status !== 'running')"
                class="inline-flex items-center gap-1.5 rounded-md btn-primary px-3.5 py-1.5 text-xs font-medium disabled:opacity-50 cursor-pointer"
              >
                <Loader2 v-if="evaluating" class="h-3.5 w-3.5 animate-spin" />
                <Send v-else class="h-3.5 w-3.5" />
                <span>{{ evaluating ? '处理中...' : '提交回答' }}</span>
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>
