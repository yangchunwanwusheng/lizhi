<script setup lang="ts">
/** 学到的面法放在一处管：开、关、删。还没学到时说清什么时候会有。 */
import { computed, ref, watch } from 'vue';
import { HttpError } from '../api';
import { answeredText, applyChoice, approaches, settledText, type Approach } from './approach';
import { errText } from './model';
import { removeLater, removing } from './undo';
import HabitCard from './HabitCard.vue';

const props = defineProps<{ mission: string }>();
const items = ref<Approach[]>();
const problem = ref(''), busy = ref(''), said = ref('');
/** 服务还没有这一项时整块不出现。 */
const absent = ref(false);
let turn = 0;
async function load() {
  const mine = ++turn;
  problem.value = '';
  try {
    const rows = await approaches.list(props.mission);
    if (mine === turn) items.value = rows;
  } catch (e) {
    if (mine !== turn) return;
    if (e instanceof HttpError && e.status === 404) absent.value = true;
    else problem.value = errText(e);
  }
}
watch(() => props.mission, () => void load(), { immediate: true });
const shown = computed(() => items.value?.filter((item) => item.state !== 'rejected' && !removing.has('approach:' + item.id)) || []);
const change = (item: Approach, on: boolean) => act(item, on ? 'on' : 'off');
async function act(item: Approach, action: 'on' | 'off' | 'keep' | 'drop') {
  busy.value = item.id;
  problem.value = said.value = '';
  const asked = !!item.tryout?.question;
  try {
    applyChoice(items.value || [], await approaches.set(item.id, action));
    if (action === 'keep' || action === 'drop') said.value = asked ? answeredText(item.state, 'book') : settledText(item.state);
  } catch (e) {
    problem.value = errText(e);
  } finally {
    busy.value = '';
  }
}
function forget(item: Approach) {
  removeLater('approach:' + item.id, '“' + item.line + '”', async (init) => {
    applyChoice(items.value || [], await approaches.set(item.id, 'forget', init));
    items.value = items.value?.filter((row) => row.id !== item.id);
  });
}
</script>

<template>
  <section v-if="!absent" class="lz-card" aria-labelledby="habits-title">
    <h2 id="habits-title">怎么面你</h2>
    <p class="lz-note">每面完一场，面试官会想想怎样问更适合你。从下一场开始用，拿不准的先问你，你随时能关。</p>
    <p class="habits-said" role="status">{{ said }}</p>
    <p v-if="problem" class="lz-error" role="alert">{{ problem }} <button class="lz-link" @click="load">再试一次</button></p>
    <p v-else-if="items && !shown.length" class="lz-note">还没有。面完一场，这里会写清学到了什么、依据你的哪句话。</p>
    <HabitCard v-for="item in shown" :key="item.id" :item="item" :busy="busy === item.id" @change="change(item, $event)" @decide="act(item, $event)" @forget="forget(item)" />
  </section>
</template>

<style scoped>
.lz h2 { margin: 0 0 6px; }
.habits-said { margin: 0; font-weight: 550; }
.habits-said:not(:empty) { margin-bottom: 12px; }
.lz h2 + .lz-note { margin: 0 0 14px; }
</style>
