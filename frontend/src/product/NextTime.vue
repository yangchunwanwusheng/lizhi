<script setup lang="ts">
/** 下一场会怎样面你：学到了什么、依据哪句话、问法怎么变、哪些没采用。学习要几分钟，进度和失败都说清楚。 */
import { computed, onBeforeUnmount, ref, watch } from 'vue';
import { Check, LoaderCircle } from 'lucide-vue-next';
import { HttpError } from '../api';
import { answeredText, applyChoice, approaches, askOf, droppedOf, keptOf, notedOf, settledText, STEPS, tryingOf, type Approach, type Learning } from './approach';
import { errText } from './model';
import { removeLater, removing } from './undo';
import HabitCard from './HabitCard.vue';
import Pulse from './Pulse.vue';
import TryoutCard from './TryoutCard.vue';

const props = defineProps<{ mission: string; sid: string; turns: { id: string; label: string; question: string }[] }>();
defineEmits<{ manage: [] }>();
const learning = ref<Learning>(), items = ref<Approach[]>([]);
const problem = ref(''), wrong = ref(''), busy = ref(''), undecided = ref(''), said = ref(''), answered = ref(false);
let run = 0, timer = 0;
onBeforeUnmount(() => { run++; clearTimeout(timer); });
/** quick：刚交了感受，学习可能还没起步，多看几眼。 */
async function look(quick = 0) {
  clearTimeout(timer);
  const mine = ++run, sid = props.sid;
  try {
    const now = await approaches.learning(sid);
    const rows = now.state === 'done' ? await approaches.list(props.mission) : [];
    if (mine !== run) return;
    learning.value = now;
    if (now.state === 'done') items.value = rows;
    problem.value = '';
    if (now.state === 'running' || quick > 0) timer = window.setTimeout(() => void look(now.state === 'running' ? 0 : quick - 1), document.hidden ? 6000 : 2000);
  } catch (e) {
    if (mine !== run) return;
    // 服务还没有这一项，整块不出现。
    if (e instanceof HttpError && e.status === 404) learning.value = undefined;
    else problem.value = errText(e);
  }
}
watch(() => props.sid, () => { learning.value = undefined; items.value = []; problem.value = wrong.value = undecided.value = said.value = ''; answered.value = false; void look(3); }, { immediate: true });
const step = computed(() => Math.max(0, STEPS.findIndex((s) => s.id === learning.value?.step)));
const kept = computed(() => keptOf(items.value, learning.value, props.sid).filter((item) => !removing.has('approach:' + item.id)));
const dropped = computed(() => droppedOf(items.value, learning.value, props.sid));
const trying = computed(() => tryingOf(items.value, learning.value, props.sid).filter((item) => !removing.has('approach:' + item.id)));
/** 拿不准的问他一句。一次只问一条，剩下的开场前再问。 */
const ask = computed(() => (answered.value ? undefined : askOf(items.value, props.sid)));
/** 留不留这场试的那条。先按返回的状态回话，再读一次还能改成什么。 */
async function decide(action: 'keep' | 'drop') {
  const tryout = learning.value?.tryout, sid = props.sid;
  if (!tryout || busy.value) return;
  busy.value = tryout.id;
  undecided.value = '';
  try {
    const row = await approaches.set(tryout.id, action);
    if (sid !== props.sid) return;
    Object.assign(tryout, { state: row.state, can: [] });
    await look();
  } catch (e) {
    if (sid === props.sid) undecided.value = errText(e);
  } finally {
    busy.value = '';
  }
}
const change = (item: Approach, on: boolean) => act(item, on ? 'on' : 'off');
async function act(item: Approach, action: 'on' | 'off' | 'keep' | 'drop') {
  const asked = item === ask.value;
  busy.value = item.id;
  wrong.value = '';
  try {
    applyChoice(items.value, await approaches.set(item.id, action));
    said.value = asked ? answeredText(item.state, 'after') : action === 'keep' || action === 'drop' ? settledText(item.state) : '';
    if (asked) answered.value = true;
  } catch (e) {
    wrong.value = errText(e);
  } finally {
    busy.value = '';
  }
}
function forget(item: Approach) {
  removeLater('approach:' + item.id, '“' + item.line + '”', async (init) => {
    applyChoice(items.value, await approaches.set(item.id, 'forget', init));
    items.value = items.value.filter((row) => row.id !== item.id);
  });
}
</script>

<template>
  <template v-if="learning || problem">
    <TryoutCard v-if="learning?.tryout" :key="'tryout-' + sid" :tryout="learning.tryout" :busy="busy === learning.tryout.id" :wrong="undecided" @decide="decide" />
    <Pulse v-if="learning" :key="sid" :sid="sid" :turns="turns" @sent="look(5)" />
    <section v-if="learning?.state !== 'none' || problem" class="lz-card next-time" aria-labelledby="next-title">
      <h2 id="next-title">下一场会这样面你</h2>
      <p v-if="problem" class="lz-error" role="alert">暂时看不到。{{ problem }} <button class="lz-link" @click="look()">再看一次</button></p>
      <template v-else-if="learning?.state === 'running'">
        <p role="status">面试官正在想怎样问更适合你，要几分钟。先看别的也行，想好了会出现在这里。</p>
        <ol>
          <li v-for="(s, i) in STEPS" :key="s.id" :class="{ done: i < step, now: i === step }" :aria-current="i === step ? 'step' : undefined">
            <Check v-if="i < step" aria-hidden="true" /><LoaderCircle v-else-if="i === step" aria-hidden="true" /><i v-else aria-hidden="true" />{{ s.name }}
          </li>
        </ol>
      </template>
      <p v-else-if="learning?.state === 'failed'" role="status">{{ learning.reason || '这次没想出来，可能是模型暂时没有回应。' }}下一场先按原来的方式面，不影响这份复盘。</p>
      <template v-else>
        <p v-if="!ask && !kept.length && !trying.length && (dropped.length || !learning?.reason)">{{ dropped.length ? '想了几种新问法，都没有比原来的更适合你，下一场照旧。' : '这场没有看出需要改的地方，下一场照旧。' }}</p>
        <p v-if="learning?.reason" :class="{ 'lz-note': ask || kept.length || trying.length || dropped.length }">{{ learning.reason }}</p>
        <HabitCard v-if="ask" :key="'ask-' + ask.id" :item="ask" place="after" :busy="busy === ask.id" @decide="act(ask, $event)" />
        <HabitCard v-for="(item, i) in kept" :key="item.id" :item="item" :open="i < 2" :busy="busy === item.id" @change="change(item, $event)" @forget="forget(item)" />
        <HabitCard v-for="(item, i) in trying" :key="item.id" :item="item" :open="kept.length + i < 2" :busy="busy === item.id" @decide="act(item, $event)" @forget="forget(item)" />
        <p class="said" role="status">{{ said }}</p>
        <p v-if="wrong" class="lz-error" role="alert">没改成。{{ wrong }}</p>
        <details v-if="dropped.length" class="dropped">
          <summary>想过但没采用的{{ dropped.length }}条</summary>
          <ul><li v-for="row in dropped" :key="row.line"><b>{{ row.line }}</b><span v-if="row.why">{{ row.why }}</span></li></ul>
        </details>
        <p v-for="line in notedOf(learning)" :key="line" class="noted">{{ line }}</p>
        <button class="lz-link" @click="$emit('manage')">看看面试官还知道什么</button>
      </template>
    </section>
  </template>
</template>

<style scoped>
.next-time { display: grid; gap: 12px; }
.lz .next-time h2 { margin: 0; }
.next-time > p { margin: 0; }
.next-time ol { display: flex; flex-wrap: wrap; gap: 8px 26px; margin: 0; padding: 0; list-style: none; color: var(--sub); font-size: 14px; }
.next-time ol li { display: flex; align-items: center; gap: 8px; }
.next-time ol :is(svg, i) { flex: none; width: 16px; height: 16px; }
.next-time ol i { border: 1.5px solid var(--lz-line); border-radius: 50%; }
.next-time .done svg { color: var(--lz-success); }
.next-time .now { color: var(--ink); font-weight: 550; }
.next-time .now svg { color: var(--lz-accent); animation: next-turn 1.1s linear infinite; }
@keyframes next-turn { to { transform: rotate(1turn); } }
@media (prefers-reduced-motion: reduce) { .next-time .now svg { animation: none; } }
.next-time > .said { font-weight: 550; }
.next-time > .said:empty { margin-top: -12px; }
.next-time > .noted { overflow-wrap: anywhere; font-size: 14px; }
.dropped { padding-top: 14px; border-top: 1px solid var(--lz-line); font-size: 14px; }
.dropped summary { cursor: pointer; color: var(--sub); }
.dropped ul { display: grid; gap: 10px; margin: 10px 0 0; padding: 0; list-style: none; }
.dropped b { display: block; font-weight: 550; }
.dropped span { color: var(--sub); }
.lz .next-time > .lz-link { justify-self: start; }
</style>
