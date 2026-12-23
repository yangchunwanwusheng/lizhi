<script setup lang="ts">
/** 把本人前后两次说法摆在一起，点哪段就回到哪一问。只摆原话，不替人下结论。 */
import { computed } from 'vue';
import { ArrowRight } from 'lucide-vue-next';
import type { CoachingNotes } from '../api';
import type { PlaybackTurn } from './reviewTurns';

const props = defineProps<{ notes: CoachingNotes; rows: PlaybackTurn[]; labels: Record<string, string>; cover?: boolean }>();
const emit = defineEmits<{ jump: [turn: string] }>();
const insight = computed(() => props.notes.insight);
const question = (id?: string | null) => props.rows.find((t) => t.turn_id === id)?.question.replaceAll('`', '');
const first = computed(() => insight.value?.focus_quote || props.rows.find((t) => t.turn_id === props.notes.priority_turn)?.answer);
const later = computed(() => insight.value?.support_turn);
const caution = computed(() => !later.value || props.cover ? '' : insight.value?.kind === 'amend' ? '如果后面只是表示不确定，就保留这个限制。'
  : insight.value?.kind === 'distinguish' ? '先核对两句各自指的是什么。它们可能同时成立。' : '先看两段说的是不是同一件事，再决定要不要放在一起讲。');
</script>

<template>
  <div class="quote-pair">
    <button class="anchor-source" @click="emit('jump', notes.priority_turn)">
      <span>{{ labels[notes.priority_turn] }} · 当时的回答<ArrowRight /></span>
      <strong>{{ question(notes.priority_turn) }}</strong>
      <q>{{ first }}</q>
    </button>
    <button v-if="later && cover" class="anchor-source later" @click="emit('jump', later)">
      <span>先自己重答，或回看{{ labels[later] }}<ArrowRight /></span>
    </button>
    <button v-else-if="later" class="anchor-source later" @click="emit('jump', later)">
      <span>{{ labels[later] }} · {{ insight!.kind === 'amend' ? '后来的说法' : '可对照的后文' }}<ArrowRight /></span>
      <strong>{{ question(later) }}</strong>
      <q>{{ insight!.support_quote }}</q>
    </button>
    <p v-if="caution" class="lz-note">{{ caution }}</p>
  </div>
</template>

<style scoped>
.quote-pair { display: flex; flex-wrap: wrap; gap: 12px; }
.lz .anchor-source { display: flex; flex: 1 1 300px; flex-direction: column; justify-content: flex-start; min-width: 0; padding: 12px 14px; border: 1px solid var(--line); border-radius: var(--lz-control); background: var(--lz-paper); font-size: 14px; line-height: 1.7; text-align: left; overflow-wrap: anywhere; }
.lz .anchor-source:hover { border-color: var(--lz-choice-border); }
.anchor-source span { display: flex; align-items: center; gap: 4px; color: var(--lz-accent); font-size: 13px; }
.anchor-source span svg { width: 15px; height: 15px; }
.anchor-source.later span { color: var(--lz-success); }
.anchor-source strong { display: block; margin: 4px 0 2px; }
.anchor-source q { display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 5; line-clamp: 5; overflow: hidden; quotes: '“' '”'; }
.quote-pair .lz-note { flex: 1 0 100%; margin: 0; }
</style>
