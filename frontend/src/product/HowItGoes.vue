<script setup lang="ts">
/** 开始之前几句话：能怎么用面试官，这场会按哪些习惯来，拿不准的问他一句。读不到习惯就只说第一句。 */
import { computed, ref, watch } from 'vue';
import { MessagesSquare } from 'lucide-vue-next';
import { answeredText, approaches, askOf, type Approach } from './approach';
import { errText } from './model';
import HabitCard from './HabitCard.vue';
import type { TryoutNotice } from '../api';
const props = defineProps<{ mission: string; tryout?: TryoutNotice | null }>();
defineEmits<{ manage: [] }>();
const items = ref<Approach[]>([]);
const said = ref(''), wrong = ref(''), busy = ref(false);
let turn = 0;
watch(() => props.mission, async (mission) => {
  const mine = ++turn;
  items.value = [];
  said.value = wrong.value = '';
  if (!mission) return;
  const rows = await approaches.list(mission).catch(() => []);
  if (mine === turn) items.value = rows;
}, { immediate: true });
const on = computed(() => items.value.filter((item) => item.state === 'on'));
/** 进来一次只问一条，答过就不接着问下一条。 */
const ask = computed(() => (said.value ? undefined : askOf(items.value)));
/** 他点头的那条可能换下了本来要试的，那段预告就不能再留着。 */
const notice = computed(() => {
  const row = items.value.find((item) => item.id === props.tryout?.id);
  return row && row.state !== 'trying' ? '' : props.tryout?.notice;
});
async function answer(item: Approach, action: 'keep' | 'drop') {
  if (busy.value) return;
  const mine = turn;
  busy.value = true;
  wrong.value = '';
  try {
    const row = await approaches.set(item.id, action);
    const rows = await approaches.list(props.mission).catch(() => items.value.map((one) => (one.id === row.id ? { ...one, ...row } : one)));
    if (mine !== turn) return;
    items.value = rows;
    said.value = answeredText(row.state, 'before');
  } catch (e) {
    if (mine === turn) wrong.value = errText(e);
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <div class="how-goes">
    <p><MessagesSquare aria-hidden="true" />答不上可以要提示，题没听懂可以反问，也能随时让面试官问简单点、难一点。</p>
    <template v-if="on.length">
      <b>这场会按你的习惯来</b>
      <ul><li v-for="item in on.slice(0, 3)" :key="item.id">{{ item.line }}</li></ul>
    </template>
    <p v-if="notice" class="first-try">{{ notice }}</p>
    <HabitCard v-if="ask" :key="ask.id" :item="ask" place="before" :busy="busy" @decide="answer(ask, $event)" />
    <p class="answered" role="status">{{ said }}</p>
    <p v-if="wrong" class="lz-error" role="alert">没记上，不影响开始。{{ wrong }}</p>
    <template v-if="on.length">
      <button class="lz-link" @click="$emit('manage')">{{ on.length > 3 ? '看全部' + on.length + '条' : '看依据，或者关掉' }}</button>
    </template>
  </div>
</template>

<style scoped>
.how-goes { display: grid; gap: 6px; padding: 12px 14px; border-radius: var(--lz-control); background: var(--lz-sky); font-size: 14px; line-height: 1.65; }
.how-goes p { display: flex; gap: 8px; margin: 0; }
.how-goes svg { flex: none; width: 17px; height: 17px; margin-top: 3px; color: var(--lz-accent); }
.how-goes .answered { font-weight: 550; }
.how-goes .answered:empty { margin-top: -6px; }
.how-goes :deep(.habit) { margin-top: 4px; padding: 12px 0 4px; }
.how-goes :deep(.habit dl div) { background: var(--lz-paper); }
.how-goes b { margin-top: 4px; font-weight: 600; }
.how-goes ul { margin: 0; padding-left: 1.2em; }
.lz .how-goes .lz-link { justify-self: start; font-size: 13px; }
</style>
