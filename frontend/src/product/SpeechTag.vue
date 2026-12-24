<script setup lang="ts">
/** 面试官这句话是提示还是解释。普通提问不挂标签。图标和字都说清楚，不只靠颜色。 */
import { Lightbulb, MessageCircleQuestion } from 'lucide-vue-next';
import type { Speech } from './guide';
defineProps<{ speech: Pick<Speech, 'kind' | 'tag' | 'about' | 'source'> }>();
</script>

<template>
  <span class="speech-tag" :class="speech.kind">
    <component :is="speech.kind === 'hint' ? Lightbulb : MessageCircleQuestion" aria-hidden="true" />
    <b>{{ speech.tag }}</b><template v-if="speech.about"> · {{ speech.about }}</template><small v-if="speech.source">{{ speech.source }}</small>
  </span>
</template>

<style scoped>
.speech-tag { display: inline-flex; align-items: center; flex-wrap: wrap; gap: 0 5px; padding: 2px 10px 2px 8px; border-radius: 9px; font-size: 13px; line-height: 1.7; letter-spacing: 0; }
.speech-tag svg { flex: none; width: 15px; height: 15px; }
.speech-tag b { font-weight: 600; }
.speech-tag small { margin-left: 4px; padding-left: 9px; border-left: 1px solid currentColor; font-size: 12px; line-height: 1.2; opacity: .86; }
.hint { background: var(--lz-warning-bg); color: var(--lz-warning); }
.explain { background: var(--lz-success-bg); color: var(--lz-success); }
</style>
