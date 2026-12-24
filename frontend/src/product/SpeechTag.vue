<script setup lang="ts">
/** 面试官这句话是提示、解释，还是换了个说法。普通提问不挂标签。图标和字都说清楚，不只靠颜色。 */
import { Lightbulb, MessageCircleQuestion, RefreshCw } from 'lucide-vue-next';
import type { Speech } from './guide';
defineProps<{ speech: Pick<Speech, 'kind' | 'tag' | 'about' | 'source'> }>();
const icons = { hint: Lightbulb, explain: MessageCircleQuestion, rephrase: RefreshCw };
</script>

<template>
  <span class="speech-tag" :class="speech.kind">
    <component :is="icons[speech.kind]" aria-hidden="true" />
    <b>{{ speech.tag }}</b><template v-if="speech.about"> · {{ speech.about }}</template><small v-if="speech.source">{{ speech.source }}</small>
  </span>
</template>

<style scoped>
.speech-tag { display: inline-flex; align-items: center; flex-wrap: wrap; gap: 0 5px; padding: 2px 10px 2px 8px; border-radius: 9px; font-size: 13px; line-height: 1.7; letter-spacing: 0; }
.speech-tag svg { flex: none; width: 15px; height: 15px; }
.speech-tag b { font-weight: 600; }
.speech-tag small { margin-left: 4px; padding-left: 9px; border-left: 1px solid currentColor; font-size: 12px; line-height: 1.2; }
.hint { background: var(--lz-warning-bg); color: var(--lz-warning); }
.explain { background: var(--lz-success-bg); color: var(--lz-success); }
.rephrase { background: var(--lz-tint); color: var(--lz-ink); box-shadow: inset 0 0 0 1px var(--lz-line); }
</style>
