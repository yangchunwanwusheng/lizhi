<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { ArrowRight, ChevronDown, Code2, RefreshCcw } from 'lucide-vue-next';
import type { DutyRevision, FeedbackPoint, ReviewOriginalTurn, SessionFeedback } from '../api';
import AnswerSteps from './AnswerSteps.vue';
import { answeredWithHelp, covers, pointTitle, stepsOf, turnsOf, unfinished } from './sameQuestion';

const props = defineProps<{
  feedback?: SessionFeedback;
  questions: Record<string, { label: string; question: string }>;
  /** 本场的有效回答，用来摆同一道题先后几次怎么答的。 */
  rows: ReviewOriginalTurn[];
  loading: boolean;
  failure?: string;
  online: boolean;
  blocked?: boolean;
  previous?: string;
  corrections: DutyRevision[];
  hidden?: boolean;
}>();
const emit = defineEmits<{
  retry: [turn: string]; jump: [turn: string]; drill: [turn: string, task: string];
  generate: []; redo: []; renew: []; reveal: []; browse: []; revise: [change: DutyRevision];
}>();
const gaps = computed(() => (props.feedback?.points || []).filter((p) => p.kind === 'gap'));
const voided = computed(() => (props.feedback?.turns || []).filter((t) => t.grade === 'void'));
const left = computed(() => unfinished(props.feedback?.failures));
/** 没讲评完的太多，还下不了结论，先请他补做。 */
const halfway = computed(() => props.feedback?.conclusion?.level === 'none' && left.value.unread.length > 0);
const paths = computed(() => new Map(gaps.value.map((p) => [key(p), stepsOf(turnsOf(p), props.rows)])));
const pathOf = (p: FeedbackPoint) => paths.value.get(key(p)) || [];
const helped = (p: FeedbackPoint) => answeredWithHelp(props.feedback?.turns.find((t) => covers(t, p.turn_id)));
const open = ref<string[]>([]);
watch(() => props.feedback?.session_id, () => { open.value = []; });
const key = (p: FeedbackPoint) => p.turn_id + ':' + p.offset;
function toggle(p: FeedbackPoint) {
  open.value = open.value.includes(key(p)) ? open.value.filter((k) => k !== key(p)) : [...open.value, key(p)];
}
const more = (p: FeedbackPoint) => pathOf(p).length ? pathOf(p).some((s) => s.said.length > 40 || s.cue.length > 40) : p.excerpt.length < p.quote.trim().length;
// 没答出来的题，知识点就是要补的东西，不藏在按钮后面。
const blank = computed(() => new Set((props.feedback?.turns || []).filter((t) => t.grade === 'unsure').map((t) => t.turn_id)));
</script>

<template>
  <section class="lz-card verdict" :data-level="feedback?.conclusion?.level" aria-labelledby="verdict-title">
    <template v-if="feedback">
      <template v-if="feedback.conclusion">
        <h2 id="verdict-title">{{ feedback.conclusion.headline }}</h2>
        <p class="basis">
          {{ feedback.conclusion.basis }}<span v-if="previous">{{ previous }}</span>
          <small>只按这场的回答判断，评语由模型写成，请对照原话看。</small>
        </p>
        <button v-if="halfway" class="lz-primary" :disabled="blocked || loading" @click="emit('redo')">
          <RefreshCcw :class="{ spin: loading }" />{{ loading ? '正在补做…' : '补做' }}
        </button>
      </template>
      <template v-else>
        <h2 id="verdict-title">这场是旧版讲评</h2>
        <p class="basis">下面是当时写的内容，没有整场结论。新版会告诉你能不能过、先补哪几处，需要再调用一次模型。</p>
        <button v-if="online" class="lz-primary" :disabled="blocked || loading" @click="emit('renew')">
          <RefreshCcw :class="{ spin: loading }" />{{ loading ? '正在重新评…' : '用新版再评一次' }}
        </button>
      </template>
      <p v-for="change in corrections" :key="change.project_id" class="role-change">
        <b>{{ change.name }}</b>的分工已按你本场的更正来讲：{{ change.duty || change.scope }}。
        <button v-if="change.source_id" class="lz-link" @click="emit('revise', change)">改到档案里</button>
      </p>

      <div v-if="gaps.length && hidden" class="start">
        <p>你选了先自己重答。</p>
        <button class="lz-secondary" @click="emit('retry', gaps[0].turn_id)">先重答一问</button>
        <button class="lz-link" @click="emit('reveal')">直接看该补什么</button>
      </div>
      <template v-else-if="gaps.length">
        <h3>{{ feedback.outdated ? '当时列出的要补的地方' : `今晚先补这${['一', '两', '三'][gaps.length - 1]}处` }}</h3>
        <ol class="fixes">
          <li v-for="(p, i) in gaps" :key="key(p)">
            <button class="asked" @click="emit('jump', p.turn_id)">
              <span class="order">{{ i + 1 }}</span>
              <span>{{ pointTitle(p, questions[p.turn_id]?.question) }}</span>
            </button>
            <p v-if="helped(p)" class="helped">提示后答出</p>
            <AnswerSteps v-if="pathOf(p).length" :steps="pathOf(p)" :whole="open.includes(key(p))" />
            <blockquote v-else>
              <small>你说的是</small>
              <q>{{ open.includes(key(p)) ? p.quote : p.excerpt + (more(p) ? '……' : '') }}</q>
            </blockquote>
            <p><b>{{ pathOf(p).length > 1 ? '还差什么' : '缺什么' }}</b>{{ p.note }}</p>
            <p v-if="p.know && blank.has(p.turn_id)"><b>要懂的</b>{{ p.know }}</p>
            <p class="tonight"><b>今晚做</b>{{ p.practice }}</p>
            <div v-if="open.includes(key(p))" class="detail">
              <p v-if="p.know && !blank.has(p.turn_id)"><b>要懂的</b>{{ p.know }}</p>
              <p v-if="p.say"><b>可以这样说</b>{{ p.say }}</p>
              <template v-if="p.variant">
                <p><b>换个场景看</b>{{ p.variant }}</p>
              </template>
            </div>
            <button v-if="p.drill" class="lz-link drill" :disabled="blocked" @click="emit('drill', p.turn_id, p.drill.id)">
              <Code2 />练一道题：{{ p.drill.title }}
            </button>
            <div class="actions">
              <button class="lz-secondary" @click="emit('retry', p.turn_id)">重答这一问</button>
              <button v-if="(p.know && !blank.has(p.turn_id)) || p.say || p.variant || more(p)" class="lz-link" :aria-expanded="open.includes(key(p))" @click="toggle(p)">
                {{ open.includes(key(p)) ? '收起' : p.say ? '看可以怎么说' : '展开' }}<ChevronDown />
              </button>
            </div>
          </li>
        </ol>
      </template>
      <p v-else-if="feedback.conclusion && feedback.conclusion.level !== 'none'" class="nothing">{{ ['risk', 'close'].includes(feedback.conclusion.level) ? '这次没有列出先补哪几处。去逐题回看里挑没讲清的一问，重答一遍。' : '想再稳一点，可以挑一问重答。' }}</p>

      <details v-if="voided.length" class="voided">
        <summary>{{ voided.length }}问没有算进去</summary>
        <p v-for="t in voided" :key="t.turn_id">
          <button class="lz-link" @click="emit('jump', t.turn_id)">{{ t.label || questions[t.turn_id]?.label || '原问答' }} <ArrowRight /></button>
          {{ t.note }}
        </p>
      </details>
      <p v-if="left.unread.length || left.unchecked.length" class="lz-note">
        <template v-if="left.unread.length">有几问还没讲评：{{ left.unread.join('；') }}。</template>
        <template v-if="left.unchecked.length">有几处要补的还没核对完，先没列出来：{{ left.unchecked.join('；') }}。</template>
        <button v-if="!halfway" class="lz-link" :disabled="blocked || loading" @click="emit('redo')">
          <RefreshCcw />{{ loading ? '正在补做…' : '补做' }}
        </button>
      </p>
    </template>
    <div v-else class="blank">
      <div v-if="loading">
        <h2 id="verdict-title" role="status"><RefreshCcw class="spin" />正在看你这场的回答</h2>
        <p class="basis">几秒钟就好。写好后这里会告诉你能不能过、先补哪几处。</p>
      </div>
      <div v-else>
        <h2 id="verdict-title">{{ online ? '这场的结论还没生成' : '没有连接模型，这场不下结论' }}</h2>
        <p class="basis">原话和练习记录都已保存，可以逐题回看和重答。</p>
      </div>
      <div class="start">
        <button v-if="online && !loading" class="lz-primary" :disabled="blocked" @click="emit('generate')">{{ failure ? '重新生成' : '生成结论' }}</button>
        <button :class="online && !loading ? 'lz-link' : 'lz-secondary'" @click="emit('browse')">{{ loading ? '先逐题回看' : '逐题回看' }}<ArrowRight /></button>
      </div>
    </div>
    <p v-if="failure" class="lz-error" role="alert">{{ failure }}</p>
  </section>
</template>

<style scoped>
.verdict { padding: 22px 26px 24px; overflow-wrap: anywhere; }
.lz .verdict h2 { margin: 0; font-size: clamp(21px, 2.3vw, 27px); line-height: 1.35; display: flex; align-items: center; gap: 8px; }
.verdict[data-level='risk'] h2 { color: var(--lz-warning); }
.verdict[data-level='ready'] h2 { color: var(--lz-success); }
.basis { margin: 4px 0 0; font-size: 14px; }
.basis small { margin-left: 8px; color: var(--lz-sub); font-size: 12px; }
.basis span { margin-left: 4px; }
.role-change { margin: 6px 0 0; font-size: 14px; }
.lz .role-change .lz-link { display: inline; min-height: 0; padding: 0; }
.lz .verdict h3 { margin: 12px 0 8px; font-size: 15px; }
/* 放不下时整张换行并占满那一行，不留空格子。 */
.fixes { list-style: none; margin: 0; padding: 0; display: flex; flex-wrap: wrap; gap: 12px; }
.fixes li { flex: 1 1 250px; min-width: 0; display: flex; flex-direction: column; gap: 7px; padding: 13px 14px; border: 1px solid var(--lz-line); border-radius: 14px; font-size: 14px; line-height: 1.65; }
.fixes p { margin: 0; }
.fixes b { margin-right: 8px; color: var(--lz-accent); white-space: nowrap; }
.asked { display: flex; gap: 8px; text-align: left; font-weight: 650; font-size: 15px; line-height: 1.5; }
.asked span:last-child { display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 4; line-clamp: 4; overflow: hidden; }
.verdict > .lz-note { margin: 12px 0 0; }
.fixes .helped { justify-self: start; align-self: flex-start; padding: 1px 9px; border-radius: 8px; background: var(--lz-sky); color: var(--lz-accent); font-size: 13px; }
.order { flex: none; width: 22px; height: 22px; border-radius: 50%; display: grid; place-items: center; background: var(--lz-tint); color: var(--lz-accent); font-size: 13px; }
blockquote { margin: 0; padding-left: 10px; border-left: 3px solid var(--lz-line); }
blockquote small { display: block; color: var(--lz-sub); font-size: 12px; }
blockquote q { quotes: '“' '”'; white-space: pre-wrap; }
.tonight { background: var(--lz-tint); border-radius: 10px; padding: 8px 10px; }
.detail { display: grid; gap: 7px; border-top: 1px solid var(--lz-line); padding-top: 8px; }
.actions { margin-top: auto; display: flex; flex-wrap: wrap; align-items: center; gap: 4px 14px; }
.actions button { min-height: 40px; }
:is(.actions, .drill) svg { flex: none; width: 15px; height: 15px; }
/* 练习题接在“今晚做”后面，各张卡片的按钮行才在同一条线上。 */
.lz .drill { align-self: flex-start; min-height: 32px; text-align: left; }
.start { display: flex; flex-wrap: wrap; align-items: center; gap: 10px 16px; margin-top: 12px; }
/* 还没有结论时只占一条，把地方让给下面有内容的卡片。 */
.blank { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px 24px; }
.lz .blank h2 { font-size: 20px; }
.blank .start { margin: 0; }
.verdict .lz-error { margin: 12px 0 0; }
.verdict > .lz-primary { margin-top: 12px; }
.nothing { margin: 12px 0 0; }
.voided { margin-top: 10px; font-size: 14px; }
.voided summary { cursor: pointer; color: var(--lz-sub); min-height: 32px; }
.spin { animation: turn 1.2s linear infinite; }
@keyframes turn { to { transform: rotate(360deg); } }
@media (prefers-reduced-motion: reduce) { .spin { animation: none; } }
@media (max-width: 800px) {
  .verdict { padding: 19px; }
  .basis small { display: block; margin-left: 0; }
}
</style>
