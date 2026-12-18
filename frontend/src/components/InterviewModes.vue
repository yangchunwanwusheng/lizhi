<script setup lang="ts">
import { Keyboard, AudioLines, Video, Check } from 'lucide-vue-next'
import type { InterviewMode } from '../api'

defineProps<{ mode: InterviewMode; disabled?: boolean; detailed?: boolean; videoUnavailable?: boolean }>()
defineEmits<{ select: [mode: InterviewMode] }>()
const choices = [
  { id:'text', label:'文字', icon:Keyboard, title:'纯文字面试', note:'键盘作答，无需麦克风或摄像头' },
  { id:'voice', label:'语音', icon:AudioLines, title:'语音＋文字', note:'听题、插话，随时用文字补充或修正' },
  { id:'video', label:'视频', icon:Video, title:'视频＋语音', note:'本机回看声音、表情和动作，数字人可选' },
] as const
</script>

<template>
  <div class="interview-modes" :class="{detailed}" role="group" aria-label="面试方式">
    <button v-for="m in choices" :key="m.id" type="button"
      :disabled="disabled || (videoUnavailable && m.id==='video')" :aria-pressed="mode===m.id"
      :title="videoUnavailable && m.id==='video' ? '开始计时面试后可使用视频' : m.note"
      @click="$emit('select',m.id)">
      <component :is="m.icon" :size="detailed?21:16"/>
      <span v-if="detailed"><strong>{{m.title}}</strong><small>{{m.note}}</small></span>
      <template v-else>{{m.label}}</template>
      <Check v-if="detailed && mode===m.id" class="mode-check" :size="18"/>
    </button>
  </div>
</template>
<style scoped>
.interview-modes { display:flex;gap:2px;padding:3px;background:var(--color-soft);border-radius:24px;max-width:100% }
button { min-width:0;display:flex;align-items:center;justify-content:center;gap:6px;padding:7px 12px;border-radius:24px;color:var(--color-subtle);font-size:13px;white-space:nowrap }
button:hover:not(:disabled){color:var(--color-ink);background:var(--iv-hover)}
button[aria-pressed=true]{background:var(--color-paper);box-shadow:0 2px 9px #24253b13;color:var(--color-ink);font-weight:600}
button:disabled{opacity:.5}
.detailed{display:grid;gap:10px;background:none;padding:0}
.detailed button{padding:14px 17px;border:1px solid var(--color-line);border-radius:17px;background:var(--iv-field);justify-content:flex-start;text-align:left;gap:15px;white-space:normal}
.detailed button[aria-pressed=true]{border-color:var(--iv-accent);box-shadow:0 0 0 .5px var(--iv-accent);background:var(--iv-rose)}
.detailed button[aria-pressed=true] svg{color:var(--iv-accent)}
strong{display:block;font-size:16px;font-weight:600;color:var(--color-ink)}
small{display:block;font-size:13px;font-weight:400;color:var(--color-subtle);margin-top:3px}
.mode-check{margin-left:auto}
@media(max-width:1150px),(max-height:780px){button{padding:6px 9px}.detailed button{padding:10px 13px;gap:11px}}
@media(max-width:620px){.interview-modes:not(.detailed) button{padding:8px;font-size:12px}.interview-modes:not(.detailed) svg{display:none}.detailed small{font-size:12px}.detailed strong{font-size:15px}}
</style>
