<script setup lang="ts">
/** 同一道题的过程：先怎么答、面试官给了什么提示、后来怎么答。 */
import type { Step } from './sameQuestion';

defineProps<{
  steps: Step[];
  /** 正在看的那一次。给了它，那一次全文露出，其余两行，点一下就过去。 */
  current?: string;
  /** 全部展开。 */
  whole?: boolean;
  labels?: Record<string, string>;
}>();
const emit = defineEmits<{ jump: [turn: string] }>();
</script>

<template>
  <ol class="answer-steps" aria-label="这道题的过程">
    <template v-for="(step, i) in steps" :key="step.turn_id">
      <li v-if="step.cue" class="cue">
        <b>{{ step.hint ? '提示' : '换个问法' }}</b>
        <span :class="{ short: !whole && step.turn_id !== current }">{{ step.cue }}</span>
      </li>
      <li class="said" :aria-current="step.turn_id === current || undefined">
        <b>{{ steps.length < 2 ? '你答' : i ? '后来答' : '先答' }}</b>
        <div>
          <q :class="{ short: !whole && step.turn_id !== current }">{{ step.said }}</q>
          <button v-if="current && step.turn_id !== current" class="lz-link" @click="emit('jump', step.turn_id)">看{{ labels?.[step.turn_id] || '这一次' }}</button>
        </div>
      </li>
    </template>
  </ol>
</template>

<style scoped>
.answer-steps { display: grid; gap: 6px; margin: 0; padding: 0; list-style: none; }
.answer-steps li { display: grid; grid-template-columns: 4.6em minmax(0, 1fr); align-items: start; gap: 0 8px; padding: 0 0 0 10px; border: 0; border-left: 3px solid var(--lz-line); border-radius: 0; font-size: 14px; line-height: 1.65; }
.answer-steps b { margin: 0; color: var(--lz-sub); font-size: 13px; font-weight: 500; line-height: inherit; }
.answer-steps .cue { border-left-color: var(--lz-choice-border); color: var(--lz-ink-2); }
.answer-steps .cue b { color: var(--lz-accent); }
.answer-steps q { quotes: '“' '”'; white-space: pre-wrap; overflow-wrap: anywhere; }
.answer-steps [aria-current] { padding-block: 8px; border-left-color: var(--lz-accent); background: var(--lz-tint); }
.answer-steps .short { display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; line-clamp: 2; overflow: hidden; }
.answer-steps button { display: block; min-height: 32px; font-size: 13px; }
@media (max-width: 640px) { .answer-steps button { min-height: 40px; } }
</style>
