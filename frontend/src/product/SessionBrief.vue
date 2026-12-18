<script setup lang="ts">
import { computed } from 'vue';
import { groupInterviewTurns } from './reviewTurns';
import { ArrowRight, CheckCircle2, Flag, MessageSquareText, RefreshCcw, Sparkles, Target } from 'lucide-vue-next';
import type { CoachingNotes, ReviewOriginalTurn, StudioReport } from '../api';
const props = defineProps<{
  rows: ReviewOriginalTurn[];
  timeline?: StudioReport['interview_timelines'][number];
  notes?: CoachingNotes;
  loading: boolean;
  online: boolean;
  failure?: string;
}>();
const emit = defineEmits<{ jump: [id: string]; coach: [] }>();
const grouped = computed(() => groupInterviewTurns(props.rows));
const answered = computed(() => grouped.value.answered);
const asked = computed(() => grouped.value.asked);
const pendingCount = computed(() => grouped.value.pending.reduce((n, group) => n + group.items.length, 0));
const stages = computed(
  () =>
    props.timeline?.plan?.stages.map((item) => {
      const turns = item.id === 'questions' ? asked.value : answered.value.filter((t) => t.stage_id === item.id);
      const history = props.timeline?.stage_history?.find((s) => s.id === item.id);
      const execution =
        history?.execution_turn_id || props.rows.find((t) => t.challenge_receipt?.mode === item.id)?.turn_id;
      const first = execution || turns[0]?.turn_id || props.rows.find((t) => t.stage_id === item.id)?.turn_id;
      return {
        id: item.id,
        title: item.title,
        host: item.host,
        count: turns.length,
        first,
        execution,
        seconds: history?.seconds || 0,
      };
    }) || [],
);
const role = computed(() => props.timeline?.plan?.profile);
const duration = computed(() => stages.value.reduce((sum, item) => sum + item.seconds, 0));
const runs = computed(() => props.rows.flatMap((t) => (t.challenge_receipt ? [t] : [])));
const lastExecution = computed(() => runs.value.at(-1));
function pos(id: string) {
  return props.rows.findIndex((t) => t.turn_id === id) + 1;
}
function positions(ids: string[]) {
  return ids.map(pos).filter(Boolean).join('、');
}
function elapsed(n: number) {
  return Math.floor(n / 60) + '分' + String(Math.floor(n % 60)).padStart(2, '0') + '秒';
}
</script>

<template>
  <section class="session-summary">
    <header class="lz-split">
      <div>
        <small>{{ role?.company || '技术求职' }} · {{ role?.role || '项目练习' }}</small>
        <h2>
          <span class="recap-counts">
            <template v-if="answered.length || !asked.length">{{ answered.length }}次作答</template>
            <template v-if="asked.length">{{ answered.length ? ' · ' : '' }}{{ asked.length }}次反问</template>
          </span>
          <span class="recap-meta" v-if="duration || runs.length">
            <span class="recap-divider" aria-hidden="true"> · </span>
            <template v-if="duration">{{ elapsed(duration) }}</template>
            <template v-if="runs.length">{{ duration ? ' · ' : '' }}{{ runs.length }}次实战</template>
          </span>
        </h2>
      </div>
      <span class="purpose" v-if="role?.goal">本场重点 · {{ role.goal }}</span>
    </header>
    <div class="recap-grid" v-if="notes">
      <article>
        <h3><CheckCircle2 />值得保留</h3>
        <p>{{ notes.strength }}</p>
        <button @click="emit('jump', notes.strength_turn)">
          回看第{{ pos(notes.strength_turn) }}问 <ArrowRight />
        </button>
      </article>
      <article>
        <h3><Flag />优先改进</h3>
        <p>{{ notes.priority }}</p>
        <button @click="emit('jump', notes.priority_turn)">
          核对第{{ pos(notes.priority_turn) }}问 <ArrowRight />
        </button>
      </article>
      <article>
        <h3><Target />下一次怎么练</h3>
        <p>{{ notes.next_step }}</p>
        <button @click="emit('jump', notes.priority_turn)">从这里开始重答 <ArrowRight /></button>
      </article>
    </div>
    <div v-else-if="loading" class="recap-working" role="status">
      <RefreshCcw class="spin" />正在结合本场回答和实战记录整理建议，可以先逐题回看。
    </div>
    <div v-else class="recap-start">
      <div v-if="lastExecution">
        <b>回到当时的判断</b>
        <p>{{ lastExecution.challenge_receipt?.question }}</p>
        <button class="lz-link" @click="emit('jump', lastExecution.turn_id)">查看代码与结果 <ArrowRight /></button>
      </div>
      <div v-else-if="answered.length">
        <b>回看你的第一次作答</b>
        <p>{{ answered[0].question }}</p>
        <button class="lz-link" @click="emit('jump', answered[0].turn_id)">核对当时的回答 <ArrowRight /></button>
      </div>
      <div v-else-if="asked.length">
        <b>回看你向面试官提出的问题</b>
        <p>反问单独记录，不参与作答评价。</p>
      </div>
      <button v-if="answered.length && online && timeline?.finished_at" class="lz-secondary" @click="emit('coach')">
        <Sparkles />{{ failure ? '重新生成建议' : '生成复盘建议' }}
      </button>
      <span v-else-if="!online">本地练习仅保留问答与运行记录，不给出模型评价。</span>
    </div>
    <button v-if="notes && lastExecution" class="lz-link" @click="emit('jump', lastExecution.turn_id)">
      查看本场实战与通过用例 <ArrowRight />
    </button>
    <template v-if="notes">
      <p class="lz-note" v-if="!notes.coverage">
        历史建议基于{{ notes.reviewed_turns.length }}条回答。实际运行结果以判题记录为准。
      </p>
      <p class="lz-note" v-else-if="notes.coverage.complete">
        已读完本场{{ notes.coverage.total }}条有效回答。实际运行结果以判题记录为准。
      </p>
      <details class="coverage" v-else>
        <summary>仅阅读部分材料 · 已读{{ notes.coverage.read }}/{{ notes.coverage.total }}条回答，查看范围</summary>
        <p v-if="notes.coverage.partial_turns.length">第{{ positions(notes.coverage.partial_turns) }}问的题面、回答或回执未读全。</p>
        <p v-if="notes.coverage.omitted_turns.length">未读第{{ positions(notes.coverage.omitted_turns) }}问。</p>
        <p>建议只针对已读片段。全部问答仍可在下方回看。</p>
      </details>
    </template>
    <slot />
    <p class="lz-error" v-if="failure">{{ failure }}</p>
    <nav aria-label="按环节回看" class="recap-track">
      <button
        v-for="stage in stages"
        :key="stage.id"
        :disabled="!stage.first"
        @click="stage.first && emit('jump', stage.first)"
      >
        {{ stage.title
        }}<small>{{
          stage.execution
            ? '已提交 · ' + elapsed(stage.seconds)
            : stage.count
              ? stage.count + (stage.id === 'questions' ? '问 · ' : '答 · ') + elapsed(stage.seconds)
              : stage.first
                ? '有对话'
                : '未作答'
        }}</small>
      </button>
    </nav>
    <details v-if="pendingCount" :key="timeline?.session_id" class="ask-list">
      <summary>待向招聘方确认 · {{ pendingCount }}条</summary>
      <p class="lz-note">岗位材料还不能回答这些问题。导出本场时会附上可勾选的清单。</p>
      <div v-for="group in grouped.pending" :key="group.title" class="ask-group">
        <b>{{ group.title }}</b>
        <button v-for="item in group.items" :key="item.turn_id" class="ask-mark" @click="emit('jump', item.turn_id)">
          <MessageSquareText /><span>{{ item.answer }}</span
          ><ArrowRight />
        </button>
      </div>
    </details>
  </section>
</template>
<style scoped>
.session-summary {
  border-radius: 23px;
  padding: 24px;
  background: #ffffffd9;
  border: 1px solid white;
  box-shadow: 0 12px 42px #263d650c;
  min-width: 0;
}
.session-summary header h2 {
  display: block;
  font-size: 20px;
  margin: 4px 0 0;
}
.recap-counts,
.recap-meta {
  display: inline-block;
  white-space: nowrap;
}
.session-summary header small,
.purpose {
  font-size: 14px;
  color: var(--sub);
}
.purpose {
  max-width: 48%;
}
.recap-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 12px;
  margin: 18px 0 10px;
}
.recap-grid article {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  padding: 17px;
  border-radius: 16px;
  background: #edf8f4;
  color: #155845;
}
.recap-grid article:nth-child(2) {
  background: #fff5e8;
  color: #8c4a19;
}
.recap-grid article:nth-child(3) {
  background: #edf3ff;
  color: #284f9e;
}
.recap-grid article p,
.recap-start p {
  color: #293d60;
  font-size: 14px;
  margin: 11px 0 16px;
  line-height: 1.75;
}
.recap-grid button,
.ask-mark {
  display: flex;
  gap: 5px;
  align-items: center;
  margin-top: auto;
  font-size: 13px;
  font-weight: 600;
}
.recap-start,
.recap-working {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  background: #f2f6ff;
  color: #344d7d;
  font-size: 14px;
  margin-top: 14px;
  border-radius: 16px;
  padding: 16px;
}
.recap-start > div {
  flex: 1 1 58%;
}
.recap-working {
  justify-content: flex-start;
}
.recap-track {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(108px, 1fr));
  gap: 6px;
  margin-top: 16px;
}
.recap-track button {
  border: 1px solid #dde5f6;
  border-radius: 12px;
  padding: 8px 4px;
  font-size: 13px;
}
.recap-track small {
  display: block;
  color: var(--sub);
  font-size: 12px;
}
.recap-track button:hover {
  background: var(--sky);
}
.session-summary details {
  font-size: 14px;
  border-top: 1px solid var(--line);
  padding-top: 12px;
  margin-top: 18px;
}
.ask-list summary {
  cursor: pointer;
  font-weight: 600;
  color: var(--lz-cta);
}
.coverage {
  color: var(--lz-warning);
  overflow-wrap: anywhere;
}
.coverage summary {
  cursor: pointer;
  font-weight: 600;
}
.coverage p {
  margin-top: 6px;
}
.ask-group {
  margin-top: 10px;
  border-radius: var(--lz-control);
  background: var(--lz-tint);
  padding: 12px 14px;
}
.ask-mark {
  width: 100%;
  font-weight: 400;
  text-align: left;
  gap: 9px;
  padding: 9px 0;
  color: var(--lz-cta);
  line-height: 1.65;
}
.ask-mark span {
  flex: 1;
  min-width: 0;
  overflow-wrap: anywhere;
}
.ask-mark + .ask-mark {
  border-top: 1px solid var(--lz-line);
}
.ask-mark svg {
  flex-shrink: 0;
  color: var(--lz-blue);
}
.ask-mark:hover {
  color: var(--lz-blue);
}
@media (max-width: 780px) {
  .session-summary {
    padding: 16px;
  }
  .session-summary header > div {
    width: 100%;
  }
  .recap-meta {
    display: block;
    font-weight: 500;
    color: var(--lz-sub);
    font-size: 14px;
    margin-top: 3px;
  }
  .recap-divider {
    display: none;
  }
  .recap-grid {
    grid-template-columns: 1fr;
  }
  .purpose {
    max-width: 100%;
  }
  .recap-track {
    grid-template-columns: repeat(2, 1fr);
  }
  .recap-track button:only-child {
    grid-column: 1 / -1;
  }
}
</style>
