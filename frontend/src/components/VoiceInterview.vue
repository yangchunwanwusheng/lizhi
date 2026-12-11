<script setup lang="ts">
import { api } from '../api'
import { ref, shallowRef, watch, onMounted, onUnmounted } from 'vue'
import { openLocalVoice } from '../localVoice'
import { ReviewAudio } from '../utteranceAudio'
import { isAcknowledgement, matchesPlayback, VoiceFloor, type PlaybackTrace } from '../voiceFloor'
import InterviewVideo from './InterviewVideo.vue'

const props = defineProps<{ question: string; scope: string; disabled: boolean; busy: boolean; canSubmit: boolean; missionId: string; sessionId?: string }>()
const emit = defineEmits<{ (event: 'append', text: string, uncertain?: string[]): void; (event: 'submit'): void; (event: 'review-start', segments: string[]): void; (event: 'replace-heard', original: string, revised: string): void; (event: 'playback', scope: string, question: string, trace: PlaybackTrace): void }>()
const active = ref(false)
const error = ref('')
const interim = ref('')
const pendingKey = (scope: string, question: string) => `pp_interview_draft:voice-pending:${JSON.stringify([scope, question])}`
let boundKey = pendingKey(props.scope, props.question)
const pending = ref(sessionStorage.getItem(boundKey) || '')
const preparing = ref(false)
const voices = ref<SpeechSynthesisVoice[]>([])
const voiceURI = ref('')
let controller: AbortController | undefined
let session: { close(): void } | undefined
const reviewAudio = new ReviewAudio()
const reviewClip = shallowRef<ReturnType<ReviewAudio['append']>>()
const reviewedText = ref('')
let reviewedOriginal = ''
const reviewing = ref(false)
let reviewAbort: AbortController | undefined
function clearReview() {
  reviewAbort?.abort()
  reviewAbort = undefined
  reviewing.value = false
  reviewClip.value = undefined
  reviewAudio.clear()
  reviewedText.value = ''
}
async function relisten() {
  const segment = reviewClip.value
  if (!segment || reviewing.value) return
  const req = new AbortController()
  reviewAbort = req
  reviewedOriginal = segment.segments.join('\n')
  reviewedText.value = ''
  emit('review-start', segment.segments)
  reviewing.value = true
  error.value = ''
  try {
    const result = await api.relisten(segment.blob, req.signal)
    if (req.signal.aborted) return
    reviewedText.value = result.text
    if (!result.text) error.value = '这段未听出文字，可直接编辑草稿。'
  } catch (cause) {
    if (!req.signal.aborted) error.value = cause instanceof Error ? cause.message : '复听未完成'
  } finally {
    if (reviewAbort === req) reviewing.value = false
  }
}
let generation = 0
const floor = new VoiceFloor()
let acknowledgementStart = false
let pausedByCommand = false
let segmentDuringSpeech = false
let interruptedByAnswer = false

const speakingNow = ref(false)
let speechSequence = 0
let spokenFragment = ''
let playback: { scope: string; question: string; start: number; signals: Pick<PlaybackTrace, 'first_signal_ms' | 'first_text_ms' | 'first_ack_ms'> } | undefined
function markSignal(field: keyof NonNullable<typeof playback>['signals']) {
  if (playback) playback.signals[field] ??= Math.round(performance.now() - playback.start)
}
function finishPlayback(outcome: PlaybackTrace['outcome']) {
  if (playback) {
    const { scope, question, start, signals } = playback
    playback = undefined
    emit('playback', scope, question, { ...signals, end_ms: Math.round(performance.now() - start), outcome })
  }
  speakingNow.value = false
}
function stopSpeech(outcome: PlaybackTrace['outcome'] = 'cancelled') {
  speechSequence++
  window.speechSynthesis?.cancel()
  finishPlayback(outcome)
}
function closeInput() {
  clearReview()
  generation++
  floor.reset()
  controller?.abort()
  controller = undefined
  session?.close()
  session = undefined
  interim.value = ''
  acknowledgementStart = false
  pausedByCommand = false
  segmentDuringSpeech = false
  interruptedByAnswer = false
  preparing.value = false
}
function stop() {
  active.value = false
  closeInput()
  stopSpeech()
}
function stopManually() {
  if (interim.value) pending.value = pending.value ? `${pending.value}\n${interim.value}` : interim.value
  stop()
}
function refreshVoices() {
  voices.value = window.speechSynthesis?.getVoices().filter(v => v.localService && /^zh([_-]|$)/i.test(v.lang)) ?? []
  if (!voices.value.some(v => v.voiceURI === voiceURI.value)) voiceURI.value = voices.value[0]?.voiceURI ?? ''
}
function speak(text: string) {
  floor.reset()
  stopSpeech()
  spokenFragment = ''
  const voice = voices.value.find(v => v.voiceURI === voiceURI.value)
  if (!voice || !window.speechSynthesis) { error.value = '没有可用的本地中文朗读音色，请在系统中安装中文语音。'; return }
  const utterance = new SpeechSynthesisUtterance(text)
  const sequence = speechSequence
  const scope = props.scope
  utterance.onstart = () => {
    if (sequence !== speechSequence) return
    speakingNow.value = true
    playback = { scope, question: text, start: performance.now(), signals: {} }
  }
  utterance.onend = () => { if (sequence === speechSequence) finishPlayback('ended') }
  utterance.onboundary = event => {
    if (sequence === speechSequence && event.name === 'word') {
      // charIndex denotes the start of the next word. Only use completed speech.
      spokenFragment = text.slice(Math.max(0, event.charIndex - 48), event.charIndex)
    }
  }
  utterance.voice = voice
  utterance.lang = voice.lang
  utterance.onerror = event => {
    if (sequence !== speechSequence) return
    finishPlayback('error')
    if (event.error !== 'interrupted' && event.error !== 'canceled') error.value = `朗读失败：${event.error}`
  }
  window.speechSynthesis.speak(utterance)
}
async function listen() {
  closeInput()
  const current = generation
  const abort = new AbortController()
  controller = abort
  preparing.value = true
  try {
    const opened = await openLocalVoice({
      onLevel(rms, ms, crossing) {
        if (current !== generation || !speakingNow.value || !active.value || props.disabled || props.busy) return
        if (rms >= 0.005) markSignal('first_signal_ms')
        if (floor.audio(rms, ms, crossing)) {
          segmentDuringSpeech = true
          interruptedByAnswer = true
          stopSpeech(floor.decision)
        }
      },
      onText(text, final, uncertain, clip) {
        if (current !== generation || !active.value || props.disabled || props.busy) return
        const value = text.trim()
        if (!value) return
        const command = value.replace(/[\s，。！？、,.!?]/g, '')
        const speaking = speakingNow.value
        if (speaking) {
          markSignal('first_text_ms')
          if (isAcknowledgement(value)) markSignal('first_ack_ms')
        }
        if (speaking) segmentDuringSpeech = true
        const length = command.length
        if (speaking && command === '等等') {
          pausedByCommand = true
          stopSpeech('command')
        }
        if (speaking && isAcknowledgement(value)) acknowledgementStart = true
        const substantial = length >= 8 || /^(打断一下|我想补充|我有问题)/.test(command)
        if (speaking && !pausedByCommand && floor.text(value, spokenFragment)) {
          interruptedByAnswer = true
          stopSpeech('words')
        }
        if (!final) { interim.value = value; return }
        floor.reset()
        interim.value = ''
        const backchannel = segmentDuringSpeech && isAcknowledgement(value)
        const uncertainShort = !substantial && (pausedByCommand || backchannel || (!interruptedByAnswer && (acknowledgementStart || segmentDuringSpeech)))
        pausedByCommand = false
        acknowledgementStart = false
        segmentDuringSpeech = false
        interruptedByAnswer = false
        if (command === '等等') { reviewAudio.clear(); return }
        if (uncertainShort || (speaking && matchesPlayback(value, spokenFragment))) {
          reviewAudio.clear()
          pending.value = pending.value ? `${pending.value}\n${value}` : value
          return
        }
        if (command === '回答完毕') {
          if (!props.canSubmit) { error.value = '回答草稿为空，请先作答。'; return }
          closeInput(); stopSpeech(); emit('submit'); return
        }
        reviewClip.value = reviewAudio.append(value, clip)
        emit('append', value, uncertain)
      },
      onError(message) { if (current === generation) { error.value = message; stopManually() } },
    }, abort.signal)
    if (current !== generation || !active.value) { opened.close(); return false }
    session = opened
    preparing.value = false
    return true
  } catch (cause) {
    if (current === generation && !abort.signal.aborted) { error.value = cause instanceof Error ? cause.message : '本地语音启动失败'; stopManually() }
    return false
  }
}
async function start() {
  if (props.busy || props.disabled) return
  error.value = ''
  refreshVoices()
  active.value = true
  const question = props.question
  if (await listen() && active.value && question === props.question) { speak(question) }
}
function prepareSubmit() {
  if (interim.value) pending.value = pending.value ? `${pending.value}\n${interim.value}` : interim.value
  if (pending.value) {
    stop()
    error.value = '有待确认的语音片段，请加入草稿或丢弃后再提交。'
    return false
  }
  if (props.canSubmit && speakingNow.value) stopSpeech()
  return true
}
function addPending() {
  if (pending.value) emit('append', pending.value)
  pending.value = ''
  error.value = ''
}
defineExpose({ prepareSubmit })
watch([pending, interim], ([confirmed, partial]) => {
  const value = [confirmed, partial].filter(Boolean).join('\n')
  if (value) sessionStorage.setItem(boundKey, value)
  else sessionStorage.removeItem(boundKey)
}, { flush: 'sync' })
watch([() => props.scope, () => props.question], ([scope, question], [oldScope]) => {
  if (interim.value) pending.value = pending.value ? `${pending.value}\n${interim.value}` : interim.value
  if (scope !== oldScope) stop()
  else { closeInput(); stopSpeech() }
  boundKey = pendingKey(scope, question)
  pending.value = sessionStorage.getItem(boundKey) || ''
  error.value = ''
}, { flush: 'sync' })
watch(() => props.disabled, disabled => { if (disabled) stopManually() }, { flush: 'sync' })
watch([() => props.question, () => props.busy], ([question, busy], [oldQuestion, oldBusy]) => {
  if (!active.value || props.disabled) return
  if (busy) { closeInput(); stopSpeech(); return }
  if (question !== oldQuestion || oldBusy) {
    void (async () => {
      if (await listen() && active.value && question === props.question && !props.busy) { speak(question) }
    })()
  }
})
onMounted(() => { refreshVoices(); window.speechSynthesis?.addEventListener('voiceschanged', refreshVoices) })
onUnmounted(() => { stopManually(); window.speechSynthesis?.removeEventListener('voiceschanged', refreshVoices) })
</script>

<template>
  <div class="space-y-2 rounded border border-white/10 bg-[#141417] p-2 text-xs">
    <div class="flex flex-wrap items-center gap-2">
      <button class="rounded btn-secondary px-2 py-1 disabled:opacity-50" :disabled="disabled || (busy && !active)" @click="active ? stopManually() : start()">{{ active ? '退出语音面试' : '开始语音面试' }}</button>
      <label class="text-[#A4A4AF]">本地中文音色
        <select v-model="voiceURI" class="max-w-40 rounded border border-white/15 bg-[#0C0C0E] px-1 py-1 text-[#EAEAEF]">
          <option v-if="!voices.length" value="">无可用音色</option>
          <option v-for="voice in voices" :key="voice.voiceURI" :value="voice.voiceURI">{{ voice.name }}</option>
        </select>
      </label>
      <button v-if="active" class="underline text-[#C4B5FD]" @click="stopSpeech()">停止朗读，继续收听</button>
      <button class="underline text-[#C4B5FD] disabled:opacity-50" :disabled="!voiceURI" @click="speak('你好，这是本地中文语音试听。')">试听</button>
      <span v-if="active" class="text-[#7DD4AE]">{{ busy ? '等待评审' : preparing ? '正在准备本地语音…' : '持续聆听中' }}</span>
    </div>
    <p class="text-[#9898A3]">可尝试说“等等”停止朗读，识别可能不稳定，也可点击“停止朗读，继续收听”。完整说出“回答完毕”提交；停顿不会提交，文字可随时修改。</p>
    <p class="text-[#9898A3]">说“上一句改为……”可替换上一段听写。提交前可编辑或撤销。</p>
    <InterviewVideo v-if="sessionId && !disabled" :mission-id="missionId" :session-id="sessionId" :speaking="speakingNow" @start-voice="!active && start()" />
    <div v-if="reviewClip || reviewedText" class="space-y-1">
      <button v-if="reviewClip" class="underline text-[#C4B5FD]" :disabled="reviewing || busy || disabled" @click="relisten">{{ reviewing ? '正在复听…' : reviewClip.segments.length === 1 ? '发送上段录音到项目服务复听' : `发送最近${reviewClip.segments.length}段回答到项目服务复听` }}</button>
      <p v-if="reviewedText">复听文稿：{{ reviewedText }} <button class="underline" @click="emit('replace-heard', reviewedOriginal, reviewedText)">采用这段文稿</button></p>
    </div>
    <p v-if="interim" class="text-[#9898A3]">识别中：{{ interim }}</p>
    <div v-if="pending" class="text-[#D4D4DC]">待确认：{{ pending }} <button class="underline text-[#C4B5FD]" @click="addPending">加入草稿</button> <button class="underline" @click="pending = ''; error = ''">丢弃</button></div>
    <p v-if="error" role="alert" class="text-[#F29CA0]">{{ error }}</p>
  </div>
</template>
