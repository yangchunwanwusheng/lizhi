<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, shallowRef } from 'vue'
import { CircleStop, RotateCcw, X } from 'lucide-vue-next'
import { LocalVoiceModel, openLocalVoice } from '../localVoice'
import type { DeliveryReport } from '../delivery/meter'
import { clockText } from '../delivery/insights'
import DeliveryCoach from './DeliveryCoach.vue'

defineProps<{ question?:string;sessionId:string;turnId:string;goal:string }>()
const emit=defineEmits<{cancel:[];complete:[report:DeliveryReport]}>()
const modal=ref<HTMLDialogElement>(),coach=ref<InstanceType<typeof DeliveryCoach>>()
const active=ref(false), ready=ref(false), elapsed=ref(0), issue=ref(''), partial=ref('')
const speech=new LocalVoiceModel()
const input=shallowRef<Awaited<ReturnType<typeof openLocalVoice>>>()
let controller:AbortController|undefined
let timer:ReturnType<typeof setInterval>|undefined
function stop(){
  clearInterval(timer)
  controller?.abort()
  controller=undefined
  input.value?.close()
  input.value=undefined
  speech.release()
  active.value=ready.value=false
  partial.value=''
}
function cancel(){
  stop()
  modal.value?.close()
  emit('cancel')
}
function finish(){
  const report=coach.value?.snapshot('')
  stop()
  if(!report?.pitch||report.voiced<.45){
    issue.value='有效声音太短，换个安静的位置再说一两句试试。'
    coach.value?.discard()
    return
  }
  modal.value?.close()
  emit('complete',report)
}
function hidden(){if(document.hidden)cancel()}
async function start(){
  if(active.value)return
  issue.value=''
  elapsed.value=0
  active.value=true
  const request=controller=new AbortController()
  try{
    const capture=await openLocalVoice({
      onAudio(data,rate){if(request===controller&&ready.value)coach.value?.audio(data,rate)},
      onText(text,final){
        if(request!==controller)return
        partial.value=text
        if(final)coach.value?.transcript(text)
      },
      onError(message){if(request===controller){stop();issue.value=message}},
    },request.signal,speech)
    if(controller!==request){capture.close();return}
    input.value=capture
    ready.value=true
    const at=performance.now()
    timer=setInterval(()=>{
      elapsed.value=Math.floor((performance.now()-at)/1000)
      if(elapsed.value>=90)finish()
    },250)
  }catch(e){
    if(controller!==request)return
    stop()
    issue.value='无法打开麦克风或本地听写，请检查权限和语音资源。'
  }
}
onMounted(()=>{
  modal.value?.showModal()
  document.addEventListener('visibilitychange',hidden)
})
onBeforeUnmount(()=>{stop();document.removeEventListener('visibilitychange',hidden);modal.value?.close()})
</script>

<template>
  <dialog ref="modal" class="rehearsal" aria-labelledby="rehearse-heading" @cancel.prevent="cancel">
    <div class="title-bar"><h3 id="rehearse-heading"><RotateCcw/>再练本题</h3><button @click="cancel" aria-label="取消本地重练"><X/></button></div>
    <p class="prompt">{{question}}</p>
    <p class="goal">{{goal}}</p>
    <p class="explain">这次只练表达，最多90秒。对照结果仅在本页保留，不会替换原回答，也不会发给面试官。</p>
    <DeliveryCoach ref="coach" practice :session-id="sessionId" :round="turnId" :video="true" :active="active"
       :ready="ready" :listening="ready" :disabled="false" :busy="false" @request="start"/>
    <p v-if="issue" role="alert">{{issue}}</p>
    <p class="hear" v-if="active">{{!ready?'正在准备本地听写…':partial||'想好后就开始说。'}}</p>
    <div v-if="active" class="bottom"><span>{{clockText(elapsed)}} / 01:30</span>
      <button class="btn-primary" :disabled="!ready" @click="finish"><CircleStop/>结束并对照</button>
    </div>
    <button class="cancel" @click="cancel">返回复盘</button>
  </dialog>
</template>
<style scoped>
.rehearsal{width:min(630px,94vw);max-height:90dvh;margin:auto;padding:22px 26px 18px;border-radius:23px;color:var(--color-ink);border:1px solid var(--iv-border,var(--color-line));background:var(--iv-bar,var(--color-paper));box-shadow:var(--iv-shadow,0 20px 90px #161b3040);backdrop-filter:blur(36px);overflow:auto;font-size:14px}
.rehearsal::backdrop{background:#10142754;backdrop-filter:blur(7px)}
.title-bar,.bottom,h3{display:flex;align-items:center;gap:8px}
.title-bar,.bottom{justify-content:space-between}
h3{font-size:18px;font-weight:620}.title-bar button{padding:7px}
svg{height:18px;width:18px}
.goal{font-size:13px;margin:8px 0 12px;line-height:1.7;padding:10px 13px;border-radius:12px;background:var(--iv-blue,var(--color-well))}
.prompt{font-size:17px;font-weight:540;margin:14px 0 9px;line-height:1.6;overflow-wrap:anywhere}
.explain,.hear,[role="alert"]{line-height:1.65;font-size:13px;color:var(--color-subtle);margin-bottom:16px;overflow-wrap:anywhere}
[role="alert"]{color:var(--color-warning);margin-top:10px}
.hear{max-height:96px;overflow:auto}
.bottom{margin-top:16px}.bottom span{font-variant-numeric:tabular-nums}
.cancel{display:block;margin:15px auto 0;color:var(--color-subtle);text-decoration:underline;text-underline-offset:4px}
@media(max-width:510px){.rehearsal{padding:16px 13px}}
</style>
