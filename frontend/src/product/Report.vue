<script setup lang="ts">
import { lineLabel } from './lineLabel';
import { computed, defineAsyncComponent, nextTick, onMounted, ref, watch } from 'vue';
import {
  ArrowRight,
  Code2,
  Download,
  Flag,
  MessagesSquare,
  Check,
  Layers3,
  ChevronRight,
  ArrowUpRight,
  FileText,
  ListChecks,
} from 'lucide-vue-next';
import { api, type DutyRevision, type CoachingNotes, type Rehearsal, type ReviewOriginalTurn, type SessionFeedback, type StudioReport } from '../api';
import { post, uid } from './model';
import { reviewError } from './reviewError';
import { sessionIndex } from './sessionIndex';
import ObservationDemo from './ObservationDemo.vue';
import StudyEvidence from './StudyEvidence.vue';
import ReadingView from './ReadingView.vue';
import SessionBrief from './SessionBrief.vue';
import Verdict from './Verdict.vue';
import ReviewCoach from './ReviewCoach.vue';
import PracticeCompare from './PracticeCompare.vue';
import { getCoach, lenses, updateCoach, type CoachItem } from './coach';
import { clipsForAnswer, defaultSession, groupInterviewTurns, confirmationLines, replyLabel, reviewPlayback, submissionLabel, type LocalClip } from './reviewTurns';
import RetryAnswer from './RetryAnswer.vue';
import ProbeReview from './ProbeReview.vue';
const LocalReview = defineAsyncComponent(() => import('../components/DeliveryReview.vue'));
const Retest = defineAsyncComponent(() => import('./IndependentRetest.vue'));
const props = defineProps<{
  mid: string;
  focus: string;
  sid: string;
  clips: LocalClip[];
  online: boolean;
  voice: boolean;
  justFinished: boolean;
}>();
const emit = defineEmits<{
  again: [question?: Rehearsal];
  echo: [sid: string];
  retell: [gap: Gap];
  revise: [change: DutyRevision];
  work: [id: string, origin: string, sid: string];
  clear: [];
  position: [sid: string, turn: string];
}>();
import type { Gap } from './mind';
const data = ref<StudioReport>(),
  session = ref(props.sid),
  focus = ref(props.focus);
const loadFailure = ref(''),
  practiceFailure = ref(''),
  goalFailure = ref(''),
  traceFailure = ref(''),
  busy = ref(false),
  taskId = ref(''),
  detail = ref<HTMLElement>();
const pending = ref(''),
  coachFailures = ref<Record<string, string>>({}),
  cached = ref<Record<string, CoachingNotes>>({});
// 结论和题间对照分开请求：一个失败不影响另一个。
const feedback = ref<Record<string, SessionFeedback>>({}),
  feedbackPending = ref(''),
  feedbackFailures = ref<Record<string, string>>({});
const GRADE_LABELS: Record<string, string> = {
  clear: '讲清了',
  partial: '讲了一部分，缺关键一步',
  missing: '没答到题目问的',
  unsure: '没答出来',
  void: '这一问不算',
};
const NOT_ANSWERS = ['rephrase', 'clarify_question', 'ask_employer', 'no_questions', 'withdraw', 'thinking'];
const coachItems = ref<CoachItem[]>([]);
const coachError = ref(''), coachReady = ref(false), decision = ref(''), splitMessage = ref('');
const preference = computed(() => {
  const item = coachItems.value.find((i) => i.kind === 'preference' && i.status === 'active');
  return item?.kind === 'preference' ? item.payload.order : undefined;
});
const sessionOptions = computed(() => sessionIndex(data.value));
const sessions = computed(() => sessionOptions.value.map(s => s.sid));
const reading = computed(() => data.value?.session_readings?.[session.value]);
const timeline = computed(() => data.value?.interview_timelines.find((t) => t.session_id === session.value));
const byTurn = computed(() => new Map(data.value?.interview_review.turns.map((r) => [r.turn_id, r])));
const rows = computed(() => reviewPlayback(
  (data.value?.turns || [])
    .filter((t) => t.session_id === session.value)
    .map((t) => ({ ...t, review: byTurn.value.get(t.turn_id) })),
));
const grouped = computed(() => groupInterviewTurns(rows.value));
const eligible = computed(() => grouped.value.answered);
// 新场次只读取后端有效答序号。旧记录没有序号时按相同规则回放。
const turnLabels = computed(() => Object.fromEntries(rows.value.map(t => {
  if (t.stage_id === 'questions') return [t.turn_id, '反问' + (grouped.value.asked.indexOf(t) + 1)];
  const position = t.answer_position === undefined ? eligible.value.indexOf(t) + 1 : t.answer_position;
  return [t.turn_id, position ? '第' + position + '问' : '对话记录'];
})));
// 每一问都有讲评或写明原因；澄清题意和思考停顿不写作答。
function turnFeedback(t: ReviewOriginalTurn): string {
  if (t.premise_slip) return t.summary || '';
  if (rows.value.some(next => !next.retracted && next.correction_of === t.turn_id)) return '已由后续回答更正，保留原话供核对，不计入有效作答。';
  if (t.retracted) return '原判已撤回，不再沿用当时的反馈。';
  const f = feedback.value[session.value];
  const hit = f?.turns.find((row) => row.turn_id === t.turn_id);
  if (hit) return hit.grade === 'void' ? hit.note : (GRADE_LABELS[hit.grade] || hit.grade) + '。' + hit.note;
  if (t.stage_id === 'questions' || t.next_action === 'wait' || NOT_ANSWERS.includes((t as { decision?: { intent?: string } }).decision?.intent || ''))
    return '';
  if (feedbackPending.value === session.value) return '';
  if (!f) return '';
  const failed = f.failures.find((row) => row.turns.includes(t.turn_id));
  return '讲评未生成：' + (failed?.reason || '本场讲评没有覆盖这一轮。');
}
const selected = computed(() => {
  const explicit = rows.value.find((t) => t.turn_id === focus.value);
  if (explicit) return explicit;
  const effective = eligible.value;
  return (
    effective.find((t) => t.turn_id === notes.value?.priority_turn) ||
    effective.find((t) => t.gaps?.length) ||
    effective[0] ||
    grouped.value.asked[0] ||
    rows.value[0]
  );
});
const search = ref('');
const questionList = ref<HTMLElement>();
const matches = computed(() => {
  const words = search.value.toLowerCase().trim().split(/\s+/);
  return rows.value
    .map(t => ({ t }))
    .filter(({ t }) => {
      const all = [t.question, t.answer, t.stage_title, t.host, ...(t.review?.answers || []).map((a) => a.answer)]
        .join(' ')
        .toLowerCase();
      return words.every((w) => all.includes(w));
    });
});
const anchor = computed(() => timeline.value?.plan?.material.rehearsal);
const before = computed(() =>
  data.value?.turns.find(
    (t) => t.turn_id === anchor.value?.turn_id && t.session_id === anchor.value?.session_id && !t.retracted,
  ),
);
const firstAttempt = computed(() => {
  if (!anchor.value) return;
  const first = rows.value.find((t) => t.question === anchor.value?.question);
  if (!first) return;
  let latest = first;
  for (const t of rows.value) if (t.correction_of === latest.turn_id) latest = t;
  return latest;
});
function originalSession() {
  const original = before.value;
  if (!original?.session_id) return;
  session.value = original.session_id;
  search.value = '';
  jump(original.turn_id);
}
function rehearse(branch = false) {
  const item = selected.value;
  if (!item?.stage_id) return;
  emit('again', {
    ...(branch ? { branch: true } : {}),
    turn_id: item.turn_id,
    question: item.question,
    stage_id: item.stage_id,
    session_id: session.value,
  });
}
const canDrill = computed(() => {
  const t = selected.value;
  return (
    !!timeline.value?.finished_at &&
    !!timeline.value?.plan?.live &&
    !!t &&
    !t.premise_slip &&
    eligible.value.includes(t) &&
    ['intro', 'knowledge', 'project', 'resume', 'design', 'industry', 'match'].includes(t.stage_id || '')
  );
});

const notes = computed(() => cached.value[session.value]);
const earlierAdvice = computed(() =>
  data.value?.historical_session_notes?.filter((entry) => entry.session_id === session.value).at(-1),
);
// 已核对原话的建议，以及新版因阅读不全等原因未引用原话的建议，都正常保留。
const legacyNotes = computed(() => {
  const n = notes.value;
  if (!n) return false;
  const schema = n.schema_version?.match(/^episode_review-v(\d+)$/);
  if (schema) return Number(schema[1]) < 6;
  if (n.insight) return false;
  const version = n.prompt_version?.match(/^episode_review-v(\d+)$/);
  return version ? Number(version[1]) < 7 : !n.prompt_version;
});
const priority = computed(() => eligible.value.find((row) => row.turn_id === notes.value?.priority_turn));
// 偏好加载完成之前先收起建议，避免先展示后发现用户选择了先重答。
const retryFirst = computed(() => (!coachReady.value || preference.value === 'retry_first') && !priority.value?.review?.answers.length);
const showAdvice = ref(false);
const revealAdvice = computed(() => !retryFirst.value || showAdvice.value);
watch([notes, retryFirst, session], () => { showAdvice.value = false; });
const related = computed(() => {
  const ids = notes.value?.related_turns || [];
  return eligible.value.filter((row) => row.turn_id !== priority.value?.turn_id && ids.includes(row.turn_id));
});
const canKeep = computed(() => coachReady.value && timeline.value?.finished_at && !anchor.value);
const practiceGoal = computed(() => {
  const context = timeline.value?.plan?.context_selection;
  if (context?.mode !== 'practice' || !timeline.value?.finished_at) return;
  const goal = coachItems.value.find((item) => item.id === context.goal_id && item.version === context.version);
  return goal?.kind === 'goal' && goal.status === 'active' ? goal : undefined;
});
const earlierPractice = computed(() => {
  const goal = practiceGoal.value;
  if (!goal || !data.value) return [];
  const sessions = data.value.interview_timelines;
  const limit = sessions.findIndex(s => s.session_id === session.value);
  if (limit < 1) return [];
  const earlier = sessions.slice(0, limit).filter(s => s.finished_at && !s.plan?.material.rehearsal);
  const rows = data.value.turns;
  return earlier.flatMap(s => {
    const available = groupInterviewTurns(rows.filter(t => t.session_id === s.session_id)).answered;
    const original = available.find(t => goal.source_refs.includes(t.turn_id));
    const c = s.plan?.context_selection;
    const practiced = c?.mode === 'practice' && c.goal_id === goal.id && c.version === goal.version;
    const item = original || (practiced && available.find(t => t.question === s.plan?.stages[0].opening));
    return item ? [item] : [];
  });
});
function nextQuestion(t: ReviewOriginalTurn) {
  if (t.next_action === 'finish') return '本轮结束，没有下一问。';
  return t.followup_question || '没有记录下一问。';
}
const voiceClips = computed(() => clipsForAnswer(props.clips, selected.value));
const sources = computed(() => selected.value?.review?.sources || []);
// 后面几问里回头补的话，原样挂在它补的那一问上。
const supplements = computed(() => (data.value?.turns || []).filter(t =>
  t.decision?.supplement_of === selected.value?.turn_id && !!selected.value && !t.retracted));
const attempts = computed(() => selected.value?.submissions || []);
const receiptOnly = computed(() => selected.value?.runs.filter(({receipt}) =>
  !attempts.value.some(a => a.interview?.attempt_id === receipt.attempt_id)) || []);
const electiveId = ref('');
const electives = computed(() => selected.value?.review?.elective_retests ?? []);
watch(electives, (choices) => { electiveId.value = choices[0]?.id ?? ''; }, { immediate: true });
const retest = computed(() => selected.value?.review?.lab_choices.find((l) => l.independent));
const original = computed(() => rows.value.find((t) => t.turn_id === selected.value?.correction_of));
const corrected = computed(() => rows.value.find((t) => t.correction_of === selected.value?.turn_id));
function saveFile(name: string, body: string, kind = 'text/markdown') {
  const url = URL.createObjectURL(new Blob([body], { type: kind + ';charset=utf-8' }));
  const link = document.createElement('a');
  link.href = url;
  link.download = name;
  link.click();
  URL.revokeObjectURL(url);
}
function diagnostic() {
  traceFailure.value = '';
  const trace = sessionStorage.getItem('lz.trace.' + session.value);
  if (!trace) {
    traceFailure.value = '当前标签页未保存该场通话时序。';
    return;
  }
  saveFile('砺知-通话时序.json', trace, 'application/json');
}
function exportSession() {
  const body = data.value?.session_markdown?.[session.value];
  if (body) saveFile('砺知-面试复盘.md', body);
}
function exportAll() {
  const bodies = sessionOptions.value.map((s) => data.value?.session_markdown?.[s.sid]).filter(Boolean);
  if (bodies.length) saveFile('砺知-全部面试复盘.md', bodies.join('\n---\n\n'));
}
const retryAnswer = ref<InstanceType<typeof RetryAnswer>>();
async function followRecommendation() {
  const step = reading.value?.next_practice;
  if (!step?.turn_id) return;
  jump(step.turn_id);
  await nextTick();
  if (step.kind === 'independent' && step.task_id && selected.value?.turn_id === step.turn_id &&
      selected.value.review?.lab_choices.some(lab => lab.id === step.task_id && lab.independent)) {
    taskId.value = step.task_id;
  }
}
// 逐题回看默认收着，点到某一问时展开。
const browsing = ref(false);
function jump(id: string, retry = false) {
  browsing.value = true;
  if (!matches.value.some(({ t }) => t.turn_id === id)) search.value = '';
  focus.value = id;
  void nextTick(() => {
    if (retry && selected.value?.turn_id === id && retryAnswer.value) {
      retryAnswer.value.begin();
      return;
    }
    detail.value?.focus({ preventScroll: true });
    detail.value?.scrollIntoView({ behavior: 'instant', block: 'start' });
  });
}
// Keep the selected turn below the sticky search field, including after rotation or a layout change.
function revealSelection() {
  const list = questionList.value;
  const btn = list?.querySelector<HTMLElement>('button[aria-pressed=true]');
  if (!list || !btn) return;
  const view = list.getBoundingClientRect();
  const header = list.querySelector('.search-toolbar')?.getBoundingClientRect();
  const top = Math.max(view.top, header?.bottom ?? view.top);
  const rect = btn.getBoundingClientRect();
  if (rect.bottom > view.bottom || rect.top < top) {
    list.scrollTop += (rect.top + rect.bottom - top - view.bottom) / 2;
  }
}
watch([selected, search], revealSelection, { flush: 'post' });
watch(
  questionList,
  (list, _, onCleanup) => {
    if (!list) return;
    const observer = new ResizeObserver(revealSelection);
    observer.observe(list);
    onCleanup(() => observer.disconnect());
  },
  { flush: 'post' },
);
async function load() {
  loadFailure.value = '';
  try {
    data.value = await api.getStudioReport(props.mid);
  } catch (e) {
    loadFailure.value = (data.value ? '未能更新复盘，当前显示上次读取的记录。' : '暂时无法读取本场复盘。') + reviewError(e);
    return;
  }
  cached.value = {};
  for (const item of [...(data.value.session_notes || []), ...(data.value.retry_notes || [])])
    cached.value[item.retry_id || item.session_id] = item;
  feedback.value = {};
  for (const item of data.value.session_feedback || []) feedback.value[item.session_id] = item;
  if (!session.value || !sessions.value.includes(session.value)) session.value = defaultSession(data.value, sessions.value);
}
async function loadCoach() {
  coachError.value = '';
  try {
    coachItems.value = await getCoach(props.mid);
    coachReady.value = true;
  } catch (e) {
    coachError.value = '未能读取教练设置。' + reviewError(e);
  }
}
async function savedItem(item: CoachItem) {
  coachItems.value = [...coachItems.value.filter((i) => i.id !== item.id), item];
  if (item.kind !== 'split') return;
  const sid = data.value?.turns.find((t) => t.turn_id === item.source_refs[0])?.session_id;
  if (sid) delete cached.value[sid];
  if (sid === session.value) splitMessage.value = '已拆开这两段回答，原话都在。需要新建议时可以手动生成。';
  await run(load);
}
async function completeGoal() {
  const item = practiceGoal.value;
  if (!item) return;
  await run(async () => {
    goalFailure.value = '';
    let updated;
    try {
      updated = await updateCoach(props.mid, item, { status: 'retired' });
    } catch (e) {
      goalFailure.value = reviewError(e);
      return;
    }
    await savedItem(updated);
    decision.value = '这项目标已完成，下次不再提醒。';
  });
}
async function run(fn: () => Promise<void>) {
  if (busy.value) return;
  busy.value = true;
  try {
    await fn();
  } finally {
    busy.value = false;
  }
}
async function coach(retry?: string, refresh = false, sid = session.value) {
  const key = retry || sid;
  if (!props.online || pending.value || (cached.value[key] && !refresh) || !timeline.value?.finished_at) return;
  pending.value = key;
  delete coachFailures.value[key];
  try {
    const val = await post<CoachingNotes>(
      '/api/studio/report/' + props.mid + '/sessions/' + sid + '/notes' + (retry ? '?retry_id=' + retry : ''),
      {},
    );
    if (val.session_id !== sid || val.retry_id !== retry) throw Error('未能对应原场，已保留原答。');
    cached.value[key] = val;
    if (!retry && session.value === sid) splitMessage.value = '';
  } catch (e) {
    coachFailures.value[key] = reviewError(e) + ' 问答和判题记录仍然可用。';
  } finally {
    pending.value = '';
  }
}
async function loadFeedback(redo = false, renew = false) {
  const sid = session.value;
  const current = feedback.value[sid];
  if (!props.online || feedbackPending.value || !timeline.value?.finished_at) return;
  // 只补上次没讲到的问；全部讲完后再点不重复调用模型。
  if (current && !renew && (!redo || !current.failures.length)) return;
  feedbackPending.value = sid;
  delete feedbackFailures.value[sid];
  try {
    const val = await post<SessionFeedback>(
      '/api/studio/report/' + props.mid + '/sessions/' + sid + '/feedback' + (renew ? '?renew=true' : redo ? '?retry=true' : ''),
      {},
    );
    if (val.session_id !== sid) throw Error('未能对应原场，已保留原答。');
    feedback.value[sid] = val;
    if ((redo || renew) && session.value === sid) await load();
  } catch (e) {
    feedbackFailures.value[sid] = reviewError(e) + ' 问答记录和已有建议不受影响。';
  } finally {
    feedbackPending.value = '';
  }
}
function generateCoach() {
  void coach();
}
async function afterRetry() {
  await run(load);
}
function practice(task: string, mode: 'code' | 'vibe', turn?: string) {
  void run(async () => {
    const t = rows.value.find((row) => row.turn_id === turn) || selected.value;
    const sid = session.value;
    practiceFailure.value = '';
    try {
      const w = await api.registerWorkbench({
        task_id: task,
        challenge_id: uid(),
        mission_id: props.mid,
        entry_source: 'report',
        mode,
        source_turn_id: t.turn_id,
      });
      emit('work', w.challenge_id, t.turn_id, sid);
    } catch (e) {
      practiceFailure.value = '未能打开练习。' + reviewError(e);
    }
  });
}
const verdict = computed(() => feedback.value[session.value]);
const questions = computed(() => Object.fromEntries(rows.value.map((t) =>
  [t.turn_id, { label: turnLabels.value[t.turn_id], question: t.question }])));
const gapFor = (id: string) => verdict.value?.points.find((p) => p.kind === 'gap' && p.turn_id === id);
const keeps = computed(() => verdict.value?.points.filter((p) => p.kind === 'keep') || []);
const readingCards = computed(() => reading.value && !verdict.value
  ? { ...reading.value, cards: reading.value.cards.filter((card) => card.short) } : undefined);
const previous = computed(() => {
  const order = sessionOptions.value;
  const older = order.slice(order.findIndex((s) => s.sid === session.value) + 1);
  const counts = older.map((s) => feedback.value[s.sid]?.conclusion?.counts).find(Boolean);
  if (!counts) return '';
  const total = counts.clear + counts.partial + counts.missing + counts.unsure;
  return total ? `上一场能评${total}问，讲清了${counts.clear}问。` : '';
});
// 打开复盘就该看到结论，不用再点一次。每场只自动请求一次，失败了由人决定要不要重试。
const requested = new Set<string>();
watch(() => [session.value, timeline.value?.finished_at, eligible.value.length, feedbackPending.value], () => {
  const sid = session.value;
  if (!sid || requested.has(sid) || feedback.value[sid] || !timeline.value?.finished_at || !eligible.value.length
      || !props.online || feedbackPending.value) return;
  requested.add(sid);
  void loadFeedback().then(() => run(load));
});
function revealVerdict() {
  showAdvice.value = true;
}
watch([session, selected], () => {
  practiceFailure.value = '';
  if (session.value && selected.value) emit('position', session.value, selected.value.turn_id);
});
watch(session, () => {
  decision.value = splitMessage.value = '';
  goalFailure.value = traceFailure.value = '';
  search.value = '';
  browsing.value = false;
});
onMounted(() =>
  run(async () => {
    void loadCoach();
    await load();
    if (props.focus) jump(props.focus);
    if (props.justFinished && props.sid === session.value && !props.focus && eligible.value.length && props.online) void coach();
  }),
);
</script>
<template>
  <main class="lz-board">
    <header class="lz-split">
      <h1>面试复盘<small v-if="timeline?.plan?.profile">{{ [timeline.plan.profile.company, timeline.plan.profile.role].filter(Boolean).join(' · ') }}</small></h1>
      <div class="lz-row">
        <select
          v-if="sessions.length > 1"
          aria-label="选择场次"
          v-model="session"
          :disabled="busy"
          @change="focus = ''"
        >
          <option v-for="s in sessionOptions" :key="s.sid" :value="s.sid">{{ s.label }}</option>
        </select>
        <button v-if="data?.session_markdown?.[session]" class="lz-secondary" @click="exportSession"><Download />导出笔记</button>
        <button class="lz-secondary" @click="emit('again')">准备新面试<ArrowRight /></button>
      </div>
    </header>
    <div v-if="loadFailure" role="alert" class="lz-error lz-split">
      <span>{{ loadFailure }}</span>
      <button class="lz-secondary" @click="run(load)" :disabled="busy">重新读取复盘</button>
    </div>
    <ProbeReview
      v-if="data?.probes?.[session]"
      :key="'probes-' + session"
      :probes="data.probes[session]"
      :labels="turnLabels"
      @jump="(id) => jump(id)"
      @retell="emit('retell', $event)"
    />
    <Verdict
      v-if="timeline?.finished_at && eligible.length"
      :feedback="verdict"
      :questions="questions"
      :loading="feedbackPending === session"
      :failure="feedbackFailures[session]"
      :online="online"
      :blocked="!!pending || busy"
      :previous="previous"
      :corrections="reading?.corrections || []"
      :hidden="!revealAdvice"
      @retry="(id) => jump(id, true)"
      @jump="jump"
      @drill="(turn, task) => practice(task, 'code', turn)"
      @generate="loadFeedback()"
      @redo="loadFeedback(true)"
      @renew="loadFeedback(false, true)"
      @reveal="revealVerdict"
      @revise="(change) => emit('revise', change)"
    />
    <p v-else-if="timeline && !timeline.finished_at" class="lz-card">这场还没结束。结束面试后，这里会给出结论。</p>
    <section v-if="before && firstAttempt" class="lz-card rehearsal-comparison">
      <div class="lz-split">
        <h2><MessagesSquare />同一道题，两次回答</h2>
        <button class="lz-link" @click="originalSession">返回原场次 <ArrowUpRight /></button>
      </div>
      <p class="question-again">{{ before.question }}</p>
      <div class="pair">
        <p><small>上次回答</small>{{ before.answer }}</p>
        <p><small>本次回答</small>{{ firstAttempt.answer }}</p>
      </div>
      <template v-if="cached[firstAttempt.turn_id]">
        <p><b>变化</b> {{ cached[firstAttempt.turn_id].strength }}</p>
        <p><b>还可以改进</b> {{ cached[firstAttempt.turn_id].priority }}</p>
      </template>
      <button v-else-if="online && timeline?.finished_at" class="lz-link" :disabled="!!pending"
        @click="coach(firstAttempt.turn_id, false, before.session_id)">
        {{ pending === firstAttempt.turn_id ? '正在比对…' : '看两次差在哪' }}<ChevronRight />
      </button>
      <p v-if="coachFailures[firstAttempt.turn_id]" class="lz-error" role="alert">{{ coachFailures[firstAttempt.turn_id] }}</p>
      <div v-if="anchor?.branch" class="pair branch-prompts">
        <p><small>上次的下一问</small>{{ nextQuestion(before) }}</p>
        <p><small>这次的下一问</small>{{ nextQuestion(firstAttempt) }}</p>
      </div>
    </section>
    <p v-if="practiceFailure" role="alert" class="lz-error">{{ practiceFailure }}</p>
    <div v-if="practiceGoal" class="practice-choice">
      <div>
        <b>本场专项 · {{ lenses[practiceGoal.payload.lens] }}</b>
        <p v-if="practiceGoal.payload.note">{{ practiceGoal.payload.note }}</p>
        <p>回看这场的原话，你觉得已经讲清楚了吗？没有练到也可以保留目标。</p>
      </div>
      <div class="lz-row">
        <button class="lz-secondary" :disabled="busy" @click="completeGoal">已讲清，完成目标</button>
        <button class="lz-link" :disabled="busy" @click="decision = '已保留这项目标，下次可以继续练。'">继续练</button>
      </div>
      <p v-if="goalFailure" role="alert" class="lz-error">{{ goalFailure }}</p>
    </div>
    <p role="status" class="decision" v-if="decision">{{ decision }}</p>
    <PracticeCompare
      v-if="practiceGoal && earlierPractice.length && eligible.length"
      :key="session + ':' + practiceGoal.id"
      :mid="mid"
      :goal="practiceGoal.id"
      :version="practiceGoal.version"
      :before="earlierPractice"
      :after="eligible"
      :online="online"
    />
    <details v-if="selected" class="fold turns-fold" :open="browsing || !online" @toggle="browsing = ($event.target as HTMLDetailsElement).open">
      <summary>逐题回看和重答<small>{{ rows.length }}条对话</small></summary>
      <section class="lz-report">
        <div class="lz-cols review">
          <nav ref="questionList" class="lz-card lz-questions" aria-label="逐题回看">
            <div class="search-toolbar">
              <div class="lz-split">
                <h2>逐题回看</h2>
                <small v-if="search">{{ matches.length }} / {{ rows.length }}</small>
              </div>
              <input type="search" v-model="search" aria-label="搜索问题和回答" placeholder="搜索问题和回答" />
            </div>
            <p v-if="!matches.length" class="lz-note">没有匹配的对话，可以试试环节或关键词。</p>
            <button
              v-for="{ t } in matches"
              :key="t.turn_id"
              :aria-pressed="t.turn_id === selected.turn_id"
              :disabled="busy"
              @click="jump(t.turn_id)"
            >
              <small
                >{{ turnLabels[t.turn_id] }} · {{ t.stage_title || '项目追问'
                }}{{ t.runs.length ? ' · 有实战' : '' }}{{ t.correction_of ? ' · 更正' : '' }}</small
              >
              <span>{{ t.stage_id === 'questions' ? t.answer : t.question }}</span>
            </button>
          </nav>
          <article
            class="lz-card lz-detail"
            ref="detail"
            tabindex="-1"
            aria-labelledby="review-question"
            @focusin="focus = selected.turn_id"
            @pointerdown="focus = selected.turn_id"
          >
            <small class="lz-note"
              >{{ turnLabels[selected.turn_id] }} · {{ selected.host || '面试官' }} ·
              {{ selected.stage_title }}</small
            >
            <h2 id="review-question" v-if="selected.stage_id === 'questions'">候选人反问 · {{ replyLabel(selected) }}</h2>
            <h2 id="review-question" v-else>{{ selected.question.replaceAll('`', '') }}</h2>
            <div class="lz-split original-answer">
              <h3>{{ selected.stage_id === 'questions' ? '我的原话' : '当时的回答' }}</h3>
              <div v-if="canDrill" class="lz-row drill-links">
                <button class="lz-link" @click="rehearse()">用这题加练3分钟 <ArrowRight /></button>
                <button v-if="!anchor" class="lz-link" @click="rehearse(true)">从这里再面 <ArrowRight /></button>
              </div>
            </div>
            <p class="lz-quote">{{ selected.answer }}</p>
            <template v-if="supplements.length">
              <h3>后来补充</h3>
              <p v-for="t in supplements" :key="t.turn_id" class="lz-quote">{{ t.control_text }}</p>
            </template>
            <p class="lz-note" v-if="canDrill && !anchor">从这里再面时，面试官只看原题之前的对话和这次的新回答。</p>
            <ReviewCoach
              v-if="canKeep && priority?.turn_id !== selected.turn_id && eligible.includes(selected)"
              :individual="!!priority"
              :key="selected.turn_id"
              :mid="mid"
              :rows="rows"
              :source="selected"
              :related="[]"
              :items="coachItems"
              @jump="jump"
              @saved="savedItem"
            />
            <button v-if="corrected" class="lz-link" @click="jump(corrected.turn_id)">
              这句话已更正，查看新回答 <ArrowUpRight />
            </button>
            <button v-if="original" class="lz-link" @click="jump(original.turn_id)">更正前的原答 <ArrowUpRight /></button>
            <div v-if="voiceClips.length">
              <h3>本机回看</h3>
              <video v-for="clip in voiceClips" :key="clip.url" controls :src="clip.url" />
              <button class="lz-link" @click="emit('clear')">清除本页录像</button>
            </div>
            <section v-if="selected.source_check" class="receipts">
              <h3><Code2 />原函数核对</h3>
              <p>
                {{ selected.source_check.prediction === 'pass' ? '预测全部通过' : '预测存在失败样例' }} ·
                {{
                  selected.source_check.matches_prediction === null
                    ? '未完成'
                    : selected.source_check.matches_prediction
                      ? '与实测一致'
                      : '与实测不同'
                }}
              </p>
              <p v-for="check in selected.source_check.tests" :key="check.name">
                {{ check.name }} · 预期 {{ check.expected_preview }}，实际 {{ check.actual_preview }}
              </p>
            </section>
            <details v-if="selected.review?.source_diff" :key="'source-' + selected.turn_id">
              <summary>{{ selected.source_check ? '本场原函数' : '本次源码题面' }}</summary>
              <pre>{{ selected.review.source_diff }}</pre>
            </details>
            <details v-for="(s, i) in sources" :key="selected.turn_id + '-' + i">
              <summary>
                {{ s.path }} <span v-if="s.line_start">· {{ lineLabel(s.line_start) }}</span>
              </summary>
              <pre>{{ s.excerpt }}</pre>
              <a v-if="s.url && /^https:\/\/(github\.com|atomgit\.com|gitcode\.com|gitee\.com)\/[^/]+\/[^/]+\/blob\/[a-f0-9]{7,64}\//i.test(s.url)"
                :href="s.url" target="_blank" rel="noopener noreferrer">查看固定版本源码{{ s.line_start ? ' · ' + lineLabel(s.line_start, s.line_end) : '（记录里没有行号）' }}</a>
            </details>
            <template v-if="revealAdvice && turnFeedback(selected)"
              ><h3><ListChecks />这一问的讲评</h3>
              <p>{{ turnFeedback(selected) }}</p></template
            >
            <p v-else-if="!verdict && selected.summary && selected.stage_id !== 'questions'">{{ selected.summary }}</p>
            <div v-if="revealAdvice && gapFor(selected.turn_id)" class="turn-gap">
              <p><b>缺什么</b>{{ gapFor(selected.turn_id)!.note }}</p>
              <p><b>今晚做</b>{{ gapFor(selected.turn_id)!.practice }}</p>
              <p v-if="gapFor(selected.turn_id)!.say"><b>可以这样说</b>{{ gapFor(selected.turn_id)!.say }}</p>
            </div>
            <template v-if="selected.followup_question"
              ><h3><MessagesSquare />{{ selected.stage_id === 'questions' ? '面试官回应' : '接下来的问题' }}</h3>
              <p>{{ selected.followup_question }}</p></template
            >
            <p v-if="!selected.runs.length && (selected.challenge_left || selected.challenge_declined)">本轮未提交实战，不计为失败。</p>
            <p v-if="selected.runs.some(run => run.originId === selected.turn_id)" class="lz-note">
              这次实战从本题发起。没有关联的追问回答，提交结果保留在这里。
            </p>
            <section v-for="{receipt} in receiptOnly" :key="receipt.attempt_id" class="receipts">
              <h3><Code2 />面试实战 · 判题回执</h3>
              <p>{{ receipt.question }}</p>
              <p class="lz-note">本场仅保留判题回执，没有可展开的提交详情。</p>
            </section>
            <div v-if="attempts.length" class="receipts">
              <h3><Code2 />实际提交</h3>
              <details v-for="a in attempts" :key="a.id">
                <summary>
                  {{ a.title }} · {{ a.execution !== 'completed' ? '未完成' : a.passed ? '通过' : '未通过' }}
                  <span v-if="a.total_count"> · {{ a.passed_count }}/{{ a.total_count }}</span> ·
                  <span class="submission-label">{{ submissionLabel(a) }}</span>
                </summary>
                <p>{{ a.feedback }}</p>
                <p v-if="a.hidden_summary">隐藏用例通过 {{ a.hidden_summary.passed }} / {{ a.hidden_summary.total }}</p>
                <p v-if="a.provided_advice">收到{{ a.provided_advice }}条文字建议。</p>
                <template v-for="check in a.tests" :key="check.name">
                  <p v-if="check.expected_preview != null && check.actual_preview != null">{{ check.name }} · 预期 {{ check.expected_preview }}，实际 {{ check.actual_preview }}</p>
                </template>
                <p v-if="a.provided_proposals">
                  助手提供{{ a.provided_proposals }}份方案，应用到编辑器{{ a.applied_proposals || 0 }}份。
                </p>
                <details v-for="proposal in a.vibe_trace" :key="proposal.proposal_id">
                  <summary>
                    {{ proposal.provider_status === 'offline_demo' ? '离线演示' : '助手建议' }} ·
                    {{ proposal.summary || '查看改动' }}
                  </summary>
                  <pre>{{ proposal.unified_diff }}</pre>
                </details>
                <details v-if="a.human_post_edit_diff">
                  <summary>应用后你又改了什么</summary>
                  <pre>{{ a.human_post_edit_diff }}</pre>
                </details>
                <details v-if="a.submitted_source">
                  <summary>实际提交的代码</summary>
                  <pre>{{ a.submitted_source }}</pre>
                </details>
              </details>
            </div>
            <RetryAnswer
              v-if="eligible.includes(selected)"
              :key="selected.turn_id"
              ref="retryAnswer"
              :mid="mid"
              :sid="session"
              :turn="selected.turn_id"
              :prompt="selected.review?.practice_prompt || selected.question"
              :voice="voice"
              :sample-after="revealAdvice && preference === 'retry_first' && priority?.turn_id === selected.turn_id ? notes?.example : null"
              :has-retry="!!selected.review?.answers.length"
              @saved="afterRetry"
            />
            <article v-for="(a, i) in selected.review?.answers" :key="a.id" class="comparison">
              <h3>第{{ i + 1 }}次重答</h3>
              <div class="pair">
                <p><small>原答</small>{{ selected.answer }}</p>
                <p>
                  <small>重答 · {{ a.answer }}</small>
                </p>
              </div>
              <template v-if="cached[a.id]"
                ><p><b>变化</b> {{ cached[a.id].strength }}</p>
                <p><b>还可以改进</b> {{ cached[a.id].priority }}</p>
                <p><b>下一步</b> {{ cached[a.id].next_step }}</p>
                <p v-if="cached[a.id].example"><b>这次值得保留的原话</b> {{ cached[a.id].example }}</p></template
              >
              <button
                v-else-if="online && timeline?.finished_at && eligible.includes(selected)"
                class="lz-link"
                :disabled="!!pending"
                @click="coach(a.id)"
              >
                {{ pending === a.id ? '正在比对…' : '对比原答与重答' }}<ChevronRight />
              </button>
              <p v-if="coachFailures[a.id]" class="lz-error" role="alert">{{ coachFailures[a.id] }}</p>
            </article>
            <section v-if="grouped.answered.includes(selected) && selected.review?.lab_choices.length" class="review-labs">
              <h3><Layers3 />换个场景试试</h3>
              <div v-for="item in selected.review.lab_choices.filter((x) => !x.independent).slice(0, 2)" :key="item.id" class="lz-row lab-choice">
                <span>{{ item.title }}</span>
                <button
                  v-for="m in ['code', 'vibe'] as const"
                  :key="m"
                  class="lz-link"
                  @click="practice(item.id, m)"
                  :disabled="busy"
                >
                  {{ m === 'code' ? '独立编程' : 'Vibe Coding' }}
                </button>
              </div>
              <button v-if="retest" class="lz-secondary" @click="taskId = retest.id">
                独立复测 · 换一道未提交的题<ArrowRight />
              </button>
              <p v-if="practiceFailure" role="alert" class="lz-error">{{ practiceFailure }}</p>
            </section>
            <section v-if="grouped.answered.includes(selected) && electives.length" class="review-labs">
              <h3><Code2 />自选编程题</h3>
              <p class="lz-note">这道口述题没有绑定实战方向。你可以另选一道编程题，结果单独记录。</p>
              <select v-model="electiveId" aria-label="自选复测题目" class="elective-select">
                <option v-for="lab in electives" :key="lab.id" :value="lab.id">{{ lab.title }}</option>
              </select>
              <button class="lz-secondary" :disabled="!electiveId || busy" @click="taskId = electiveId">
                独立复测 · 开始自选题<ArrowRight />
              </button>
            </section>
            <Retest
              v-if="taskId"
              :elective="electives.some((lab) => lab.id === taskId)"
              :mid="mid"
              :turn="selected.turn_id"
              :task-id="taskId"
              @close="taskId = ''"
              @done="
                taskId = '';
                run(load);
              "
            />
          </article>
        </div>
      </section>
    </details>
    <details v-if="keeps.length && revealAdvice" class="fold">
      <summary>答得好的地方<small>{{ keeps.length }}处</small></summary>
      <article v-for="p in keeps" :key="p.turn_id + p.offset" class="kept">
        <q>{{ p.excerpt }}</q>
        <p>{{ p.note }}</p>
        <button class="lz-link" @click="jump(p.turn_id)">回看{{ turnLabels[p.turn_id] }} <ArrowRight /></button>
      </article>
    </details>
    <details v-if="selected || reading" class="fold">
      <summary>更多<small>前后对照、依据记录、导出</small></summary>
      <section v-if="reading?.next_practice?.kind === 'independent'" class="lz-card lz-split next-practice">
        <div><strong>换一道没见过的题</strong><p>{{ reading.next_practice.reason }}</p></div>
        <button class="lz-secondary" @click="followRecommendation">试一道新题<ArrowRight /></button>
      </section>
        <SessionBrief
          :rows="rows"
          :current="selected?.turn_id"
          :timeline="timeline"
          :notes="notes"
          :retry-first="retryFirst"
          :show-advice="showAdvice"
          :online="online"
          :loading="pending === session"
          :failure="coachFailures[session]"
          :blocked="!!pending"
          @jump="jump"
          @coach="generateCoach"
          @toggle-advice="showAdvice = !showAdvice"
        >
          <details v-if="earlierAdvice" :key="'prior-' + session" class="prior-advice">
            <summary>查看旧版建议 · 请先核对后续回答</summary>
            <p class="lz-note">这条旧建议只标出了前面的回答。后面如有更正，请以更正后的原话为准。</p>
            <p>{{ earlierAdvice.priority }}</p>
            <p>{{ earlierAdvice.next_step }}</p>
            <button class="lz-link" @click="jump(earlierAdvice.priority_turn)">回到对应的原话</button>
          </details>
          <div v-if="legacyNotes && online" class="practice-choice">
            <p>这份反馈来自旧版教练，可以保留原文或用新版重新阅读本场。</p>
            <button class="lz-link" :disabled="!!pending" @click="coach(undefined, true)">{{ pending === session ? '正在整理…' : '请新版教练重新复盘' }}</button>
          </div>
          <p role="status" class="decision" v-if="splitMessage">{{ splitMessage }}</p>
          <p class="lz-error" role="alert" v-if="coachError">
            {{ coachError }}
            <button class="lz-link" @click="loadCoach">重试读取</button>
          </p>
          <ReviewCoach
            v-if="canKeep && priority"
            :key="priority.turn_id + ':' + related.map((t) => t.turn_id).join(',')"
            :mid="mid"
            :rows="rows"
            :source="priority"
            :related="related"
            :located="!!notes?.insight?.support_turn"
            :items="coachItems"
            @jump="jump"
            @saved="savedItem"
          />
        </SessionBrief>
    <section class="lz-card boundary-review" v-for="check in reading?.boundary_checks" :key="check.source_turn">
      <h2>{{ check.label }} · {{ check.call }}</h2>
      <button class="lz-link" @click="jump(check.source_turn)">第{{ check.position }}问 · {{ check.quote }}</button>
      <p>{{ check.result }}</p>
      <details v-if="check.receipt">
        <summary>查看运行依据</summary>
        <p>确认的规则 <code>{{ check.expression }}</code></p>
        <p>登记样例 {{ check.receipt.original_snapshot }}</p>
        <p>单例核对 {{ check.receipt.check_snapshot }}</p>
        <p>运行号 {{ check.receipt.run_id }}</p>
      </details>
    </section>
    <ObservationDemo v-if="timeline?.observations?.length" :key="session" :history="timeline.observations" :mid="mid" :sid="session" />
      <StudyEvidence v-if="data && reading" :key="'evidence-' + session" :report="data" :sid="session" @jump="jump" />
      <LocalReview v-if="session && eligible.some(t => t.interaction_mode === 'voice' || t.interaction_mode === 'video')"
        :key="'local-' + session" :session-id="session" :items="eligible" />
      <ReadingView v-if="readingCards?.cards.length" :key="'reading-' + session" :reading="readingCards" :prefer-practice="retryFirst" @jump="jump" />
      <div class="lz-row exports">
        <button v-if="sessions.length > 1" class="lz-link" @click="exportAll"><FileText />导出全部场次的笔记</button>
        <button
          v-if="rows.some((t) => t.interaction_mode === 'voice' || t.interaction_mode === 'video')"
          class="lz-link"
          @click="diagnostic"
        >
          <Download />导出本机通话时序
        </button>
        <button v-if="data" class="lz-link data-backup" @click="saveFile('砺知-投递目标记录.json', JSON.stringify(data, null, 2), 'application/json')">
          备份原始数据（给开发者看的JSON）
        </button>
        <p v-if="traceFailure" class="lz-error" role="alert">{{ traceFailure }}</p>
      </div>
    </details>
    <section v-if="timeline?.finished_at && eligible.length" class="lz-card lz-split next-practice">
      <div><strong>你走之后，他们会怎么说你</strong><p>请三位没看过简历的人听完这场，看你最在意的事有几件被带了出去。</p></div>
      <button class="lz-secondary" @click="emit('echo', session)">请他们听这一场<ArrowRight /></button>
    </section>
    <div class="lz-card" v-if="!selected && !loadFailure" role="status">{{ busy ? '正在读取面试记录…' : '本场还没有已提交的回答。' }}</div>
  </main>
</template>
<style scoped>
.next-practice { margin-block:12px; gap:12px; flex-wrap:wrap; }
.next-practice p { margin-top:5px; }
.boundary-review { overflow-wrap:anywhere; margin-block:12px; }
h1 small { display:inline-block; margin-left:12px; font-size:14px; font-weight:400; color:var(--lz-sub); letter-spacing:0; }
.fold { margin-block:10px; }
.fold > summary { cursor:pointer; min-height:48px; display:flex; align-items:center; gap:10px; padding:0 18px; font-weight:650; background:var(--lz-paper); border:1px solid var(--line); border-radius:14px; }
.fold > summary::before { content:'▸'; color:var(--lz-blue); }
.fold[open] > summary::before { content:'▾'; }
.fold > summary small { font-weight:400; font-size:13px; color:var(--lz-sub); }
.fold > summary:focus-visible { outline:3px solid var(--lz-focus); outline-offset:2px; }
.kept { padding:12px 18px; line-height:1.7; overflow-wrap:anywhere; }
.kept q { quotes:'“' '”'; }
.turn-gap { background:var(--lz-tint); border-radius:12px; padding:10px 14px; margin-top:8px; }
.turn-gap b { margin-right:8px; color:var(--lz-cta); }
.exports { flex-wrap:wrap; margin-block:10px; }
.exports button { min-height:40px; }
.data-backup { font-size:12px; color:var(--lz-sub); }
.lz-board > .lz-card, .fold .lz-card { margin-block:10px; }
.boundary-review p { margin-block:8px; }

.carry-role { margin:12px 0; gap:14px; }
.carry-role p { margin:.25em 0; }
.carry-role small { color:var(--sub); }
@media(max-width:760px) {
  .lz .lz-board { padding-top:6px; }
  .lz-board > header.lz-split { margin:0; gap:8px; }
  .lz-board > header h1 { font-size:1.3rem; margin:6px 0; }
  .lz-board > header .lz-row { gap:6px; }
  .lz-board > header .lz-row button { min-height:36px; padding:6px 10px; }
}
.elective-select {
  display: block;
  width: 100%;
  min-height: 42px;
  margin: 10px 0;
  padding: 8px;
  border: 1px solid var(--line);
  border-radius: 9px;
  background: #fff;
  color: inherit;
}
.lz-board .lz-questions {
  padding-top: 0;
}
.search-toolbar {
  position: sticky;
  top: 0;
  z-index: 1;
  padding: 12px 0;
  background: #fff;
  margin-inline: -14px;
  padding-inline: 14px;
}
.search-toolbar small {
  color: var(--sub);
  margin-right: 10px;
}
.lz .search-toolbar input {
  padding: 8px 12px;
  font-size: 14px;
}
.lz-detail .original-answer {
  margin: 16px 0 8px;
}
.lz-detail .original-answer h3 {
  margin: 0;
}
.lz-detail .drill-links {
  margin: 0;
  gap: 3px 16px;
}
.drill-links button {
  min-height: 40px;
}
.decision {
  color: var(--lz-success);
  font-size: 14px;
  margin-top: 12px;
}
.practice-choice {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 12px;
  margin-top: 15px;
  background: var(--lz-tint);
  padding: 14px 16px;
  border-radius: 14px;
  font-size: 14px;
}
.practice-choice > div:first-child {
  flex: 1 1 350px;
}
.practice-choice p {
  color: var(--sub);
  margin-top: 3px;
}
.lz-detail .lz-quote + .lz-note {
  margin-top: 9px;
}
.branch-prompts p {
  color: var(--lz-cta);
}
.lz-report {
  grid-template-columns: minmax(0, 1fr);
}
.prior-advice {
  border-top: 1px solid var(--line);
  padding-top: 12px;
  line-height: 1.65;
}
.prior-advice summary {
  cursor: pointer;
  color: var(--sub);
  font-size: 14px;
}
.rehearsal-comparison .question-again {
  margin: 16px 0 12px;
}
.rehearsal-comparison .pair p {
  white-space: pre-wrap;
  line-height: 1.75;
  font-size: 15px;
}
.rehearsal-comparison .pair small {
  font-weight: 650;
}
.lz-questions {
  background: var(--base);
  scroll-padding-top: 90px;
}

.lz-detail {
  scroll-margin-top: 20px;
  line-height: 1.8;
  min-width: 0;
}
.lz-detail h2 {
  margin-top: 7px;
}
.lz-detail > details summary,
.receipts summary {
  padding-block: 7px;
  min-height: 40px;
  color: var(--lz-cta);
  font-size: 14px;
}
.lz-detail summary:focus-visible {
  outline: 3px solid var(--lz-focus);
  outline-offset: 2px;
}
.submission-label {
  display: inline-block;
}
.lz-detail .lab-choice {
  background: var(--lz-tint);
  border-radius: var(--lz-control);
  padding: 10px 14px;
  gap: 4px 16px;
  margin: 10px 0 14px;
  font-size: 14px;
}
.lab-choice > span {
  flex: 1 1 245px;
}
.lab-choice button,
.lz-report > .lz-row button,
.lz-detail > button {
  min-height: 40px;
}
.lz-detail > p {
  white-space: pre-line;
}
.lz-questions {
  position: sticky;
  top: 15px;
}
.lz-questions span {
  display: -webkit-box;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
  line-clamp: 2;
  overflow: hidden;
}
.comparison,
.receipts {
  border-top: 1px solid var(--line);
  margin-top: 19px;
}
.comparison p {
  margin: 8px 0;
  font-size: 14px;
}
.comparison b {
  margin-right: 8px;
  color: #195952;
}
.pair {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 10px;
  margin: 8px 0;
}
.pair p {
  background: var(--base);
  padding: 12px 15px;
  border-radius: 12px;
  white-space: pre-wrap;
}
.pair p:last-child {
  background: #eaf7f2;
}
.pair small {
  display: block;
  font-size: 14px;
  color: var(--ink);
  margin-bottom: 4px;
}
.lz-detail details.sample {
  background: var(--sky);
  padding: 12px 16px;
  border-radius: 12px;
}
@media (max-width: 800px) {
  .lz-board > header {
    padding-bottom: 16px;
  }
  .lz-board > header .lz-row {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    width: 100%;
  }
  .lz-board > header .lz-row select {
    grid-column: 1 / -1;
    width: 100%;
  }
  .lz-questions {
    position: static;
  }
  .pair {
    grid-template-columns: 1fr;
  }
  .lz-detail .lz-secondary {
    white-space: normal;
  }
  .lab-choice > span {
    flex-basis: 100%;
  }
  .lab-choice button {
    justify-content: center;
    flex: 1 1 auto;
    background: white;
    border: 1px solid var(--lz-line);
    border-radius: var(--lz-compact);
  }
  .review-labs > button {
    width: 100%;
  }
}
</style>
