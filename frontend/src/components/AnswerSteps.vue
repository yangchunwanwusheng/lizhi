<script setup lang="ts">
import { computed, inject, ref, watch } from 'vue'
import { ArrowLeft, ArrowRight, X } from 'lucide-vue-next'
import { supportKey } from '../delivery/support'
import { stepsFor } from '../delivery/pace'
const props=defineProps<{stage:string;question:string}>()
const support=inject(supportKey,undefined)
const step=ref(0)
const prompts=computed(()=>stepsFor(props.stage))
watch([()=>props.question,()=>support?.guided.value],()=>{step.value=0})
</script>
<template>
  <div v-if="support?.guided.value" class="step-aid">
    <button :disabled="step===0" aria-label="上个表达步骤" @click="step--"><ArrowLeft/></button>
    <span>{{step+1}} / {{prompts.length}}</span>
    <b>{{prompts[step]}}</b>
    <button :disabled="step===prompts.length-1" aria-label="下个表达步骤" @click="step++"><ArrowRight/></button>
    <button aria-label="关闭分步提示" class="close" @click="support.guided.value=false"><X/></button>
  </div>
</template>
<style scoped>
.step-aid{display:flex;gap:6px;justify-content:center;align-items:center;padding:7px 10px;border:1px solid var(--iv-border,var(--color-line));border-radius:15px;background:var(--iv-field,var(--color-well));font-size:13px;max-width:560px;margin:8px auto}
.step-aid span{color:var(--iv-accent,var(--color-brand));white-space:nowrap;font-variant-numeric:tabular-nums}
.step-aid b{font-weight:500;color:var(--color-body);flex:1;text-align:center}
.step-aid button{display:grid;place-items:center;flex:none;padding:6px;border-radius:50%}
.step-aid button:hover:not(:disabled){background:var(--iv-hover,var(--color-paper))}
.step-aid button:disabled{opacity:.35}
.step-aid svg{width:15px;height:15px}
@media(max-width:500px){.step-aid{padding:6px;gap:3px}.step-aid button{padding:4px}.step-aid b{font-size:12px}}
</style>
