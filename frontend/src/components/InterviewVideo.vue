<script setup lang="ts">
import { nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { api } from '../api'

const props = defineProps<{ missionId: string; sessionId: string; speaking: boolean }>()
const emit = defineEmits<{ startVoice: [] }>()
const remote = ref<HTMLVideoElement | null>(null)
const local = ref<HTMLVideoElement | null>(null)
const enabled = ref(false)
const camera = ref(false)
const status = ref('')
const seen = ref(false)
let peer: RTCPeerConnection | undefined
let stream: MediaStream | undefined
let state: RTCDataChannel | undefined
let generation = 0
function stop() {
  generation++
  const old = peer
  peer = undefined
  old?.close()
  stream?.getTracks().forEach(t => t.stop())
  stream = undefined
  state = undefined
  enabled.value = false
  seen.value = false
}
function sendState() {
  if (state?.readyState === 'open') state.send(props.speaking ? 'speaking' : 'listening')
}
async function start() {
  status.value = '正在连接…'
  enabled.value = true
  let current: RTCPeerConnection | undefined
  const opening = ++generation
  try {
    const config = await api.videoConfig(props.missionId, props.sessionId)
    if (generation !== opening) return
    current = new RTCPeerConnection(config)
    peer = current
    await nextTick()
    if (peer !== current) return
    if (camera.value) {
      const media = await navigator.mediaDevices.getUserMedia({ video: { width: 320, height: 240, frameRate: 12 }, audio: false })
      if (peer !== current) { media.getTracks().forEach(t => t.stop()); return }
      stream = media
      if (local.value) local.value.srcObject = media
      current.addTrack(media.getVideoTracks()[0], media)
    } else current.addTransceiver('video', { direction: 'recvonly' })
    state = current.createDataChannel('interviewer')
    state.onopen = sendState
    state.onmessage = e => { if (peer === current && Number(e.data) > 0) seen.value = true }
    current.ontrack = e => { if (remote.value && peer === current) remote.value.srcObject = new MediaStream([e.track]) }
    current.onconnectionstatechange = () => {
      if (peer !== current) return
      if (current?.connectionState === 'connected') { status.value = ''; emit('startVoice') }
      if (current?.connectionState === 'failed') { stop(); status.value = '视频连接失败，请重新连接。' }
    }
    await current.setLocalDescription(await current.createOffer())
    const deadline = performance.now() + 8000
    while (current.iceGatheringState !== 'complete' && peer === current && performance.now() < deadline) {
      await new Promise(resolve => setTimeout(resolve, 40))
    }
    if (peer !== current) return
    const answer = await api.videoOffer(props.missionId, props.sessionId, current.localDescription!.sdp)
    if (peer === current) await current.setRemoteDescription(answer)
  } catch (e) {
    if (generation === opening) {
      stop()
      status.value = e instanceof Error ? e.message : '视频无法连接'
    }
  }
}
watch(() => props.speaking, sendState)
watch(() => props.sessionId, stop)
onBeforeUnmount(stop)
</script>

<template>
  <div class="space-y-2">
    <label v-if="!enabled"><input v-model="camera" type="checkbox"> 同时发送我的摄像头画面</label>
    <button class="btn-secondary rounded px-2 py-1" @click="enabled ? stop() : start()">{{ enabled ? '关闭视频' : '开启视频面试与语音' }}</button>
    <p role="status">{{ status || (seen ? '面试端已收到摄像头画面' : '') }}</p>
    <div v-if="enabled" class="flex gap-2">
      <video ref="remote" aria-label="数字人面试官" autoplay muted playsinline class="w-48 max-w-[60%] rounded" />
      <video v-if="camera" ref="local" aria-label="我的摄像头" autoplay muted playsinline class="w-28 max-w-[35%] rounded" />
    </div>
  </div>
</template>
