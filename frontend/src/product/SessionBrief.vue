<script setup lang="ts">
/** 旧场次当时的教练建议。有了新版结论就不再出现，同一场只给一套说法。 */
import { computed } from 'vue';
import { ArrowRight } from 'lucide-vue-next';
import type { CoachingNotes } from '../api';
import type { PlaybackTurn } from './reviewTurns';
import QuotePair from './QuotePair.vue';

const props = defineProps<{
  rows: PlaybackTurn[];
  labels: Record<string, string>;
  notes: CoachingNotes;
  retryFirst?: boolean;
  showAdvice?: boolean;
}>();
const emit = defineEmits<{ jump: [id: string, retry?: boolean]; toggleAdvice: [] }>();
const titles = {
  advance: '后面说的能帮到前面这题吗',
  amend: '后面的话改了前面的说法',
  distinguish: '把两次说法放在一起看',
  clarify: '这里还需要说具体',
  boundary: '把分工或条件说清楚',
  retain: '这次可以保留的说法',
  correct: '按最后确认的说法重讲',
};
const insight = computed(() => props.notes.insight);
const primary = computed(() => props.rows.find((t) => t.turn_id === props.notes.priority_turn));
const title = computed(() => {
  const item = insight.value;
  if (!item) return '先把这一问讲清楚';
  if (item.source_receipt_bound) return '用本场实测核对预测';
  if (item.kind === 'correct' && primary.value?.stage_id === 'project' && primary.value.probe_id) return '让回答对准源码题的条件';
  return titles[item.kind];
});
const reveal = computed(() => !props.retryFirst || !!props.showAdvice);
const named = (ids: string[]) => ids.map((id) => props.labels[id]).filter(Boolean).join('、');
</script>

<template>
  <section v-if="primary" class="lz-card session-summary" aria-labelledby="advice-title">
    <p class="lz-note">这场当时的建议，由模型写成，请对照原话看。</p>
    <h2 id="advice-title">{{ title }}</h2>
    <p v-if="!reveal">先按自己的理解重答，再看当时的建议。</p>
    <div id="practice-advice" v-show="reveal">
      <p>{{ notes.priority }}</p>
      <p v-if="insight?.effect" class="lz-note">{{ insight.effect }}</p>
      <p class="practice-line"><b>下一步</b>{{ notes.next_step }}</p>
    </div>
    <div class="lz-row">
      <button class="lz-primary" @click="emit('jump', notes.priority_turn, true)">从这里开始重答<ArrowRight /></button>
      <button v-if="retryFirst" class="lz-link" :aria-expanded="!!showAdvice" aria-controls="practice-advice" @click="emit('toggleAdvice')">
        {{ showAdvice ? '收起重答建议' : '查看重答建议' }}
      </button>
    </div>
    <QuotePair :notes="notes" :rows="rows" :labels="labels" :cover="!reveal" @jump="emit('jump', $event)" />
    <details v-if="notes.coverage && !notes.coverage.complete" class="coverage">
      <summary>仅阅读部分材料 · 已读{{ notes.coverage.read }}/{{ notes.coverage.total }}条回答，查看范围</summary>
      <p v-if="notes.coverage.partial_turns.length">{{ named(notes.coverage.partial_turns) }}的题面、回答或回执未读全。</p>
      <p v-if="notes.coverage.omitted_turns.length">未读{{ named(notes.coverage.omitted_turns) }}。</p>
      <p>建议只针对已读片段。全部问答仍可在逐题回看里看到。</p>
    </details>
  </section>
</template>

<style scoped>
.session-summary { overflow-wrap: anywhere; }
.session-summary > * + *, #practice-advice > * + * { margin-top: 10px; }
.lz .session-summary h2 { margin-top: 2px; font-size: 20px; }
.practice-line { padding: 10px 14px; border-radius: var(--lz-control); background: var(--lz-tint); }
.practice-line b { margin-right: 8px; color: var(--lz-accent); }
.session-summary .lz-row { gap: 6px 18px; }
.coverage { color: var(--lz-warning); font-size: 14px; }
.coverage summary { font-weight: 600; cursor: pointer; }
.coverage p { margin-top: 6px; }
</style>
