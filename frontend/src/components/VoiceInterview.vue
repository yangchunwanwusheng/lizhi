<script setup lang="ts">
import { AudioLines, CircleStop, Mic, Volume2 } from 'lucide-vue-next'
import { api } from '../api'
import { computed, inject, ref, shallowRef, watch, onMounted, onUnmounted } from 'vue'
import { spokenControl } from '../delivery/pace'
import { supportKey } from '../delivery/support'
import { LocalVoiceModel, openLocalVoice } from '../localVoice'
import { ReviewAudio } from '../utteranceAudio'
import { auditionText, planUtterance, preferredVoice, sayQuestion, soundChoicesFor, voiceFor, type Timbre, type QuestionVoice, type SpeechSpeed, type VoiceOptions } from '../questionVoice'
import { closedBeforeRequest, isAcknowledgement, isReplyToConfirmation, matchesPlayback, VoiceFloor, type PlaybackTrace } from '../voiceFloor'
import InterviewVideo from './InterviewVideo.vue'
import DeliveryCoach from './DeliveryCoach.vue'
import { SpeechMotion } from '../interviewer/speechMotion'
const lips=new SpeechMotion()
const support=inject(supportKey,undefined)
const studioVoice=ref(false)
const motionIssue=ref('')
const yielding=ref(false)
let yieldTimer: ReturnType<typeof setTimeout> | undefined

const props = defineProps<{ question: string; spokenQuestion?: string; confirmation?: string; scope: string; disabled: boolean; busy: boolean; canSubmit: boolean; missionId: string; sessionId?: string; videoHost?: HTMLElement; videoEnabled?: boolean; pinVideo?: boolean; hostName?: string; holdTurn?:boolean; roundKey?:string }>()
const emit = defineEmits<{ (event: 'append', text: string, uncertain?: string[]): void; (event: 'submit'): void; (event: 'review-start', segments: string[]): void; (event: 'replace-heard', original: string, revised: string): void; (event: 'playback', scope: string, question: string, trace: PlaybackTrace): void }>()
const paceUtterance=ref('')
function keepUtterance(){
  if(paceUtterance.value)emit('append',paceUtterance.value)
  paceUtterance.value=''
}
const active = ref(false)
const showHost=ref(false)
const coach=ref<InstanceType<typeof DeliveryCoach>>()
const playerMode=computed(()=>props.videoEnabled===true && !!props.sessionId && !showHost.value)
function deliverySnapshot(answer:string){return coach.value?.snapshot(answer)}
const videoAnalysis=computed(()=>!!coach.value?.videoAnalysis)
const connected = ref(false)
const error = ref('')
const interim = ref('')
const pendingKey = (scope: string, question: string) => `pp_interview_draft:voice-pending:${JSON.stringify([scope, question])}`
let boundKey = pendingKey(props.scope, props.question)
const pending = ref(sessionStorage.getItem(boundKey) || '')
const preparing = ref(false)
const voices = ref<SpeechSynthesisVoice[]>([])
const voiceURI = ref('')
const model = new LocalVoiceModel()
let controller: AbortController | undefined
let session: Awaited<ReturnType<typeof openLocalVoice>> | undefined
const useReference = ref(false)
const fastYield = ref(false)
const voicesAvailable=ref<VoiceOptions>({native:false,english:false,neural:false,melo:false})
const loadingVoices=ref(true)
const timbre=ref<Timbre>('auto')
const speed=ref<SpeechSpeed>('normal')
const speedLabel=computed(()=>({slow:'慢速',normal:'正常',fast:'稍快'})[speed.value])
const soundChoices=computed(()=>soundChoicesFor(voicesAvailable.value))
const selectedTimbre=computed({
  get:()=>timbre.value==='auto'?soundChoices.value[0]?.key:timbre.value,
  set:(choice:QuestionVoice)=>{timbre.value=choice},
})
const voiceLabel=computed(()=>!useReference.value?'系统音色':soundChoices.value.find(v=>v.key===selectedTimbre.value)?.label)
const prefKey=()=>props.sessionId?'pp_interview_draft:voice-prefs:'+props.sessionId:''
function restoreSound(){
  const pref=preferredVoice(voicesAvailable.value,prefKey())
  if(pref.voice)timbre.value=pref.voice
  speed.value=pref.speed
}
watch([timbre,speed],()=>{
  if(!prefKey() || loadingVoices.value)return
  try{sessionStorage.setItem(prefKey(),JSON.stringify({voice:timbre.value,speed:speed.value}))}catch{ /* Preferences are optional. */ }
})
function replaySlower(){
  if(!active.value||props.disabled||props.busy||preparing.value||rendering.value||props.holdTurn)return
  carrying.value=false
  void speak(props.question, false, 'slow')
}
const carrying=ref(false)
let heardWhileBusy = 0
let spokenQuestionKey = ''
let loadingModel:Promise<void>|undefined
let preheat:AbortController|undefined
// Load the local speech model when the voice panel is chosen. No media permission or stream here.
function prepareEngine() {
  const request = preheat = new AbortController()
  loadingModel=model.acquire(request.signal, message=>{error.value=message}).then(()=>undefined).catch(cause=>{
    if (request.signal.aborted || request !== preheat) return
    error.value=cause instanceof Error?cause.message:'中文模型准备失败'
    model.release()
  }).finally(()=>{if(request === preheat) loadingModel=undefined})
}
const rendering = ref(false)
let renderRequest: AbortController | undefined
const reviewAudio = new ReviewAudio()
const reviewClip = shallowRef<ReturnType<ReviewAudio['append']>>()
const reviewedText = ref('')
const reviewVisible = ref(false)
let reviewedOriginal = ''
const reviewing = ref(false)
const replaying = ref(false)
let replay: AudioContext | undefined
let reviewAbort: AbortController | undefined
function endReplay() {
  if (replay) void replay.close()
  replay = undefined
  replaying.value = false
}
function clearReview() {
  stopSample()
  endReplay()
  reviewAbort?.abort()
  reviewAbort = undefined
  reviewing.value = false
  reviewClip.value = undefined
  reviewVisible.value = false
  reviewAudio.clear()
  reviewedText.value = ''
}
async function replayLocally() {
  if (replaying.value) { endReplay(); return }
  const clip = reviewClip.value
  if (!clip || reviewing.value) return
  // 避免把原声重新识别成下一句，先关麦再回放。
  const edited = reviewedText.value
  stopManually()
  reviewClip.value = clip
  reviewedText.value = edited
  reviewVisible.value = !!edited
  const player = replay = new AudioContext()
  replaying.value = true
  try {
    const pcm = new Int16Array(await clip.blob.arrayBuffer())
    if (player !== replay) return
    const audio = player.createBuffer(1, pcm.length, 16000)
    audio.copyToChannel(Float32Array.from(pcm, n => n / 32768), 0)
    const source = player.createBufferSource()
    source.buffer = audio
    source.connect(player.destination)
    source.onended = () => { if (player === replay) endReplay() }
    source.start()
  } catch {
    if (player === replay) { endReplay(); error.value='原声回放失败，请检查本机音频输出。' }
  }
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
    reviewVisible.value = Boolean(result.text)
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
const listeningCue = ref(0)
const opening = ref(0)
let speechSequence = 0
let confirmationAt: number | undefined
let firstSignalAt: number | undefined
let spokenFragment = ''
let playback: { scope: string; question: string; start: number; signals: Omit<PlaybackTrace, 'end_ms' | 'outcome'> } | undefined
function markSignal(field: keyof NonNullable<typeof playback>['signals']) {
  if (playback) playback.signals[field] ??= Math.round(performance.now() - playback.start)
}
function finishPlayback(outcome: PlaybackTrace['outcome']) {
  lips.stop()
  if (playback && !['ended','error','cancelled'].includes(outcome)) {
    yielding.value=true
    clearTimeout(yieldTimer)
    yieldTimer=setTimeout(()=>{yielding.value=false},760)
  }
  if (playback) {
    const { scope, question, start, signals } = playback
    playback = undefined
    emit('playback', scope, question, { ...signals, end_ms: Math.round(performance.now() - start), outcome })
  }
  speakingNow.value = false
  opening.value = 0
}
function stopSpeech(outcome: PlaybackTrace['outcome'] = 'cancelled') {
  speechSequence++
  confirmationAt = undefined
  firstSignalAt = undefined
  renderRequest?.abort()
  renderRequest = undefined
  rendering.value = false
  session?.stopReference()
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
  spokenQuestionKey = ''
  preheat?.abort()
  clearTimeout(yieldTimer)
  carrying.value=false
  heardWhileBusy=0
  yielding.value=false
  closeInput()
  model.release()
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
const sampleState = ref<'idle'|'loading'|'playing'>('idle')
let sample: {context: AudioContext; controller: AbortController} | undefined
function stopSample() {
  sample?.controller.abort()
  if (sample) void sample.context.close()
  sample=undefined
  sampleState.value='idle'
}
watch([timbre, speed, useReference], stopSample)
async function previewVoice() {
  if (sample) { stopSample(); return }
  if (active.value || props.disabled) return
  error.value=''
  const voice = selectedTimbre.value??'native'
  const phrase = auditionText(voice)
  const request = sample = {context:new AudioContext(), controller:new AbortController()}
  const {context, controller} = request
  sampleState.value='loading'
  try {
    await context.resume()
    if (request !== sample) return
    const buffer = await api.renderQuestion(sayQuestion(phrase,voice),controller.signal,voice,speed.value)
    if (request !== sample) return
    const audio = await context.decodeAudioData(buffer)
    if (request !== sample) return
    const source=context.createBufferSource()
    source.buffer=audio
    source.connect(context.destination)
    source.onended=()=>{if(request===sample) stopSample()}
    source.start()
    sampleState.value='playing'
  } catch (cause) {
    if (request !== sample) return
    stopSample()
    error.value=cause instanceof Error?cause.message:'试听失败，请选择其他音色。'
  }
}
async function speak(text: string, preview = false, playbackSpeed: SpeechSpeed = speed.value) {
  if (!preview) spokenQuestionKey=text
  floor.reset()
  stopSpeech()
  spokenFragment = ''
  const sequence = speechSequence
  const scope = props.scope
  const question = text
  if (!preview && props.spokenQuestion) text = props.spokenQuestion
  const prefix = !preview && props.confirmation && text.startsWith(props.confirmation) ? props.confirmation : ''
  const parts = prefix && prefix.length < text.length ? [prefix, text.slice(prefix.length)] : [text]
  if (useReference.value && !preview && session) {
    const input = session
    const request = new AbortController()
    renderRequest = request
    rendering.value = true
    try {
      const english=voicesAvailable.value.english && !/\p{Script=Han}/u.test(text) && /[a-z]{2}/i.test(text)
      const voice = english?'english':voiceFor(text,timbre.value,voicesAvailable.value)
      const { chunks, confirmationChunks } = planUtterance(parts, voice)
      if (!chunks.length) return
      const audio:ArrayBuffer[]=[]
      // The neural renderer has one slot. Keep all pieces sequential and in one voice.
      for (const part of chunks) {
        if (request.signal.aborted) return
        audio.push(await api.renderQuestion(part, request.signal, voice, playbackSpeed))
      }
      if (sequence !== speechSequence || input !== session) return
      await input.playReference(audio, confirmationChunks, request.signal, requested => {
        confirmationAt = requested
        speakingNow.value = true
        playback = { scope, question, start: performance.now(), signals: { reference_blocks: 0, reduced_blocks: 0 } }
      }, () => {
        if (sequence === speechSequence) finishPlayback('ended')
      })
    } catch (cause) {
      if (!request.signal.aborted) error.value = cause instanceof Error ? cause.message : '参考朗读失败'
    } finally {
      if (request === renderRequest) rendering.value = false
    }
    return
  }
  const voice = voices.value.find(v => v.voiceURI === voiceURI.value)
  if (!voice || !window.speechSynthesis) { error.value = '没有可用的本地中文朗读音色，请在系统中安装中文语音。'; return }
  let offset = 0
  for (const [i, part] of parts.entries()) {
    const start = offset
    offset += part.length
    const utterance = new SpeechSynthesisUtterance(part)
    utterance.onstart = () => {
      if (sequence !== speechSequence || i !== 0) return
      speakingNow.value = true
      playback = { scope, question, start: performance.now(), signals: {} }
    }
    utterance.onend = () => {
      if (sequence !== speechSequence) return
      spokenFragment = text.slice(0, start + part.length).slice(-48)
      if (i < parts.length - 1) confirmationAt = session?.audioTime()
      else finishPlayback('ended')
    }
    utterance.onboundary = event => {
      if (sequence === speechSequence && event.name === 'word') {
        const end = start + event.charIndex
        spokenFragment = text.slice(Math.max(0, end - 48), end)
      }
    }
    utterance.rate = {normal:1,slow:.82,fast:1.18}[playbackSpeed]
    utterance.voice = voice
    utterance.lang = voice.lang
    utterance.onerror = event => {
      if (sequence !== speechSequence) return
      stopSpeech('error')
      if (event.error !== 'interrupted' && event.error !== 'canceled') error.value = '朗读失败：' + event.error
    }
    window.speechSynthesis.speak(utterance)
  }
}
async function listen() {
  closeInput()
  const current = generation
  const abort = new AbortController()
  controller = abort
  preparing.value = true
  try {
    if (loadingModel) await loadingModel
    if (abort.signal.aborted) return false
    const opened = await openLocalVoice({
      onAudio(samples,rate) {
        if(current===generation && active.value)coach.value?.audio(samples,rate)
      },
      async onSpeechSource(source, signal) {
        if (!studioVoice.value) return
        motionIssue.value=''
        try {
          await lips.attach(source,signal)
        } catch {
          if (signal.aborted || current!==generation) return
          lips.stop()
          motionIssue.value='未加载口型模型，暂以朗读音量控制开口。'
        }
      },
      intent: fastYield.value ? {
        playback: () => current === generation && speakingNow.value && active.value && !props.disabled && !props.busy
          ? speechSequence : undefined,
        score(value, yieldFloor) {
          if (!playback) return
          const signals = playback.signals
          signals.intent_frames = (signals.intent_frames ?? 0) + 1
          signals.peak_intent_milli = Math.max(signals.peak_intent_milli ?? 0, Math.round(value * 1000))
          if (yieldFloor) {
            segmentDuringSpeech = true
            interruptedByAnswer = true
            stopSpeech('intent')
          }
        },
      } : undefined,
      onOpening(level) {
        if (current === generation && speakingNow.value && useReference.value) opening.value = level
      },
      onShortReply() {
        if (current!==generation || !active.value || !speakingNow.value || props.busy || confirmationAt==null) return
        acknowledgementStart=true
        segmentDuringSpeech=true
        stopSpeech('reply')
      },
      onReference(_frame, reduced) {
        if (current !== generation || !playback || playback.signals.reference_blocks == null) return
        playback.signals.reference_blocks++
        if (reduced) playback.signals.reduced_blocks = (playback.signals.reduced_blocks ?? 0) + 1
      },
      onLevel(rms, ms, crossing, blockStart) {
        if (current !== generation || !active.value || props.disabled) return
        if (props.busy) {
          heardWhileBusy = rms >= .018 ? heardWhileBusy+ms : 0
          if (heardWhileBusy >= 192) carrying.value=true
          return
        }
        if (!speakingNow.value) return
        if (rms >= 0.005) {
          firstSignalAt ??= blockStart
          markSignal('first_signal_ms')
        }
        if (floor.audio(rms, ms, crossing, confirmationAt != null)) {
          segmentDuringSpeech = true
          interruptedByAnswer = true
          stopSpeech(floor.decision)
        }
      },
      onText(text, final, uncertain, clip, firstWord) {
        if (current !== generation || !active.value || props.disabled) return
        const value = text.trim()
        if (!value) return
        // Speech across a turn boundary cannot answer a question that has not been heard.
        if (props.busy || carrying.value) {
          carrying.value=true
          if (final) {
            pending.value=[pending.value,value].filter(Boolean).join('\n')
            interim.value=''
            heardWhileBusy=0
            carrying.value=false
          } else interim.value=value
          return
        }
        if (rendering.value && !isAcknowledgement(value)) stopSpeech()
        const command = value.replace(/[\s，。！？、,.!?]/g, '')
        const speaking = speakingNow.value
        // ASR may finalize an overlapping segment after the utterance has ended.
        const playbackMatch = (speaking || segmentDuringSpeech) && matchesPlayback(value, spokenFragment)
        const control=final && !playbackMatch && support ? spokenControl(command) : undefined
        if(control && support){
          interim.value=''
          floor.reset()
          segmentDuringSpeech=pausedByCommand=interruptedByAnswer=acknowledgementStart=false
          reviewAudio.clear()
          if(control==='support'){
            stopSpeech()
            paceUtterance.value=value
          }else if(control==='slower')replaySlower()
          else{
            stopSpeech()
            if(control==='pause')support.pause()
            else {support.guided.value=true;support.concise.value=true}
          }
          return
        }
        if (speaking) {
          markSignal('first_text_ms')
          if (isAcknowledgement(value)) markSignal('first_ack_ms')
          if (playbackMatch) markSignal('first_playback_match_ms')
        }
        if (speaking) segmentDuringSpeech = true
        // A completed backchannel belongs to the preceding stretch of speech.
        // Never clear a pending onset on a delayed final crossing the boundary.
        if (speaking && final && closedBeforeRequest(firstWord, session?.audioTime(), confirmationAt)) {
          firstSignalAt = undefined
        }
        // A partial has no word timing. Only the synchronized track can establish
        // a clean onset after the question. Earlier sound forces the final-word path.
        if (!final && speaking && playback?.signals.reference_blocks != null && !playbackMatch &&
            isReplyToConfirmation(value, firstSignalAt, confirmationAt)) {
          stopSpeech('reply')
          acknowledgementStart = true
          interim.value = value
          return
        }
        if (final && isReplyToConfirmation(value, firstWord, confirmationAt)) {
          if (speaking) stopSpeech('reply')
          confirmationAt = undefined
          interim.value = ''
          pending.value = pending.value ? pending.value + '\n' + value : value
          floor.reset()
          acknowledgementStart = pausedByCommand = segmentDuringSpeech = interruptedByAnswer = false
          reviewAudio.clear()
          return
        }
        const length = command.length
        if (speaking && command === '等等') {
          pausedByCommand = true
          stopSpeech('command')
        }
        if (speaking && isAcknowledgement(value)) acknowledgementStart = true
        const substantial = length >= 8 || /^(打断一下|我想补充|我有问题)/.test(command)
        if (speaking && !pausedByCommand && floor.text(value, spokenFragment, confirmationAt != null)) {
          interruptedByAnswer = true
          stopSpeech('words')
        }
        if (!final) { interim.value = value; return }
        floor.reset()
        interim.value = ''
        const backchannel = segmentDuringSpeech && isAcknowledgement(value)
        const uncertainShort = !substantial && (pausedByCommand || backchannel || (segmentDuringSpeech && length<3) ||
          (!interruptedByAnswer && (acknowledgementStart || segmentDuringSpeech)))
        pausedByCommand = false
        acknowledgementStart = false
        segmentDuringSpeech = false
        interruptedByAnswer = false
        if (command === '等等') { reviewAudio.clear(); return }
        if (uncertainShort || playbackMatch) {
          reviewAudio.clear()
          pending.value = pending.value ? `${pending.value}\n${value}` : value
          return
        }
        if (command === '回答完毕') {
          if (!props.canSubmit) { error.value = '回答草稿为空，请先作答。'; return }
          stopSpeech(); emit('submit'); return
        }
        reviewClip.value = reviewAudio.append(value, clip)
        // A listener gesture after a sentence, independent of its meaning or correctness.
        if (studioVoice.value && !speakingNow.value && length >= 4) listeningCue.value++
        coach.value?.transcript(value)
        emit('append', value, uncertain)
      },
      onError(message) { if (current === generation) { error.value = message; stopManually() } },
    }, abort.signal, model)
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
  if (await listen() && active.value && question === props.question && !pending.value && !props.holdTurn && !props.busy) {
    void speak(question)
  }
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
const listening = computed(() => active.value && !preparing.value && !speakingNow.value && !rendering.value)
defineExpose({ stop: stopManually, prepareSubmit, active, connected, listening, videoAnalysis, deliverySnapshot })
function startVideoVoice(studio:boolean) {
  studioVoice.value=studio
  if (studio && Object.values(voicesAvailable.value).some(Boolean)) useReference.value=true
  if (!active.value) void start()
}
function videoConnected(value:boolean){
  if (!value && connected.value && active.value) stopManually()
  connected.value=value
  if (!value) {
    studioVoice.value=false
    lips.stop()
    motionIssue.value=''
  }
}
watch([pending, interim], ([confirmed, partial]) => {
  const value = [confirmed, partial].filter(Boolean).join('\n')
  if (value) sessionStorage.setItem(boundKey, value)
  else sessionStorage.removeItem(boundKey)
}, { flush: 'sync' })
watch([() => props.scope, () => props.question], ([scope, question], [oldScope]) => {
  paceUtterance.value=''
  const sameStage = oldScope === scope
  const carry = sameStage && active.value && (props.busy || carrying.value)
  const carriedText = carry ? pending.value : ''
  if (!carry && interim.value) pending.value = [pending.value,interim.value].filter(Boolean).join('\n')
  if (!sameStage && !props.pinVideo) stopManually()
  else { stopSpeech(); clearReview(); floor.reset() }
  if (carry) sessionStorage.removeItem(boundKey)
  boundKey=pendingKey(scope,question)
  pending.value=[sessionStorage.getItem(boundKey),carriedText].filter(Boolean).join('\n')
  if(pending.value) sessionStorage.setItem(boundKey,pending.value)
  error.value=''
}, {flush:'sync'})
watch(() => props.disabled, disabled => { if (disabled) stopManually() }, {flush:'sync'})
watch([()=>props.sessionId,()=>props.missionId],stopManually,{flush:'sync'})
watch([() => props.question, () => props.busy], ([question,busy], [oldQuestion,oldBusy])=>{
  if (!active.value || props.disabled) return
  if (busy) {
    stopSpeech()
    clearReview()
    floor.reset()
    return
  }
  if (question!==oldQuestion || oldBusy) {
    if (props.holdTurn || pending.value || interim.value || carrying.value) return
    if (session && question!==spokenQuestionKey) void speak(question)
  }
})
onMounted(() => {
  refreshVoices()
  window.speechSynthesis?.addEventListener('voiceschanged', refreshVoices)
  prepareEngine()
  api.speechVoices().then(values=>{
    voicesAvailable.value=values
    if (active.value || !Object.values(values).some(Boolean)) return
    if (!values.native && !values.melo) timbre.value=values.neural?'neural':'english'
    useReference.value=true
    restoreSound()
  }).catch(()=>{error.value='未能读取本机朗读能力，可选择浏览器音色。'})
    .finally(()=>{loadingVoices.value=false})
})
onUnmounted(() => { stopManually(); window.speechSynthesis?.removeEventListener('voiceschanged', refreshVoices) })
</script>

<template>
  <div class="voice-panel" :class="{active, connected, 'video-choice':pinVideo && videoEnabled && !connected, 'delivery-choice':playerMode && !active}">
    <div class="delivery-switch" v-if="videoEnabled && sessionId && !active && !connected" role="group" aria-label="视频练习方式">
      <button :aria-pressed="!showHost" :disabled="disabled||busy" @click="showHost=false">临场练习</button>
      <button :aria-pressed="showHost" :disabled="disabled||busy" @click="showHost=true">数字人对话</button>
    </div>
    <DeliveryCoach v-if="sessionId && !showHost" ref="coach" :video="playerMode"
        :active="active" :ready="active && !preparing" :target="videoHost"
        :round="roundKey || boundKey" :session-id="sessionId" :listening="listening"
        :busy="busy || loadingVoices" :disabled="disabled" :can-suggest="!holdTurn && !pending && !interim && !paceUtterance"
        :has-draft="canSubmit" @request="start" @slower="replaySlower" />
    <div v-if="support && paceUtterance && !disabled" class="own-pace" role="status">
      <p>不用急，先说你最有把握的一点就好。这句暂时没有加入回答。</p>
      <div>
        <button @click="paceUtterance='';support.pause()">暂停一下</button>
        <button @click="paceUtterance='';support.guided.value=true">一步一步答</button>
        <button @click="keepUtterance">这句加入草稿</button>
        <button @click="paceUtterance=''">继续说</button>
      </div>
    </div>
    <InterviewVideo v-if="sessionId && !disabled && !loadingVoices && videoEnabled !== false && !playerMode" :video-host="videoHost" :pin-video="pinVideo" :host-name="hostName" @connected="videoConnected" :mission-id="missionId" :session-id="sessionId"
                    :speaking="speakingNow" :mic-open="active && !preparing" :opening="useReference && speakingNow ? opening : undefined"
                    :state="speakingNow?'speaking':yielding?'yielding':busy||rendering?'considering':'listening'"
                    :listening-cue="listeningCue" :sample-visemes="()=>lips.sample()" @start-voice="startVideoVoice" />
    <div class="voice-actions" v-if="active || connected || !pinVideo || !videoEnabled">
      <button :class="active ? 'btn-secondary' : 'btn-primary'" :disabled="disabled || ((loadingVoices || busy) && !active)" @click="active ? stopManually() : start()">
        <component :is="active ? CircleStop : Mic" :size="15"/>{{ connected ? (active ? '关闭麦克风' : '开启麦克风') : (active ? '退出语音面试' : '开始语音面试') }}
      </button>
      <span v-if="active" role="status" class="listening">
        <AudioLines :size="16"/>{{ busy ? '正在思考 · 仍在听你补充' : preparing ? '正在准备本地语音…' : rendering ? '正在准备朗读…' : speakingNow ? '朗读中，可插话' : holdTurn ? '不催你，想好后继续' : '正在聆听' }}
      </span>
      <button v-if="active && (speakingNow || rendering)" class="text-brand underline" @click="stopSpeech()">停止朗读，继续收听</button>
      <button v-if="active && !busy && !rendering && !speakingNow && !preparing && !holdTurn" class="text-brand underline"
        @click="carrying=false;void speak(question)">重听问题</button>
      <button v-if="active && !busy && !preparing && !holdTurn && !rendering" class="text-brand underline slower" title="仅本次放慢，不改变后续语速" @click="replaySlower">慢速重听</button>
      <button v-if="active && support && !busy" class="take-a-break" @click="support.pause()">缓一缓</button>
    </div>
    <span v-if="loadingVoices" role="status">检查朗读音色…</span>
    <details v-if="!loadingVoices" class="voice-settings">
      <summary>音色与语速<span>{{voiceLabel}} · {{speedLabel}}</span></summary>
      <div class="voice-options">
        <template v-if="!useReference && !active">
          <select v-model="voiceURI" aria-label="本地中文音色" class="min-w-0 flex-1 rounded-lg border border-edge bg-paper px-2 py-1.5">
            <option v-if="!voices.length" value="">无可用音色</option>
            <option v-for="voice in voices" :key="voice.voiceURI" :value="voice.voiceURI">{{ voice.name }}</option>
          </select>
          <button class="btn-secondary" :disabled="!voiceURI || disabled" @click="speak(auditionText(), true)"><Volume2 :size="15"/>试听</button>
        </template>
        <label v-if="Object.values(voicesAvailable).some(Boolean)" class="system-control"><input v-model="useReference" type="checkbox" :disabled="active" /> 同步参考朗读</label>
        <label class="voice-choice" v-if="useReference">音色
          <select v-model="selectedTimbre" aria-label="面试官音色" :disabled="disabled||busy||rendering">
            <option v-for="option in soundChoices" :key="option.key" :value="option.key">{{option.label}}</option>
          </select>
        </label>
        <label class="voice-choice">语速
          <select v-model="speed" aria-label="朗读语速" :disabled="disabled||busy||rendering">
            <option value="slow">慢速</option><option value="normal">正常</option><option value="fast">稍快</option>
          </select>
        </label>
        <button v-if="useReference && !active" type="button" class="sample" :disabled="disabled" @click="previewVoice">
          <component :is="sampleState==='idle'?Volume2:CircleStop" :size="15"/>
          {{sampleState==='idle'?'试听音色':sampleState==='loading'?'取消准备':'停止试听'}}
        </button>
        <label class="fast-option"><input v-model="fastYield" type="checkbox" :disabled="active" /> 快速让话（实验）</label>
      </div>
      <p v-if="useReference" class="text-subtle">
        {{active?'调整后重听本题或等下次提问生效。':'试听无需开麦，选择会保留到本场结束。'}}英文题优先用英语音色。
      </p>
      <p v-if="fastYield" class="text-subtle">在浏览器本地运行Pipecat声学模型，尝试在听写前让话。简短附和也可能中断朗读。</p>
    </details>
    <p v-if="!active && !disabled" class="voice-help">开麦后可用文字修正。说“回答完毕”提交，停顿不会提交。</p>
    <p v-else-if="active && !connected" class="voice-help">说“等等”停止朗读，“上一句改为……”修正听写，<template v-if="support">“我想暂停一下”停表，</template>“回答完毕”提交。</p>
    <p v-if="!active && !loadingVoices && !useReference && !voiceURI" role="status" class="text-amberink">当前没有可用的朗读音色。可以看题后开麦作答，或切换到文字。</p>
    <p v-if="motionIssue" role="status" class="text-amberink">{{motionIssue}}</p>
    <div v-if="reviewClip || reviewedText" class="voice-review space-y-1">
      <button v-if="reviewClip" class="underline text-brand mr-3" :disabled="reviewing || busy || disabled" @click="replayLocally">
        {{replaying ? '停止回放' : '关麦并在本机听原声'}}
      </button>
      <button v-if="reviewClip" class="underline text-brand" :disabled="reviewing || busy || disabled" @click="relisten">{{ reviewing ? '正在复听…' : reviewClip.segments.length === 1 ? '发送上段录音到项目服务复听' : `发送最近${reviewClip.segments.length}段回答到项目服务复听` }}</button>
      <div v-if="reviewVisible || reviewing" class="space-y-2">
        <label>复听文稿 · 请核对人名、术语和否定词
          <textarea v-model="reviewedText" aria-label="编辑复听文稿" rows="2" maxlength="8000"
            :disabled="reviewing" class="block w-full rounded-lg border border-edge bg-paper p-2 mt-1"/>
        </label>
        <button class="underline text-brand" :disabled="!reviewedText.trim() || reviewing || disabled || busy"
          @click="emit('replace-heard', reviewedOriginal, reviewedText)">采用这段文稿</button>
      </div>
    </div>
    <p v-if="interim" class="text-subtle">识别中：{{ interim }}</p>
    <p v-if="carrying || (busy && pending)" class="text-brand">补充内容会留给你确认，不会作为下一题的回答自动提交。</p>
    <div v-if="pending" class="space-y-1 rounded-lg border border-edge bg-paper px-3 py-2 text-body">
      <div class="flex flex-wrap items-center gap-x-4 gap-y-1">
        <span aria-live="polite">听写待确认：</span>
        <textarea v-model="pending" aria-label="修改待确认的听写" rows="2" class="w-full rounded-lg border border-edge p-2" maxlength="8000" />
        <button class="underline text-brand" @click="addPending">加入草稿</button>
        <button class="underline" @click="pending = ''; error = ''">丢弃</button>
      </div>
      <p v-if="confirmation" class="text-subtle">这里只核对听写。复述是否准确，请另行选择。</p>
    </div>
    <p v-if="error" role="alert" class="text-warning">{{ error }}</p>
  </div>
</template>

<style scoped>
.delivery-switch{display:flex;width:max-content;margin-inline:auto}
.voice-panel.video-choice .voice-settings:not([open]) summary{width:fit-content;margin-inline:auto}
.voice-panel.connected .voice-actions{gap:7px 10px}
.voice-panel.connected .voice-settings:not([open]) summary{width:fit-content;margin-inline:auto}
.delivery-choice{padding-block:16px!important}
.delivery-switch{gap:3px;padding:3px;background:var(--iv-field,var(--color-paper));border:1px solid var(--color-line);border-radius:18px}
.delivery-switch button{color:var(--color-subtle);padding:6px 14px;border-radius:16px;font-size:13px;font-weight:500}
.delivery-switch button[aria-pressed=true]{background:var(--iv-solid,var(--color-brand));color:var(--iv-on-solid,#fff)}

.voice-panel{background:#f2f7f5;border:1px solid #dce8e3;border-radius:12px;padding:14px;margin-top:14px;font-size:13px;color:var(--color-body)}
.voice-panel>*+*{margin-top:11px}
.connected{padding:8px 12px}
.connected .voice-actions button:first-child{width:auto}
.voice-actions,.voice-options,.voice-options label,.listening{display:flex;align-items:center;gap:8px}
.voice-actions,.voice-options{flex-wrap:wrap}
.voice-settings summary{font-weight:500;cursor:pointer}
.own-pace{background:var(--iv-blue,var(--color-mint));border-radius:13px;padding:10px 13px;line-height:1.6}
.own-pace div{display:flex;gap:7px;flex-wrap:wrap;margin-top:7px}
.own-pace button{background:var(--iv-field,var(--color-paper));padding:5px 9px;color:var(--color-brand);border-radius:14px}
.voice-panel:has(.pace-nudge) .voice-actions :is(.take-a-break,.slower){display:none}
.take-a-break{border-radius:16px;padding:5px 11px;background:var(--iv-field,var(--color-paper));color:var(--color-brand);border:1px solid var(--color-line)}
.voice-options .system-control{order:4}
.voice-options .voice-choice{font-weight:550;color:var(--color-body)}
.voice-options .voice-choice select{border-radius:14px;padding-inline:11px}
.voice-options button.sample{padding:6px 11px;background:var(--iv-rose,var(--color-mint));border-radius:15px}
.voice-options>label:not(.voice-choice){font-size:12px;color:var(--color-subtle)}
.voice-options .fast-option{order:5}
@media(max-width:540px){.voice-options{justify-content:flex-start;gap:7px!important}.voice-options .voice-choice select{padding:4px 6px}}
.voice-settings summary span{margin-left:10px;color:var(--color-subtle);font-size:12px}
.voice-settings>*+*{margin-top:9px}
.voice-options{column-gap:14px}
.video-choice .voice-options{border-top:1px solid var(--color-edge);padding-top:12px}
.voice-options select{border:1px solid var(--color-edge);border-radius:7px;padding:5px 8px;color:var(--color-body);background:var(--color-paper)}
.voice-options label{cursor:pointer;gap:6px}
.sample{display:inline-flex;align-items:center;gap:4px;color:var(--color-brand);min-height:31px}
.voice-panel p{font-size:12px;line-height:1.7}
.listening{color:var(--color-brand);font-weight:600}
@media(max-width:540px){.voice-actions select{flex-basis:42%}.voice-actions button:first-child{width:100%}}
@media(max-width:540px) and (max-height:745px){
 .delivery-choice{padding:8px!important;margin-top:6px!important}
 .delivery-switch button{padding:4px 10px;font-size:12px}
 .voice-panel.active:has(.voice-actions) .voice-help{display:none}
 .voice-panel.active .voice-actions button:first-child{width:auto}
 .voice-panel.active .voice-actions{gap:4px 7px}
 .voice-panel.active .voice-actions button{font-size:12px;min-height:30px}
 .voice-panel.active .voice-actions button:first-child{padding-inline:9px;font-size:12px}
 .voice-panel.active .voice-actions .listening svg{display:none}
 .voice-panel.active .listening{font-size:12px}
 .voice-panel.active .voice-actions button{padding-block:2px;min-height:25px}
 .voice-panel.active .voice-actions{gap:2px 6px}
 .voice-panel.active .voice-actions .take-a-break{padding-inline:6px}
 .voice-panel.active .voice-actions .slower{font-size:11px}
}
</style>
