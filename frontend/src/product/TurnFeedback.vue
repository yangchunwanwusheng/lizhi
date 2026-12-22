<script setup lang="ts">
import { computed } from 'vue';
import { ArrowRight, ListChecks, RefreshCcw } from 'lucide-vue-next';
import type { SessionFeedback } from '../api';

const props = defineProps<{
  active: boolean;
  online: boolean;
  feedback?: SessionFeedback;
  labels: Record<string, string>;
  loading: boolean;
  failure?: string;
  blocked?: boolean;
  reveal: boolean;
}>();
const emit = defineEmits<{ jump: [id: string]; redo: []; generate: [] }>();
const gaps = computed(() => (props.feedback?.points || []).filter((p) => p.kind === 'gap'));
const kept = computed(() => (props.feedback?.points || []).filter((p) => p.kind === 'keep'));
const reasons = computed(() => [...new Set((props.feedback?.failures || []).map((f) => f.reason))]);
function clip(text: string, limit = 80) {
  return text.length <= limit ? text : text.slice(0, limit) + '…';
}
</script>

<template>
  <section v-if="active" class="lz-card turn-feedback" aria-labelledby="turn-feedback-title">
    <div class="lz-split">
      <h2 id="turn-feedback-title"><ListChecks />提升清单</h2>
      <button
        v-if="feedback?.failures.length"
        class="lz-link"
        :disabled="blocked || loading"
        @click="emit('redo')"
      >
        <RefreshCcw />{{ loading ? '正在补做讲评…' : '补做没讲到的问' }}
      </button>
    </div>
    <p v-if="loading && !feedback" role="status" class="lz-note">
      <RefreshCcw class="spin" />正在逐问写讲评，可以先逐题回看。
    </p>
    <div v-else-if="!feedback && online" class="lz-row">
      <p class="lz-note">每一问的讲评还没有生成。</p>
      <button class="lz-secondary" :disabled="blocked" @click="emit('generate')"><ListChecks />生成逐轮讲评</button>
    </div>
    <p v-else-if="!feedback" class="lz-note">本地练习未连接模型，不生成逐轮讲评。</p>
    <template v-else>
      <p v-if="!reveal" class="lz-note">你选择了先练习。随时可以展开讲评，无需提交重答。</p>
      <template v-else>
        <h3 v-if="gaps.length">下次可以更好</h3>
        <article v-for="(p, i) in gaps" :key="p.turn_id + ':' + i" class="point gap">
          <q>{{ clip(p.quote) }}</q>
          <p>{{ p.note }}</p>
          <p class="practice"><b>下次回答</b>{{ p.practice }}</p>
          <button class="lz-link" @click="emit('jump', p.turn_id)">
            回看{{ labels[p.turn_id] || '原话' }} <ArrowRight />
          </button>
        </article>
        <details v-if="kept.length">
          <summary>值得保留 · {{ kept.length }}处</summary>
          <article v-for="(p, i) in kept" :key="p.turn_id + ':' + i" class="point keep">
            <q>{{ clip(p.quote) }}</q>
            <p>{{ p.note }}</p>
            <button class="lz-link" @click="emit('jump', p.turn_id)">
              回看{{ labels[p.turn_id] || '原话' }} <ArrowRight />
            </button>
          </article>
        </details>
        <p v-if="!gaps.length && !kept.length" class="lz-note">
          本场没有挑出需要单独提醒的地方，逐问讲评见下方问答。
        </p>
        <p v-if="reasons.length" class="lz-note">另有部分问答没有讲评：{{ reasons.join('；') }}</p>
      </template>
      <p class="lz-note">讲评由模型根据本场原话生成，可能理解错时间和分工，请对照原话核对。</p>
    </template>
    <p v-if="failure" class="lz-error" role="alert">{{ failure }}</p>
  </section>
</template>

<style scoped>
.turn-feedback {
  display: grid;
  gap: 0.6rem;
  margin-block: 0.75rem;
}
.turn-feedback h2 {
  display: flex;
  align-items: center;
  gap: 0.4rem;
  margin: 0;
  font-size: 1.05rem;
}
.turn-feedback h2 svg,
.turn-feedback h3 {
  color: var(--lz-accent, #b45309);
}
.turn-feedback h3 {
  margin: 0.4rem 0 0;
  font-size: 0.95rem;
}
.point {
  display: grid;
  gap: 0.35rem;
  padding: 0.6rem 0.75rem;
  border-inline-start: 3px solid var(--lz-line, #d6d3d1);
  background: var(--lz-surface, #fafaf9);
}
.point.gap {
  border-inline-start-color: var(--lz-warning, #b45309);
}
.point.keep {
  border-inline-start-color: var(--lz-success, #15803d);
}
.point q {
  quotes: '「' '」';
  font-weight: 600;
  overflow-wrap: anywhere;
}
.point .practice b {
  margin-inline-end: 0.4rem;
}
.point button {
  justify-self: start;
}
@media (max-width: 640px) {
  .point {
    padding: 0.5rem;
  }
}
</style>
