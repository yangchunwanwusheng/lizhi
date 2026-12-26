<script setup lang="ts">
/** 面这个人的一条习惯：学到什么、依据哪句原话、原来会怎样问、现在会怎样问。拿不准的那种写成一句问话，等他点头。 */
import { askText, becauseText, pairOf, triedText, trialText, type Approach } from './approach';
import Toggle from './Toggle.vue';
/** still是只给人看，不带开关和按钮。place是在哪儿问他。 */
withDefaults(defineProps<{ item: Approach; busy?: boolean; open?: boolean; still?: boolean; place?: 'after' | 'before' | 'book' }>(), { place: 'book' });
defineEmits<{ change: [on: boolean]; decide: [action: 'keep' | 'drop']; forget: [] }>();
</script>

<template>
  <article v-if="item.state === 'trying' && item.tryout?.question && !still" class="habit asking">
    <h3>{{ askText(item, place) }}</h3>
    <dl v-if="pairOf(item.trial)">
      <div><dt>原来会这样问</dt><dd>{{ item.trial!.before }}</dd></div>
      <div class="now"><dt>改了会这样问</dt><dd>{{ item.trial!.after }}</dd></div>
    </dl>
    <div class="habit-try">
      <button class="lz-secondary" :disabled="busy" :aria-label="'行，就这样：' + item.line" @click="$emit('decide', 'keep')">行，就这样</button>
      <button class="lz-secondary" :disabled="busy" :aria-label="'不用，照旧：' + item.line" @click="$emit('decide', 'drop')">不用，照旧</button>
    </div>
  </article>
  <article v-else class="habit" :class="{ off: item.state === 'off' }">
    <div class="habit-head">
      <h3>{{ item.line }}</h3>
      <span v-if="item.state === 'trying'" class="on-trial">试用中</span>
      <Toggle v-else-if="!still" :on="item.state === 'on'" :disabled="busy" :label="'下一场这样面：' + item.line" @change="$emit('change', $event)" />
    </div>
    <p v-if="item.quotes?.length" class="habit-why">{{ becauseText(item.quotes) }}</p>
    <p v-else-if="item.why" class="habit-why">{{ item.why }}</p>
    <details v-if="pairOf(item.trial)" :open="open">
      <summary>同一处，换了怎么问</summary>
      <dl>
        <div><dt>原来会这样问</dt><dd>{{ item.trial!.before }}</dd></div>
        <div class="now"><dt>现在会这样问</dt><dd>{{ item.trial!.after }}</dd></div>
      </dl>
      <p v-if="trialText(item.trial)" class="lz-note">{{ trialText(item.trial) }}</p>
    </details>
    <p v-else-if="trialText(item.trial)" class="lz-note">{{ trialText(item.trial) }}</p>
    <p v-if="item.effect?.line" class="lz-note">{{ item.effect.line }}</p>
    <div v-if="item.state === 'trying' && !still" class="habit-try">
      <p>{{ triedText(item) }}{{ item.tryout?.ask ? '留不留，你来定。' : triedText(item) ? '' : '下一场先试试，面完由你定留不留。' }}</p>
      <button class="lz-secondary" :disabled="busy" :aria-label="'留着：' + item.line" @click="$emit('decide', 'keep')">留着</button>
      <button class="lz-secondary" :disabled="busy" :aria-label="'不要：' + item.line" @click="$emit('decide', 'drop')">不要</button>
    </div>
    <button v-if="item.state !== 'trying' && !still" class="lz-link habit-drop" :aria-label="'删掉这条：' + item.line" :disabled="busy" @click="$emit('forget')">删掉这条</button>
  </article>
</template>

<style scoped>
.habit { display: grid; gap: 8px; min-width: 0; padding: 16px 0; border-top: 1px solid var(--lz-line); overflow-wrap: anywhere; }
.habit-head { display: flex; align-items: flex-start; gap: 14px; }
.lz .habit h3 { flex: 1; min-width: 0; margin: 0; font-size: 16px; line-height: 1.6; word-break: auto-phrase; }
.habit.off h3 { color: var(--sub); font-weight: 500; }
.lz .asking h3 { font-weight: 550; }
.habit.asking dl { margin: 2px 0; }
.habit-why { margin: 0; color: var(--sub); font-size: 14px; line-height: 1.7; }
.habit summary { cursor: pointer; color: var(--sub); font-size: 13px; }
.habit dl { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; margin: 10px 0 6px; }
.habit dl div { padding: 11px 14px 13px; border: 1px solid var(--lz-line); border-radius: var(--lz-control); }
.habit dl .now { border-color: var(--lz-choice-border); background: var(--lz-sky); }
.habit dt { color: var(--sub); font-size: 13px; }
.habit .now dt { color: var(--lz-accent); font-weight: 550; }
.habit dd { margin: 3px 0 0; font-size: 14px; line-height: 1.7; }
.on-trial { flex: none; padding: 1px 10px; border-radius: 8px; background: var(--lz-sky); color: var(--lz-accent); font-size: 13px; line-height: 1.8; }
.habit-try { display: flex; flex-wrap: wrap; align-items: center; gap: 8px 10px; font-size: 14px; }
.habit-try p { flex: 1 1 100%; margin: 0; }
.lz .habit-try button { min-height: 36px; padding: 0 16px; font-size: 14px; }
@media (max-width: 640px) { .lz .habit-try button { min-height: 40px; } }
.lz .habit-drop { justify-self: start; min-height: 28px; color: var(--sub); font-size: 13px; }
@media (max-width: 640px) { .habit dl { grid-template-columns: minmax(0, 1fr); } }
</style>
