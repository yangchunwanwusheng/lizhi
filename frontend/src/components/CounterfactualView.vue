<script setup lang="ts">
import AnswerSteps from './AnswerSteps.vue'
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
  Clock3, Pause, Play, ChevronDown, ChevronRight, FileCode2,
  Code2, Keyboard, LogOut, Sparkles, WrapText, MessageSquareText,
} from 'lucide-vue-next'
import { type api, type CounterfactualProbe, type InterviewTurn, type FailedInterviewAnswer, type InterviewSession } from '../api'
import { verdictLabel } from '../i18n'
import CodeViewer from './CodeViewer.vue'
import VoiceInterview from './VoiceInterview.vue'
import InterviewModes from './InterviewModes.vue'
import InterviewOrb from './InterviewOrb.vue'
import type { InterviewMode } from '../api'
import InterviewReturn from './InterviewReturn.vue'
import { deliveryQuestion, returnedEvidence } from '../interviewEvidence'
import { readProjectDraft, remainingUncertain, type ProjectDraft } from '../interviewSubmission'
import DictationCheck from './DictationCheck.vue'
import type { PlaybackTrace } from '../voiceFloor'
import { awaitingCorrection, reviseSpokenDraft } from '../voiceRevision'
import { suggestVoiceTerms, type VoiceTermSuggestion } from '../voiceTerms'

const props = defineProps<{
  missionId: string
  embedded?: boolean
  releasingMedia?: boolean
  preferredMode?: 'text' | 'voice' | 'video'
  probes: CounterfactualProbe[]
  legacyLocation: boolean
  fileSource: boolean
  selectedIndex: number
  scanId?: string
  turns: InterviewTurn[]
  session: InterviewSession | null
  sessionSampleAt: number
  enterChallenge: (turnId: string, decision: 'enter' | 'decline', mode?: 'code' | 'vibe') => Promise<void>
  refreshSession: () => Promise<void>
  updateSession: (operation: 'start' | 'pause' | 'resume' | 'resize' | 'finish', duration?: number) => Promise<void>
  failedAnswers: FailedInterviewAnswer[]
  evaluating: boolean
  submitAnswer: (payload: Parameters<typeof api.evalCounterfactual>[0], index?: number, local?:import('../delivery/meter').DeliveryReport) => Promise<boolean>
}>()

const emit = defineEmits<{
  (e: 'draft', present: boolean): void
  (e: 'mode', mode: InterviewMode): void
  (e: 'navigate', tab: string): void
  (e: 'select', index: number): void
}>()

const activeIdx = computed(() => props.selectedIndex)
const showSource = ref(false)
const adjustTime = ref(false)
const wrapCode = ref(true)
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
const visibleHints = computed(() => remainingUncertain(speechHints.value, answerText.value))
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
async function challengeCurrentTurn(decision: 'enter' | 'decline') {
  const turn = thread.value.at(-1)
  if (!turn?.turn_id || sessionBusy.value || props.evaluating || offline.value) return
  sessionBusy.value = true
  try { await props.enterChallenge(turn.turn_id, decision, practiceMode.value) }
  catch (error) { evalError.value = error instanceof Error ? error.message : '实战未打开' }
  finally { sessionBusy.value = false }
}
const recording = ref(false)
const inputMode = computed(() => props.preferredMode === 'video' && !selectedSession.value
  ? 'voice' : props.preferredMode ?? 'text')
const voiceOpen = computed(() => inputMode.value !== 'text')
const formal = computed(() => props.embedded && props.session?.agenda?.plan.profile.style !== 'coaching')
const practiceOptions = computed(() => props.session?.agenda?.plan.stages
  .map(s=>s.id).filter((id): id is 'code'|'vibe'=>id==='code' || id==='vibe') ?? [])
const practiceMode = ref(practiceOptions.value[0])
const allowPractice = computed(() => !props.embedded || practiceOptions.value.length>0)
const voiceInterview = ref<InstanceType<typeof VoiceInterview> | null>(null)
const videoHost = ref<HTMLElement>()
const legacyMode = ref(false)
const duration = ref(60)
const sessionBusy = ref(false)
const sessionError = ref('')
const now = ref(performance.now())
const offline = ref(!navigator.onLine)
const sentAt = ref(0)
const waitingSeconds = computed(() => Math.max(0, Math.floor((now.value - sentAt.value) / 1000)))
function updateNetwork() {
  offline.value = !navigator.onLine
  if (!offline.value && !props.evaluating) void props.refreshSession()
}
let timer: ReturnType<typeof setInterval>
onMounted(() => {
  timer = setInterval(() => { now.value = performance.now() }, 1000)
  window.addEventListener('online', updateNetwork)
  window.addEventListener('offline', updateNetwork)
})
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
  const preview = operation === 'start' && !props.session && !thread.value.length
    ? { key: draftKey.value, question: activeQuestion.value, text: answerText.value, probe: currentProbe.value?.probe_id }
    : null
  try {
    await props.updateSession(operation, operation === 'start' || operation === 'resize' ? duration.value : undefined)
    legacyMode.value = false
    adjustTime.value = false
    if (preview?.text) {
      await nextTick()
      if (!answerText.value && draftKey.value && draftKey.value !== preview.key &&
          preview.probe === currentProbe.value?.probe_id && preview.question === activeQuestion.value) {
        answerText.value = preview.text.replace(/我同意实战验证。\s*$/, '')
        forgetDraft(preview.key)
      }
    }
  } catch (error) {
    sessionError.value = error instanceof Error ? error.message : '操作失败，请重试'
  } finally { sessionBusy.value = false }
}
watch(() => props.session?.duration_minutes, value => { if (value) duration.value = value }, { immediate: true })

const composer = ref<HTMLTextAreaElement | null>(null)
let stopRecording: (() => void) | undefined
watch(voiceOpen, async open => {
  if (!open) return
  stopRecording?.()
  await scrollToQuestion()
})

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
const practiceTurn = computed(() => {
  const turn = thread.value.at(-1)
  const current = selectedSession.value
  if (!allowPractice.value || !current || current.status !== 'running' || !turn?.turn_id || turn.challenge_receipt ||
      turn.challenge_declined || turn.challenge_left || turn.next_action === 'wait') return
  if (turn.case_decision && turn.case_decision.action !== 'verify_boundary') return
  const last = props.turns.filter(t => t.session_id === current.session_id).at(-1)
  const available = currentProbe.value?.lab_prompt || ['permissions-recovery', 'rag', 'tools-mcp', 'eval-evidence'].includes(currentProbe.value?.skill_domain ?? '')
  if (last?.turn_id === turn.turn_id && available) return turn
})
const invited = computed(() => practiceTurn.value?.challenge_goal && !practiceTurn.value.challenge_declined && !practiceTurn.value.challenge_left)
const failedAnswer = computed(() => props.failedAnswers.find(f => (f.sessionId ?? null) === (selectedSession.value?.session_id ?? null) && f.probeId === currentProbe.value?.probe_id
  && f.scanId === (premiseCaseActive.value ? undefined : props.scanId)
  && f.probeIndex === (premiseCaseActive.value ? undefined : activeIdx.value)))
const activeQuestion = computed(() => thread.value.at(-1)?.followup_question || currentProbe.value?.question || '')
const contrastPrediction = ref('')
watch([answerText,contrastPrediction], () => emit('draft',!!(answerText.value.trim() || contrastPrediction.value.trim())), {immediate:true})
const contrastMode = ref<'adaptive' | 'direct' | 'reconfirm'>('adaptive')
const ruleResponse = ref<'confirm' | 'correct'>()
const ruleOffer = computed(() => thread.value.at(-1)?.rule_offer)
const contrastCase = computed(() => thread.value.at(-1)?.challenge_receipt?.contrast ||
  (ruleResponse.value === 'confirm' && ruleOffer.value))
const activeVerifyPrompt = computed(() => {
  const last = thread.value.at(-1)
  return last?.followup_question && last.verify_prompt?.question === last.followup_question && last.followup_question === activeQuestion.value ? last.verify_prompt : null
})
const lastAnswer = computed(() => thread.value.at(-1))
const evidence = computed(() => returnedEvidence(lastAnswer.value, thread.value))
const questionParts = computed(() => {
  const next = lastAnswer.value?.next_step
  // 撤回声明已出现在回执卡中。朗读、保存和提交仍使用完整原题。
  const shown = evidence.value?.decision === 'retract' && next?.trim() && activeQuestion.value.endsWith(next)
    ? next : activeQuestion.value
  return shown.split(/\x60([^\x60\n]+)\x60/g)
})
const delivery = computed(() => deliveryQuestion(activeQuestion.value, lastAnswer.value))
const failureHere = computed(() => failedAnswer.value?.question === activeQuestion.value &&
  failedAnswer.value?.parentTurnId === lastAnswer.value?.turn_id)
const quote = computed(() => {
  const turn = lastAnswer.value
  const text = turn?.retained_quote?.trim()
  return text && turn?.answer.includes(text) ? text : turn?.answer
})
const retryTopic = ref('')
const canReviseTopic = computed(() => selectedSession.value && !isClosed.value && lastAnswer.value?.retry_topics &&
  !lastAnswer.value.challenge_receipt && !lastAnswer.value.challenge_declined && !lastAnswer.value.challenge_left)
function reviseTopic(value:string) {
  retryTopic.value=value
  if (value && activeVerifyPrompt.value?.choices.some(c => c.label === answerText.value.trim())) answerText.value = ''
  pendingPrediction.value=''
  allowRetryInvitation.value=false
  if (value) composer.value?.focus()
}
const deliveries = computed(() => lastAnswer.value?.evidence_decision?.deliveries)
const spokenQuestion = computed(() => {
  if (!deliveries.value || lastAnswer.value?.evidence_decision?.action !== 'retry_probe' ||
      !activeVerifyPrompt.value) return activeQuestion.value
  const sequence = deliveries.value.map(([task, key, content], i) =>
    `第${i + 1}次，任务${task}，请求号 ${key}，内容指纹 ${content}`).join('。')
  return '我们单独推演一下。每个任务内按请求号去重。首次写入成功，但响应丢了。只有相同内容能重放，冲突不改原记录。' +
    sequence + '。最后一次应该怎么处理？'
})
const selectedRule = computed(() => ruleOffer.value || (lastAnswer.value?.case_decision
  ? thread.value.find(turn => turn.turn_id === lastAnswer.value?.case_decision?.source_turn)?.rule_offer
  : undefined))
const isClosed = computed(() => selectedSession.value?.status === 'finished')
const isPaused = computed(() => selectedSession.value?.status === 'paused')
const mediaDisabled = computed(() => props.releasingMedia || sessionBusy.value || isPaused.value || isClosed.value)
watch(mediaDisabled, disabled => { if (disabled) stopRecording?.() }, {flush:'sync'})
const pendingPrediction = ref('')
const allowRetryInvitation = ref(false)
const allowPredictionInvitation = ref(false)
const predictions = ['我预测全部通过。', '我预测至少一项不通过。']
const canOfferPrediction = computed(() => allowPractice.value && selectedSession.value?.status === 'running' &&
  !thread.value.length && !!currentProbe.value?.lab_id && predictions.includes(answerText.value) && !speechHints.value.length)
const retryChoiceSelected = computed(() => lastAnswer.value?.evidence_decision?.action === 'retry_probe' &&
  activeVerifyPrompt.value?.choices.some(choice => choice.label === answerText.value.trim()))
watch([() => lastAnswer.value?.turn_id, answerText, canOfferPrediction], () => {
  allowRetryInvitation.value = false
  allowPredictionInvitation.value = false
}, { flush: 'sync' })
function choosePrediction(label: string) {
  const current = answerText.value.trim()
  if (current && !activeVerifyPrompt.value?.choices.some(choice => choice.label.trim() === current)) {
    pendingPrediction.value = label
    return
  }
  pendingPrediction.value = ''
  answerText.value = label
  revealComposer()
}
function revealComposer() {
  nextTick(() => {
    composer.value?.focus({ preventScroll: true })
    composer.value?.closest('.composer')?.scrollIntoView({block:'nearest'})
  })
}
function usePendingPrediction() {
  const label = pendingPrediction.value
  pendingPrediction.value = ''
  answerText.value = label
  revealComposer()
}

const draftScope = computed(() => {
  return JSON.stringify([props.missionId, selectedSession.value?.session_id, props.scanId, activeIdx.value, currentProbe.value?.probe_id])
})
const draftKey = computed(() => props.missionId && currentProbe.value && activeQuestion.value
  ? 'pp_interview_draft:project:' + JSON.stringify([draftScope.value, lastAnswer.value?.turn_id, activeQuestion.value]) : '')
const storageOk = ref(true)
const restored = ref(false)
const confirmRun = computed(() => Boolean(contrastPrediction.value.trim()) && contrastMode.value === 'reconfirm')
const answerLength = computed(() => answerText.value.trim().length)
const canSubmit = computed(() => !offline.value && !sessionBusy.value && !props.evaluating &&
  !confirmRun.value && answerLength.value >= 2 && answerLength.value <= 8000 &&
  (!selectedSession.value || selectedSession.value.status === 'running'))
let sending: { scope: string; text: string } | undefined
let playbacks: PlaybackTrace[] = []
watch([draftScope, activeQuestion], () => { playbacks = [] }, { flush: 'sync' })
function recordPlayback(scope: string, question: string, trace: PlaybackTrace) {
  if (scope === draftScope.value && question === activeQuestion.value) playbacks = [...playbacks.slice(-5), trace]
}
const transcriptPane = ref<HTMLElement | null>(null)
const historyExpanded = ref(false)
const currentRound = ref<HTMLElement | null>(null)
async function scrollToQuestion() {
  await nextTick()
  const pane = transcriptPane.value
  if (!pane) return
  if (currentRound.value) {
    pane.scrollTop = 0
    const discussion = pane.closest('.discussion')
    if (discussion) discussion.scrollTop = 0
    const room = pane.closest('.room')
    if (room && room.scrollHeight > room.clientHeight && thread.value.length) {
      room.scrollTop += pane.getBoundingClientRect().top - room.getBoundingClientRect().top - 6
    }
  } else pane.scrollTop = pane.scrollHeight
}
watch([draftKey, isClosed], scrollToQuestion, { immediate: true })
watch([draftKey, draftScope], ([key, scope], [, previousScope]) => {
  historyExpanded.value = false
  showSource.value = false
  pendingPrediction.value = ''
  stopRecording?.()
  const editing = answerText.value
  spokenEdits = []
  reviewAnchor = undefined
  const keepEditing = scope === previousScope && sending?.scope === scope && sending.text !== editing
  const saved = restoreDraft(key)
  answerText.value = keepEditing ? editing : saved.answer
  speechHints.value = keepEditing ? [] : saved.uncertain
  ruleResponse.value = ruleOffer.value ? saved.rule : undefined
  contrastPrediction.value = contrastCase.value ? saved.prediction : ''
  contrastMode.value = saved.confirmRun ? 'reconfirm' : 'adaptive'
  retryTopic.value = canReviseTopic.value && Object.hasOwn(lastAnswer.value?.retry_topics ?? {},saved.topic) ? saved.topic : ''
  allowRetryInvitation.value = false
  allowPredictionInvitation.value = false
  restored.value = !!(saved.answer || contrastPrediction.value || retryTopic.value || ruleResponse.value)
  evalError.value = ''
}, { immediate: true })
watch(answerText, () => {
  spokenEdits = []
  speechHints.value = []
  pendingPrediction.value = ''
  restored.value = false
}, { flush: 'sync' })
function restoreDraft(key: string) {
  storageOk.value = true
  try {
    const data = key && sessionStorage.getItem(key)
    if (data || !key) return readProjectDraft(data)
    const draft = readProjectDraft(null)
    const oldKey = 'pp_interview_draft:' + JSON.stringify([draftScope.value, activeQuestion.value])
    const oldTopic = 'pp_interview_draft:topic:' + lastAnswer.value?.turn_id
    draft.answer = sessionStorage.getItem(oldKey) || ''
    draft.topic = sessionStorage.getItem(oldTopic) || ''
    if (draft.answer || draft.topic) {
      sessionStorage.setItem(key, JSON.stringify(draft))
      sessionStorage.removeItem(oldKey)
      sessionStorage.removeItem(oldTopic)
    }
    return draft
  } catch {
    storageOk.value = false
    return readProjectDraft(null)
  }
}
function forgetDraft(key:string) {
  try { sessionStorage.removeItem(key) } catch { storageOk.value = false }
}
watch([answerText, ruleResponse, contrastPrediction, contrastMode, retryTopic, speechHints], () => {
  const key = draftKey.value
  if (!key) return
  const draft: ProjectDraft = {
    answer: answerText.value, rule: ruleResponse.value, prediction: contrastPrediction.value,
    topic: retryTopic.value, confirmRun: contrastMode.value !== 'adaptive' || !!lastAnswer.value?.challenge_receipt?.contrast,
    uncertain: speechHints.value,
  }
  if (!draft.answer && !draft.prediction && !draft.topic && !draft.rule) return forgetDraft(key)
  try {
    sessionStorage.setItem(key, JSON.stringify(draft))
    storageOk.value = true
  } catch { storageOk.value = false }
})
onUnmounted(() => {
  stopRecording?.()
  clearInterval(timer)
  window.removeEventListener('online', updateNetwork)
  window.removeEventListener('offline', updateNetwork)
})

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
  if (!canSubmit.value || sending || !currentProbe.value) return
  if (!voiceInterview.value && sessionStorage.getItem(`pp_interview_draft:voice-pending:${JSON.stringify([draftScope.value, activeQuestion.value])}`)) {
    emit('mode','voice')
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
  sentAt.value = performance.now()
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
      ...(selectedSession.value ? { expected_revision: selectedSession.value.revision } : {}),
      ...(selectedSession.value ? { session_id: selectedSession.value.session_id } : {}),
      probe_id: currentProbe.value.probe_id,
      skill_domain: currentProbe.value.skill_domain,
      question: qText,
      answer: aText,
      ...(ruleOffer.value && ruleResponse.value ? { rule_response: ruleResponse.value } : {}),
      ...(canOfferPrediction.value && allowPredictionInvitation.value ? {allow_prediction_invitation:true} : {}),
      ...(canReviseTopic.value && retryTopic.value ? {retry_topic:retryTopic.value} :
        retryChoiceSelected.value && allowRetryInvitation.value ? { allow_retry_invitation: true } : {}),
      ...(contrastCase.value && contrastPrediction.value.trim() ? { contrast_prediction: contrastPrediction.value.trim() } : {}),
      ...(ruleResponse.value === 'confirm' && ruleOffer.value && contrastPrediction.value.trim() && contrastMode.value !== 'reconfirm'
        ? { contrast_mode: contrastMode.value } : {}),
      ...(visibleHints.value.length ? { speech_uncertain_words: visibleHints.value } : {}),
      interaction_mode: voiceInterview.value?.connected || voiceInterview.value?.videoAnalysis ? 'video' : voiceInterview.value?.active || submittedPlaybacks.length ? 'voice' : 'text',
      ...(submittedPlaybacks.length ? { voice_playbacks: submittedPlaybacks } : {}),
      unified_diff: currentProbe.value.unified_diff,
      deterministic_oracle: currentProbe.value.deterministic_oracle,
      expected_reasoning_points: currentProbe.value.expected_reasoning_points,
      evidence_id: currentProbe.value.probe_id,
      history: thread.value.map((t) => ({ question: t.question, answer: t.answer })),
    }, premise ? undefined : index, voiceInterview.value?.deliverySnapshot(aText))
    if (saved) {
      playbacks = playbacks.filter(trace => !submittedPlaybacks.includes(trace))
      if (submittedDraftKey && (draftKey.value !== submittedDraftKey || answerText.value === rawAnswer)) forgetDraft(submittedDraftKey)
      if (stillSelected() && draftScope.value === submittedScope && answerText.value === rawAnswer) answerText.value = ''
    } else if (stillSelected() && contrastMode.value === 'direct') {
      contrastMode.value = 'reconfirm'
    }
  } catch (err: any) {
    if (stillSelected()) evalError.value = err?.message || '评估失败'
  } finally {
    sending = undefined
  }
}

function handleComposerKeydown(e: KeyboardEvent) {
  if (!e.isComposing && (e.ctrlKey || e.metaKey) && e.key === 'Enter') {
    e.preventDefault()
    submitEvaluation()
  }
}

</script>

<template>
  <div class="room">
    <header v-if="!embedded" class="session-strip">
      <div class="session-heading">
        <h1>模拟面试</h1>
        <span v-if="!missionId" class="text-muted">任务尚未就绪</span>
        <span v-else-if="selectedSession" class="session-state" :class="{ idle: isClosed || isPaused }">
          <i />{{ isPaused ? '已暂停' : isClosed ? '已结束' : '进行中' }}
        </span>
        <span v-else class="session-state idle">{{ legacyMode ? '不限时练习' : '面试准备' }}</span>
        <button v-if="missionId && !legacyMode && !isClosed" class="mode-toggle"
                :disabled="sessionBusy || evaluating" @click="legacyMode = true">不限时练习</button>
        <button v-else-if="missionId && session && legacyMode" class="mode-toggle"
                :disabled="sessionBusy || evaluating" @click="legacyMode = false">返回本场面试</button>
      </div>

      <div v-if="selectedSession && !isClosed" class="session-actions">
        <div class="clock" :class="{ overtime: remaining < 0 }" aria-label="面试时间">
          <Clock3 :size="16"/><span class="elapsed">活动 {{ formatTime(displayedElapsed) }}</span>
          <span>{{ remaining >= 0 ? '剩余' : '超时' }}</span><b>{{ formatTime(remaining) }}</b>
        </div>
        <button class="btn-secondary" :disabled="sessionBusy || evaluating" @click="sessionAction(isPaused ? 'resume' : 'pause')">
          <component :is="isPaused ? Play : Pause" :size="14" />{{ isPaused ? '恢复' : '暂停' }}
        </button>
        <button class="adjust" aria-label="调整时长" :aria-expanded="adjustTime" @click="adjustTime = !adjustTime">
          <span>调整时长</span><ChevronDown :size="15"/>
        </button>
        <button class="end-session" :disabled="sessionBusy || evaluating" @click="sessionAction('finish')">
          <LogOut :size="15"/>结束面试
        </button>
      </div>
      <div v-if="missionId && (!session || session.status === 'finished')" class="session-actions presets">
        <button v-if="isClosed" class="btn-secondary" @click="emit('navigate','report')">查看本场报告</button>
        <span class="text-subtle" v-else>面试时长</span>
        <div class="segments">
          <button v-for="m in [60,180]" :key="m" :aria-pressed="duration === m" @click="duration = m">{{ m / 60 }}小时</button>
        </div>
        <label class="inline-flex gap-1 items-center">自定 <input v-model.number="duration" type="number" min="1" step="1" aria-label="自定时长（分钟）"> 分钟</label>
        <button class="btn-primary" :disabled="sessionBusy || !probes.length || evaluating" @click="sessionAction('start')">
          <Play :size="14" />开始面试
        </button>
      </div>
      <div v-if="adjustTime && selectedSession && !isClosed" class="resize-controls">
        <label>调整为 <input v-model.number="duration" type="number" min="1" step="1" aria-label="调整面试时长（分钟）"> 分钟</label>
        <button class="btn-primary" :disabled="sessionBusy || evaluating" @click="sessionAction('resize')">确定调整</button>
        <button class="text-subtle" @click="adjustTime = false; duration = selectedSession.duration_minutes">取消</button>
      </div>
      <p v-if="sessionError" role="alert" class="w-full text-warning">{{ sessionError }}</p>
    </header>

    <nav v-if="missionId" class="probe-strip" :class="{single:embedded && probes.length===1}" aria-label="面试题目">
      <select class="probe-picker" :value="activeIdx" aria-label="切换面试题"
              @change="emit('select', Number(($event.target as HTMLSelectElement).value))">
        <option v-for="(p, idx) in props.probes" :key="p.probe_id" :value="idx">
          第{{ idx + 1 }}题 · {{ p.mutation_label }}
        </option>
        <option v-if="!embedded" :value="-1">前提辨析</option>
      </select>
      <button v-for="(p, idx) in props.probes" :key="p.probe_id" :aria-current="activeIdx === idx ? 'step' : undefined"
        @click="emit('select', idx)">
        <CheckCircle2 v-if="turns.some(t => !t.retracted && (t.session_id ?? null) === (selectedSession?.session_id ?? null) && matchesProbe(t, p.probe_id, idx, scanId) && ['supported', 'premise_corrected'].includes(t.verdict))" :size="16" />
        <span v-else class="probe-num">{{ String(idx + 1).padStart(2,'0') }}</span>
        <span><span class="sr-only">探针 {{ idx + 1 }} · </span>{{ p.mutation_label }}</span>
      </button>
      <button v-if="!embedded" :aria-current="premiseCaseActive ? 'step' : undefined" @click="emit('select', -1)">
        <Scale :size="16"/><span>前提辨析</span>
      </button>
    </nav>

    <!-- Empty State -->
    <div v-if="missionId && !currentProbe" class="flex-1 flex items-center justify-center p-10 text-center">
      <div class="space-y-3">
        <GitCompare class="mx-auto h-7 w-7 text-muted" />
        <p class="text-sm text-subtle">尚未生成反事实代码探针，请先运行「简历与源码体检」。</p>
        <button @click="emit('navigate', 'quickscan')" class="rounded-md btn-primary px-3.5 py-1.5 text-xs font-medium cursor-pointer">
          前往体检
        </button>
      </div>
    </div>

    <div v-else-if="missionId && currentProbe" class="room-panes">
      <section class="sheet source" :class="{ expanded: showSource }">
        <button class="source-switch" :aria-label="showSource ? '收起源码' : '查看源码'" :aria-expanded="showSource" @click="showSource = !showSource">
          <FileCode2 :size="17"/><span class="truncate">{{ currentProbe.path }}</span>
          <span class="ml-auto shrink-0">{{ showSource ? '收起源码' : '查看源码' }}</span>
          <ChevronDown :size="15"/>
        </button>
        <div class="pane-title">
          <Code2 :size="19" /><h2>源码依据</h2>
          <span v-if="currentProbe.ast_verified" class="verified"><ShieldCheck :size="14" />语法校验通过</span>
          <button class="icon-control ml-auto" :aria-pressed="wrapCode" title="自动换行" aria-label="自动换行" @click="wrapCode = !wrapCode">
            <WrapText :size="17"/>
          </button>
        </div>
        <div class="source-content">
          <div class="source-location">
            <span class="location" :title="currentProbe.path"><FileCode2 :size="15"/><span class="truncate">{{ currentProbe.path }}</span></span>
            <div v-if="!currentProbe.lab_prompt" class="segments">
              <button v-for="mode in (['diff', 'before', 'after'] as const)" :key="mode"
                @click="viewMode = mode" :aria-pressed="viewMode === mode">
                {{ mode === 'diff' ? 'Diff 对比' : mode === 'before' ? '原代码' : '变异后' }}
              </button>
            </div>
          </div>
          <CodeViewer
            :code="currentProbe.lab_prompt ? currentProbe.before_code : viewMode === 'diff' ? currentProbe.unified_diff : viewMode === 'before' ? currentProbe.before_code : currentProbe.after_code"
            :mode="!currentProbe.lab_prompt && viewMode === 'diff' ? 'diff' : 'python'"
            :start-line="legacyLocation ? 1 : currentProbe.line_start"
            :title="currentProbe.symbol" :wrap="wrapCode"
            :subtitle="legacyLocation ? '摘录内行号，原文件位置待核对' : `第 ${currentProbe.line_start}-${currentProbe.line_end} 行`"
            max-height="none"
          />
          <details v-if="currentProbe.lab_prompt" :open="currentProbe.mutation_type === 'project_example'" class="example">
            <summary class="cursor-pointer font-semibold">{{ currentProbe.mutation_type === 'project_example' ? '本轮项目样例' : '查看训练任务要求' }}</summary>
            <p class="mt-2 whitespace-pre-line leading-relaxed">{{ currentProbe.lab_prompt }}</p>
            <template v-if="thread.length">
              <p v-for="fact in currentProbe.input_facts" :key="fact" class="mt-1 text-subtle">{{ fact }}</p>
            </template>
          </details>
          <aside v-if="selectedRule" class="evidence-card">
            <strong><GitCompare :size="16"/>本轮核对的边界</strong>
            <code>{{ currentProbe.symbol }}({{ typeof selectedRule.input === 'string' ? JSON.stringify(selectedRule.input) : selectedRule.input }})</code>
            <p v-if="lastAnswer?.case_decision">你的预测　<code>{{ lastAnswer.case_decision.predicted }}</code></p>
            <p v-else>这个输入不在原样例中。先核对复述，再说说你认为它会返回什么。</p>
            <details v-if="selectedRule.selection" class="selection-note">
              <summary>为什么选这个输入？</summary>
              <p>原样例下，这条规则和源码的结果相同。这个输入能区分两者。</p>
              <p v-if="selectedRule.selection.behaviors > 2">
                在{{ selectedRule.selection.eligible_inputs }}个可区分输入中，这一例能把{{ selectedRule.selection.behaviors }}组候选行为缩小到最多{{ selectedRule.selection.max_remaining }}组。
                局部代码变化只用于选题。
              </p>
            </details>
          </aside>
          <aside v-if="deliveries && !delivery" class="evidence-card delivery-card">
            <strong><GitCompare :size="16"/>本轮投递顺序</strong>
            <table>
              <thead><tr><th>次序</th><th>任务</th><th>请求ID</th><th>内容指纹</th></tr></thead>
              <tbody>
                <tr v-for="(record, i) in deliveries" :key="i">
                  <th scope="row">第{{ i + 1 }}次</th>
                  <td v-for="(value, col) in record" :key="col">
                    <span :class="{ changed: i > 0 && value !== deliveries[i - 1][col] }">{{ value }}</span>
                  </td>
                </tr>
              </tbody>
            </table>
            <p>首次写入已完成，响应丢失。高亮表示与上一次不同的字段。</p>
          </aside>
        </div>

      </section>

      <section class="sheet discussion">
        <div class="pane-title">
          <MessageSquareText :size="18" /><h2><span class="talk-title">面试对话</span>
            <span class="compact-title">{{lastAnswer?.host || '面试官'}} · 第{{thread.length+1}}轮</span></h2>
          <InterviewModes v-if="!isClosed" class="ml-auto" :mode="inputMode" :disabled="sessionBusy || evaluating"
            :video-unavailable="!selectedSession" @select="emit('mode',$event)"/>
        </div>
        <div ref="transcriptPane" class="transcript" :class="{ 'current-only': !historyExpanded && !isClosed }">
          <div v-if="inputMode==='video'" ref="videoHost" class="video-host"/>
          <button v-if="thread.length && !isClosed" class="mobile-history" :aria-expanded="historyExpanded"
            @click="historyExpanded=!historyExpanded">
            <MessageSquareText :size="15"/><span v-if="!historyExpanded && quote" class="last-quote">你刚才说「{{quote}}」</span>
            <span>{{historyExpanded ? '收起本题记录' : '查看本题前'+thread.length+'轮问答'}}</span><ChevronDown :size="15"/>
          </button>
          <!-- Past Completed Rounds -->
          <div v-for="(turn, index) in thread" :key="turn.turn_id || index" class="past-round space-y-3">
            <div class="flex items-center justify-between gap-2 text-xs">
              <span class="text-muted">第 {{ index + 1 }} 轮 · {{ turn.verdict === 'ungraded' ? '回答记录' : '反馈' }}</span>
              <span v-if="formal && !turn.retracted" class="text-subtle">已记录</span>
              <span v-else-if="turn.retracted" class="text-brand">原判已撤回，不计入能力观察</span>
              <span v-else-if="turn.case_decision" class="text-brand">{{ turn.challenge_receipt ? '已有回执' : turn.case_decision.action === 'verify_boundary' && !turn.challenge_declined ? '边界预测有分歧 · 待运行' : '口头核对 · 未评分' }}</span>
              <span v-else-if="turn.static_review" class="text-brand">样例预测{{ turn.verdict === 'supported' ? '与推演一致' : '与推演不符' }}</span>
              <span v-else class="inline-flex items-center gap-1.5 font-medium" :style="{ color: verdictLabel(turn.verdict).text }">
                <span class="h-1.5 w-1.5 rounded-full" :style="{ backgroundColor: verdictLabel(turn.verdict).dot }" />
                {{ verdictLabel(turn.verdict).label }}
              </span>
            </div>

            <div class="border-l-2 border-line pl-3 space-y-1.5 text-sm">
              <p class="text-subtle">问：{{ turn.question }}</p>
              <p class="text-body">答：{{ turn.answer }}</p>
            </div>

            <p v-if="!formal" class="text-sm leading-relaxed text-ink" :class="{ 'line-through opacity-60': turn.retracted }">{{ turn.summary }}</p>
            <p v-if="turn.retained_quote && turn.evidence_decision?.action !== 'retry_probe'" class="text-xs text-subtle">本轮保留的说法：{{ turn.retained_quote }}</p>
            <p v-if="turn.previous_assessment_review" class="text-xs text-brand">
              原题 · {{ { retract: '撤回原判', confirm: '确认原判', unresolved: '回执尚不能决定原判' }[turn.previous_assessment_review.change] }} · {{ turn.previous_assessment_review.reason }}
            </p>
            <div v-if="turn.new_input_check" class="border-l-2 border-brand pl-3 text-xs space-y-1">
              <p>新输入 <code>{{ turn.new_input_check.call }}</code> · 你预测 <code>{{ turn.new_input_check.predicted }}</code></p>
              <p v-if="turn.new_input_check.matched != null">原函数实测 <code>{{ turn.new_input_check.actual }}</code> · {{ turn.new_input_check.matched ? '预测一致' : '与预测不同' }}</p>
              <p v-else>本次运行未完成，保留预测。</p>
              <p v-if="turn.new_input_check.confirmed_rule" class="text-subtle">你确认的规则　<code>{{ turn.new_input_check.confirmed_rule }}</code></p>
              <details v-else class="text-subtle">
                <summary class="cursor-pointer">为什么换这个输入</summary>
                <p>原样例下仍有{{ turn.new_input_check.survivors }}种边界改写会得到相同结果。这个输入可以区分其中{{ turn.new_input_check.separated }}种。</p>
                <p>一种假设改写　<code>{{ turn.new_input_check.contrast }}</code></p>
              </details>
            </div>
            <p v-if="turn.evidence_decision && (turn !== lastAnswer || isClosed)" class="text-xs text-subtle">{{ turn.evidence_decision.reason }}</p>
            <details v-if="turn.observation_receipt" class="text-xs text-subtle">
              <summary class="w-fit cursor-pointer text-brand">查看三个故障条件的对照记录</summary>
              <table class="mt-2 w-full text-left">
                <caption class="pb-1 text-left">受控工单实验 · 请求键与最终工单数</caption>
                <thead><tr><th scope="col">条件</th><th scope="col">重用键</th><th scope="col">逐次换键</th></tr></thead>
                <tbody>
                  <tr v-for="run in turn.observation_receipt.runs" :key="run.condition" class="border-t border-line align-top">
                    <th class="py-1 pr-2 font-normal" scope="row">{{ run.description }}{{ run.condition === turn.observation_receipt.selected_condition ? '（本次）' : '' }}</th>
                    <td class="p-1">{{ run.stable_keys.join(' → ') }} · {{ run.stable_count }}条</td>
                    <td class="p-1">{{ run.fresh_keys.join(' → ') }} · {{ run.fresh_count }}条</td>
                  </tr>
                </tbody>
              </table>
            </details>

            <!-- Critic Interception Callout -->
            <div
              v-if="!formal && turn.verdict !== 'ungraded' && turn.rejected_false_gaps?.length"
              class="border-l-2 border-brand bg-brand/[0.06] px-3 py-2 space-y-1"
            >
              <div class="flex items-center gap-1.5 text-xs font-medium text-brand">
                <ShieldCheck class="h-3.5 w-3.5 text-brand" />
                <span>对抗复核拦截了 {{ turn.rejected_false_gaps?.length }} 条伪缺口</span>
              </div>
              <div v-for="(item, i) in turn.rejected_false_gaps" :key="i" class="text-xs text-body">
                <span class="line-through text-muted">{{ item.gap }}</span>
                <span class="ml-1.5 text-brand">→ {{ item.reason }}</span>
              </div>
            </div>

            <div v-if="!formal && turn.verdict === 'ungraded' && turn.reference_points?.length" class="space-y-1 text-xs">
              <div class="font-medium text-brand">参考要点（自查）</div>
              <ul class="space-y-1 text-subtle"><li v-for="(point, i) in turn.reference_points" :key="i">· {{ point }}</li></ul>
            </div>
            <p v-if="turn.static_review && !turn.retracted" class="text-xs text-subtle">尚未实际运行。预测和解释分别核对。</p>
            <div v-if="!formal && !turn.case_decision && !turn.static_review && !turn.retracted && !['ungraded', 'prediction_correct', 'prediction_incorrect'].includes(turn.verdict)" class="grid gap-4 sm:grid-cols-2 text-xs pt-1">
              <div class="space-y-1">
                <div class="font-medium text-success">亮点</div>
                <ul v-if="turn.strengths?.length" class="space-y-1 text-subtle leading-relaxed">
                  <li v-for="(s, i) in turn.strengths" :key="i">· {{ s }}</li>
                </ul>
                <p v-else class="text-muted">—</p>
              </div>
              <div class="space-y-1">
                <div class="font-medium text-amberink">实质缺口</div>
                <ul v-if="turn.gaps?.length" class="space-y-1 text-subtle leading-relaxed">
                  <li v-for="(g, i) in turn.gaps" :key="i">· {{ g }}</li>
                </ul>
                <p v-else class="text-success">暂无可核实的遗漏</p>
              </div>
            </div>

          </div>
          <div v-if="isClosed" class="end-note">
            <CheckCircle2 :size="22"/><h3>本场面试已结束</h3>
            <p>你可以回看作答记录，或在报告里核对证据与反馈。</p>
            <button class="btn-primary" @click="emit('navigate','report')">查看面试报告 <ChevronRight :size="15"/></button>
          </div>

          <div v-if="!isClosed" class="current-round" ref="currentRound" aria-live="polite">
            <InterviewOrb v-if="!thread.length && inputMode!=='video'" class="project-orb" :live="voiceInterview?.listening" :paused="isPaused" :thinking="evaluating"/>
            <div class="question-label">
              <strong>{{lastAnswer?.host || '面试官'}}</strong><span>第{{ thread.length + 1 }}轮{{ thread.length ? '追问' : '提问' }}</span>
              <span v-if="delivery?.corrected" class="origin-note">按你的更正</span>
              <button v-if="!formal && !activeVerifyPrompt && currentProbe.deterministic_oracle" @click="fillSampleAnswer"
                      class="ml-auto text-xs text-subtle hover:text-brand">填入示范回答</button>
            </div>
            <InterviewReturn v-if="evidence" :key="evidence.receipt.attempt_id" :evidence="evidence"/>
            <p v-if="lastAnswer?.challenge_left && !lastAnswer.challenge_receipt" class="decision-note">已回到原题，未提交实战。接下来可以口头解释。</p>
            <p v-else-if="lastAnswer?.challenge_declined && !lastAnswer.challenge_receipt" class="decision-note">已选择口头讨论，本轮未运行代码。</p>
            <p v-else-if="invited" class="challenge-goal">{{ lastAnswer?.case_decision?.reason || lastAnswer?.challenge_goal }}</p>
            <p v-else-if="lastAnswer?.evidence_decision && !evidence" class="pace decision-note">
              <Sparkles :size="15"/>{{lastAnswer.evidence_decision.reason}}
            </p>
            <p v-if="retryTopic" class="question-text">你想讨论的是「{{lastAnswer?.retry_topics?.[retryTopic]}}」。请补充原意，我会按这个条件重新提问。</p>
            <template v-else-if="delivery">
              <div class="delivery-card live-delivery">
                <table aria-label="本轮投递顺序">
                  <thead><tr><th>投递</th><th>任务</th><th>请求ID</th><th>内容指纹</th></tr></thead>
                  <tbody>
                    <tr v-for="(row, i) in delivery.records" :key="i">
                      <th scope="row">第{{i+1}}次</th>
                      <td v-for="(value, col) in row" :key="col">
                        <span :class="{ changed: i>0 && value!==delivery.records[i-1][col] }"><span class="sr-only" v-if="i>0 && value!==delivery.records[i-1][col]">变为</span>{{value}}</span>
                      </td>
                    </tr>
                  </tbody>
                </table>
              </div>
              <p class="delivery-context">{{delivery.context}}</p>
              <p class="question-text">{{delivery.prompt}}</p>
            </template>
            <p v-else class="question-text"><template v-for="(part, i) in questionParts" :key="i"><code v-if="i % 2">{{ part }}</code><template v-else>{{ part }}</template></template></p>
            <div v-if="invited" class="invitation-actions">
              <select v-if="practiceOptions.length>1" aria-label="本次实战方式" v-model="practiceMode" class="border border-edge bg-paper rounded-lg px-2 py-1.5">
                <option value="code">代码实战</option><option value="vibe">Vibe Coding</option>
              </select>
              <button :disabled="sessionBusy || evaluating || offline" class="btn-primary" @click="challengeCurrentTurn('enter')">
                <FlaskConical :size="15"/>接受实战邀请
              </button>
              <button :disabled="sessionBusy || evaluating || offline" class="btn-secondary" @click="challengeCurrentTurn('decline')">这次只口答</button>
            </div>
            <p v-if="invited" class="invite-note">接受后暂停面试计时。只有提交实战，结果才会带回本场。</p>
            <div v-if="ruleOffer" class="rule-box space-y-2 text-sm">
              <p class="break-words text-subtle">你刚才说「{{ ruleOffer.quote }}」</p>
              <p>面试官的理解（x代表输入）　<code class="break-all text-brand">{{ ruleOffer.expression }}</code></p>
              <div class="flex flex-wrap gap-2" role="group" aria-label="核对面试官的复述">
                <button type="button" :disabled="evaluating || sessionBusy" :aria-pressed="ruleResponse === 'confirm'"
                  :class="ruleResponse === 'confirm' ? 'btn-primary' : 'btn-secondary'" class="rounded px-3 py-1.5"
                  @click="ruleResponse = 'confirm'; revealComposer()">复述准确</button>
                <button type="button" :disabled="evaluating || sessionBusy" :aria-pressed="ruleResponse === 'correct'"
                  :class="ruleResponse === 'correct' ? 'btn-primary' : 'btn-secondary'" class="rounded px-3 py-1.5"
                  @click="ruleResponse = 'correct'; contrastPrediction = ''; revealComposer()">我来更正</button>
              </div>
              <p class="text-subtle">{{ ruleResponse === 'correct' ? '请在回答中更正。不会按原复述运行或判分。' : '未确认的复述不计分。确认后可以尝试新输入，也可以只口答。' }}</p>
            </div>
            <div v-if="activeVerifyPrompt && !retryTopic" class="verify-choices" :class="{compact:delivery}" role="group" aria-label="选择预测结果">
              <button v-for="choice in activeVerifyPrompt.choices" :key="choice.id" type="button" :disabled="evaluating || sessionBusy"
                :aria-pressed="answerText.trim()===choice.label" @click="choosePrediction(choice.label)">{{ choice.label }}</button>
              <div v-if="pendingPrediction" role="group" aria-label="确认替换草稿" class="space-y-1 text-xs text-amberink">
                <p>当前已有自由回答。使用所选项将替换草稿。</p>
                <p class="text-body">所选：{{ pendingPrediction }}</p>
                <div class="flex gap-3"><button type="button" class="underline" @click="usePendingPrediction">使用所选项</button><button type="button" class="underline" @click="pendingPrediction = ''">保留草稿</button></div>
              </div>
              <p v-if="!delivery" class="text-xs text-subtle">选择后会填入草稿，确认无误再提交。</p>
            </div>
            <label v-if="canReviseTopic" class="topic-choice">
              {{retryTopic ? '更正条件' : '我理解偏了？'}}
              <select aria-label="更正追问条件" :value="retryTopic" @change="reviseTopic(($event.target as HTMLSelectElement).value)" :disabled="evaluating || isPaused">
                <option value="">{{ retryTopic ? '继续当前问题' : '更正追问条件' }}</option>
                <option v-for="(name,id) in lastAnswer?.retry_topics" :key="id" :value="id">{{name}}</option>
              </select>
            </label>
          </div>
          <AnswerSteps v-if="!isClosed && !isPaused && selectedSession?.agenda" stage="project" :question="activeQuestion"/>
          <div v-if="voiceOpen && !isClosed" class="space-y-2">
            <VoiceInterview :key="inputMode" ref="voiceInterview" :video-host="videoHost"
              :round-key="draftKey"
              :video-enabled="inputMode==='video'" :pin-video="inputMode==='video'" :mission-id="missionId" :session-id="selectedSession?.session_id"
              :question="activeQuestion" :spoken-question="spokenQuestion" :confirmation="ruleOffer?.confirmation" :scope="draftScope"
              :hold-turn="lastAnswer?.next_action==='wait'"
              :disabled="mediaDisabled" :busy="evaluating"
              :can-submit="canSubmit" @append="appendSpeech" @review-start="startReview"
              @replace-heard="replaceHeard" @playback="recordPlayback" @submit="submitEvaluation" />
            <button v-if="undoRevision && answerText === undoRevision.after" class="text-xs underline" @click="answerText = undoRevision.before; undoRevision = null">已按改口更新草稿 · 撤销</button>
            <template v-if="voiceTerms?.draft === answerText">
              <button v-for="item in voiceTerms.suggestions" :key="item.start" class="block text-xs text-brand underline" @click="acceptVoiceTerm(item)">
                将听写的「{{ item.heard }}」改为题面用词「{{ item.term }}」
              </button>
            </template>
          </div>

          <div v-if="selectedSession && !isClosed && !isPaused && !invited && !delivery && !evidence && (selectedSession.pacing.kind!=='advance' || probes.length>1)" class="pace">
            <Sparkles :size="15" /><span>{{ selectedSession.pacing.label }}</span>
            <button v-if="selectedSession.pacing.probe_index !== null && probes[selectedSession.pacing.probe_index] && selectedSession.pacing.probe_index !== activeIdx"
              class="text-brand font-medium" @click="emit('select', selectedSession.pacing.probe_index)">下一题 · {{ probes[selectedSession.pacing.probe_index].symbol }}</button>
          </div>
          <p v-if="isPaused" class="pace">面试已暂停，恢复后可继续提交。</p>
          <p v-if="!selectedSession && !legacyMode" class="pace">点击“开始面试”后计时。直接提交将作为不限时练习。</p>
          <p v-if="legacyMode && session?.status === 'running'" class="pace">当前是练习模式，原面试仍在计时。</p>
        </div>

        <div v-if="!isClosed" class="composer">
          <div class="composer-label"><Keyboard :size="16"/>你的回答
            <button v-if="!voiceOpen" @click="toggleVoiceInput" class="mic-toggle" :aria-pressed="recording" :disabled="mediaDisabled || evaluating"
              title="调用浏览器语音识别，仅填入草稿">
              <component :is="recording ? MicOff : Mic" :size="15"/>{{ recording ? '停止口述' : '语音口述' }}
            </button>
            <span v-if="draftKey && (answerText || contrastPrediction || retryTopic || ruleResponse)" class="draft-state">
              {{ !storageOk ? '无法暂存，请勿刷新' : restored ? '已恢复本轮草稿' : '草稿已暂存' }}
            </span>
          </div>
          <label v-if="allowPractice && !retryTopic && retryChoiceSelected" class="flex items-center gap-2 text-sm text-brand">
            <input v-model="allowRetryInvitation" type="checkbox" :disabled="evaluating || sessionBusy" />
            允许面试官在有分歧时建议实战
          </label>
          <label v-if="contrastCase" class="contrast-field flex flex-wrap items-center gap-2 text-xs">
            新输入的返回值
            <input v-model="contrastPrediction" maxlength="120" :disabled="evaluating || sessionBusy" placeholder="如 10、None 或 'ok'"
              class="rounded border border-edge bg-well px-2 py-1 font-mono" />
            <span v-if="!ruleOffer" class="text-subtle">选填。提交后单独运行原函数，不改写原样例成绩。</span>
          </label>
          <button v-if="confirmRun && !ruleOffer" type="button" class="permission" @click="contrastMode='direct'">确认随回答运行这次预测</button>
          <fieldset v-if="ruleOffer && ruleResponse === 'confirm'" class="check-mode" :disabled="sessionBusy || evaluating">
            <legend class="sr-only">选择核对方式</legend>
            <label><input v-model="contrastMode" type="radio" value="adaptive" />由面试官选择</label>
            <label><input v-model="contrastMode" type="radio" value="direct" />直接运行核对</label>
            <p v-if="confirmRun" role="status">已保留预测值，请重新选择核对方式。</p>
            <p v-else>{{ contrastMode === 'adaptive' ? (allowPractice ? '先口头核对，是否接受实战由你决定。' : '只做口头核对，本场不安排实战。') : '填写预测后，提交时单独运行原函数，不改写原样例成绩。' }}</p>
          </fieldset>
          <div v-if="currentProbe.lab_prompt && !thread.length && !answerText && !evaluating" class="prediction-options">
            <button v-for="choice in predictions" :key="choice"
              class="prediction-choice" @click="answerText = choice; composer?.focus()">{{ choice }}</button>
          </div>
          <button v-if="canOfferPrediction && !evaluating" type="button" :aria-pressed="allowPredictionInvitation"
            class="permission text-sm text-brand" @click="allowPredictionInvitation = !allowPredictionInvitation">
            <CheckCircle2 v-if="allowPredictionInvitation" :size="16"/>
            {{allowPredictionInvitation ? '已允许建议实战，点击取消' : '允许面试官在有分歧时邀请实战'}}
          </button>
          <textarea
            ref="composer"
            @focus="nextTick(() => composer?.closest('.composer')?.scrollIntoView({block:'nearest'}))"
            v-model="answerText"
            @keydown="handleComposerKeydown"
            :disabled="evaluating"
            maxlength="8000"
            rows="3"
            aria-label="你的回答"
            :placeholder="ruleOffer ? '解释你对新输入的判断，或更正刚才的复述…' : currentProbe.lab_prompt ? '写下你的判断和依据…' : '写下你的思路、关键条件和验证方式…'"
          />
          <DictationCheck :editor="composer" :words="speechHints" :text="answerText" :disabled="evaluating"/>
          <div class="submit-row">
            <span v-if="offline" role="alert" class="submit-note text-warning">连接已断开，恢复后可继续提交。</span>
            <span v-else-if="evaluating" role="status" class="submit-note">正在核对回答 · {{ waitingSeconds }}秒{{ waitingSeconds >= 8 ? '，请勿重复提交' : '' }}</span>
            <span v-else-if="failedAnswer && failureHere" role="alert" class="submit-note text-warning">
              {{ failedAnswer.message }}{{answerText === failedAnswer.answer ? '原题和草稿已保留。' : ''}}
              <button v-if="!answerText" class="underline" @click="answerText = failedAnswer.answer; composer?.focus()">取回回答草稿</button>
            </span>
            <details v-else-if="failedAnswer" class="submit-note text-warning">
              <summary>本题已更新，查看未确认的上次作答</summary>
              <p>{{failedAnswer.question}}</p><p>{{failedAnswer.answer}}</p>
            </details>
            <span v-else-if="evalError" role="alert" class="submit-note text-warning">{{ evalError }}</span>
            <span v-else-if="answerLength===1 || answerLength>8000" class="submit-note text-warning">请填写2至8000个字符。</span>
            <span v-else-if="answerLength>7000" class="input-note">{{answerLength}} / 8000</span>
            <span v-else-if="delivery && !retryTopic" class="input-note">可选一项或直接解释，提交后才记录。</span>
            <span v-else-if="!fileSource" class="input-note">按 Ctrl + Enter 提交</span>
            <span v-else class="input-note">提交时，模型服务可能收到源码片段和回答。</span>
            <div class="submit-actions">
              <select v-if="practiceTurn && !invited && practiceOptions.length>1" aria-label="本次实战方式" v-model="practiceMode" class="border border-edge bg-paper rounded-lg px-2 py-1.5">
                <option value="code">代码实战</option><option value="vibe">Vibe Coding</option>
              </select>
              <button
                v-if="!selectedSession || (practiceTurn && !invited && !retryTopic && !ruleResponse)"
                :disabled="sessionBusy || evaluating || offline"
                @click="selectedSession ? challengeCurrentTurn('enter') : emit('navigate', 'labs')"
                class="inline-flex items-center gap-1 rounded-md btn-secondary px-2.5 py-1.5 text-sm cursor-pointer"
              >
                <FlaskConical class="h-3 w-3 text-success" />
                <span>{{ !selectedSession ? '沙盒实战' : ruleOffer ? '只验证原样例' : '用实战验证这轮回答' }}</span>
              </button>
              <button
                @click="submitEvaluation"
                :disabled="!canSubmit"
                class="inline-flex items-center gap-1.5 rounded-md btn-primary px-3.5 py-1.5 text-xs font-medium disabled:opacity-50 cursor-pointer"
              >
                <Loader2 v-if="evaluating" class="h-3.5 w-3.5 animate-spin" />
                <Send v-else class="h-3.5 w-3.5" />
                <span>{{ evaluating ? '处理中…' : retryTopic ? '更正并重新提问' : failureHere && answerText.trim()===failedAnswer?.answer ? '重试提交' : '提交回答' }}</span>
              </button>
            </div>
          </div>
        </div>
      </section>
    </div>
  </div>
</template>
<style scoped src="./interview.css"></style>
