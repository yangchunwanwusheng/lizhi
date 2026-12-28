<script setup lang="ts">
/** 逐题回看左边的列表：搜索和环节可以叠着筛，别处跳过来的那一问一定露得出来。 */
import { computed, ref, watch } from 'vue';
import type { ReviewTurn } from '../api';
import type { PlaybackTurn, StageGroup } from './reviewTurns';
import { titleOf } from './sameQuestion';

const props = defineProps<{
  rows: (PlaybackTurn & { review?: ReviewTurn })[];
  stages: StageGroup[];
  labels: Record<string, string>;
  marks: Record<string, { text: string; tone: string }>;
  /** 给过提示以后答出来的那几次。 */
  aided: string[];
  current: string;
  busy: boolean;
}>();
const emit = defineEmits<{ pick: [turn: string]; follow: [turn: string] }>();
const search = ref(''), stage = ref('');
const list = ref<HTMLElement>();
const found = computed(() => {
  const words = search.value.toLowerCase().trim().split(/\s+/);
  return props.rows.filter((t) => {
    const all = [titleOf(t), t.question, t.answer, t.stage_title, t.host, ...(t.review?.answers || []).map((a) => a.answer)].join(' ').toLowerCase();
    return words.every((w) => all.includes(w));
  });
});
const pills = computed(() => props.stages.filter((s) => s.turns.length)
  .map((s) => ({ ...s, count: found.value.filter((t) => s.turns.includes(t.turn_id)).length })));
const shown = computed(() => {
  const turns = props.stages.find((s) => s.id === stage.value)?.turns;
  return turns ? found.value.filter((t) => turns.includes(t.turn_id)) : found.value;
});
function clear() {
  search.value = stage.value = '';
}
/** 筛到哪个环节，右边就跟着看那个环节。实战环节先看交过代码的那一问。 */
function narrow(id: string) {
  stage.value = id;
  if (shown.value.some((t) => t.turn_id === props.current)) return;
  const submitted = props.stages.find((s) => s.id === id)?.submitted;
  const next = shown.value.find((t) => t.turn_id === submitted) || shown.value[0];
  if (next) emit('follow', next.turn_id);
}
defineExpose({
  /** 从别处跳到某一问时，筛选条件挡着它就清掉。 */
  reveal(id: string) {
    if (!shown.value.some((t) => t.turn_id === id)) clear();
  },
});
// 选中的一问始终露在列表里，换了筛选、转了屏幕、改了高度也一样。
function revealSelection() {
  const box = list.value;
  const button = box?.querySelector<HTMLElement>('button[aria-pressed=true]');
  if (!box || !button) return;
  const view = box.getBoundingClientRect(), rect = button.getBoundingClientRect();
  if (rect.top < view.top || rect.bottom > view.bottom)
    box.scrollTop += (rect.top + rect.bottom - view.top - view.bottom) / 2;
}
watch([() => props.current, shown], revealSelection, { flush: 'post' });
watch(list, (box, _, onCleanup) => {
  if (!box) return;
  const observer = new ResizeObserver(revealSelection);
  observer.observe(box);
  onCleanup(() => observer.disconnect());
}, { flush: 'post' });
</script>

<template>
  <nav class="lz-card turn-list" aria-label="逐题回看">
    <div class="finder">
      <input type="search" v-model="search" aria-label="搜索问题和回答" placeholder="搜索问题和回答" />
      <div v-if="pills.length > 1" class="stages" role="group" aria-label="按环节筛选">
        <button :aria-pressed="!stage" @click="stage = ''">全部<small>{{ found.length }}</small></button>
        <button v-for="s in pills" :key="s.id" :aria-pressed="stage === s.id" :disabled="!s.count && stage !== s.id" @click="narrow(s.id)">
          {{ s.title }}<small>{{ s.count }}</small>
        </button>
      </div>
    </div>
    <p v-if="!shown.length" class="lz-note none" role="status">没有匹配的对话。<button class="lz-link" @click="clear">看全部{{ rows.length }}条</button></p>
    <div ref="list" class="lz-questions">
      <button v-for="t in shown" :key="t.turn_id" :aria-pressed="t.turn_id === current" :disabled="busy" @click="emit('pick', t.turn_id)">
        <small>
          <span>{{ labels[t.turn_id] }} · {{ t.stage_title || '项目追问' }}{{ t.runs.length ? ' · 有实战' : '' }}{{ t.correction_of ? ' · 更正' : '' }}{{ aided.includes(t.turn_id) ? ' · 提示后答出' : '' }}{{ t.withdrawn ? ' · 已撤回' : t.muted ? ' · 已停用' : '' }}</span>
          <b v-if="marks[t.turn_id]" :data-tone="marks[t.turn_id].tone">{{ marks[t.turn_id].text }}</b>
        </small>
        <span class="ask">{{ t.stage_id !== 'questions' ? titleOf(t) : t.withdrawn ? '这一问你撤回了' : t.answer.replaceAll('`', '') }}</span>
      </button>
    </div>
  </nav>
</template>

<style scoped>
/* 头部固定，只滚下面的列表。滚动条因此不经过圆角，也不会有字从搜索框背后透出来。 */
.lz .turn-list { position: sticky; top: 15px; display: flex; flex-direction: column; max-height: calc(100dvh - 30px); padding: 0; overflow: hidden; }
.finder { flex: none; padding: 14px 14px 12px; border-bottom: 1px solid var(--line); }
.lz .finder input { padding: 8px 12px; font-size: 14px; }
.stages { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 10px; }
.lz .stages button { display: flex; align-items: center; gap: 5px; min-height: 30px; padding: 0 10px; border: 1px solid var(--line); border-radius: 15px; background: var(--lz-paper); color: var(--sub); font-size: 13px; white-space: nowrap; }
.lz .stages button:hover:not(:disabled) { color: var(--ink); border-color: var(--lz-choice-border); }
.lz .stages button[aria-pressed='true'] { border-color: var(--lz-choice-border); background: var(--lz-sky); color: var(--lz-accent); font-weight: 600; }
.stages small { font-size: 12px; font-variant-numeric: tabular-nums; }
.lz-questions { flex: 1; min-height: 0; padding: 8px 10px 12px; overflow-y: auto; }
.lz-questions::-webkit-scrollbar-track { margin-block: 4px 17px; }
.none { padding: 14px 16px 4px; }
.lz .none .lz-link { display: inline; }
.lz-questions button { display: block; width: 100%; margin: 3px 0; padding: 10px 12px; border: 1px solid transparent; border-radius: 11px; font-size: 14px; text-align: left; }
.lz-questions button:hover { background: var(--lz-tint); }
.lz-questions [aria-pressed='true'] { border-color: var(--lz-choice-border); background: var(--lz-sky); color: var(--lz-accent); }
.lz-questions small { display: flex; justify-content: space-between; gap: 8px; color: var(--sub); font-size: 13px; }
.lz-questions small span { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.lz .lz-questions b { flex: none; font-weight: 500; }
.lz-questions b[data-tone='good'] { color: var(--lz-success); }
.lz-questions b[data-tone='fix'] { color: var(--lz-warning); }
.lz-questions b[data-tone='miss'] { color: var(--lz-error); }
.ask { display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; line-clamp: 2; overflow: hidden; overflow-wrap: anywhere; }
@media (max-width: 800px) {
  .lz .turn-list { position: static; max-height: none; }
  .lz-questions { max-height: 292px; }
  /* 窄屏上环节排成一行左右滑，给列表留出地方。 */
  .stages { flex-wrap: nowrap; margin-inline: -14px; padding-inline: 14px; overflow-x: auto; scrollbar-width: none; }
  .stages button { flex: none; }
}
</style>
