<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { Circle, CircleStop, Download, Film, Trash2, X } from 'lucide-vue-next'
import type { InterviewSession, InterviewTurn } from '../api'
const props = defineProps<{ session: InterviewSession; active: boolean; turns: InterviewTurn[] }>()
const dialog = ref<HTMLDialogElement>()
const player = ref<HTMLVideoElement>()
const supported = typeof MediaRecorder !== 'undefined' && Boolean(navigator.mediaDevices?.getDisplayMedia)
const includeMic = ref(false)
const recording = ref(false)
const pending = ref(false)
const issue = ref('')
const clock = ref(0)
const confirmDiscard = ref(false)
interface Marker { seconds: number; title: string }
interface Clip { url: string; marks: Marker[]; seconds: number; filename: string }
const clips = ref<Clip[]>([])
const selected = ref(0)
const clip = computed(() => clips.value[selected.value])
const canRecord = computed(() => props.active && props.session.status==='running')
const label = computed(() => {
  const a = props.session.agenda
  const stage = a?.plan.stages[a.index]
  const round = props.turns.filter(t=>t.session_id===props.session.session_id && t.stage_id===stage?.id).length+1
  return (stage?.title || '源码面试') + ' · 第' + round + '轮'
})
const format = (s:number) => Math.floor(s/60)+':'+String(Math.floor(s%60)).padStart(2,'0')
let capture: MediaStream | undefined
let microphone: MediaStream | undefined
let context: AudioContext | undefined
let recorder: MediaRecorder | undefined
let marks: Marker[] = []
let timer: ReturnType<typeof setInterval> | undefined
let startAt=0
let generation=0
let disposed=false
function elapsed() { return Math.max(0,(performance.now()-startAt)/1000) }
function release() {
  for (const media of [capture,microphone]) media?.getTracks().forEach(t=>t.stop())
  capture=undefined
  microphone=undefined
  void context?.close()
  context=undefined
  clearInterval(timer)
}
function stop() {
  generation++
  if (recorder && recorder.state!=='inactive') recorder.stop()
  release()
  recording.value=false
  pending.value=Boolean(recorder)
}
async function begin() {
  if (pending.value||recording.value||!canRecord.value) return
  pending.value=true
  issue.value=''
  const current=++generation
  try {
    const display=await navigator.mediaDevices.getDisplayMedia({ video:{frameRate:{ideal:12,max:24}}, audio:true })
    if (current!==generation) { display.getTracks().forEach(t=>t.stop()); return }
    capture=display
    display.getVideoTracks()[0].onended=()=>{ if(current===generation)stop() }
    if (includeMic.value) {
      const mic=await navigator.mediaDevices.getUserMedia({audio:true,video:false})
      if (current!==generation) { mic.getTracks().forEach(t=>t.stop()); return }
      microphone=mic
    }
    const output = new MediaStream(display.getVideoTracks())
    const audio=[display,microphone].filter((s):s is MediaStream=>!!s?.getAudioTracks().length)
    if (audio.length>1) {
      context=new AudioContext()
      const sink=context.createMediaStreamDestination()
      for (const s of audio) context.createMediaStreamSource(s).connect(sink)
      output.addTrack(sink.stream.getAudioTracks()[0])
    } else if(audio.length) output.addTrack(audio[0].getAudioTracks()[0])
    const parts: Blob[]=[]
    const rec=new MediaRecorder(output,{videoBitsPerSecond:1200000})
    recorder=rec
    rec.ondataavailable=e=>{ if(e.data.size)parts.push(e.data) }
    rec.onerror=()=>{issue.value='录制中断，请检查设备和可用内存。';stop()}
    rec.onstop=()=>{
      if (!disposed && parts.length) {
        const url=URL.createObjectURL(new Blob(parts,{type:rec.mimeType}))
        const ext=rec.mimeType.startsWith('video/mp4')?'mp4':'webm'
        clips.value.push({url,marks,seconds:elapsed(),filename:'砺知面试-'+Date.now()+'.'+ext})
        selected.value=clips.value.length-1
      }
      if (recorder===rec) {
        release()
        recorder=undefined
        pending.value=false
        recording.value=false
      }
    }
    rec.start(1000)
    marks=[{seconds:0,title:label.value}]
    startAt=performance.now()
    clock.value=0
    timer=setInterval(()=>{clock.value=elapsed()},500)
    pending.value=false
    recording.value=true
    dialog.value?.close()
  } catch {
    if (current!==generation) return
    recorder=undefined
    stop()
    issue.value='未开始录制。授权已取消或设备不可用，面试可以继续。'
  }
}
function jump(seconds:number) {
  if (!player.value) return
  player.value.currentTime=seconds
  void player.value.play().catch(()=>{issue.value='请点击播放器继续播放。'})
}
function discard() {
  if (!clip.value) return
  URL.revokeObjectURL(clip.value.url)
  clips.value.splice(selected.value,1)
  selected.value=Math.max(0,selected.value-1)
  confirmDiscard.value=false
}
function close() {
  player.value?.pause()
  confirmDiscard.value=false
  if (pending.value && !recording.value && !recorder) stop()
}
watch(label,title=>{if(recording.value)marks.push({seconds:elapsed(),title})})
watch(canRecord,v=>{if(!v){stop();dialog.value?.close()}},{flush:'sync'})
onBeforeUnmount(()=>{
  disposed=true
  stop()
  for(const c of clips.value)URL.revokeObjectURL(c.url)
})
</script>

<template>
  <button v-if="recording" class="btn-secondary stop" @click="stop"><CircleStop/>停止录制 {{format(clock)}}</button>
  <button v-else-if="canRecord || clips.length" class="btn-secondary trigger" @click="dialog?.showModal()">
    <Film v-if="clips.length"/><Circle v-else/>{{clips.length?'本地回放':'录制'}}
  </button>
  <dialog ref="dialog" aria-labelledby="record-title" @close="close">
    <header><h2 id="record-title">本地录制与回放</h2><button aria-label="关闭录制面板" @click="dialog?.close()"><X/></button></header>
    <p>录像临时保存在本页，不上传、不评分。刷新、退出或开始新场次后清空，请先下载需要保留的片段。</p>
    <section v-if="clip">
      <label>片段
        <select v-model.number="selected" @change="confirmDiscard=false">
          <option v-for="(item,i) in clips" :key="item.url" :value="i">{{i+1}} · {{item.marks[0].title}} · {{format(item.seconds)}}</option>
        </select>
      </label>
      <video ref="player" :src="clip.url" playsinline controls aria-label="本场录像"/>
      <div class="mark-list">
        <button v-for="(m,i) in clip.marks" :key="i" @click="jump(m.seconds)">{{format(m.seconds)}} {{m.title}}</button>
      </div>
      <div class="row">
        <a class="btn-secondary" :href="clip.url" :download="clip.filename"><Download/>下载本段</a>
        <button v-if="confirmDiscard" class="text-warning" @click="discard">确认移除本段</button>
        <button v-else class="btn-secondary" @click="confirmDiscard=true"><Trash2/>移除</button>
      </div>
    </section>
    <section v-if="canRecord && supported">
      <p>在浏览器中选择本场面试标签页，可勾选共享标签页音频。请先关闭敏感内容。暂停、切到其他工作区或结束面试会停止录制。</p>
      <label><input type="checkbox" v-model="includeMic" :disabled="pending"/>同时录入我的麦克风</label>
      <button class="btn-primary" :disabled="pending" @click="begin">{{pending?'等待浏览器授权…':'选择画面并录制'}}</button>
    </section>
    <p v-else-if="!supported">本浏览器无法录制屏幕。请在桌面Chrome的本机地址或HTTPS页面打开。</p>
    <p v-if="issue" role="alert" class="text-warning">{{issue}}</p>
  </dialog>
</template>
<style scoped>
.trigger,.stop{font-size:13px;white-space:nowrap}
.stop{color:var(--color-warning)}
svg{width:15px;height:15px}
dialog{position:fixed;margin:auto;border:1px solid var(--color-line);border-radius:16px;max-height:90dvh;width:min(94vw,560px);padding:22px;color:var(--color-ink)}
dialog::backdrop{background:#10262466}
header,.mark-list,.row,label{display:flex;align-items:center;gap:10px;flex-wrap:wrap}
header{justify-content:space-between;margin-bottom:13px}header button{padding:8px}
h2{font-size:19px;font-weight:620}
p{font-size:13px;line-height:1.75;color:var(--color-subtle)}
section{padding-top:14px;margin-top:14px;border-top:1px solid var(--color-line)}
label{margin:12px 0;font-size:14px}
select{min-width:0;max-width:100%;padding:5px;border-radius:7px;border:1px solid var(--color-edge)}
video{width:100%;max-height:36vh;background:#183230;border-radius:9px}
.mark-list{margin:13px 0;color:var(--color-brand);font-size:13px}.row{justify-content:space-between}
@media(max-width:600px){.trigger,.stop{padding:7px 8px;font-size:12px}}
</style>
