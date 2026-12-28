<script setup lang="ts">
import { lineLabel } from './lineLabel';
import { computed, defineAsyncComponent, inject, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import {
  ArrowRight,
  ArrowUpRight,
  ChevronRight,
  Code2,
  Download,
  Ellipsis,
  FileText,
  Flag,
  Layers3,
  ListChecks,
  MessagesSquare,
  PencilLine,
  ScrollText,
  Trash2,
} from 'lucide-vue-next';
import { api, type DutyRevision, type CoachingNotes, type Rehearsal, type ReviewAttempt, type ReviewOriginalTurn, type SessionFeedback, type StudioReport } from '../api';
import { post, uid } from './model';
import { reviewError } from './reviewError';
import { caseChanges } from './casefile';
import { sessionIndex } from './sessionIndex';
import type { Gap } from './mind';
import ObservationDemo from './ObservationDemo.vue';
import StudyEvidence from './StudyEvidence.vue';
import ReadingView from './ReadingView.vue';
import SessionBrief from './SessionBrief.vue';
import SessionRecord from './SessionRecord.vue';
import QuotePair from './QuotePair.vue';
import TurnList from './TurnList.vue';
import CodeTabs, { type CodePiece } from './CodeTabs.vue';
import Verdict from './Verdict.vue';
import AnswerSteps from './AnswerSteps.vue';
import { answeredWithHelp, askedOf, covers, sameQuestion, stepsOf, titleOf } from './sameQuestion';
import ReviewCoach from './ReviewCoach.vue';
import PracticeCompare from './PracticeCompare.vue';
import { getCoach, lenses, updateCoach, type CoachItem } from './coach';
import { clipsForAnswer, defaultSession, groupInterviewTurns, replyLabel, reviewPlayback, stageGroups, submissionLabel, type LocalClip } from './reviewTurns';
import RetryAnswer from './RetryAnswer.vue';
import ProbeReview from './ProbeReview.vue';
import LongText from './LongText.vue';
import RichText from './RichText.vue';
import NextTime from './NextTime.vue';
import SessionTools, { type Chosen } from './SessionTools.vue';
const LocalReview = defineAsyncComponent(() => import('../components/DeliveryReview.vue'));
const Retest = defineAsyncComponent(() => import('./IndependentRetest.vue'));
const props = defineProps<{
  mid: string;
  focus: string;
  sid: string;
  clips: LocalClip[];
  online: boolean;
  voice: boolean;
}>();
const emit = defineEmits<{
  again: [question?: Rehearsal];
  echo: [sid: string];
  retell: [gap: Gap];
  revise: [change: DutyRevision];
  work: [id: string, origin: string, sid: string];
  clear: [];
  /** 去看面试官手上的全部材料。 */
  manage: [];
  position: [sid: string, place: string, step: boolean];
  /** 这一场已经删掉。last表示这个投递没有别的场次可看了。 */
  removed: [item: Chosen, last: boolean];
}>();
type View = 'verdict' | 'turns' | 'records';
const data = ref<StudioReport>(),
  session = ref(props.sid),
  focus = ref(''),
  view = ref<View>('verdict');
const exportNotice = ref(''),
  loadFailure = ref(''),
  practiceFailure = ref(''),
  goalFailure = ref(''),
  traceFailure = ref(''),
  busy = ref(false),
  taskId = ref('');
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
const MARKS: Record<string, { text: string; tone: string }> = {
  clear: { text: '讲清了', tone: 'good' },
  partial: { text: '缺关键一步', tone: 'fix' },
  missing: { text: '没答到', tone: 'miss' },
  unsure: { text: '没答出来', tone: 'miss' },
  void: { text: '不计', tone: '' },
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
    .map((t) => ({ ...t, root: t.review, review: byTurn.value.get(t.turn_id) })),
));
const grouped = computed(() => groupInterviewTurns(rows.value));
const stages = computed(() => stageGroups(rows.value, timeline.value));
// 停用、撤回的不评，也不拿去重答和对比。它们仍占一问，编号照旧。
const eligible = computed(() => grouped.value.answered.filter((t) => !t.muted && !t.asked_only));
// 新场次只读取后端有效答序号。旧记录没有序号时按相同规则回放。
const turnLabels = computed(() => Object.fromEntries(rows.value.map(t => {
  if (t.stage_id === 'questions') {
    const order = grouped.value.asked.indexOf(t) + 1;
    return [t.turn_id, order ? '反问' + order : t.decision?.intent === 'no_questions' ? '道别' : '对话记录'];
  }
  const position = t.answer_position === undefined ? grouped.value.answered.indexOf(t) + 1 : t.answer_position;
  return [t.turn_id, position ? '第' + position + '问' : '对话记录'];
})));
// 每一问都有讲评或写明原因；澄清题意和思考停顿不写作答。
function turnFeedback(t: ReviewOriginalTurn): string {
  if (t.premise_slip) return t.summary || '';
  if (rows.value.some(next => !next.retracted && next.correction_of === t.turn_id)) return '这句后来更正过。原话留着给你对照，不算作回答。';
  if (t.retracted) return '当时的反馈有误，已经撤掉了。';
  if (t.withdrawn) return '';
  if (t.muted) return '你停用了这一答，没有评。';
  if (t.review_note || t.asked_only) return t.review_note || '这段话不计入作答。';
  const f = feedback.value[session.value];
  const hit = gradeFor(t.turn_id);
  if (hit) return hit.grade === 'void' ? hit.note : (hit.ran_against && hit.grade === 'clear' ? '讲清了，但有一处和跑出来的不一样' : GRADE_LABELS[hit.grade] || hit.grade) + '。' + hit.note;
  if (t.stage_id === 'questions' || t.next_action === 'wait' || NOT_ANSWERS.includes((t as { decision?: { intent?: string } }).decision?.intent || ''))
    return '';
  if (feedbackPending.value === session.value) return '';
  if (!f) return '';
  const failed = f.failures.find((row) => !row.check && row.turns.includes(t.turn_id));
  return '讲评未生成：' + (failed?.reason || '本场讲评没有覆盖这一轮。');
}
const selected = computed(() => {
  const explicit = rows.value.find((t) => t.turn_id === focus.value);
  if (explicit) return explicit;
  const effective = eligible.value;
  return (
    lead.value ||
    effective.find((t) => t.gaps?.length) ||
    effective[0] ||
    grouped.value.asked[0] ||
    rows.value[0]
  );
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
  if (original?.session_id) visit(original.session_id, original.turn_id);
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
const verdict = computed(() => feedback.value[session.value]);
/** 没有讲评，也不是正在写讲评，才拿当时的旧建议出来。 */
const advised = computed(() => !verdict.value && feedbackPending.value !== session.value);
const earlierAdvice = computed(() =>
  data.value?.historical_session_notes?.filter((entry) => entry.session_id === session.value).at(-1),
);
const priority = computed(() => eligible.value.find((row) => row.turn_id === notes.value?.priority_turn));
/** 最该先重答的那一问：讲评列在第一位的缺口，没有讲评时用旧版建议指的那问。 */
const lead = computed(() => {
  const gap = verdict.value?.points.find((p) => p.kind === 'gap')?.turn_id;
  return gap ? eligible.value.find((row) => row.turn_id === gap) : priority.value;
});
// 偏好加载完成之前先收起建议，避免先展示后发现用户选择了先重答。
const retryFirst = computed(() => (!coachReady.value || preference.value === 'retry_first') && !lead.value?.review?.answers.length);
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
const FIXED_SOURCE = /^https:\/\/(github\.com|atomgit\.com|gitcode\.com|gitee\.com)\/[^/]+\/[^/]+\/blob\/[a-f0-9]{7,64}\//i;
/** 这一问用到的代码：题面或原函数，加上引用过的片段。 */
const quoted = computed<CodePiece[]>(() => {
  const review = selected.value?.review;
  return [
    ...(review?.source_diff ? [{ label: selected.value?.source_check ? '本场原函数' : '本次源码题面', text: review.source_diff, diff: true }] : []),
    ...(review?.sources || []).map((s) => ({
      label: [s.path.split('/').at(-1), lineLabel(s.line_start)].filter(Boolean).join(' · '),
      text: s.excerpt,
      note: s.path,
      ...(s.url && FIXED_SOURCE.test(s.url)
        ? { href: s.url, link: '查看固定版本源码' + (s.line_start ? ' · ' + lineLabel(s.line_start, s.line_end) : '（记录里没有行号）') } : {}),
    })),
  ];
});
/** 一次提交留下的代码：交上去的、助手给的、自己后来改的。 */
const handedIn = (a: ReviewAttempt): CodePiece[] => [
  ...(a.submitted_source ? [{ label: '实际提交的代码', text: a.submitted_source }] : []),
  ...(a.vibe_trace || []).map((p) => ({
    label: (p.provider_status === 'offline_demo' ? '离线演示' : '助手建议') + ' · ' + (p.summary || '查看改动'), text: p.unified_diff, diff: true,
  })),
  ...(a.human_post_edit_diff ? [{ label: '应用后你又改了什么', text: a.human_post_edit_diff, diff: true }] : []),
];
// 后面几问里回头补的话，原样挂在它补的那一问上。
const supplements = computed(() => (data.value?.turns || []).filter(t =>
  t.decision?.supplement_of === selected.value?.turn_id && !!selected.value && !t.retracted && !t.withdrawn));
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
function backup() {
  return run(() => readReport('json'));
}
const entry = computed(() => sessionOptions.value.find((s) => s.sid === session.value));
// 只有一场时没有下拉框，自己起的标题写在页名旁边。
const target = computed(() => [sessions.value.length < 2 && entry.value?.title, timeline.value?.plan?.profile.company, timeline.value?.plan?.profile.role].filter(Boolean).join(' · '));
const spoken = computed(() => rows.value.some((t) => t.interaction_mode === 'voice' || t.interaction_mode === 'video'));
const more = ref(false), moreButton = ref<HTMLButtonElement>();
/** 选了一项、按了Esc或焦点离开，都把菜单收起来。 */
function closeMore(event?: KeyboardEvent | FocusEvent) {
  if (event instanceof FocusEvent && (event.currentTarget as HTMLElement).contains(event.relatedTarget as Node | null)) return;
  if (event instanceof KeyboardEvent && more.value) moreButton.value?.focus();
  more.value = false;
}
const tools = ref<InstanceType<typeof SessionTools>>();
/** 菜单一点就收起，先把焦点还给菜单按钮，弹窗关掉时才有地方可回。 */
function manage(what: 'rename' | 'remove') {
  if (!entry.value) return;
  const { sid, label, title } = entry.value;
  moreButton.value?.focus();
  tools.value?.[what]({ mid: props.mid, sid, label, title });
}
/** 接着看更早的一场，没有更早的就看后面那场。先从页面上拿掉，断网也不会再看到它。 */
async function dropped(item: Chosen) {
  const order = sessions.value, at = order.indexOf(item.sid), next = order[at + 1] || order[at - 1] || '';
  if (data.value) data.value = {
    ...data.value,
    interview_timelines: data.value.interview_timelines.filter((t) => t.session_id !== item.sid),
    turns: data.value.turns.filter((t) => t.session_id !== item.sid),
  };
  emit('removed', item, !next);
  if (!next) return;
  visit(next);
  await load();
}
function diagnostic() {
  traceFailure.value = '';
  const trace = sessionStorage.getItem('lz.trace.' + session.value);
  if (!trace) {
    traceFailure.value = '这个标签页里没有存这场的通话记录。';
    return;
  }
  saveFile('砺知-通话时序.json', trace, 'application/json');
}
function exportSession() {
  return run(() => readReport('session'));
}
function exportAll() {
  return run(() => readReport('all'));
}
type ExportKind = 'session' | 'all' | 'json';
function saveReport(latest: StudioReport, kind: ExportKind) {
  if (kind === 'json') return saveFile('砺知-投递目标记录.json', JSON.stringify(latest, null, 2), 'application/json');
  const ids = kind === 'all' ? sessions.value : [session.value];
  const body = ids.map(id => latest.session_markdown?.[id]).filter(Boolean).join('\n---\n\n');
  if (body) saveFile(kind === 'all' ? '砺知-全部面试复盘.md' : '砺知-面试复盘.md', body);
  else loadFailure.value = '还没有可导出的复盘笔记。';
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
// ---- 三个视图，一次只看一个 ----
const detail = ref<HTMLElement>(), list = ref<InstanceType<typeof TurnList>>(), tabs = ref<HTMLElement>();
const views = computed(() => [
  { id: 'verdict' as const, name: '本场结论', icon: Flag, count: 0 },
  { id: 'turns' as const, name: '逐题回看', icon: MessagesSquare, count: rows.value.length },
  { id: 'records' as const, name: '证据与记录', icon: ScrollText, count: 0 },
]);
// 人点出来的切换要能后退，网址自己对齐的不算一步。
let stepping = false;
function show(next: View) {
  if (view.value === next) return;
  stepping = true;
  view.value = next;
}
function turnTab(event: KeyboardEvent) {
  const ids = views.value.map((v) => v.id), at = ids.indexOf(view.value);
  const to = { ArrowRight: at + 1, ArrowLeft: at - 1, Home: 0, End: ids.length - 1 }[event.key];
  if (to === undefined) return;
  event.preventDefault();
  show(ids[(to + ids.length) % ids.length]);
  void nextTick(() => tabs.value?.querySelector<HTMLElement>('[aria-selected=true]')?.focus());
}
/** 从结论、记录或另一问跳到这一问。retry直接把光标放进重答框。 */
function jump(id: string, retry = false) {
  const near = !!detail.value?.getClientRects().length;
  show('turns');
  list.value?.reveal(id);
  focus.value = id;
  void nextTick(() => {
    if (retry && selected.value?.turn_id === id && retryAnswer.value) return retryAnswer.value.begin();
    const box = detail.value;
    if (!box) return;
    box.focus({ preventScroll: true });
    const { top } = box.getBoundingClientRect();
    const seen = top >= 0 && top < innerHeight * 0.4;
    if (near && seen) return;
    const calm = matchMedia('(prefers-reduced-motion: reduce)').matches;
    if (!seen) box.scrollIntoView({ behavior: near && !calm ? 'smooth' : 'instant', block: 'start' });
    // 到了之后亮一下边框，告诉人看哪里。
    if (!calm) box.animate([{ outline: '2px solid var(--lz-choice-border)' }, { outline: '2px solid transparent' }], { duration: 1200, easing: 'ease-in' });
  });
}
/** 按网址摆好：verdict看结论，records看记录，其余是某一问，空着由这场有什么来定。 */
function arrive(place: string) {
  if (place === 'verdict' || place === 'records') {
    view.value = place;
  } else if (place) {
    view.value = 'turns';
    jump(place);
  } else {
    focus.value = '';
    // 没有连接模型、以前也没讲评过的场次给不出结论，直接看原话。为练某一问开的场次例外，先看练得怎样。
    const drilled = before.value || timeline.value?.plan?.context_selection?.mode === 'practice';
    const judged = props.online || verdict.value || notes.value || drilled;
    view.value = judged && timeline.value?.finished_at && eligible.value.length ? 'verdict' : 'turns';
  }
}
/** 换一场，或者在同一场里前进后退。上一场临时留下的提示都清掉。 */
function visit(sid: string, place = '') {
  if (sid && sid !== session.value && sessions.value.includes(sid)) {
    session.value = sid;
    decision.value = splitMessage.value = goalFailure.value = traceFailure.value = taskId.value = '';
  }
  arrive(place);
}
defineExpose({ visit });
const changes = inject(caseChanges)!;
const materialVersion = ref(0);
let requestId = 0;
onBeforeUnmount(() => requestId++);
watch(changes.revision, () => void readReport('change'), { flush: 'sync' });
const load = () => readReport();
async function readReport(reason?: 'change' | ExportKind) {
  const mine = ++requestId, sid = session.value;
  const exporting = reason && reason !== 'change';
  const first = !data.value;
  loadFailure.value = exportNotice.value = '';
  let latest: StudioReport;
  try {
    latest = await api.getStudioReport(props.mid);
    if (mine !== requestId) return;
    if (latest?.mission?.id !== props.mid) throw Error('返回的复盘不属于这份投递。');
  } catch (e) {
    if (mine !== requestId) return;
    if (reason === 'change') {
      materialVersion.value++;
      data.value = undefined;
    }
    loadFailure.value = (exporting ? '没能核实最新材料，未导出。' : data.value ? '没能更新，现在看到的是上次的内容。' : '暂时无法读取本场复盘。') + reviewError(e);
    return;
  }
  // 广播可能漏收。连笔记里没列出的原始记录也要对过才能下载。
  if (reason && !first && JSON.stringify(latest) === JSON.stringify(data.value)) {
    if (reason !== 'change' && sid === session.value) saveReport(latest, reason);
    return;
  }
  data.value = latest;
  cached.value = {};
  for (const item of [...(data.value.session_notes || []), ...(data.value.retry_notes || [])])
    cached.value[item.retry_id || item.session_id] = item;
  feedback.value = {};
  for (const item of data.value.session_feedback || []) feedback.value[item.session_id] = item;
  if (!session.value || !sessions.value.includes(session.value)) session.value = defaultSession(data.value, sessions.value);
  if (reason && !first) {
    // 材料改动可能让旧讲评失效，刷新时不自动重评。
    materialVersion.value++;
    requested.add(session.value);
    exportNotice.value = '材料有改动，已换成最新的。请确认后再点一次导出。';
  }
  if (first) arrive(props.focus);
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
  if (sid === session.value) splitMessage.value = '已拆开这两段回答，原话都在，以后不再把它们放在一起看。';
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
async function coach(retry?: string, sid = session.value) {
  const key = retry || sid;
  const version = materialVersion.value;
  if (!props.online || pending.value || cached.value[key] || !timeline.value?.finished_at) return;
  pending.value = key;
  delete coachFailures.value[key];
  try {
    const val = await post<CoachingNotes>(
      '/api/studio/report/' + props.mid + '/sessions/' + sid + '/notes' + (retry ? '?retry_id=' + retry : ''),
      {},
    );
    if (version !== materialVersion.value) return;
    if (val.session_id !== sid || val.retry_id !== retry) throw Error('返回的不是这一场的内容，没有采用，原来的回答还在。');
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
  const version = materialVersion.value;
  const current = feedback.value[sid];
  if (!props.online || feedbackPending.value || !timeline.value?.finished_at) return;
  // 只补上次没讲到的问；全部讲完后再点不重复调用模型。
  if (current && !renew && (!redo || !(current.failures.length || current.owed?.some((row) => !row.verdict)))) return;
  feedbackPending.value = sid;
  delete feedbackFailures.value[sid];
  try {
    const val = await post<SessionFeedback>(
      '/api/studio/report/' + props.mid + '/sessions/' + sid + '/feedback' + (renew ? '?renew=true' : redo ? '?retry=true' : ''),
      {},
    );
    if (version !== materialVersion.value) return;
    if (val.session_id !== sid) throw Error('返回的不是这一场的内容，没有采用，原来的回答还在。');
    feedback.value[sid] = val;
    if ((redo || renew) && session.value === sid) await load();
  } catch (e) {
    feedbackFailures.value[sid] = reviewError(e) + ' 问答记录和已有建议不受影响。';
  } finally {
    feedbackPending.value = '';
  }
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
const questions = computed(() => Object.fromEntries(rows.value.map((t) =>
  [t.turn_id, { label: turnLabels.value[t.turn_id], question: titleOf(t) }])));
const answered = computed(() => eligible.value.map((t) => ({ id: t.turn_id, label: turnLabels.value[t.turn_id], question: titleOf(t).slice(0, 40) })));
/** 答完之后面试官说的那句，是追问、提示还是解释。 */
const nextTitle = (t: ReviewOriginalTurn) => (t.stage_id === 'questions' ? '面试官回应' : t.decision?.help?.told ? '面试官先讲了关键的一步' : t.decision?.help?.level ? '面试官接着给了提示' : t.decision?.explain ? '面试官接着作了解释' : '接下来的问题');
// 同一道题答过几次的，讲评和要补的地方合在一条里，点开哪一次都看得到。
const gapFor = (id: string) => verdict.value?.points.find((p) => p.kind === 'gap' && covers(p, id));
const gradeFor = (id: string) => verdict.value?.turns.find((row) => covers(row, id));
/** 结果只标在讲评依据的那一次上，其余几次写明合起来看。 */
const marks = computed(() => Object.fromEntries((revealAdvice.value && verdict.value?.turns || []).flatMap((t) => {
  if (!MARKS[t.grade]) return [];
  const mark = t.ran_against && t.grade === 'clear' ? { text: '有一处和实测不同', tone: 'fix' } : MARKS[t.grade];
  return [...(t.turn_ids || []).map((id) => [id, { text: '合起来看', tone: '' }]), [t.turn_id, mark]];
})));
/** 哪几次是给过提示以后答出来的。 */
const aided = computed(() => rows.value.filter((t) => {
  const row = gradeFor(t.turn_id);
  if (t.asked_only || (!t.assisted && !t.root?.hint)) return false;
  return !row || row.grade === 'clear' || row.grade === 'partial';
}).map((t) => t.turn_id));
const steps = computed(() => selected.value ? stepsOf(sameQuestion(selected.value, eligible.value), eligible.value) : []);
/** 答得好的地方。旧场次没有讲评时，用当时教练留下的那一句。 */
const keeps = computed(() => {
  if (verdict.value) return verdict.value.points.filter((p) => p.kind === 'keep').map((p) =>
    ({ turn_id: p.turn_id, excerpt: p.excerpt + (p.excerpt.length < p.quote.trim().length ? '……' : ''), note: p.note, helped: answeredWithHelp(gradeFor(p.turn_id)), more: gradeFor(p.turn_id)?.more }));
  const n = notes.value;
  if (!advised.value || !n?.strength_turn || !n.strength) return [];
  return [{ turn_id: n.strength_turn, excerpt: n.strength_quote || '', note: n.strength === n.strength_quote ? '' : n.strength, helped: false, more: '' }];
});
// 同一场只给一套评价：有讲评就只看讲评，没有才看当时的教练建议，再没有才看按题意整理的精读。
const readingCards = computed(() => {
  const cards = reading.value?.cards.filter((card) => card.short) || [];
  return reading.value && !verdict.value && !notes.value && cards.length ? { ...reading.value, cards } : undefined;
});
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
  const version = materialVersion.value;
  void loadFeedback().then(() => { if (version === materialVersion.value) return run(load); });
});
const place = computed(() => !selected.value ? '' : view.value === 'turns' ? selected.value.turn_id : view.value);
watch([session, place], () => {
  practiceFailure.value = '';
  if (session.value) emit('position', session.value, place.value, stepping);
  stepping = false;
});
onMounted(() =>
  run(async () => {
    void loadCoach();
    await load();
  }),
);
</script>
<template>
  <main class="lz-board report">
    <header class="lz-split">
      <h1>面试复盘<small v-if="target" :title="target">{{ target }}</small></h1>
      <div class="lz-row">
        <select v-if="sessions.length > 1" aria-label="选择场次" :value="session" :disabled="busy" @change="visit(($event.target as HTMLSelectElement).value)">
          <option v-for="s in sessionOptions" :key="s.sid" :value="s.sid">{{ s.label }}</option>
        </select>
        <button v-if="data?.session_markdown?.[session]" class="lz-secondary" :disabled="busy" @click="exportSession"><Download />导出笔记</button>
        <button class="lz-secondary" @click="emit('again')">准备新面试<ArrowRight /></button>
        <div v-if="data" class="more" @keydown.esc="closeMore" @focusout="closeMore">
          <button ref="moreButton" class="lz-secondary" aria-label="更多操作" title="更多操作" :aria-expanded="more" @click="more = !more"><Ellipsis /></button>
          <div v-if="more" class="lz-menu" @click="closeMore()">
            <button v-if="entry" @click="manage('rename')"><PencilLine />{{ entry.title ? '改标题' : '起个标题' }}</button>
            <button v-if="sessions.length > 1" :disabled="busy" @click="exportAll"><FileText />导出全部场次的笔记</button>
            <button v-if="spoken" @click="diagnostic"><Download />导出本机通话时序</button>
            <button :disabled="busy" @click="backup"><Download />备份原始数据（JSON）</button>
            <button v-if="entry" class="drop" @click="manage('remove')"><Trash2 />删除这一场</button>
          </div>
        </div>
      </div>
    </header>
    <p v-if="exportNotice" class="lz-note" role="status">{{ exportNotice }}</p>
    <p v-if="traceFailure" class="lz-error" role="alert">{{ traceFailure }}</p>
    <div v-if="loadFailure" role="alert" class="lz-error lz-split">
      <span>{{ loadFailure }}</span>
      <button class="lz-secondary" @click="run(load)" :disabled="busy">重新读取复盘</button>
    </div>
    <template v-if="selected">
      <div ref="tabs" class="lz-tabs" role="tablist" aria-label="复盘内容" @keydown="turnTab">
        <button
          v-for="v in views"
          :key="v.id"
          :id="'tab-' + v.id"
          role="tab"
          :aria-selected="view === v.id"
          :aria-controls="'view-' + v.id"
          :tabindex="view === v.id ? 0 : -1"
          @click="show(v.id)"
        >
          <component :is="v.icon" aria-hidden="true" /><span>{{ v.name }}<i v-if="v.count" aria-hidden="true">{{ v.count }}</i></span>
        </button>
      </div>
      <div v-show="view === 'verdict'" id="view-verdict" class="view" role="tabpanel" aria-labelledby="tab-verdict">
        <SessionBrief
          v-if="notes && advised"
          :rows="rows"
          :labels="turnLabels"
          :notes="notes"
          :retry-first="retryFirst"
          :show-advice="showAdvice"
          @jump="jump"
          @toggle-advice="showAdvice = !showAdvice"
        />
        <Verdict
          v-if="timeline?.finished_at && eligible.length"
          :feedback="verdict"
          :questions="questions"
          :rows="eligible"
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
          @reveal="showAdvice = true"
          @browse="show('turns')"
          @revise="(change) => emit('revise', change)"
        />
        <section v-else class="lz-card unjudged">
          <h2>{{ !timeline ? '这是早先的记录，没有整场结论' : timeline.finished_at ? '这场没有可以评的回答，不下结论' : '这场还没结束，结束后这里会给出结论' }}</h2>
          <button class="lz-secondary" @click="show('turns')">逐题回看原话<ArrowRight /></button>
        </section>
        <NextTime v-if="timeline?.finished_at && eligible.length" :mission="mid" :sid="session" :turns="answered" @manage="emit('manage')" />
        <p v-if="practiceFailure" role="alert" class="lz-error">{{ practiceFailure }}</p>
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
            @click="coach(firstAttempt.turn_id, before.session_id)">
            {{ pending === firstAttempt.turn_id ? '正在比对…' : '看两次差在哪' }}<ChevronRight />
          </button>
          <p v-if="coachFailures[firstAttempt.turn_id]" class="lz-error" role="alert">{{ coachFailures[firstAttempt.turn_id] }}</p>
          <div v-if="anchor?.branch" class="pair branch-prompts">
            <p><small>上次的下一问</small>{{ nextQuestion(before) }}</p>
            <p><small>这次的下一问</small>{{ nextQuestion(firstAttempt) }}</p>
          </div>
        </section>
        <template v-if="advised">
          <ReadingView v-if="readingCards" :key="'reading-' + session" :reading="readingCards" :prefer-practice="retryFirst" @jump="jump" />
          <details v-if="earlierAdvice" :key="'prior-' + session" class="lz-card prior-advice">
            <summary>查看旧版建议 · 请先核对后续回答</summary>
            <p class="lz-note">这条旧建议只标出了前面的回答。后面如有更正，请以更正后的原话为准。</p>
            <p>{{ earlierAdvice.priority }}</p>
            <p>{{ earlierAdvice.next_step }}</p>
            <button class="lz-link" @click="jump(earlierAdvice.priority_turn)">回到对应的原话</button>
          </details>
        </template>
        <ProbeReview
          v-if="data?.probes?.[session]"
          :key="'probes-' + session + '-' + materialVersion"
          :mission="mid"
          :sid="session"
          :probes="data.probes[session]"
          :labels="turnLabels"
          @jump="(id) => jump(id)"
          @retell="emit('retell', $event)"
        />
        <section v-if="verdict?.owed?.length && revealAdvice" class="lz-card owed" aria-labelledby="owed-title">
          <h2 id="owed-title">说好复盘再对的</h2>
          <article v-for="o in verdict.owed" :key="o.turn_id">
            <LongText class="lz-quote" :text="o.said" name="你当时说的" />
            <p :class="o.verdict">{{ o.text }}</p>
            <button class="lz-link" @click="jump(o.turn_id)">回看{{ turnLabels[o.turn_id] || '那一问' }}<ArrowRight /></button>
            <button v-if="!o.verdict && online" class="lz-link" :disabled="!!feedbackPending" @click="loadFeedback(true)">再对一次</button>
          </article>
          <p class="lz-note">这是模型的判断，没有真跑过。</p>
        </section>
        <section v-if="practiceGoal" class="lz-card practice-choice" aria-labelledby="goal-title">
          <div>
            <h2 id="goal-title">本场专项 · {{ lenses[practiceGoal.payload.lens] }}</h2>
            <p v-if="practiceGoal.payload.note">{{ practiceGoal.payload.note }}</p>
            <p>回看这场的原话，你觉得已经讲清楚了吗？没有练到也可以保留目标。</p>
          </div>
          <div class="lz-row">
            <button class="lz-secondary" :disabled="busy" @click="completeGoal">已讲清，完成目标</button>
            <button class="lz-link" :disabled="busy" @click="decision = '已保留这项目标，下次可以继续练。'">继续练</button>
          </div>
          <p v-if="goalFailure" role="alert" class="lz-error">{{ goalFailure }}</p>
        </section>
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
        <section v-if="keeps.length && revealAdvice" class="lz-card keeps" aria-labelledby="keeps-title">
          <h2 id="keeps-title">答得好的地方</h2>
          <ul>
            <li v-for="(p, i) in keeps" :key="i">
              <q v-if="p.excerpt">{{ p.excerpt }}</q>
              <p v-if="p.note">{{ p.note }}</p>
              <p v-if="p.more" class="lz-note">还可以补一句：{{ p.more }}</p>
              <p v-if="p.helped"><span class="aided">提示后答出</span></p>
              <button class="lz-link" @click="jump(p.turn_id)">回看{{ turnLabels[p.turn_id] }}<ArrowRight /></button>
            </li>
          </ul>
        </section>
        <div class="next-steps">
          <section v-if="reading?.next_practice?.kind === 'independent'" class="lz-card">
            <h2>换一道没见过的题</h2>
            <p>{{ reading.next_practice.reason }}</p>
            <button class="lz-secondary" @click="followRecommendation">试一道新题<ArrowRight /></button>
          </section>
          <section v-if="timeline?.finished_at && eligible.length" class="lz-card">
            <h2>你走之后，他们会怎么说你</h2>
            <p>请三位没看过简历的人听完这场，看你最在意的事有几件被带了出去。</p>
            <button class="lz-secondary" @click="emit('echo', session)">请他们听这一场<ArrowRight /></button>
          </section>
        </div>
      </div>
      <div v-show="view === 'turns'" id="view-turns" class="lz-report lz-cols review" role="tabpanel" aria-labelledby="tab-turns">
        <TurnList
          ref="list"
          :key="session"
          :rows="rows"
          :stages="stages"
          :labels="turnLabels"
          :marks="marks"
          :aided="aided"
          :current="selected.turn_id"
          :busy="busy"
          @pick="jump"
          @follow="focus = $event"
        />
        <article
          class="lz-card lz-detail"
          ref="detail"
          tabindex="-1"
          aria-labelledby="review-question"
          @focusin="focus = selected.turn_id"
          @pointerdown="focus = selected.turn_id"
        >
          <small class="lz-note">{{ [turnLabels[selected.turn_id], selected.host || '面试官', selected.stage_title].filter(Boolean).join(' · ') }}</small>
          <h2 id="review-question" v-if="selected.stage_id === 'questions'">候选人反问 · {{ replyLabel(selected) }}</h2>
          <h2 id="review-question" v-else>{{ titleOf(selected) }}</h2>
          <p v-if="!steps.length && selected.root?.asked" class="lz-note">面试官当时这样问：{{ askedOf(selected) }}</p>
          <h3>{{ selected.stage_id === 'questions' ? '我的原话' : steps.length > 1 ? `这道题你答了${steps.length}次` : selected.first_said ? '更正后的回答' : '当时的回答' }}<span v-if="aided.includes(selected.turn_id)" class="aided">提示后答出</span></h3>
          <AnswerSteps v-if="steps.length" :steps="steps" :current="selected.turn_id" :labels="turnLabels" @jump="(id) => jump(id)" />
          <p v-else-if="selected.withdrawn" class="lz-note">{{ selected.stage_id === 'questions' ? '这一问你撤回了，原话不再显示。' : '这一答你撤回了，原话不再显示，也不评。' }}</p>
          <p v-else class="lz-quote">{{ selected.answer }}</p>
          <p v-if="selected.first_said" class="lz-note">讲评按你更正后的说法来。当时说的是：{{ selected.first_said }}</p>
          <template v-if="supplements.length">
            <h3>后来补充</h3>
            <p v-for="t in supplements" :key="t.turn_id" class="lz-quote">{{ t.control_text }}</p>
          </template>
          <button v-if="corrected" class="lz-link" @click="jump(corrected.turn_id)">
            这句话已更正，查看新回答 <ArrowUpRight />
          </button>
          <button v-if="original" class="lz-link" @click="jump(original.turn_id)">更正前的原答 <ArrowUpRight /></button>
          <template v-if="revealAdvice && turnFeedback(selected)"
            ><h3><ListChecks />{{ steps.length > 1 ? '这道题的讲评' : '这一问的讲评' }}</h3>
            <p>{{ turnFeedback(selected) }}</p>
            <p v-if="gradeFor(selected.turn_id)?.more" class="lz-note">还可以补一句：{{ gradeFor(selected.turn_id)!.more }}</p>
            <p v-if="gradeFor(selected.turn_id)?.withdrawn" class="lz-note">原来列过一处要补的，对着原话复核后撤下了。</p></template
          >
          <p v-else-if="!verdict && selected.summary && selected.stage_id !== 'questions'" class="told">{{ selected.summary }}</p>
          <div v-if="revealAdvice && gapFor(selected.turn_id)" class="turn-gap">
            <p><b>缺什么</b>{{ gapFor(selected.turn_id)!.note }}</p>
            <p><b>今晚做</b>{{ gapFor(selected.turn_id)!.practice }}</p>
            <p v-if="gapFor(selected.turn_id)!.say"><b>可以这样说</b>{{ gapFor(selected.turn_id)!.say }}</p>
          </div>
          <RetryAnswer
            v-if="eligible.includes(selected)"
            :key="selected.turn_id"
            ref="retryAnswer"
            :mid="mid"
            :sid="session"
            :turn="selected.turn_id"
            :prompt="[selected.question, selected.root?.question].includes(selected.review?.practice_prompt) ? '' : selected.review?.practice_prompt"
            :voice="voice"
            :sample-after="revealAdvice && preference === 'retry_first' && priority?.turn_id === selected.turn_id ? notes?.example : null"
            :has-retry="!!selected.review?.answers.length"
            @saved="afterRetry"
          />
          <article v-for="(a, i) in selected.review?.answers" :key="a.id" class="comparison">
            <h3>第{{ i + 1 }}次重答</h3>
            <div class="pair">
              <p><small>原答</small>{{ selected.answer }}</p>
              <p><small>重答</small>{{ a.answer }}</p>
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
          <template v-if="selected.followup_question"
            ><h3><MessagesSquare />{{ nextTitle(selected) }}</h3>
            <p><RichText :text="selected.followup_question" /></p></template
          >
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
          <template v-if="quoted.length">
            <h3 v-if="!selected.source_check"><Code2 />这一问用到的代码</h3>
            <CodeTabs :key="selected.turn_id" :pieces="quoted" name="这一问用到的代码" />
          </template>
          <p v-if="!selected.runs.length && (selected.challenge_left || selected.challenge_declined)">这一问的实战没有提交，不算失败。</p>
          <p v-if="selected.runs.some(run => run.originId === selected.turn_id)" class="lz-note">
            这次实战是从这一问开始的。之后没有接着聊，提交的结果留在这里。
          </p>
          <section v-for="{receipt} in receiptOnly" :key="receipt.attempt_id" class="receipts">
            <h3><Code2 />面试实战 · 判题回执</h3>
            <p>{{ receipt.question }}</p>
            <p class="lz-note">这场只留下了判题结果，看不到提交的代码。</p>
          </section>
          <section v-if="attempts.length" class="receipts">
            <h3><Code2 />实际提交</h3>
            <article v-for="a in attempts" :key="a.id" class="submission">
              <p class="submission-head">
                <b>{{ a.title }}</b>
                <span :data-passed="a.execution === 'completed' && !!a.passed">{{ a.execution !== 'completed' ? '未完成' : a.passed ? '通过' : '未通过' }}<template v-if="a.total_count"> · {{ a.passed_count }}/{{ a.total_count }}</template></span>
                <small>{{ submissionLabel(a) }}</small>
              </p>
              <p>{{ a.feedback }}</p>
              <p v-if="a.hidden_summary">隐藏用例通过 {{ a.hidden_summary.passed }} / {{ a.hidden_summary.total }}</p>
              <p v-if="a.provided_advice">收到{{ a.provided_advice }}条文字建议。</p>
              <template v-for="check in a.tests" :key="check.name">
                <p v-if="check.expected_preview != null && check.actual_preview != null">{{ check.name }} · 预期 {{ check.expected_preview }}，实际 {{ check.actual_preview }}</p>
              </template>
              <p v-if="a.provided_proposals">
                助手提供{{ a.provided_proposals }}份方案，应用到编辑器{{ a.applied_proposals || 0 }}份。
              </p>
              <CodeTabs :pieces="handedIn(a)" :name="(a.title || '这次提交') + '的代码'" />
            </article>
          </section>
          <section v-if="canDrill || coachError || canKeep && eligible.includes(selected)" class="carry-on">
            <h3><ArrowRight />接着练这一问</h3>
            <div v-if="canDrill" class="lz-row drill-links">
              <button class="lz-link" @click="rehearse()">用这题加练3分钟 <ArrowRight /></button>
              <button v-if="!anchor" class="lz-link" @click="rehearse(true)">从这里再面 <ArrowRight /></button>
            </div>
            <p class="lz-note" v-if="canDrill && !anchor">从这里再面时，面试官只看原题之前的对话和这次的新回答。</p>
            <ReviewCoach
              v-if="canKeep && eligible.includes(selected)"
              :key="selected.turn_id + related.length"
              :mid="mid"
              :labels="turnLabels"
              :source="selected"
              :related="priority === selected ? related : []"
              :located="!!notes?.insight?.support_turn"
              :items="coachItems"
              @jump="jump"
              @saved="savedItem"
            />
            <p role="status" class="decision" v-if="splitMessage">{{ splitMessage }}</p>
            <p class="lz-error" role="alert" v-if="coachError">
              {{ coachError }}
              <button class="lz-link" @click="loadCoach">重试读取</button>
            </p>
          </section>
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
            <p class="lz-note">这道题没有对应的编程题。你可以自己选一道，结果单独记。</p>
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
      <div v-show="view === 'records'" id="view-records" class="view" role="tabpanel" aria-labelledby="tab-records">
        <SessionRecord :key="session" :rows="rows" :stages="stages" :labels="turnLabels" :timeline="timeline" :no-slip="data?.probes?.[session]?.slip?.asked === false" @jump="jump" />
        <section v-if="timeline?.finished_at && verdict && (notes?.insight?.support_turn || online && eligible.length > 1)" class="lz-card" aria-labelledby="pair-title">
          <div class="lz-split">
            <div>
              <h2 id="pair-title">前后两次说法</h2>
              <p v-if="!notes?.insight?.support_turn" class="lz-note">{{ notes ? '没有找到需要放在一起核对的两处。' : '找出你在这场里前后说法可能对不上的两处，把原话摆在一起。' }}</p>
            </div>
            <button v-if="!notes" class="lz-secondary" :disabled="!!pending" @click="coach()">{{ pending === session ? '正在对照…' : coachFailures[session] ? '重新对照' : '对照前后回答' }}</button>
          </div>
          <QuotePair v-if="notes?.insight?.support_turn" class="said-twice" :notes="notes" :rows="rows" :labels="turnLabels" @jump="jump" />
          <p v-if="coachFailures[session]" class="lz-error" role="alert">{{ coachFailures[session] }}</p>
        </section>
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
        <StudyEvidence v-if="data && reading" :key="'evidence-' + session" :report="data" :sid="session" :labels="turnLabels" @jump="jump" />
        <LocalReview v-if="session && eligible.some(t => t.interaction_mode === 'voice' || t.interaction_mode === 'video')"
          :key="'local-' + session" :session-id="session" :items="eligible" />
      </div>
    </template>
    <div class="lz-card nothing" v-else-if="!loadFailure" role="status">
      <p>{{ busy ? '正在读取面试记录…' : entry ? '本场还没有已提交的回答。' : '这个投递还没有面试记录。' }}</p>
      <button v-if="!busy && entry" class="lz-link" @click="manage('remove')"><Trash2 />删除这一场</button>
    </div>
    <SessionTools ref="tools" @renamed="load" @removed="dropped" />
  </main>
</template>
<style scoped>
.report > header h1 { display: flex; align-items: baseline; min-width: 0; white-space: nowrap; }
h1 small { min-width: 0; margin-left: 12px; overflow: hidden; color: var(--lz-sub); font-size: 14px; font-weight: 400; letter-spacing: 0; text-overflow: ellipsis; }
.report > header .lz-row { flex-wrap: nowrap; }
.report > header select { max-width: clamp(200px, 100vw - 790px, 380px); text-overflow: ellipsis; }
.more { position: relative; }
.lz .more > .lz-secondary { justify-content: center; width: 42px; padding-inline: 0; }
.lz .lz-menu .drop { color: var(--lz-error); }
.nothing { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 8px 16px; margin-top: 12px; }
.nothing p { margin: 0; }
.report > .lz-tabs { margin: 6px 0 18px; }
.lz-tabs > button { --room: 34px; }
.lz-tabs > button:has(i) { --room: 64px; }
.view { display: grid; grid-template-columns: minmax(0, 1fr); gap: 14px; }
.view > p { margin: 0; }
.lz .view > .lz-card h2 { margin: 0; font-size: 18px; }
.unjudged { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px 24px; }
.lz .view > .reading-view { margin: 0; }
.keeps ul { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 300px), 1fr)); gap: 14px 30px; margin: 12px 0 0; padding: 0; list-style: none; }
.keeps li { min-width: 0; line-height: 1.7; overflow-wrap: anywhere; }
.keeps q { display: block; padding-left: 12px; border-left: 3px solid var(--lz-success); font-weight: 600; quotes: '“' '”'; }
.keeps p { margin-top: 4px; color: var(--lz-ink-2); font-size: 14px; }
.lz .keeps .aided { margin-left: 0; }
.keeps .lz-link { min-height: 36px; }
.owed article { margin-top: 12px; line-height: 1.7; }
.owed article + article { padding-top: 12px; border-top: 1px solid var(--line); }
.owed article p { margin: 6px 0 0; }
.owed .right { color: var(--lz-success); }
.owed .wrong { color: var(--lz-warning); }
.owed .lz-link + .lz-link { margin-left: 14px; }
.owed > .lz-note { margin-top: 10px; }
.next-steps { display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 340px), 1fr)); gap: 14px; }
.next-steps:empty { display: none; }
.next-steps .lz-card { display: flex; flex-direction: column; align-items: flex-start; gap: 6px; }
.lz .next-steps h2 { margin: 0; font-size: 18px; }
.next-steps p { margin-bottom: 8px; color: var(--sub); }
.next-steps .lz-secondary { margin-top: auto; }
.said-twice { margin-top: 12px; }
.boundary-review { overflow-wrap: anywhere; }
.boundary-review p { margin-block: 8px; }
.boundary-review .lz-link { min-height: 40px; text-align: left; }
.prior-advice { line-height: 1.7; }
.prior-advice summary, .boundary-review summary { color: var(--lz-accent); font-size: 14px; cursor: pointer; }
.prior-advice p { margin-top: 8px; }
.decision { margin-top: 12px; color: var(--lz-success); font-size: 14px; }
.practice-choice { display: flex; flex-wrap: wrap; align-items: center; gap: 12px 24px; }
.practice-choice > div:first-child { flex: 1 1 300px; }
.practice-choice p { margin-top: 4px; color: var(--sub); }
.rehearsal-comparison .question-again { margin: 12px 0; }
.rehearsal-comparison .pair p { font-size: 15px; line-height: 1.75; }
.branch-prompts p { color: var(--lz-ink-2); }
.pair { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; margin: 8px 0; }
.pair p { padding: 12px 15px; border-radius: var(--lz-control); background: var(--lz-tint); white-space: pre-wrap; overflow-wrap: anywhere; }
.pair p:last-child { background: var(--lz-success-bg); }
.pair small { display: block; margin-bottom: 4px; color: var(--lz-ink-2); font-size: 13px; font-weight: 600; }

/* 逐题回看：左边选，右边看。 */
.lz-detail { min-width: 0; line-height: 1.8; overflow-wrap: anywhere; outline-offset: 2px; scroll-margin-top: 15px; }
.lz-detail:focus-visible { outline: none; }
.lz .lz-detail h2 { margin: 4px 0 0; font-size: 20px; line-height: 1.5; }
.lz-detail > p { white-space: pre-line; }
.lz-detail > .told { margin-top: 10px; }
.lz-detail > button { min-height: 40px; }
.turn-gap { margin-top: 8px; padding: 12px 16px; border-radius: var(--lz-control); background: var(--lz-tint); }
.turn-gap p + p { margin-top: 6px; }
.turn-gap b { margin-right: 8px; color: var(--lz-accent); }
.comparison, .receipts, .carry-on, .review-labs { margin-top: 20px; border-top: 1px solid var(--line); }
.comparison p { margin: 8px 0; font-size: 14px; }
.comparison b { margin-right: 8px; color: var(--lz-success); }
.submission + .submission { margin-top: 14px; padding-top: 14px; border-top: 1px dashed var(--line); }
.submission p { font-size: 14px; }
.submission-head { display: flex; flex-wrap: wrap; align-items: baseline; gap: 2px 12px; }
.lz .submission-head b { font-size: 15px; }
.submission-head span { color: var(--lz-warning); font-variant-numeric: tabular-nums; }
.submission-head [data-passed='true'] { color: var(--lz-success); }
.submission-head small { color: var(--sub); font-size: 13px; }
.lz-detail .drill-links { gap: 3px 18px; margin: 0; }
.drill-links button { min-height: 40px; }
.lz-detail .lab-choice { gap: 4px 16px; margin: 10px 0 14px; padding: 10px 14px; border-radius: var(--lz-control); background: var(--lz-tint); font-size: 14px; }
.lab-choice > span { flex: 1 1 245px; }
.lab-choice button { min-height: 40px; }
.lz .aided { margin-left: 10px; padding: 2px 9px; border-radius: 8px; background: var(--lz-sky); color: var(--lz-accent); font-size: 13px; font-weight: 500; }
.elective-select { min-height: 42px; margin: 10px 0; }

@media (min-width: 801px) {
  .lz .view > .reading-view { padding: 26px; }
}
@media (min-width: 1000px) {
  .lz .report > header { flex-wrap: nowrap; }
}
@media (max-width: 800px) {
  .lz .report > header h1 { margin-bottom: 6px; font-size: 1.4rem; }
  .report > header .lz-row { flex-wrap: wrap; gap: 8px; width: 100%; }
  .report > header .lz-row > select { flex: 1 0 100%; max-width: none; }
  .report > header .lz-row > button { flex: 1; }
  .report > .lz-tabs { margin-bottom: 14px; }
  .pair { grid-template-columns: 1fr; }
  .lab-choice > span { flex-basis: 100%; }
  .lz .lab-choice button { flex: 1 1 auto; justify-content: center; border: 1px solid var(--line); border-radius: var(--lz-compact); background: var(--lz-paper); }
  .review-labs > button { width: 100%; white-space: normal; }
}
</style>
