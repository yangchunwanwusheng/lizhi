<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { auditionText, lobbySoundKey, preferredVoice, soundChoicesFor, type QuestionVoice, type SpeechSpeed, type VoiceOptions } from '../questionVoice'
import { ArrowLeft, ArrowRight, Clock3, Mic, ShieldCheck, Video, Volume2, X } from 'lucide-vue-next'
import InterviewOrb from './InterviewOrb.vue'
import InterviewModes from './InterviewModes.vue'
import { api, type ConfirmedPlan, type InterviewMode } from '../api'

const props = defineProps<{ mode: InterviewMode; plan: ConfirmedPlan; stageNames: string[]; busy: boolean; error: string; online: boolean }>()
const hasPractice = computed(() => props.plan.stages.some(s => s.id === 'code' || s.id === 'vibe'))
const emit = defineEmits<{ edit: []; mode:[mode:InterviewMode]; start: [mode: InterviewMode] }>()
function selectMode(mode:InterviewMode) {
  if (mode === props.mode) return
  release()
  issue.value = ''
  emit('mode', mode)
}
const video = ref<HTMLVideoElement>()
const microphone = ref(false)
const camera = ref(false)
const sound = ref(false)
const available=ref<VoiceOptions>()
const selectedVoice=ref<QuestionVoice>()
const speed=ref<SpeechSpeed>('normal')
const options=computed(()=>available.value?soundChoicesFor(available.value):[])
const loadingSound=ref(false)
watch(()=>props.mode,async mode=>{
  if(mode==='text'||available.value||loadingSound.value)return
  loadingSound.value=true
  try{
    const values=await api.speechVoices()
    const pref=preferredVoice(values)
    available.value=values
    speed.value=pref.speed
    selectedVoice.value=pref.voice??options.value[0]?.key
  }catch{issue.value='暂时无法读取可选音色，仍可用系统音色试听。'}
  finally{loadingSound.value=false}
},{immediate:true})
function storeSound(){
  stopSound()
  try{
    sessionStorage.setItem(lobbySoundKey,JSON.stringify({voice:selectedVoice.value,speed:speed.value}))
  }catch{issue.value='浏览器未能暂存设置，进入面试后可再次选择。'}
}
const level = ref(0)
const issue = ref('')
const testing = ref('')
const devicesAvailable = computed(() => Boolean(navigator.mediaDevices?.getUserMedia))
const notes = computed(() => {
  if (props.mode === 'text') return '已选择纯文字，进入后即可键盘作答。'
  if (props.mode === 'voice') return '进入后点“开始语音面试”开麦，可随时核对听写。'
  return '可只看自己的临场表现，也可与数字人对话。设备检测不会启动分析。'
})
let mic: MediaStream | undefined
let cam: MediaStream | undefined
let audio: AudioContext | undefined
let sample = 0
let generation = 0
let utterance: SpeechSynthesisUtterance | undefined
let player: HTMLAudioElement | undefined
let objectUrl = ''
let request: AbortController | undefined
function stopMic() {
  mic?.getTracks().forEach(t => t.stop())
  mic = undefined
  cancelAnimationFrame(sample)
  void audio?.close()
  audio = undefined
  microphone.value = false
  level.value = 0
}
function stopCam() {
  cam?.getTracks().forEach(t => t.stop())
  if (video.value) video.value.srcObject = null
  cam = undefined
  camera.value = false
}
function stopSound() {
  request?.abort()
  request = undefined
  if (player) {
    player.onended = null
    player.pause()
  }
  if (objectUrl) URL.revokeObjectURL(objectUrl)
  if (utterance) {
    utterance.onend = utterance.onerror = null
    utterance = undefined
    window.speechSynthesis?.cancel()
  }
  objectUrl = ''
  player = undefined
  sound.value = false
}
function release() {
  generation++
  testing.value = ''
  stopMic()
  stopCam()
  stopSound()
}
async function test(kind: 'mic' | 'camera') {
  if (kind === 'camera' && camera.value) return stopCam()
  if (kind === 'mic' && microphone.value) return stopMic()
  const id = ++generation
  issue.value = ''
  testing.value = kind
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: kind === 'mic', video: kind === 'camera' })
    if (id !== generation) { stream.getTracks().forEach(t => t.stop()); return }
    if (kind === 'camera') {
      cam = stream
      if (video.value) video.value.srcObject = stream
      camera.value = true
      cam.getVideoTracks()[0].onended = stopCam
    } else {
      mic = stream
      audio = new AudioContext()
      if (audio.state === 'suspended') await audio.resume()
      if (id !== generation) return
      const analyser = audio.createAnalyser()
      analyser.fftSize = 512
      audio.createMediaStreamSource(mic).connect(analyser)
      const bytes = new Uint8Array(analyser.fftSize)
      const measure = () => {
        analyser.getByteTimeDomainData(bytes)
        level.value = Math.min(100, Math.round(Math.sqrt(bytes.reduce((n,x) => n + (x - 128)**2, 0) / bytes.length) * 5))
        sample = requestAnimationFrame(measure)
      }
      measure()
      mic.getAudioTracks()[0].onended = stopMic
      microphone.value = true
    }
  } catch {
    if (id !== generation) return
    if (kind === 'mic') stopMic()
    else stopCam()
    issue.value = '设备不可用或未授权。请检查浏览器权限，也可以直接使用文字面试。'
  } finally {
    if (id === generation) testing.value = ''
  }
}
async function audition() {
  if (sound.value) { stopSound(); return }
  issue.value = ''
  const text = auditionText(selectedVoice.value)
  const voice = window.speechSynthesis?.getVoices().find(v => v.localService && v.lang.startsWith('zh'))
  sound.value = true
  if (!selectedVoice.value && voice) {
    const message = utterance = new SpeechSynthesisUtterance(text)
    message.rate={slow:.82,normal:1,fast:1.18}[speed.value]
    message.voice = voice
    message.onend = () => { utterance = undefined; sound.value = false }
    message.onerror = () => { utterance = undefined; if (sound.value) issue.value = '无法播放本地音色。'; sound.value = false }
    window.speechSynthesis.speak(message)
    return
  }
  const controller = request = new AbortController()
  try {
    const bytes = await api.renderQuestion(text, controller.signal,selectedVoice.value,speed.value)
    if (controller.signal.aborted) return
    objectUrl = URL.createObjectURL(new Blob([bytes], { type: 'audio/wav' }))
    player = new Audio(objectUrl)
    player.onended = stopSound
    await player.play()
  } catch {
    if (!controller.signal.aborted) { stopSound(); issue.value = '当前设备暂时无法试听，请检查音量和中文朗读服务。' }
  }
}
onBeforeUnmount(release)
</script>

<template>
  <div class="lobby-scroll">
    <div class="lobby">
      <button class="back" @click="release();emit('edit')" :disabled="busy"><ArrowLeft/>返回修改方案</button>
      <section class="sheet waiting-room">
        <div class="setup">
          <h1>选择面试方式</h1>
          <p class="subtitle">面试中可以切换，写好的回答会保留。</p>
          <InterviewModes :mode="mode" detailed :disabled="busy" @select="selectMode"/>
          <div v-if="mode!=='text'" class="device">
            <div v-if="options.length" class="lobby-tune">
              <label>音色<select aria-label="候场音色" v-model="selectedVoice" @change="storeSound">
                <option v-for="v in options" :key="v.key" :value="v.key">{{v.label}}</option>
              </select></label>
              <label>语速<select aria-label="候场语速" v-model="speed" @change="storeSound">
                <option value="slow">慢速</option><option value="normal">正常</option><option value="fast">稍快</option>
              </select></label>
            </div>
            <div class="checks">
              <button class="btn-secondary" @click="test('mic')" :aria-pressed="microphone" :disabled="busy || !devicesAvailable || !!testing"><Mic/>{{microphone?'停止检测':'检测麦克风'}}</button>
              <button v-if="mode==='video'" class="btn-secondary" :aria-pressed="camera" @click="test('camera')" :disabled="busy || !devicesAvailable || !!testing"><Video/>{{camera?'关闭预览':'预览摄像头'}}</button>
              <button class="btn-secondary" :aria-pressed="sound" :disabled="busy" @click="audition"><Volume2/>{{sound?'停止试听':'试听声音'}}</button>
            </div>
            <label v-if="microphone" class="level">麦克风音量<meter min="0" max="100" :value="level"/></label>
            <p v-if="testing" role="status">请在浏览器中允许访问{{testing==='mic'?'麦克风':'摄像头'}}，也可以取消授权。</p>
            <p v-if="issue || !devicesAvailable" class="error" role="alert">{{issue || '浏览器无法采集音视频，仍可用键盘作答。'}}</p>
            <p>检测可跳过。预览仅在本机显示，离开候场页自动关闭。</p>
          </div>
          <p class="privacy" v-else><ShieldCheck/>本场开场时不会请求设备权限。</p>
        </div>
        <div class="preview" :class="{camera}">
          <video v-show="camera" ref="video" autoplay muted playsinline aria-label="本机预览"/>
          <button v-if="camera" class="close-preview" @click="stopCam" aria-label="关闭预览"><X/></button>
          <template v-else>
            <InterviewOrb :live="sound" />
            <h2>{{plan.profile.role}}</h2>
            <p class="summary"><Clock3/>{{plan.stages.length}}个环节 · {{plan.minutes}}分钟</p>
            <ol class="lineup" aria-label="本场顺序">
              <li v-for="(title,i) in stageNames" :key="i">{{title}}</li>
            </ol>
            <p class="policy">{{hasPractice ? '收到实战邀请时，可选择继续问答。' : '本场全程口答，不会邀请你进入实战。'}}</p>
          </template>
        </div>
        <footer>
          <div aria-live="polite">
            <p class="mode-info">{{notes}}</p>
            <p v-if="!online">本地提纲练习 · 不进行模型评审或AI代码协作。</p>
            <p v-if="error" class="error" role="alert">{{error}}</p>
          </div>
          <button class="btn-primary start" :disabled="busy" @click="release();emit('start',mode)">{{busy?'正在开场…':'开始面试'}}<ArrowRight/></button>
        </footer>
      </section>
    </div>
  </div>
</template>
<style scoped>
.lobby-tune{display:flex;flex-wrap:wrap;gap:8px 18px;align-items:center;margin-bottom:12px}
.lobby-tune label{display:flex;align-items:center;gap:7px;font-size:13px}
.lobby-tune select{color:var(--color-body);padding:6px 12px;border-radius:17px;border:1px solid var(--color-edge);background:var(--iv-field,var(--color-paper))}
@media(max-width:520px){.lobby-tune{gap:7px 12px}.lobby-tune label{gap:4px;font-size:12px}.lobby-tune select{padding:5px 7px}}

.lobby-scroll{overflow:auto;min-height:0;flex:1;display:flex;flex-direction:column}
.lobby{width:min(1060px,95%);margin:auto;padding:20px 0 5vh}
.back,.summary,.checks,.privacy,.level,footer{display:flex;align-items:center;gap:9px}
.back{color:var(--color-subtle);font-size:14px;padding:10px 0;margin-bottom:10px}
.back:hover{color:var(--color-ink)}
.waiting-room{display:grid;grid-template-columns:1.07fr 1fr;overflow:hidden}
.setup,.preview{padding:clamp(22px,3.5vw,46px);min-width:0}
.setup{background:var(--iv-field)}
h1{font-size:clamp(23px,2.25vw,30px);font-weight:650;letter-spacing:-.02em}
h2{font-size:clamp(20px,2vw,26px);font-weight:620;overflow-wrap:anywhere}
p,.level{font-size:13px;line-height:1.7;color:var(--color-subtle)}
.subtitle{margin:5px 0 24px;font-size:14px}
svg{width:17px;height:17px}
.preview{display:flex;flex-direction:column;justify-content:center;align-items:center;text-align:center;position:relative;isolation:isolate;background:radial-gradient(ellipse at 17% 64%,var(--iv-rose),transparent 70%),radial-gradient(ellipse at 93% 27%,var(--iv-blue),transparent 74%)}
.interview-orb{--orb-size:clamp(125px,18vh,182px);margin:0 auto 33px}
.preview video{position:absolute;inset:0;width:100%;height:100%;object-fit:contain;background:#121723;transform:scaleX(-1)}
.close-preview{position:absolute;top:14px;right:14px;background:#101322ab;color:white;border-radius:50%;padding:12px}
.summary{margin-top:9px;font-size:14px}
.lineup{display:flex;justify-content:center;gap:6px;flex-wrap:wrap;margin-top:24px;font-size:14px}
.lineup li:not(:first-child)::before{content:'→';margin:0 8px 0 2px;color:var(--color-muted)}
.policy{margin-top:9px}
.privacy,.device{margin-top:20px}
.checks{flex-wrap:wrap;margin-bottom:9px}
.checks button{font-size:13px;min-height:37px}
.checks button[aria-pressed=true]{border-color:var(--iv-accent)}
.level{margin-block:9px}
meter{flex:1}
.error{color:var(--color-warning)}
footer{grid-column:1/-1;justify-content:space-between;padding:21px clamp(22px,3.5vw,46px);border-top:1px solid var(--color-line);background:var(--iv-field)}
.mode-info{color:var(--color-ink);font-size:14px}
.start{font-size:16px;min-height:48px;padding:10px 30px;flex:none}
@media(max-height:800px){.lobby{padding:4px 0 18px}.back{margin-bottom:3px}.setup,.preview{padding-block:21px}.subtitle{margin-bottom:13px}.privacy,.device{margin-top:12px}footer{padding-block:15px}}
@media(max-width:850px){
 .lobby{padding:2px 0 10px;max-width:620px}.waiting-room{grid-template-columns:1fr}.setup{padding:17px}.back{margin:0}
 .subtitle{margin:3px 0 13px}.preview{padding:14px 14px 14px 85px;align-items:flex-start;text-align:left;min-height:106px}
 .preview.camera{min-height:205px;grid-row:1}.interview-orb{--orb-size:53px;position:absolute;left:16px;top:24px}
 .preview h2{font-size:17px}.summary,.lineup,.policy{margin-top:3px;font-size:12px;justify-content:flex-start}
 .privacy,.device{margin-top:12px}.checks{gap:6px}.checks button{padding:8px}.mode-info{font-size:13px}
 footer{padding:13px 16px;align-items:stretch;flex-direction:column}.start{min-height:44px}
}
@media(max-width:400px){.checks button{padding-inline:8px;font-size:12px}.checks svg{display:none}}
</style>
