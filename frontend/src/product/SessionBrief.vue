<script setup lang="ts">
import { computed } from 'vue';
import { groupInterviewTurns, type PlaybackTurn } from './reviewTurns';
import { ArrowRight, CheckCircle2, Flag, MessageSquareText, RefreshCcw, Sparkles, Target } from 'lucide-vue-next';
import type { CoachingNotes, StudioReport } from '../api';
const props = defineProps<{
  rows: PlaybackTurn[];
  current?: string;
  timeline?: StudioReport['interview_timelines'][number];
  notes?: CoachingNotes;
  retryFirst?: boolean;
  showAdvice?: boolean;
  loading: boolean;
  blocked?: boolean;
  online: boolean;
  failure?: string;
}>();
const emit = defineEmits<{ jump: [id: string, retry?: boolean]; coach: []; toggleAdvice: [] }>();
const coachingTitle = {
  advance: '核对后文能说明什么',
  amend: '对照后文，核对原来的判断',
  distinguish: '把两次说法放在一起看',
  clarify: '这里还需要说具体',
  boundary: '把分工或条件说清楚',
  retain: '这次可以保留的说法',
  correct: '按最后确认的说法重讲',
};
const insight = computed(() => props.notes?.insight);
const reveal = computed(() => !props.retryFirst || !!props.showAdvice);
const primary = computed(() => props.rows.find(t => t.turn_id === props.notes?.priority_turn));
const reviewHeading = computed(() => {
  const item = insight.value;
  if (!item) return '';
  if (item.source_receipt_bound) return '用本场实测核对预测';
  if (item.kind === 'correct' && primary.value?.stage_id === 'project' && primary.value.probe_id) {
    return '让回答对准源码题的条件';
  }
  return coachingTitle[item.kind];
});
const supporting = computed(() => props.rows.find(t => t.turn_id === insight.value?.support_turn));
const grouped = computed(() => groupInterviewTurns(props.rows));
const answered = computed(() => grouped.value.answered);
const asked = computed(() => grouped.value.asked);
const sourceTurn = computed(() => {
  const candidates = answered.value.filter((turn) => turn.source_check);
  return candidates.find((turn) => turn.source_check?.execution === 'completed' &&
    turn.source_check.matches_prediction === false) || candidates[0];
});
const sourceCheck = computed(() => sourceTurn.value?.source_check);
const sourceCountInPriority = computed(() => props.notes?.insight?.source_receipt_bound === true &&
  props.notes.priority_turn === sourceTurn.value?.turn_id);
const firstDifference = computed(() => {
  if (sourceCheck.value?.execution !== 'completed') return;
  return sourceCheck.value.tests.find((test) => !test.passed &&
    typeof test.expected_preview === 'string' && typeof test.actual_preview === 'string');
});
const pendingCount = computed(() => grouped.value.pending.reduce((n, group) => n + group.items.length, 0));
const runs = computed(() => props.rows.flatMap(t => t.runs.map(run => ({...run, turnId: t.turn_id}))));
const lastExecution = computed(() => runs.value.at(-1));
const stages = computed(
  () =>
    props.timeline?.plan?.stages.map((item) => {
      const turns = item.id === 'questions' ? asked.value : answered.value.filter((t) => t.stage_id === item.id);
      const history = props.timeline?.stage_history?.find((s) => s.id === item.id);
      const execution = runs.value.filter(run => history?.execution_turn_id
        ? run.originId === history.execution_turn_id && (!run.receipt.mode || run.receipt.mode === item.id)
        : run.receipt.mode === item.id).at(-1)?.turnId;
      const first = execution || turns[0]?.turn_id || props.rows.find((t) => t.stage_id === item.id)?.turn_id;
      return {
        id: item.id,
        title: item.title,
        host: item.host,
        count: turns.length,
        selected: !!props.current && (props.current === execution || props.rows.some((t) =>
          t.turn_id === props.current && t.stage_id === item.id && !t.runs.length,
        )),
        first,
        execution,
        seconds: history?.seconds || 0,
      };
    }) || [],
);
const visited = computed(() => stages.value.filter((s) => s.first));
const untouched = computed(() => stages.value.filter((s) => !s.first).map((s) => s.title));
const role = computed(() => props.timeline?.plan?.profile);
const duration = computed(() => stages.value.reduce((sum, item) => sum + item.seconds, 0));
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
        <h2>
          <span>{{ role?.company || '模拟面试' }} · {{ role?.role || '项目练习' }}</span>
          <span class="session-meta">
            <span class="recap-counts">
              <template v-if="answered.length || !asked.length">{{ answered.length }}次作答</template>
              <template v-if="asked.length">{{ answered.length ? ' · ' : '' }}{{ asked.length }}次反问</template>
            </span>
            <span class="recap-meta" v-if="duration || runs.length">
              <span class="recap-divider" aria-hidden="true"> · </span>
              <template v-if="duration">{{ elapsed(duration) }}</template>
              <template v-if="runs.length">{{ duration ? ' · ' : '' }}{{ runs.length }}次实战</template>
            </span>
          </span>
        </h2>
      </div>
      <span class="purpose" v-if="role?.goal">本场重点 · {{ role.goal }}</span>
    </header>
    <div class="recap-grid deep-brief" v-if="notes && insight && primary">
      <section class="coach-reading">
        <h3><Flag />{{ reviewHeading }}</h3>
        <p class="anchor-question">{{ primary.question.replaceAll('`', '') }}</p>
        <p v-if="!reveal">先按自己的理解重答，再查看教练建议。</p>
        <p v-else>{{ notes.priority }}</p>
        <div class="brief-actions">
          <button class="retry-now" @click="emit('jump', notes.priority_turn, true)">从这里开始重答 <ArrowRight /></button>
          <button v-if="retryFirst" class="show-advice" :aria-expanded="!!showAdvice" aria-controls="practice-advice"
            @click="emit('toggleAdvice')">{{ showAdvice ? '收起重答建议' : '查看重答建议' }}</button>
        </div>
        <div id="practice-advice" v-show="reveal">
          <p v-if="insight.effect" class="listener">{{ insight.effect }}</p>
          <p class="practice-line"><Target aria-hidden="true" />{{ notes.next_step }}</p>
        </div>
      </section>
      <section class="turn-pair">
        <h3><MessageSquareText />{{ insight.support_turn ? '对照两次回答' : '回看你的原话' }}</h3>
        <button class="anchor-source" @click="emit('jump', notes.priority_turn)">
          <span>第{{ pos(notes.priority_turn) }}问 · 当时的回答 <ArrowRight /></span>
          <q>{{ insight.focus_quote }}</q>
        </button>
        <button v-if="insight.support_turn && insight.support_quote && reveal" class="anchor-source later"
          @click="emit('jump', insight.support_turn)">
          <span>第{{ pos(insight.support_turn) }}问 · {{ insight.kind === 'amend' ? '后来的说法' : '可对照的后文' }} <ArrowRight /></span>
          <strong v-if="supporting">{{ supporting.question.replaceAll('`', '') }}</strong>
          <q>{{ insight.support_quote }}</q>
        </button>
        <button v-else-if="insight.support_turn" class="anchor-source later" @click="emit('jump', insight.support_turn)">
          <span>先自己重答，或回看第{{ pos(insight.support_turn) }}问 <ArrowRight /></span>
        </button>
        <small v-if="insight.kind === 'amend'">如果后面只是表示不确定，就保留这个限制。</small>
        <small v-else-if="insight.kind === 'distinguish'">先核对两句各自指的是什么。它们可能同时成立。</small>
        <small v-else-if="insight.support_turn">请核对两段是否说的是同一件事，再决定要不要放在一起讲。</small>
      </section>
      <section v-if="notes.strength && notes.strength_turn" class="kept-line">
        <h3><CheckCircle2 />值得保留</h3>
        <div v-if="notes.strength_quote" class="kept-source">
          <template v-if="reveal">
            <q v-if="notes.strength_quote.length <= 180">{{ notes.strength_quote }}</q>
            <details v-else><summary>展开这段原话</summary><q>{{ notes.strength_quote }}</q></details>
            <p v-if="notes.strength !== notes.strength_quote"><span>教练解读</span>{{ notes.strength }}</p>
          </template>
          <p v-else>先按自己的理解重答，再展开建议核对原话。</p>
        </div>
        <p v-else-if="reveal">{{ notes.strength }}</p>
        <p v-else>先按自己的理解重答，再查看教练建议。</p>
        <button @click="emit('jump', notes.strength_turn)">回看第{{ pos(notes.strength_turn) }}问 <ArrowRight /></button>
      </section>
    </div>
    <div class="recap-grid" v-else-if="notes">
      <button v-if="retryFirst" class="show-advice" :aria-expanded="!!showAdvice" @click="emit('toggleAdvice')">
        {{ showAdvice ? '收起重答建议' : '查看重答建议' }}
      </button>
      <article v-if="notes.strength && notes.strength_turn">
        <h3><CheckCircle2 />值得保留</h3>
        <template v-if="reveal">
          <template v-if="notes.strength_quote">
            <q v-if="notes.strength_quote.length <= 180">{{ notes.strength_quote }}</q>
            <details v-else><summary>展开这段原话</summary><q>{{ notes.strength_quote }}</q></details>
            <p v-if="notes.strength !== notes.strength_quote">教练解读 · {{ notes.strength }}</p>
          </template>
          <p v-else>{{ notes.strength }}</p>
        </template>
        <p v-else>先按自己的理解重答，再查看教练建议。</p>
        <button @click="emit('jump', notes.strength_turn)">
          回看第{{ pos(notes.strength_turn) }}问 <ArrowRight />
        </button>
      </article>
      <article>
        <h3><Flag />优先改进</h3>
        <p v-if="reveal">{{ notes.priority }}</p>
        <p v-else>先按自己的理解重答，再查看教练建议。</p>
        <button @click="emit('jump', notes.priority_turn)">
          核对第{{ pos(notes.priority_turn) }}问 <ArrowRight />
        </button>
      </article>
      <article>
        <h3><Target />下一次怎么练</h3>
        <p v-if="reveal">{{ notes.next_step }}</p>
        <button @click="emit('jump', notes.priority_turn, true)">从这里开始重答 <ArrowRight /></button>
      </article>
    </div>
    <div v-else-if="loading" class="recap-working" role="status">
      <RefreshCcw class="spin" />正在结合本场回答和实战记录整理建议，可以先逐题回看。
    </div>
    <div v-else class="recap-start">
      <div v-if="lastExecution">
        <b>回到当时的判断</b>
        <p>{{ lastExecution.receipt.question }}</p>
        <button class="lz-link" @click="emit('jump', lastExecution.turnId)">查看代码与结果 <ArrowRight /></button>
      </div>
      <div v-else-if="answered.length">
        <b>从第一段回答开始</b>
        <p>{{ answered[0].question.replaceAll('`', '') }}</p>
        <div class="lz-row">
          <button class="lz-link" @click="emit('jump', answered[0].turn_id)">核对当时的回答 <ArrowRight /></button>
          <button class="lz-link" @click="emit('jump', answered[0].turn_id, true)">重答这道题 <RefreshCcw /></button>
        </div>
      </div>
      <div v-else-if="asked.length">
        <b>回看你向面试官提出的问题</b>
        <p>反问单独记录，不参与作答评价。</p>
      </div>
      <button v-if="answered.length && online && timeline?.finished_at" class="lz-secondary" :disabled="blocked" @click="emit('coach')">
        <Sparkles />{{ failure ? '重新生成建议' : '生成复盘建议' }}
      </button>
      <span v-else-if="!online">本地练习可回看原话和运行记录，未生成模型评价。</span>
    </div>
    <details v-if="sourceTurn && sourceCheck" :key="`${timeline?.session_id || ''}:${sourceTurn.turn_id}`" class="source-comparison">
      <summary>原函数核对 · 第{{ pos(sourceTurn.turn_id) }}问</summary>
      <div class="source-comparison-body">
        <p v-if="!sourceCountInPriority">你的预测：{{ sourceCheck.prediction === 'pass' ? '全部通过' : '存在失败样例' }}</p>
        <template v-if="sourceCheck.execution === 'completed'">
          <p v-if="!sourceCountInPriority && sourceCheck.passed_count !== null">本场版本：{{ sourceCheck.passed_count }}/{{ sourceCheck.total_count }}项通过<span v-if="sourceCheck.matches_prediction !== null"> · {{ sourceCheck.matches_prediction ? '与预测一致' : '与预测不同' }}</span></p>
          <p v-if="firstDifference">{{ firstDifference.name }} · 预期 {{ firstDifference.expected_preview }}，实际 {{ firstDifference.actual_preview }}</p>
          <p v-else-if="sourceCheck.passed_count != null && sourceCheck.passed_count < sourceCheck.total_count">
            只有汇总结果。可以自选一对边界输入，先预测，再逐步核对。
          </p>
          <p class="source-limit">仅覆盖本场原函数版本 {{ sourceCheck.source_hash.slice(0, 8) }} 和这组样例。</p>
        </template>
        <p v-else>本次核对未完成，无法比较预测与实测。</p>
        <div class="source-actions">
          <button @click="emit('jump', sourceTurn.turn_id)">回看原话 <ArrowRight /></button>
          <button @click="emit('jump', sourceTurn.turn_id, true)">重答这题 <ArrowRight /></button>
        </div>
      </div>
    </details>
    <button v-if="notes && lastExecution" class="lz-link" @click="emit('jump', lastExecution.turnId)">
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
    <p class="lz-error" role="alert" v-if="failure">{{ failure }}</p>
    <nav v-if="visited.length" aria-label="按环节回看" class="recap-track">
      <button
        v-for="stage in visited"
        :key="stage.id"
        :aria-current="stage.selected ? 'step' : undefined"
        @click="stage.first && emit('jump', stage.first)"
      >
        {{ stage.title }}
        <small>
          {{ stage.execution ? '已提交' : stage.count ? stage.count + (stage.id === 'questions' ? '次反问' : '次作答') : '有对话' }}
          <template v-if="stage.seconds"> · {{ elapsed(stage.seconds) }}</template>
        </small>
      </button>
    </nav>
    <p v-if="untouched.length" class="untouched">未作答 · {{ untouched.join('、') }}</p>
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
  background: var(--lz-surface);
  backdrop-filter: blur(22px) saturate(125%);
  border: var(--lz-glass-edge);
  box-shadow: var(--lz-elevation);
  min-width: 0;
}
.session-summary header h2 {
  display: block;
  font-size: 20px;
  margin: 4px 0 0;
}
.session-meta {
  display: block;
  font-weight: 450;
  letter-spacing: 0;
  margin-top: 5px;
  font-size: 14px;
  color: var(--lz-sub);
  font-variant-numeric: tabular-nums;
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
  background: var(--sky);
  color: var(--lz-accent);
}
.recap-grid article p,
.recap-start p {
  color: var(--ink);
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
  background: linear-gradient(120deg, var(--lz-sky), var(--lz-tint));
  color: var(--ink);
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
  grid-template-columns: repeat(auto-fit, minmax(min(108px, 100%), 1fr));
  gap: 6px;
  margin-top: 16px;
}
.recap-track button {
  border: 1px solid var(--line);
  border-radius: 12px;
  padding: 8px 4px;
  font-size: 13px;
}
.recap-track small {
  display: block;
  color: var(--sub);
  font-size: 12px;
}
.recap-track button:only-child {
  display: flex;
  gap: 8px;
  align-items: baseline;
  justify-content: center;
  justify-self: start;
  padding-inline: 16px;
  min-height: 38px;
}
.recap-track button:hover {
  background: var(--sky);
}
.recap-track button[aria-current] {
  color: var(--lz-blue);
  background: var(--lz-sky);
  border-color: var(--lz-choice-border);
}
.untouched {
  font-size: 13px;
  margin-top: 10px;
  color: var(--lz-sub);
}
.recap-start .lz-row {
  gap: 4px 20px;
}
.recap-start button,
.recap-grid button,
.session-summary summary {
  min-height: 36px;
}
.recap-start p {
  margin: 6px 0 2px;
}
.recap-start > span {
  color: var(--lz-sub);
  font-size: 13px;
}
.session-summary summary:focus-visible {
  outline: 3px solid var(--lz-focus);
  outline-offset: 2px;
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
.source-comparison summary { color:var(--lz-cta); font-weight:600; cursor:pointer; }
.source-comparison-body { color:var(--lz-ink); line-height:1.7; overflow-wrap:anywhere; }
.source-comparison-body p { margin:6px 0; }
.source-comparison-body .source-limit { color:var(--lz-sub); font-size:13px; }
.source-actions { display:flex; flex-wrap:wrap; gap:4px 20px; }
.source-actions button { min-height:40px; display:flex; align-items:center; gap:5px; color:var(--lz-blue); font-weight:600; }
.source-actions button:focus-visible { outline:3px solid var(--lz-focus); outline-offset:2px; }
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
  .session-summary header h2 { font-size: 18px; }
  .session-meta { font-size: 13px; }
  .recap-meta { white-space: normal; }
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
/* 阅读顺序与键盘顺序一致，短屏先给出原题、判断和重答入口。 */
.recap-grid.deep-brief { grid-template-columns:minmax(0,1.05fr) minmax(0,1fr); gap:16px; }
.deep-brief section { min-width:0; padding:18px; border-radius:16px; font-size:14px; line-height:1.75; overflow-wrap:anywhere; }
.deep-brief h3 { font-size:15px; display:flex; gap:7px; align-items:center; color:var(--lz-cta); margin:0; }
.turn-pair { background:var(--lz-tint); }
.deep-brief .coach-reading .anchor-question { font-size:19px; line-height:1.5; font-weight:650; }
.deep-brief .anchor-source { margin-top:12px; display:block; width:100%; padding:12px 14px; text-align:left; background:white; border:1px solid var(--lz-line); border-radius:11px; }
.deep-brief .anchor-source:hover { border-color:var(--lz-focus); }
.anchor-source span { display:flex; align-items:center; gap:4px; color:var(--lz-blue); }
.anchor-source strong { display:block; margin:6px 0 3px; font-size:14px; line-height:1.55; color:var(--lz-ink); }
.anchor-source q { display:block; quotes:"“" "”"; font-weight:400; margin-top:4px; font-size:14px; color:var(--lz-ink); }
.deep-brief .later { margin-top:9px; }
.later span { color:var(--lz-success); }
.deep-brief small { display:block; color:var(--lz-sub); margin-top:8px; }
.coach-reading { display:flex; flex-direction:column; gap:11px; background:var(--lz-sky); color:var(--lz-ink); }
.deep-brief .coach-reading h3 { color:var(--lz-accent); }
.deep-brief .coach-reading p { margin:0; }
.listener { color:var(--sub); }
.deep-brief .coach-reading .practice-line { margin-top:10px; display:flex; gap:8px; align-items:flex-start; background:white; padding:12px 14px; border-radius:11px; }
.practice-line svg { flex:none; color:var(--lz-blue); margin-top:3px; }
.brief-actions { display:flex; flex-wrap:wrap; align-items:center; gap:6px 14px; }
.brief-actions .show-advice { min-height:42px; color:var(--lz-blue); }
.brief-actions button:focus-visible { outline:3px solid var(--lz-focus); outline-offset:3px; }
.coach-reading .retry-now { align-self:flex-start; color:white; background:var(--lz-cta); box-shadow:var(--lz-cta-shadow); border-radius:12px; min-height:42px; padding:0 14px; }
.kept-line button { color:var(--lz-blue); min-height:34px; }
.deep-brief .kept-line { grid-column:1 / -1; background:#edf8f4; display:flex; gap:14px; align-items:center; padding-block:10px; }
.kept-line h3,.kept-line button { flex:none; color:var(--lz-success); }
.kept-line p { flex:1; margin:0; }
.kept-source { min-width:0; flex:1; overflow-wrap:anywhere; }
.kept-source q { display:block; color:var(--lz-ink); quotes:"“" "”"; white-space:pre-wrap; }
.kept-source summary { color:var(--lz-success); cursor:pointer; }
.kept-source p { margin-top:4px; font-size:14px; }
.kept-source p span { margin-right:8px; color:var(--lz-success); font-weight:600; }
@media (max-width:780px) {
 .recap-grid.deep-brief { grid-template-columns:minmax(0,1fr); gap:10px; }
 .deep-brief section { padding:14px; }
 .deep-brief .coach-reading .anchor-question { font-size:16px; }
 .recap-counts, .recap-meta { font-size:15px; display:inline; }
 .recap-divider { display:inline; }
 .brief-actions { gap:4px 10px; }
 .coach-reading .retry-now { min-height:44px; padding:0 12px; }
 .deep-brief .kept-line { display:grid; gap:5px; }
}
</style>
