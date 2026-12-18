<script setup lang="ts">
import { computed, inject, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { ArrowRight, Check, Coffee, Feather, X } from 'lucide-vue-next'
import { supportKey } from '../delivery/support'
import { stepsFor } from '../delivery/pace'
const props=defineProps<{paused:boolean;disabled:boolean;locked:boolean;stageId:string;sessionId:string;error:string}>()
const emit=defineEmits<{pause:[];resume:[]}>()
const support=inject(supportKey)!
const {guided,concise,allowSuggestions}=support
const panel=ref<HTMLDialogElement>()
const resting=ref(false)
const elapsed=ref(0)
const cue=computed(()=>elapsed.value<6?'先把注意力收回来':elapsed.value<14?'想一句最想说的话':'按自己的节奏继续')
let timer:ReturnType<typeof setInterval>|undefined
function timeOff(){clearInterval(timer);timer=undefined}
function hide(){
  panel.value?.close()
  timeOff()
  resting.value=false
}
async function show(){
  if(props.disabled||props.locked)return
  await nextTick()
  if(!panel.value?.open)panel.value?.showModal()
}
function pauseHere(){
  if(props.disabled||props.locked)return
  elapsed.value=0
  resting.value=true
  void show()
  if(!props.paused)emit('pause')
  else startClock()
}
function startClock(){
  timeOff()
  const at=performance.now()
  timer=setInterval(()=>{elapsed.value=Math.min(20,Math.floor((performance.now()-at)/1000));if(elapsed.value===20)timeOff()},250)
}
watch(()=>props.paused,now=>{
  if(now&&resting.value)startClock()
  if(!now&&resting.value)hide()
})
watch(()=>props.sessionId,hide)
onBeforeUnmount(timeOff)
defineExpose({pauseHere,show})
</script>
<template>
  <button class="support-entry" aria-label="调整面试节奏" title="调整面试节奏" :disabled="locked||disabled" @click="show">
    <Feather/><span>{{guided||concise?'逐步练习':'调整节奏'}}</span>
  </button>
  <dialog ref="panel" class="pace-dialog" aria-labelledby="pace-heading" @cancel.prevent="hide">
    <button class="dismiss" aria-label="关闭节奏设置" @click="hide"><X/></button>
    <template v-if="resting">
      <div class="center">
        <div class="resting" :style="{'--rest':Math.min(360,elapsed*18)+'deg'}"><span>{{paused?20-elapsed:'…'}}</span></div>
        <h2 id="pace-heading">{{paused?cue:'正在暂停本场面试'}}</h2>
        <p v-if="paused">计时、麦克风和镜头都已暂停。20秒后也不会自动恢复。</p>
        <p v-if="error" role="alert">{{error}}</p>
        <p v-if="paused" class="takeaway">{{stepsFor(stageId)[0]}}，不用一次说完。</p>
        <button class="btn-primary" v-if="paused" :disabled="locked" @click="emit('resume')">准备好了，恢复计时<ArrowRight/></button>
        <button v-else-if="!locked" class="btn-secondary" @click="hide">回到本题</button>
        <small v-if="paused">恢复后，设备仍然由你手动开启。</small>
      </div>
    </template>
    <template v-else>
      <h2 id="pace-heading">按自己的节奏来</h2>
      <p>{{paused?'本场已暂停。':'暂时没想好，可以停下来整理一下。'}}这些选择不会计入技术评价。</p>
      <button class="pause-here" @click="pauseHere"><Coffee/><div><b>我有点紧张，缓一缓</b><small>暂停计时，关掉麦克风和镜头，保留草稿</small></div><ArrowRight/></button>
      <label><input type="checkbox" v-model="guided"/><span><b>一步一步答</b><small>按当前环节给出三个表达步骤，随时可以收起。</small></span></label>
      <label><input type="checkbox" v-model="concise"/><span><b>一次只问一个点</b><small>接下来的口头追问用短句，只传递简问偏好，不传临场指标。</small></span></label>
      <label><input type="checkbox" v-model="allowSuggestions"/><span><b>允许轻提示</b><small>只在你开启临场分析后，根据停顿、语速或音量变化给出可关闭的建议。</small></span></label>
      <button class="btn-primary apply" @click="hide"><Check/>回到本题</button>
    </template>
  </dialog>
</template>
<style scoped>
.support-entry{display:inline-flex;align-items:center;gap:5px;color:var(--color-brand);font-size:13px;min-height:32px;white-space:nowrap}
.support-entry svg,.pace-dialog svg{width:17px;height:17px;flex:none}
.pace-dialog{margin:auto;width:min(455px,93vw);max-height:88dvh;overflow:auto;padding:28px;box-sizing:border-box;background:var(--iv-bar,var(--color-paper));color:var(--color-body);border:1px solid var(--iv-border,var(--color-line));border-radius:26px;box-shadow:0 26px 85px -20px #07122a6e;backdrop-filter:blur(32px) saturate(120%);font-size:14px}
.pace-dialog::backdrop{background:#171c343d;backdrop-filter:blur(6px)}
.dismiss{position:absolute;right:18px;top:18px;display:grid;place-items:center;width:34px;height:34px;border-radius:50%;background:var(--iv-field,var(--color-well))}
.pace-dialog h2{font-size:21px;line-height:1.4;font-weight:630;color:var(--color-ink)}
.pace-dialog p{margin:10px 0 16px;font-size:13px;line-height:1.7;color:var(--color-subtle)}
.pace-dialog small{display:block;line-height:1.62;margin-top:5px;color:var(--color-subtle);font-size:12px}
.pause-here,label{display:flex;align-items:flex-start;gap:11px;padding:13px 0;width:100%;text-align:left;cursor:pointer}
.pause-here{align-items:center;line-height:1.5;padding-inline:14px;background:var(--iv-rose,var(--color-well));border:1px solid var(--iv-border,var(--color-line));border-radius:16px;margin-bottom:9px}
.pause-here svg{color:var(--iv-accent,var(--color-brand))}.pause-here svg:last-child{margin-left:auto}
label input{margin-top:4px;accent-color:var(--iv-accent);width:16px;height:16px;flex:none}
label+label{border-top:1px solid var(--color-line)}
.apply{margin:12px 0 0 auto}.center{text-align:center}.center .btn-primary{margin:20px auto 10px}
.resting{display:grid;place-items:center;width:104px;height:104px;margin:5px auto 24px;border-radius:50%;background:conic-gradient(var(--iv-marker,#dc4464) var(--rest),var(--color-line) var(--rest));box-shadow:0 0 38px var(--iv-rose)}
.resting span{display:grid;place-items:center;background:var(--color-paper);color:var(--color-ink);width:97px;height:97px;border-radius:50%;font-size:33px;font-weight:500;font-variant-numeric:tabular-nums}
.takeaway{padding:12px;background:var(--iv-blue,var(--color-well));border-radius:12px}
@media(max-width:1000px){.support-entry span{display:none}.support-entry{width:30px;justify-content:center}}
@media(max-width:500px){.pace-dialog{padding:23px 18px}.support-entry{width:24px}.support-entry svg{width:16px}}
</style>
