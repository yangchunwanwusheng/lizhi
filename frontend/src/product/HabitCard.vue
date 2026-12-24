<script setup lang="ts">
/** 面这个人的一条习惯：学到什么、依据哪句原话、原来会怎样问、现在会怎样问。 */
import { trialText, type Approach } from './approach';
import Toggle from './Toggle.vue';
defineProps<{ item: Approach; busy?: boolean; open?: boolean }>();
defineEmits<{ change: [on: boolean]; forget: [] }>();
</script>

<template>
  <article class="habit" :class="{ off: item.state === 'off' }">
    <div class="habit-head">
      <h3>{{ item.line }}</h3>
      <Toggle :on="item.state === 'on'" :disabled="busy" :label="'下一场这样面：' + item.line" @change="$emit('change', $event)" />
    </div>
    <p v-if="item.quotes?.length" class="habit-why">因为你说过<q v-for="(quote, i) in item.quotes.slice(0, 2)" :key="i">{{ quote }}</q></p>
    <p v-else-if="item.why" class="habit-why">{{ item.why }}</p>
    <details v-if="item.trial?.before && item.trial.after" :open="open">
      <summary>同一处，换了怎么问</summary>
      <dl>
        <div><dt>原来会这样问</dt><dd>{{ item.trial.before }}</dd></div>
        <div class="now"><dt>现在会这样问</dt><dd>{{ item.trial.after }}</dd></div>
      </dl>
      <p v-if="trialText(item.trial)" class="lz-note">{{ trialText(item.trial) }}</p>
    </details>
    <p v-if="item.effect?.line" class="lz-note">{{ item.effect.line }}</p>
    <button class="lz-link habit-drop" :aria-label="'删掉这条：' + item.line" :disabled="busy" @click="$emit('forget')">删掉这条</button>
  </article>
</template>

<style scoped>
.habit { display: grid; gap: 8px; min-width: 0; padding: 16px 0; border-top: 1px solid var(--lz-line); overflow-wrap: anywhere; }
.habit-head { display: flex; align-items: flex-start; gap: 14px; }
.lz .habit h3 { flex: 1; min-width: 0; margin: 0; font-size: 16px; line-height: 1.6; }
.habit.off h3 { color: var(--sub); font-weight: 500; }
.habit-why { margin: 0; color: var(--sub); font-size: 14px; line-height: 1.7; }
.habit q { margin-left: 6px; color: var(--lz-ink-2); quotes: '“' '”'; }
.habit summary { cursor: pointer; color: var(--sub); font-size: 13px; }
.habit dl { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; margin: 10px 0 6px; }
.habit dl div { padding: 11px 14px 13px; border: 1px solid var(--lz-line); border-radius: var(--lz-control); }
.habit dl .now { border-color: var(--lz-choice-border); background: var(--lz-sky); }
.habit dt { color: var(--sub); font-size: 13px; }
.habit .now dt { color: var(--lz-accent); font-weight: 550; }
.habit dd { margin: 3px 0 0; font-size: 14px; line-height: 1.7; }
.lz .habit-drop { justify-self: start; min-height: 28px; color: var(--sub); font-size: 13px; }
@media (max-width: 640px) { .habit dl { grid-template-columns: minmax(0, 1fr); } }
</style>
