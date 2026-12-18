<script setup lang="ts">
import { computed, inject, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import { Activity, AudioLines, Camera, CameraOff, Maximize2, Minimize2, Hand, LockKeyhole, ScanFace, UserRound } from 'lucide-vue-next'
import { DeliveryMeter } from '../delivery/meter'
import { clockText, describe } from '../delivery/insights'
import { inspectCamera } from '../delivery/camera'
import { paceHint, hintCopy, type PaceHint } from '../delivery/pace'
import { supportKey } from '../delivery/support'
import { latestReport } from '../delivery/journal'

const props=defineProps<{
  video:boolean; active:boolean; ready:boolean; listening:boolean; disabled:boolean; busy:boolean
  target?:HTMLElement; round:string; sessionId:string; practice?:boolean; canSuggest?:boolean; hasDraft?:boolean
}>()
const emit=defineEmits<{request:[];slower:[]}>()
const parentSupport=inject(supportKey,undefined)
const support=props.practice?undefined:parentSupport
const suggestion=ref<PaceHint>()
let alreadyPrompted=false
let previous=latestReport(props.sessionId)
function supportAction(action:'pause'|'steps'|'slow'|'hide') {
  suggestion.value=undefined
  if(!support)return
  if(action==='pause')support.pause()
  if(action==='steps')support.guided.value=true
  if(action==='slow')emit('slower')
}
const enabled=ref(false)
const soundOptIn=ref(false)
const wantImage=ref(false)
const attached=ref(false)
const preview=ref<HTMLVideoElement>()
const issue=ref('')
const elapsed=ref(0)
const feedback=ref('')
const expanded=ref(false)
const canExpand=computed(()=>!!document.fullscreenEnabled&&!!props.target?.closest('.conversation,.discussion'))
function syncExpansion(){
  expanded.value=!!document.fullscreenElement && document.fullscreenElement===props.target?.closest('.conversation,.discussion')
}
async function toggleSize(){
  try{
    if(expanded.value) await document.exitFullscreen()
    else await props.target?.closest('.conversation,.discussion')?.requestFullscreen()
  }catch{issue.value='当前浏览器不支持放大，仍可在本页练习。'}
}
const cameraState=ref<'starting'|'active'|'failed'|'off'>('off')
const meter=shallowRef(new DeliveryMeter())
const bars=ref(Array.from({length:32},()=>0))
const pitch=ref<number>()
const db=ref<number>()
const face=ref(false), shoulders=ref(false), hands=ref(false)
const readout=ref('等待开口')
let session:MediaStream|undefined, observer:ReturnType<typeof inspectCamera>|undefined
let op=0, tick=0
const waiting=ref(false)
const eligible=computed(()=>enabled.value && props.listening && !props.disabled && !props.busy)
const videoAnalysis=computed(()=>attached.value||!!meter.value.lastCamera)
const canUseVideo=computed(()=>props.video&&Boolean(navigator.mediaDevices?.getUserMedia))
const recording=computed(()=>enabled.value&&props.active)
const cameraNote=computed(()=>{
  if(waiting.value)return '等待摄像头授权'
  if(cameraState.value==='starting')return '准备本地画面分析…'
  if(!eligible.value)return '轮到你作答时开始分析'
  return readout.value
})

function reset(){
  previous=latestReport(props.sessionId)
  alreadyPrompted=false
  suggestion.value=undefined
  observer?.reset()
  meter.value=new DeliveryMeter()
  if(attached.value)meter.value.enableCamera()
  bars.value=Array.from({length:32},()=>0)
  pitch.value=db.value=undefined
  face.value=shoulders.value=hands.value=false
  readout.value='请保持脸部和双肩入镜'
  tick=0
  elapsed.value=0
  feedback.value=''
}
function releaseCamera() {
  if(expanded.value && document.fullscreenElement)void document.exitFullscreen().catch(()=>undefined)
  op++
  waiting.value=false
  observer?.close()
  observer=undefined
  session?.getTracks().forEach(t=>t.stop())
  session=undefined
  if(preview.value)preview.value.srcObject=null
  attached.value=false
  wantImage.value=false
  cameraState.value='off'
  face.value=shoulders.value=hands.value=false
  feedback.value=''
}
function stopAnalysis(){
  suggestion.value=undefined
  releaseCamera()
  enabled.value=false
  soundOptIn.value=false
  issue.value=''
  meter.value.interrupt()
}
function discard(){stopAnalysis();reset()}
function unavailable(message:string){
  releaseCamera()
  issue.value=message
}
async function acquireImage(){
  if(!wantImage.value||!props.ready||!enabled.value||waiting.value||session||document.hidden)return
  const token=++op
  issue.value=''
  waiting.value=true
  try{
    const media=await navigator.mediaDevices.getUserMedia({
      video:{width:{ideal:640},height:{ideal:480},frameRate:{ideal:15,max:18},facingMode:'user'},audio:false
    })
    if(token!==op||!enabled.value||!preview.value||document.hidden){
      media.getTracks().forEach(t=>t.stop())
      if(token===op)releaseCamera()
      return
    }
    session=media
    preview.value.srcObject=media
    media.getVideoTracks()[0].onended=()=>{if(op===token)unavailable('镜头已断开，仍可分析声音。')}
    await preview.value.play()
    if(token!==op||!preview.value)return
    waiting.value=false
    attached.value=true
    meter.value.enableCamera()
    observer=inspectCamera(preview.value,frame=>{
      if(op!==token||!eligible.value)return
      meter.value.picture(frame)
      face.value=meter.value.visibleFace; shoulders.value=meter.value.visibleShoulders; hands.value=meter.value.visibleHands
      readout.value=frame.status==='multiple'?'多人入镜，本帧不分析':frame.status==='small'?'可稍微靠近镜头':
        !face.value?'脸部未入镜':!shoulders.value?'请让双肩入镜':hands.value?'面部、双肩和手部可见':'已识别面部与双肩'
    },state=>{
      if(op!==token)return
      if(state==='failed'){unavailable('本地视觉模型未能启动。已关镜头，声音分析仍可使用。');return}
      cameraState.value=state
    },()=>op===token&&eligible.value)
  } catch (e){
    if(op!==token)return
    unavailable(e instanceof DOMException && e.name==='NotAllowedError'?
      '未授权摄像头，已切换为仅分析声音。':'摄像头不可用，已切换为仅分析声音。')
  }
}
function begin(withCamera:boolean) {
  if(props.disabled || props.busy)return
  enabled.value=true
  issue.value=''
  wantImage.value=withCamera
  if(!props.active) emit('request')
  else if(withCamera) void acquireImage()
}
function onHidden(){
  if(!document.hidden)return
  meter.value.interrupt()
  if(enabled.value) {
    releaseCamera()
    enabled.value=false
    soundOptIn.value=false
    issue.value='离开页面后已停止分析。若要继续，请重新开启。'
  }
}
watch(()=>props.active,active=>{
  if(!active){stopAnalysis();return}
  if(!props.video && soundOptIn.value)enabled.value=true
})
watch(()=>props.ready,ready=>{if(ready&&wantImage.value)void acquireImage()})
watch(()=>props.round,reset,{flush:'sync'})
watch(()=>props.sessionId,discard,{flush:'sync'})
watch(()=>props.disabled,v=>{if(v)stopAnalysis()},{flush:'sync'})
watch(eligible,ok=>{
  if(!ok){
    meter.value.interrupt()
    observer?.reset()
    pitch.value=db.value=undefined
    bars.value=bars.value.map(()=>0)
  }
},{flush:'sync'})
onMounted(()=>{
  document.addEventListener('visibilitychange',onHidden)
  document.addEventListener('fullscreenchange',syncExpansion)
})
onBeforeUnmount(()=>{
  document.removeEventListener('visibilitychange',onHidden)
  document.removeEventListener('fullscreenchange',syncExpansion)
  discard()
})

function audio(data:Float32Array,rate:number) {
  if(!eligible.value||document.hidden)return
  const m=meter.value
  m.audio(data,rate)
  if(++tick%2===0){
    if(support?.allowSuggestions.value && props.canSuggest && !alreadyPrompted && tick%8===0){
      const hint=paceHint(m.pacing(previous))
      if(hint && !(hint==='start' && props.hasDraft)){suggestion.value=hint;alreadyPrompted=true}
    }
    elapsed.value=m.seconds
    const last=m.latestMoment()
    feedback.value=last && m.seconds-last.at<3.5?describe(last).name:''
    db.value=m.db>-85?m.db:undefined
    pitch.value=m.pitch
    bars.value=[...bars.value.slice(1),Math.max(0,Math.min(1,(m.db+59)/49))]
  }
}
function transcript(text:string){if(eligible.value)meter.value.transcript(text)}
function snapshot(answer:string){return meter.value.snapshot(answer)}
defineExpose({audio,transcript,snapshot,videoAnalysis,discard})
</script>
<template>
  <div class="delivery-launch" v-if="!active && video">
    <p v-if="!practice" class="delivery-intro">练习时观察语调、停顿、表情和手势，结束后按题回看。</p>
    <div class="delivery-ctas">
      <button class="btn-primary" :disabled="disabled||busy||!canUseVideo" @click="begin(true)"><Camera/>开启声音与画面分析</button>
      <button class="btn-secondary" :disabled="disabled||busy" @click="begin(false)"><AudioLines/>只分析声音</button>
    </div>
    <p v-if="!practice" class="delivery-policy"><LockKeyhole/>分析只在本机进行，不留录音录像。摘要保存在当前标签页，退出登录后清除。</p>
  </div>
  <label v-if="!active && !video" class="sound-opt"><input type="checkbox" v-model="soundOptIn"/>同时分析声音变化<span>仅本机 · 不计分</span></label>
  <Teleport :to="target || 'body'" :disabled="!target || !video">
    <div v-if="recording" class="delivery-live" :class="{compact:!video,expanded}">
      <div class="delivery-grid" :class="{audioonly:!wantImage}">
        <figure v-if="wantImage" class="delivery-mirror">
          <video ref="preview" aria-label="本机镜头预览" muted autoplay playsinline/>
          <span class="mirror-label"><i/>仅自己可见</span>
          <button v-if="canExpand" class="expand" @click="toggleSize" :aria-label="expanded?'退出临场全屏':'放大临场画面'" :title="expanded?'退出临场全屏':'放大临场画面'">
            <component :is="expanded?Minimize2:Maximize2"/>
          </button>
          <button @click="releaseCamera" aria-label="关闭本机摄像头" title="关闭本机摄像头"><CameraOff/></button>
        </figure>
        <div class="delivery-readout">
          <div class="delivery-head"><b><Activity/>临场表现 <small>{{clockText(elapsed)}}</small></b><button v-if="!practice" @click="stopAnalysis">停止分析</button></div>
          <div class="delivery-meters" :aria-label="eligible?'实时声音变化':'等候作答'">
            <div class="levels" aria-hidden="true"><i v-for="(n,i) in bars" :key="i" :style="{height:(7+93*n)+'%'}"/></div>
            <div class="numbers"><span>音高 <strong>{{pitch??'—'}}</strong> Hz</span><span>音量 <strong>{{db??'—'}}</strong> dBFS</span></div>
          </div>
          <div class="presence" v-if="wantImage">
            <span :class="{seen:face}"><ScanFace/>面部</span>
            <span :class="{seen:shoulders}"><UserRound/>双肩</span>
            <span :class="{seen:hands}"><Hand/>手部</span>
          </div>
          <p class="camera-note" v-if="wantImage">{{eligible && feedback && face ? feedback : cameraNote}}</p>
          <p class="camera-note" v-else>{{eligible?(feedback||'只分析作答时的声音'):'读题和等待时不计入分析'}}
            <button v-if="canUseVideo" :disabled="busy" @click="begin(true)">打开本机镜头</button>
          </p>
        </div>
      </div>
    </div>
  </Teleport>
  <aside v-if="suggestion && eligible && canSuggest && support?.allowSuggestions.value" class="pace-nudge" role="status">
    <span>{{hintCopy[suggestion]}}</span>
    <div><button @click="supportAction('pause')">缓一缓</button>
      <button @click="supportAction('steps')">一步一步答</button>
      <button @click="supportAction('slow')">慢速重听</button>
      <button @click="supportAction('hide')">不用了</button></div>
  </aside>
  <p v-if="issue" class="delivery-notice" role="status">{{issue}}</p>
  <div class="retained" v-if="!enabled && meter.seconds>=.5">
    <span>本题已采集的摘要会随提交保留在本机。</span><button @click="discard">丢弃本题摘要</button>
  </div>
  <button class="resume-analysis" v-if="active&&!enabled" :disabled="busy||disabled" @click="begin(false)">开启声音分析</button>
</template>
<style scoped src="./deliveryCoach.css"></style>
