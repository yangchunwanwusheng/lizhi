<script setup lang="ts">
import { nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { presenters, type Presenter } from '../interviewer/orchardFace'
import StudioHost from './StudioHost.vue'
import type { HostState } from '../interviewer/motion'
import { Maximize2, Minimize2, Video, VideoOff } from 'lucide-vue-next'
import { api } from '../api'

const props = defineProps<{ missionId: string; sessionId: string; speaking: boolean; micOpen: boolean; opening?: number; videoHost?: HTMLElement; pinVideo?: boolean; hostName?: string; state: HostState; listeningCue: number; sampleVisemes:()=> Record<string,number>|undefined }>()
const desktop = window.matchMedia('(min-width:901px) and (min-height:601px)')
const wide = ref(desktop.matches)
function updateLayout() { wide.value = desktop.matches }
desktop.addEventListener('change', updateLayout)
const emit = defineEmits<{ startVoice: [studio:boolean]; connected: [active: boolean] }>()
const local = ref<HTMLVideoElement | null>(null)
const enabled = ref(false)
const camera = ref(false)
const prefKey='pp_interview_draft:presenter:'+props.sessionId
const portrait = ref<Presenter>('lixia')
try { if(sessionStorage.getItem(prefKey)==='wenzhi')portrait.value='wenzhi' } catch { /* Default on unavailable storage. */ }
watch(portrait,v=>{ try {sessionStorage.setItem(prefKey,v)}catch{ /* Can still change locally. */ } })
const still=ref(false)
const participants:Presenter[]=['lixia','wenzhi']
const ready = ref(false)
const linked = ref(false)
const canExpand = document.fullscreenEnabled
const expanded = ref(false)
function trackExpansion() {
  expanded.value=!!document.fullscreenElement && document.fullscreenElement===props.videoHost?.closest('.conversation,.discussion')
}
document.addEventListener('fullscreenchange',trackExpansion)
async function toggleExpansion() {
  try {
    if (expanded.value) await document.exitFullscreen()
    else await props.videoHost?.closest('.conversation,.discussion')?.requestFullscreen()
  } catch { status.value='无法进入全屏，可继续在窗口内面试。' }
}
const hostLabels: Record<HostState,string> = {
  listening:'在听',considering:'思考中',speaking:'正在提问',yielding:'请继续',
}
function updateConnection() {
  if (!enabled.value || !linked.value || !ready.value) return
  status.value = ''
  emit('connected', true)
  emit('startVoice',true)
}
function hostReady() {
  ready.value=true
  updateConnection()
}
function hostError(){
  stop()
  status.value='形象加载失败。请切换另一位面试官，或继续语音面试。'
}
const sharing = ref(false)
const shareSupported = Boolean(navigator.mediaDevices?.getDisplayMedia)
const status = ref('')
const seen = ref(false)
let peer: RTCPeerConnection | undefined
let stream: MediaStream | undefined
let state: RTCDataChannel | undefined
let generation = 0
function stop() {
  if (expanded.value && document.fullscreenElement) void document.exitFullscreen().catch(()=>undefined)
  generation++
  const old = peer
  peer = undefined
  old?.close()
  stream?.getTracks().forEach(t => t.stop())
  stream = undefined
  state = undefined
  status.value = ''
  enabled.value = false
  still.value=false
  ready.value = linked.value = false
  seen.value = false
  sharing.value = false
  camera.value = false
  emit('connected', false)
}
async function start(share = false) {
  sharing.value = share
  status.value = presenters[portrait.value].name+'正在准备…'
  enabled.value = true
  let current: RTCPeerConnection | undefined
  const opening = ++generation
  try {
    if (!share && !camera.value) {
      linked.value=true
      return
    }
    if (share) {
      const display = await navigator.mediaDevices.getDisplayMedia({
        video: { width: { ideal: 1024 }, frameRate: { ideal: 8, max: 12 } }, audio: false,
      })
      if (generation !== opening) { display.getTracks().forEach(t=>t.stop()); return }
      stream = display
      display.getVideoTracks()[0].onended = () => { if (generation === opening) stop() }
    }
    const config = await api.videoConfig(props.missionId, props.sessionId)
    if (generation !== opening) return
    current = new RTCPeerConnection(config)
    peer = current
    await nextTick()
    if (peer !== current) return
    {
      const media = stream ?? await navigator.mediaDevices.getUserMedia({ video: { width: 320, height: 240, frameRate: 12 }, audio: false })
      if (peer !== current) { media.getTracks().forEach(t => t.stop()); return }
      stream = media
      media.getVideoTracks()[0].onended = () => { if (peer === current) stop() }
      if (local.value) local.value.srcObject = media
      current.addTransceiver(media.getVideoTracks()[0], {direction:'sendonly',streams:[media]})
    }
    state = current.createDataChannel('interviewer')
    state.onmessage = e => { if (peer === current && Number(e.data) > 0) seen.value = true }
    current.onconnectionstatechange = () => {
      if (peer !== current) return
      if (current?.connectionState === 'connected') { linked.value=true; updateConnection() }
      if (current?.connectionState === 'disconnected') status.value = '视频暂时断开，请检查网络。'
      if (current?.connectionState === 'failed') { stop(); status.value = '视频连接失败，请重新连接。' }
    }
    await current.setLocalDescription(await current.createOffer())
    const deadline = performance.now() + 8000
    while (current.iceGatheringState !== 'complete' && peer === current && performance.now() < deadline) {
      await new Promise(resolve => setTimeout(resolve, 40))
    }
    if (peer !== current) return
    // Both locally drawn hosts use the same send-only camera channel.
    const answer = await api.videoOffer(props.missionId, props.sessionId, current.localDescription!.sdp,'studio')
    if (peer === current) await current.setRemoteDescription(answer)
  } catch (e) {
    if (generation === opening) {
      stop()
      status.value = e instanceof DOMException && e.name==='NotAllowedError'
        ? '已取消共享或未授权，仍可使用语音和文字。' : '视频未能连接，请检查设备或重新连接。'
    }
  }
}
watch(() => props.sessionId, stop)
onBeforeUnmount(() => {
  document.removeEventListener('fullscreenchange',trackExpansion)
  desktop.removeEventListener('change', updateLayout)
  stop()
})
</script>

<template>
  <Teleport :to="videoHost || 'body'" :disabled="!enabled || !videoHost || (!wide && !pinVideo)">
  <div :class="[enabled && videoHost && (wide || pinVideo) ? 'camera-dock' : 'video-setup',{'live-studio':enabled}]">
    <div v-if="!enabled" class="presenters" role="group" aria-label="选择面试官">
      <button v-for="id in participants" :key="id" :aria-pressed="id===portrait" @click="portrait=id" :aria-label="presenters[id].name">
        <span class="headshot" :class="id"><img :src="presenters[id].asset" alt=""/></span>
        <strong>{{presenters[id].name}}</strong>
        <span class="pick-dot"/>
      </button>
    </div>
    <div class="video-controls flex flex-wrap items-center justify-between gap-3">
      <label v-if="!enabled" class="inline-flex items-center gap-1.5 cursor-pointer"><input v-model="camera" type="checkbox"> 同时发送我的摄像头画面</label>
      <button v-if="enabled && pinVideo && canExpand" class="btn-secondary zoom"
        :aria-label="expanded?'退出全屏':'放大面试画面'" :title="expanded?'退出全屏':'放大面试画面'" @click="toggleExpansion">
        <component :is="expanded?Minimize2:Maximize2" :size="15"/>
      </button>
      <button :class="!enabled && pinVideo ? 'btn-primary start-camera' : 'btn-secondary'" @click="enabled ? stop() : start()">
        <component :is="enabled ? VideoOff : Video" :size="15"/>{{ enabled ? (sharing ? '停止共享' : '关闭视频') : '开启视频面试与语音' }}
      </button>
      <button v-if="!enabled && shareSupported" class="btn-secondary" @click="start(true)">共享代码窗口</button>
      <p v-if="status || seen" role="status" class="text-subtle" :class="{received:seen && !status}">{{ status || (sharing ? '面试端已收到共享画面' : '面试端已收到摄像头画面') }}</p>
    </div>
    <p v-if="!enabled" class="privacy">
      形象和音色可以自由搭配。{{camera?'将发送已授权的摄像头画面。':'默认只开麦。'}}
      画面不录制、不用于评分。<template v-if="shareSupported">共享前请隐藏敏感信息。</template>
    </p>
    <div v-if="enabled" class="feeds studio">
      <figure class="studio-frame">
        <StudioHost :presenter="portrait" @still="still=true" :state="props.state" :opening="opening" :listening-cue="listeningCue" :sample-visemes="sampleVisemes" @ready="hostReady" @error="hostError"/>
        <figcaption>{{presenters[portrait].name}}{{still?' · 静态模式':''}} · {{!linked || !ready ? '准备中' : micOpen ? hostLabels[props.state] : '麦克风已关闭'}}</figcaption>
      </figure>
      <figure v-if="camera || sharing" :class="{self:camera && !sharing}"><video ref="local" :aria-label="sharing?'我的共享窗口':'我的摄像头'" autoplay muted playsinline /><figcaption>{{sharing?'正在共享':'我'}}</figcaption></figure>
    </div>
  </div>
  </Teleport>
</template>
<style scoped>
.presenters{display:flex;gap:12px;justify-content:center;margin:12px auto;flex-wrap:wrap}
.presenters button{display:flex;align-items:center;gap:12px;flex:1;max-width:244px;min-width:122px;padding:6px 17px 6px 7px;border-radius:19px;border:1px solid var(--iv-border,var(--color-edge));background:var(--iv-field,var(--color-paper));box-shadow:0 5px 12px #19253306;transition:background .2s}
.presenters button[aria-pressed=true]{border-color:var(--iv-accent,var(--color-brand));background:var(--iv-rose,var(--color-mint))}
.presenters button:hover{background:var(--iv-hover,var(--color-canvas))}
.presenters strong{font-size:16px;font-weight:600;color:var(--color-ink)}
.headshot{height:66px;width:65px;overflow:hidden;position:relative;border-radius:14px;background:linear-gradient(125deg,#ffe9d3,#fbd6df)}
.headshot img{position:absolute;left:50%;top:0;width:116%;height:auto;max-width:none;transform:translateX(-50%)}
.headshot.wenzhi{background:linear-gradient(140deg,#d9fbf5,#aec8c9)}
.headshot.wenzhi img{width:132%}
.pick-dot{width:14px;height:14px;border-radius:50%;margin-left:auto;border:1px solid var(--color-edge)}
button[aria-pressed=true] .pick-dot{background:var(--iv-accent,var(--color-brand));border:3px solid var(--color-paper);outline:1px solid var(--iv-accent,var(--color-brand))}
@media(max-width:540px){.presenters{gap:7px}.presenters button{gap:6px;min-width:98px;padding:4px 7px 4px 4px;border-radius:15px}.headshot{width:43px;height:46px}.presenters strong{font-size:14px}.pick-dot{width:10px;height:10px}}

.camera-dock{padding:12px 18px 16px;border-top:1px solid var(--color-line);font-size:13px}
.privacy{font-size:12px;line-height:1.6;color:var(--color-muted);margin-top:9px}
.video-setup{container-type:inline-size}
.video-setup .video-controls{gap:12px;justify-content:center}
.start-camera{order:-1}
.video-setup select{max-width:100%}
@container (max-width:475px){
 .start-camera{width:100%;justify-content:center}
 .video-setup .video-controls label{order:2}
}
.feeds{display:flex;align-items:stretch;gap:12px;margin-top:10px}
figure{display:grid;place-items:center;margin:0;min-width:0;position:relative;background:#192d2e;border-radius:10px;overflow:hidden;flex:1}
video{height:clamp(100px,18dvh,207px);width:100%;object-fit:contain}
.live-studio{position:relative}
.live-studio .video-controls{position:absolute;z-index:1;top:20px;right:12px;color:white;justify-content:flex-end}
.live-studio .video-controls .btn-secondary{font-size:12px;background:#102522bf;color:#fff;border:1px solid #ffffff55;box-shadow:none;backdrop-filter:blur(8px)}
.live-studio .video-controls p{font-size:12px;background:#102522bf;color:#fff;border-radius:6px;padding:3px 7px;order:-1}
.feeds.studio{position:relative;margin-top:0}
.studio-frame{display:block;height:clamp(176px,30dvh,356px);flex:1.55}
.studio .self{position:absolute;bottom:10px;right:12px;width:22%;height:42%;border:2px solid #ffffffe0;box-shadow:0 2px 10px #1f313533}
.studio .self video{height:100%;max-height:100%;object-fit:cover}
.studio video{height:100%;max-height:clamp(194px,27dvh,340px)}
@media(max-width:720px){
 .studio-frame{height:clamp(128px,20vh,203px)}
 .live-studio .video-controls{top:13px;right:6px;gap:5px}
 .live-studio .video-controls p{position:absolute;top:0;right:calc(100% + 4px);white-space:nowrap;font-size:11px;max-width:43vw;overflow:hidden;text-overflow:ellipsis}
 .live-studio .video-controls p.received{clip-path:inset(50%);width:1px;height:1px;overflow:hidden}
 .live-studio .self:after{content:"";position:absolute;top:5px;right:6px;background:#47e7a8;width:7px;height:7px;border-radius:50%;box-shadow:0 0 0 2px #14343188}
 .live-studio .video-controls .btn-secondary{font-size:11px;min-height:29px;padding:4px 8px}
 .studio .self{bottom:7px;right:7px;width:23%;height:36%}
 .studio .self figcaption{font-size:10px;left:3px;bottom:3px;padding:1px 4px}
 .studio video{max-height:clamp(132px,19vh,188px)}
}
figcaption{position:absolute;bottom:6px;left:8px;padding:2px 7px;background:#102421cc;color:#fff;border-radius:5px;font-size:12px}
</style>
