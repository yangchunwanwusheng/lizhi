<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from 'vue'
import type { HostState } from '../interviewer/motion'
import { presenters, type Presenter } from '../interviewer/orchardFace'
const props=defineProps<{ presenter:Presenter; state:HostState; opening?:number; listeningCue:number; sampleVisemes?:()=>Record<string,number>|undefined }>()
const emit=defineEmits<{ ready:[]; error:[]; still:[] }>()
const canvas=ref<HTMLCanvasElement>()
const fallback=ref(false)
const controller=new AbortController()
const reduced=window.matchMedia('(prefers-reduced-motion: reduce)')
let removing=false
function lost() {
  if(removing || fallback.value)return
  controller.abort()
  fallback.value=true
  emit('still')
}
onMounted(async()=>{
  try {
    const {openOrchard}=await import('../interviewer/orchard')
    if (!canvas.value || controller.signal.aborted) return
    await openOrchard(canvas.value,controller.signal,()=>({
      state:props.state,opening:props.opening,visemes:props.sampleVisemes?.(),reducedMotion:reduced.matches,
      listeningCue:props.listeningCue,
    }),props.presenter)
    if (!controller.signal.aborted) emit('ready')
  } catch { lost() }
})
onBeforeUnmount(()=>{removing=true;controller.abort()})
</script>

<template>
  <div class="studio-portrait" :class="presenter">
    <div aria-hidden="true" class="garden">
      <i v-for="i in 8" :key="i" :style="{'--i':i}"></i>
    </div>
    <canvas v-if="!fallback" ref="canvas" :aria-label="presenters[presenter].name+'，荔枝面试官'" role="img"
            :data-state="state" @webglcontextlost="lost" @contextlost="lost"/>
    <img v-else :src="presenters[presenter].asset" :alt="presenters[presenter].name+'静态形象'" @load="emit('ready')" @error="emit('error')"/>
  </div>
</template>
<style scoped>
.studio-portrait{width:100%;height:100%;position:relative;overflow:hidden;isolation:isolate;container-type:size;
 --leaf:#98735f;--glint:#fff9d6;--wash:#fddcc9;--dusk:#efa8a9;--ground:#f4d5c4;
 background:radial-gradient(ellipse at 55% 10%,#fff8ec 0,transparent 52%),radial-gradient(circle at 2% 86%,var(--dusk),transparent 54%),linear-gradient(125deg,var(--ground),#fff6e8 55%,var(--wash))}
.studio-portrait.wenzhi{--leaf:#42746e;--dusk:#9fc8c3;--ground:#c9dfdc;--wash:#ccd9cb}
canvas,.garden{position:absolute;inset:0;width:100%;height:100%;display:block}
img{position:absolute;height:137%;width:auto;top:4%;left:50%;transform:translateX(-50%)}
.garden{overflow:hidden;background:linear-gradient(112deg,#fffcf450,transparent 55%,#ffffff22)}
.garden::before,.garden::after{content:"";position:absolute;left:50%;top:48%;width:78cqh;height:78cqh;border-radius:50%;transform:translate(-50%,-50%) rotate(-35deg);border:1px solid #ffffffe6;box-shadow:0 0 0 8px #fff9ef35,0 0 0 10px #fff1d5bb,0 0 0 15px #ffffff30,0 0 90px #ffffff9e,inset 0 0 78px #ffffffad}
.garden::after{border:1.3px dashed var(--leaf);opacity:.28;width:93cqh;height:93cqh;box-shadow:none}
.garden i{position:absolute;left:calc((var(--i) * 13% - 9%));top:calc(mod(var(--i) * 37, 89) * 1%);height:clamp(3px,.8cqh,8px);aspect-ratio:1;transform:rotate(45deg);background:#fffceb;opacity:.87;box-shadow:0 0 13px var(--glint);animation:drift 5s ease-in-out calc(var(--i) * -.85s) infinite alternate}
@keyframes drift{to{transform:translate(12px,-15px) rotate(125deg);opacity:.3}}
@media(prefers-reduced-motion:reduce){.garden i{animation:none}}
</style>
