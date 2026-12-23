<script setup lang="ts">
/** 这场是怎么过的：各环节用时、要向招聘方确认的事、原函数核对。只陈述记录，不评价。 */
import { computed } from 'vue';
import { ArrowRight } from 'lucide-vue-next';
import type { StudioReport } from '../api';
import { groupInterviewTurns, type PlaybackTurn, type StageGroup } from './reviewTurns';

const props = defineProps<{
  rows: PlaybackTurn[];
  stages: StageGroup[];
  labels: Record<string, string>;
  timeline?: StudioReport['interview_timelines'][number];
  /** 计划里约好可能故意说错一次，这场没有说。也要告诉本人，免得他回头去猜。 */
  noSlip?: boolean;
}>();
const emit = defineEmits<{ jump: [turn: string, retry?: boolean] }>();
const grouped = computed(() => groupInterviewTurns(props.rows));
const pending = computed(() => grouped.value.pending.reduce((n, group) => n + group.items.length, 0));
const runs = computed(() => props.rows.flatMap((t) => t.runs.map(() => t.turn_id)));
const spent = computed(() => props.stages.reduce((sum, s) => sum + s.seconds, 0));
const longest = computed(() => Math.max(...props.stages.map((s) => s.seconds), 1));
const elapsed = (n: number) => (n >= 60 ? Math.floor(n / 60) + '分' : '') + Math.round(n % 60) + '秒';
const stages = computed(() => props.stages.map((s) => {
  const said = (s.id === 'questions' ? grouped.value.asked : grouped.value.answered).filter((t) => s.turns.includes(t.turn_id)).length;
  return { ...s, note: s.submitted ? '已提交代码' : said ? said + (s.id === 'questions' ? '次反问' : '次作答') : s.turns.length ? '有对话' : '没走到' };
}));
const facts = computed(() => [
  grouped.value.answered.length + '次作答',
  grouped.value.asked.length && grouped.value.asked.length + '次反问',
  runs.value.length && runs.value.length + '次实战',
  spent.value && '用时' + elapsed(spent.value),
  props.noSlip && '面试官没有故意说错',
].filter(Boolean).join(' · '));
// 对同一段原函数预测过几次时，先看和实测对不上的那次。
const checked = computed(() => {
  const all = grouped.value.answered.filter((t) => t.source_check);
  return all.find((t) => t.source_check?.execution === 'completed' && t.source_check.matches_prediction === false) || all[0];
});
const check = computed(() => checked.value?.source_check);
const difference = computed(() => check.value?.execution === 'completed' ? check.value.tests.find((t) => !t.passed &&
  typeof t.expected_preview === 'string' && typeof t.actual_preview === 'string') : undefined);
</script>

<template>
  <div class="records">
    <section class="lz-card passage" aria-labelledby="passage-title">
      <h2 id="passage-title">这场的过程</h2>
      <p class="lz-note recap-meta">{{ facts }}</p>
      <ul v-if="stages.length" :class="{ timed: spent }">
        <li v-for="s in stages" :key="s.id" :class="{ missed: !s.turns.length }">
          <b>{{ s.title }}</b>
          <template v-if="spent">
            <span class="track" aria-hidden="true"><i v-if="s.seconds" :style="{ width: Math.max(1.5, s.seconds / longest * 100) + '%' }" /></span>
            <span class="time">{{ s.seconds ? elapsed(s.seconds) : '' }}</span>
          </template>
          <small>{{ s.note }}</small>
        </li>
      </ul>
      <button v-if="runs.length" class="lz-link" @click="emit('jump', runs.at(-1)!)">查看代码与结果<ArrowRight /></button>
    </section>
    <section v-if="pending" class="lz-card ask-list" aria-labelledby="ask-title">
      <h2 id="ask-title">待向招聘方确认<small>{{ pending }}条</small></h2>
      <p class="lz-note">岗位材料还答不了这些。导出笔记时会附上可勾选的清单。</p>
      <div v-for="group in grouped.pending" :key="group.title" class="ask-group">
        <h3>{{ group.title }}</h3>
        <button v-for="item in group.items" :key="item.turn_id" class="ask-mark" @click="emit('jump', item.turn_id)">
          <span>{{ item.answer }}</span><ArrowRight />
        </button>
      </div>
    </section>
    <details v-if="checked && check" :key="checked.turn_id" class="lz-card source-comparison">
      <summary>原函数核对 · {{ labels[checked.turn_id] }}</summary>
      <p>你的预测：{{ check.prediction === 'pass' ? '全部通过' : '存在失败样例' }}</p>
      <template v-if="check.execution === 'completed'">
        <p v-if="check.passed_count !== null">
          本场版本：{{ check.passed_count }}/{{ check.total_count }}项通过<template v-if="check.matches_prediction !== null"> · {{ check.matches_prediction ? '与预测一致' : '与预测不同' }}</template>
        </p>
        <p v-if="difference">{{ difference.name }} · 预期 {{ difference.expected_preview }}，实际 {{ difference.actual_preview }}</p>
        <p v-else-if="check.passed_count != null && check.passed_count < check.total_count">只有汇总结果。可以自选一对边界输入，先预测，再逐步核对。</p>
        <p class="lz-note">仅覆盖本场原函数版本 {{ check.source_hash.slice(0, 8) }} 和这组样例。</p>
      </template>
      <p v-else>本次核对未完成，无法比较预测与实测。</p>
      <div class="lz-row">
        <button class="lz-link" @click="emit('jump', checked.turn_id)">回看原话<ArrowRight /></button>
        <button class="lz-link" @click="emit('jump', checked.turn_id, true)">重答这题<ArrowRight /></button>
      </div>
    </details>
  </div>
</template>

<style scoped>
.records { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 420px), 1fr)); gap: 14px; }
.source-comparison { grid-column: 1 / -1; }
.lz .records h2 { margin: 0; font-size: 18px; }
.records h2 small { color: var(--sub); font-size: 13px; font-weight: 400; }
.records .lz-note { margin-top: 4px; }
ul { display: grid; gap: 2px; margin: 14px 0 0; padding: 0; list-style: none; }
li { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 4px 14px; align-items: center; min-height: 34px; font-size: 14px; }
.timed li { grid-template-columns: 108px minmax(40px, 1fr) 76px 78px; }
li b { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.track { height: 6px; }
.track i { display: block; height: 100%; border-radius: 0 4px 4px 0; background: var(--lz-choice-border); }
.time { color: var(--lz-ink-2); font-variant-numeric: tabular-nums; text-align: right; }
li small { color: var(--sub); font-size: 13px; }
.missed b, .missed small { color: var(--sub); font-weight: 400; }
.passage > .lz-link { min-height: 40px; margin-top: 8px; }
.ask-group { margin-top: 12px; }
.lz .ask-group h3 { margin: 0; color: var(--sub); font-size: 13px; }
.lz .ask-mark { display: flex; align-items: center; gap: 9px; width: 100%; min-height: 40px; padding: 8px 0; border-bottom: 1px solid var(--line); font-size: 14px; line-height: 1.65; text-align: left; }
.lz .ask-mark:last-child { border-bottom: 0; }
.ask-mark span { display: -webkit-box; flex: 1; min-width: 0; -webkit-box-orient: vertical; -webkit-line-clamp: 3; line-clamp: 3; overflow: hidden; overflow-wrap: anywhere; }
.ask-mark svg { flex: none; color: var(--lz-accent); }
.ask-mark:hover { color: var(--lz-accent); }
.source-comparison { font-size: 14px; line-height: 1.7; overflow-wrap: anywhere; }
.source-comparison p { margin: 6px 0; }
.source-comparison .lz-row { gap: 4px 20px; }
.source-comparison .lz-link { min-height: 40px; }
@media (max-width: 520px) {
  .timed li { grid-template-columns: minmax(0, 1fr) auto auto; padding-block: 5px; }
  .timed .track { grid-column: 1 / -1; order: 1; }
  .timed .missed .track { display: none; }
}
</style>
