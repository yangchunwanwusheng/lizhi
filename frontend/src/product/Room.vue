<script setup lang="ts">
import { latestStageAnswer, type LocalClip } from './reviewTurns';
import { computed, defineAsyncComponent, nextTick, onMounted, onBeforeUnmount, ref, shallowRef, watch } from 'vue';
import {
  ArrowRight,
  CalendarDays,
  PencilLine,
  ChevronDown,
  Clock,
  Code2,
  Ellipsis,
  Keyboard,
  Lightbulb,
  Mic,
  MicOff,
  NotebookPen,
  Pause,
  PhoneOff,
  Play,
  Send,
  Video,
  Volume2,
} from 'lucide-vue-next';
import {
  api,
  HttpError,
  type InterviewMode,
  type InterviewSession,
  type QuestionBasis,
  type StageControlAction,
  type StudioState,
  type StageAnswer,
  type CheckProgress,
  type SourcePrediction,
} from '../api';
import { current, errText, uid, post } from './model';
import { isFiller } from './turnPace';
import type { InterviewCallBridge } from '../workbench';
import { useCall } from './useCall';
import { useLocalDelivery } from './useLocalDelivery';
import { beforeAnswer, effectiveAnswers } from './reviewTurns';
import RepositoryShelf from './RepositoryShelf.vue';
import ObservationDemo from './ObservationDemo.vue';
import BoundaryPanel from './BoundaryChoice.vue';
import type { BoundaryChoice } from '../api';
import CallWave from './CallWave.vue';
import ThemePicker from './ThemePicker.vue';
import { readDraft, writeDraft as storeDraft } from './draft';
import InterviewBrand from '../components/InterviewBrand.vue';
import SpeechTag from './SpeechTag.vue';
import CheckCard from './CheckCard.vue';
import { checkKey, toldNow, watchChecks } from './livecheck';
import { PLACE, plainDiff } from './probeDiff';
import { clip as shorten, hintLabel, hintLevel, lastSpot, materialNames, onCode, openingWords, progress, replanLine, speaking, tempoLine } from './guide';
const Notebook = defineAsyncComponent(() => import('./Notebook.vue'));
const props = defineProps<{
  state: StudioState;
  prefs: { mode: InterviewMode; record: boolean };
  voice: boolean;
  ai: boolean;
  reload: () => Promise<StudioState>;
}>();
const emit = defineEmits<{
  report: [sid: string];
  clip: [clip: LocalClip];
  work: [id: string];
  home: [];
}>();
// 交卷后先不换画面，等面试官开口时题面和声音一起出来。
const held = shallowRef<StudioState>();
// 面试官出声前本人又接着说：指着刚交的那一答，画面留在原来那一问，说完再连起来重交。
const extending = shallowRef<{ turn: string; said: string; playbacks?: StageAnswer['voice_playbacks'] }>();
const shown = computed(() => held.value ?? beforeAnswer(props.state, extending.value?.turn));
const session = computed(() => shown.value.interview_session!),
  agenda = computed(() => session.value.agenda!);
// 排查问题用的菜单项不给学生看；本机设了lz.debug才出现。
const debug = !!readDraft('lz.debug');
const mid = props.state.mission.id,
  sid = session.value.session_id;
const turnsOf = (state: StudioState) => state.counterfactual_turns.filter((t) => t.session_id === sid && !t.retracted);
const turns = computed(() => turnsOf(shown.value));
const now = computed(() => current(session.value, turns.value));
const numberedTurns = computed(() => effectiveAnswers(turns.value));
const probe = computed(() =>
  now.value.stage.id === 'project'
    ? now.value.stage.probe || props.state.scan_result?.counterfactual_probes?.[0]
    : undefined,
);
const codeInPlay = computed(() => onCode(turns.value, now.value.stage.id, probe.value?.symbol?.split('.').at(-1)));
const sourceLines = computed(() => plainDiff(probe.value?.unified_diff || probe.value?.before_code || '', probe.value?.line_start));
const lastStage = computed(() => agenda.value.index === agenda.value.plan.stages.length - 1);
const checking = ref<HTMLDialogElement>();
const basisDialog = ref<HTMLDialogElement>();
const basis = shallowRef<QuestionBasis>();
const basisError = ref('');
let basisRequest = 0;
function clearBasis() {
  basisRequest++;
  basis.value = undefined;
  basisError.value = '';
}
watch(() => session.value.revision, () => {
  basisDialog.value?.close();
  clearBasis();
});
async function showBasis() {
  call.disarm();
  moreControls.value = false;
  clearBasis();
  const requestId = basisRequest;
  const revision = session.value.revision;
  const id = now.value.questionId;
  basisDialog.value?.showModal();
  try {
    const card = await api.questionBasis(mid, sid, revision);
    if (requestId !== basisRequest || session.value.revision !== revision) return;
    if (card.question_id !== id) {
      basisError.value = '题目已经换了，关掉再看一次。';
      return;
    }
    basis.value = card;
  } catch (e) {
    if (requestId === basisRequest) basisError.value = errText(e);
  }
}
const prediction = ref<'pass' | 'fail'>();
const eligibleCheck = computed(
  () =>
    agenda.value.plan.live &&
    !extending.value &&
    probe.value?.assessment_snapshot &&
    ['project_example', 'source_run'].includes(probe.value.mutation_type) &&
    !turns.value.some((t) => t.stage_id === 'project' && !t.control),
  );
const previousCheck = computed(() => now.value.last?.source_check);
const boundaryTurn = computed(() => {
  const current = turns.value.at(-1);
  if (now.value.stage.id !== 'project' || current?.stage_id !== 'project') return;
  return current;
});
function focusBoundary() {
  call.interrupt();
  call.disarm();
  cancelPreparation();
}
async function decideBoundary(choice: BoundaryChoice) {
  if (busy.value || paused.value || unconfirmed.value || draft.value.trim() || offered.value) return;
  focusBoundary();
  const packet: StageAnswer = {
    session_id: sid, expected_revision: session.value.revision, client_submission_id: uid(),
    boundary_choice: choice, answer: '核对本轮解释', interaction_mode: 'text',
  };
  await task(choice.action === 'verify' ? '正在核对输入…' : '正在记录选择…', async () => {
    await api.answerStage(mid, packet);
    await props.reload();
  });
}
let checkMuted = false;
function openCheck() {
  if (!eligibleCheck.value || busy.value || paused.value || unconfirmed.value) return;
  call.interrupt();
  call.disarm();
  if (mic.value && !muted.value) {
    call.mute();
    checkMuted = true;
  }
  checking.value?.showModal();
}
function closeCheck() {
  checking.value?.close();
  if (checkMuted && muted.value) call.mute();
  checkMuted = false;
}
function verify() {
  if (!prediction.value || !probe.value?.assessment_snapshot) return;
  const source_check = {
    prediction: prediction.value,
    snapshot: probe.value.assessment_snapshot,
    consent: true,
  } as const;
  closeCheck();
  void sendAnswer(source_check);
}
const mode = ref<InterviewMode>(props.prefs.mode),
  busy = ref(''),
  issue = ref(''),
  more = ref(false),
  confirm = ref(''),
  editing = ref(false);
const askVoice = ref(false),
  wantsRecording = ref(props.prefs.record),
  video = ref<HTMLVideoElement>();
const recordSelection = ref(false);
const decision = ref<HTMLDialogElement>();
const historyButton = ref<HTMLButtonElement>();
const moreButton = ref<HTMLButtonElement>();
const answerBox = ref<HTMLTextAreaElement>();
function closeDecision() {
  askVoice.value = false;
  confirm.value = '';
}
watch(
  [askVoice, confirm],
  ([ask, action]) => {
    if (!ask && !action) {
      decision.value?.close();
      return;
    }
    if (ask) recordSelection.value = wantsRecording.value;
    call.disarm();
    more.value = showConversation.value = false;
    decision.value?.showModal();
  },
  { flush: 'post' },
);
function closePopovers(event: Event) {
  const target = event.target as Element;
  if (!target.closest('.live-history, .conversation-link')) showConversation.value = false;
  if (!target.closest('.lz-menu, .more-button')) more.value = false;
  if (!target.closest('.room-controls')) {
    moreControls.value = false;
    controlChoice.value = '';
  }
}
function escapePopover() {
  if (showBook.value && !more.value && !showConversation.value && !moreControls.value) return closeBook();
  moreControls.value = false;
  controlChoice.value = '';
  if (more.value) moreButton.value?.focus();
  else if (showConversation.value) historyButton.value?.focus();
  more.value = showConversation.value = false;
}
const paused = computed(() => session.value.status === 'paused');
const offered = computed(
  () =>
    now.value.last?.next_action === 'challenge' &&
    !now.value.last.challenge_declined &&
    !now.value.last.challenge_receipt &&
    !now.value.last.challenge_left,
);
const draftKey = computed(() => 'lz.draft.' + sid + '.' + session.value.revision);
function writeDraft(key: string, text?: string) {
  if (!storeDraft(key, text)) notice.value = '无法在本机保存草稿，刷新前请先复制。';
}
const unconfirmed = ref(readDraft(draftKey.value + '.pending'));
const previousDraft = ref(!!unconfirmed.value && readDraft(draftKey.value + '.previous') === '1');
function keepUnconfirmed(text: string, previous = false) {
  unconfirmed.value = text;
  previousDraft.value = !!text && previous;
  writeDraft(draftKey.value + '.pending', text);
  writeDraft(draftKey.value + '.previous', previousDraft.value ? '1' : '');
}
const workKey = 'lz.workdraft.' + sid;
const workDraft = ref(readDraft(workKey));
watch(workDraft, (value) => writeDraft(workKey, value), { flush: 'sync' });
// 交上去还没换到下一问就刷新了，回来时结果已经到了：那之后又说的话，从旧草稿里接回来。
for (let back = 1; back <= 3 && !readDraft(draftKey.value); back++) {
  const key = 'lz.draft.' + sid + '.' + (session.value.revision - back), last = turns.value.at(-1);
  let sent;
  try {
    sent = JSON.parse(readDraft(key + '.submission') || '{}');
  } catch {
    continue;
  }
  if (typeof sent?.said !== 'number' || !last?.turn_id || sent.client_submission_id !== last.client_submission_id) continue;
  const text = readDraft(key).trim();
  if (!isFiller(text.slice(sent.said))) {
    writeDraft(draftKey.value, text);
    writeDraft(draftKey.value + '.continues', last.turn_id);
  }
  removeDraft(key);
}
const draft = ref(readDraft(draftKey.value));
const savedExtension = readDraft(draftKey.value + '.continues');
if (savedExtension && savedExtension === turns.value.at(-1)?.turn_id) {
  const half = turns.value.at(-1)!;
  extending.value = { turn: savedExtension, said: half.control_text || half.answer };
}
// 思考和撤回不进入后端有效回答。更正入口与草稿恢复必须用同一个有效目标。
const lastSubmitted = computed(() => latestStageAnswer(turns.value, now.value.stage.id));
const savedCorrection = readDraft(draftKey.value + '.correction');
const correction = ref(savedCorrection && savedCorrection === lastSubmitted.value?.turn_id ? savedCorrection : undefined);
const correctedTurn = computed(() =>
  correction.value ? turns.value.find((t) => t.turn_id === correction.value) : undefined,
);
const displayedQuestion = computed(() => correctedTurn.value?.question || now.value.question);
// 问之前先接的那几句用小字单列，题目仍是最醒目的那句。
const leadIn = computed(() => (correctedTurn.value ? ''
  : openingWords(displayedQuestion.value, turns.value.filter((t) => t.followup_question === displayedQuestion.value).at(-1), now.value.stage.lead_in)));
// 面试官这句是提示、解释、换了个说法，还是提问。换成题面时标在题面上方，只是插一句时另起一块，原题不动。
const speech = computed(() => (correctedTurn.value ? undefined : speaking(turns.value, now.value.stage.id, now.value.stage.lead_in)));
const aside = computed(() => (speech.value && speech.value.text !== now.value.question ? speech.value : undefined));
const hinted = computed(() => (correctedTurn.value ? 0 : hintLevel(turns.value, now.value.stage.id)));
const firstHint = computed(() => hinted.value > 0 && turns.value.filter((t) => t.decision?.help?.level).length === 1);
const where = computed(() => progress(session.value));
// 刚重排过时间就说一句，到下一轮为止。刷新后不再重复，本子里还查得到。
const replanned = shallowRef<{ line: string; at: number }>();
watch(() => session.value.replans?.length || 0, (count, before) => {
  if (count > before) replanned.value = { line: replanLine(session.value.replans!.at(-1)), at: turns.value.length };
});
// 反问和道别时面试官不再出题，快慢的提示跟着收起。
const shift = computed(() => (replanned.value?.at === turns.value.length && replanned.value.line)
  || (now.value.stage.id === 'questions' ? '' : tempoLine(turns.value.at(-1)?.decision?.tempo)));
// 当场核对：开场时留着这一项才去问。旁边只说正在核对哪一句，结论等面试官说出来再摆。
const told = computed(() => (correctedTurn.value ? undefined : toldNow(turns.value)));
const checks = shallowRef<CheckProgress['items']>([]);
const verifying = computed(() => (paused.value ? undefined : checks.value.filter((c) => !turns.value.some((t) => t.live_check?.id === c.id)).at(-1)));
const checkWatch = watchChecks(() => api.interviewChecks(mid, sid), (items) => (checks.value = items));
if (readDraft(checkKey(sid)) === '1')
  watch(() => turns.value.filter((t) => t.answer && !t.control).at(-1)?.turn_id, (id) => id && checkWatch.start(), { immediate: true });
onBeforeUnmount(checkWatch.stop);
// 离开再回来，先说上次聊到哪。答了新的一句就收起。
const cameBackAt = ref(turns.value.length || -1);
const spot = computed(() => lastSpot(turns.value, agenda.value.plan.stages));
const habits = computed(() => session.value.approaches || []);
const showBook = ref(false);
const bookButton = ref<HTMLButtonElement>();
function closeBook() {
  showBook.value = false;
  bookButton.value?.focus();
}
const asking = computed(() => now.value.stage.id === 'questions' && !correction.value);
const replyLabels = { posting: '来自岗位说明', company: '来自公司背景', hypothetical: '模拟示例', unknown: '待向招聘方确认' };
// ---- 现场控制条 ----
// 按钮只表达意图，不代替回答：常用三项常驻，其余收起；需要选择的动作先展开选项。
const moreControls = ref(false);
const controlChoice = ref<'' | 'role' | 'project'>('');
const roleCorrection = ref('');
// 重听要先落一条控制事件。请求期间按钮不显示“重听”，避免把“还没开始播”误认成“已播完”。
const relistening = ref(false);
const projects = computed(() => agenda.value.plan.material.dossier?.projects || []);
const controlsOpen = computed(() =>
  agenda.value.plan.live && !asking.value && !paused.value && !session.value.challenge &&
  session.value.status === 'running',
);
let controlError: unknown;
async function control(
  action: StageControlAction,
  choice: { ownership?: 'teammate' | 'excluded'; project_index?: number; responsibility?: string; repository_scan?: string } = {},
) {
  if (!controlsOpen.value || busy.value || offered.value || extending.value) return false;
  if (unconfirmed.value && action === 'change_topic') {
    notice.value = '还有一段话没确认，先决定要不要加进草稿，再换题。';
    return false;
  }
  const trigger = document.activeElement instanceof HTMLButtonElement ? document.activeElement : undefined;
  const key = draftKey.value;
  call.disarm();
  call.takePartial();
  cancelPreparation();
  moreControls.value = false;
  controlChoice.value = '';
  controlError = undefined;
  if (action === 'repeat') relistening.value = true;
  let reply: string | undefined;
  let moved = false;
  await task(
    '正在处理…',
    async () => {
      call.mark('control_' + action);
      try {
        const turn = await api.stageControl(mid, {
          session_id: sid,
          expected_revision: session.value.revision,
          client_submission_id: uid(),
          action,
          interaction_mode: mic.value ? mode.value : 'text',
          question_id: now.value.questionId,
          voice_playbacks: mic.value ? call.answerPlayback() : undefined,
          ...choice,
        });
        reply = turn.followup_question;
        if (action === 'correct_role') roleCorrection.value = '';
        // 换方向会换题：旧题草稿不能带到新题。其余控制仍是同一题，草稿原样迁移。
        moved = turn.decision?.intent === 'pivot' || !!turn.move_to;
      } catch (e) {
        controlError = e;
        throw e;
      }
      // 播放进度随控制请求留一份快照，但不在此时“提交”：同一题的打断与已听进度要累计到
      // 真正的回答一起提交，面试官才能看到完整听题过程。
      await props.reload();
      if (moved) clearDraft(key);
      else moveDraft(key);
    },
    false,
  );
  relistening.value = false;
  await nextTick();
  if (trigger && document.activeElement === document.body) {
    const destination = trigger.isConnected && !trigger.disabled && trigger.getClientRects().length ? trigger : answerBox.value;
    destination?.focus({ preventScroll: true });
  }
  if (reply === undefined || paused.value || !mic.value) return reply !== undefined;
  // 重听读原题；其余控制只读面试官的简短回应，不再重复整道题。
  if (action === 'repeat' || action === 'switch_project' || action === 'change_topic' || action === 'rephrase') void read();
  else void read(reply);
  return true;
}
async function relisten() {
  // 现场面试把重听记为控制事件，下一轮模型才知道刚重播过。接着说到一半时只在本机重读。
  if (!controlsOpen.value || extending.value) return read();
  const done = await control('repeat');
  // 没记上是因为网络或服务故障：原题仍在本机重读，并如实说明这次重听不进本场记录。
  // 状态冲突（409）不在这里兜底：题面可能已变，保留“核对进度”的提示。
  const stale = controlError instanceof HttpError && controlError.status === 409;
  if (!done && controlError && !stale && !busy.value) {
    issue.value = '';
    notice.value = '这次重听没有记入本场记录，题目已在本机重读。';
    void read();
  }
}
const pausedForEdit = ref(false);
const showConversation = ref(false);
// 按时间顺序排，打开时停在最新一条。
const historyPanel = ref<HTMLElement>();
watch(showConversation, async (open) => {
  if (!open) return;
  await nextTick();
  if (historyPanel.value) historyPanel.value.scrollTop = historyPanel.value.scrollHeight;
});
const failed = shallowRef<StageAnswer>(),
  connected = ref(false);
const elapsed = ref(session.value.elapsed_seconds),
  due = ref(0);
let timer: number,
  base = performance.now();
const remain = computed(() => Math.max(0, session.value.duration_minutes * 60 - Math.floor(elapsed.value)));
const clock = computed(() => Math.floor(remain.value / 60) + ':' + String(remain.value % 60).padStart(2, '0'));
let spokenEnd: { key: string; draft: string; length: number } | undefined;
// 默认开启，本场可关。停顿时先把终稿交给模型，追问不必等交卷后才开始想。
const prepareConsent = ref(true);
let prepared: { packet: StageAnswer; expiry: number; rejected?: boolean } | undefined;
type PreparedFailure = { packet: StageAnswer; question: string; turn?: string; stage: string; challenge?: string };
let knownPreparedFailure: PreparedFailure | undefined;
const retryOffer = shallowRef<PreparedFailure>();
const requirePrepared = new WeakSet<StageAnswer>();
// 刷新后恢复已确认但未收到结果的提交。只保存提交元数据，正文沿用同题草稿。
// 不恢复预备授权，也不会在挂载时发起请求。
const answerLength = computed(() => [...draft.value].length);
const tooLong = computed(() => answerLength.value > 8000);
const savedSubmission = readDraft(draftKey.value + '.submission');
// 刷新时还没有回音的那一答。
let unanswered: StageAnswer | undefined;
if (savedSubmission && draft.value.trim() && !correction.value) {
  try {
    const saved = JSON.parse(savedSubmission);
    if (saved?.session_id === sid && saved.expected_revision === session.value.revision &&
        (saved.interaction_mode === 'voice' || saved.interaction_mode === 'video' || saved.interaction_mode === 'text') &&
        typeof saved.client_submission_id === 'string' && /^[0-9a-f]{32}$/.test(saved.client_submission_id)) {
      const packet: StageAnswer = {
        session_id: sid, expected_revision: session.value.revision, answer: draft.value.trim().slice(0, saved.said),
        interaction_mode: saved.interaction_mode, client_submission_id: saved.client_submission_id,
        voice_playbacks: saved.voice_playbacks, final_segment_chars: saved.final_segment_chars, concise_questions: true,
        continues: saved.continues, revised: saved.revised,
      };
      if (saved.prepared ?? saved.interaction_mode !== 'text') requirePrepared.add(packet);
      failed.value = packet;
      if (saved.interaction_mode !== 'text' && Date.now() - saved.waiting < 60000) unanswered = packet;
    }
  } catch {
    // 无法解析的本地缓存不是新提交的依据。
    writeDraft(draftKey.value + '.submission');
  }
}
function cancelPreparation() {
  const old = prepared;
  prepared = undefined;
  if (!old?.packet.client_submission_id) return;
  clearTimeout(old.expiry);
  void api.cancelPreparedAnswer(mid, {
    session_id: old.packet.session_id,
    expected_revision: old.packet.expected_revision,
    client_submission_id: old.packet.client_submission_id,
  }).catch(() => { call.mark('prepare_cancel_failed'); });
}
function prepareStableAnswer() {
  if (!prepareConsent.value || tooLong.value || !agenda.value.plan.live || !mic.value || !auto.value ||
      busy.value || paused.value || editing.value || correction.value || offered.value ||
      unconfirmed.value || partial.value || wantsRecording.value || recordingDraft || failed.value || !draft.value.trim()) return;
  const answer = draft.value.trim();
  if (prepared?.packet.answer === answer && prepared.packet.expected_revision === session.value.revision) return;
  cancelPreparation();
  const packet = makeAnswerPacket(answer, undefined, uid(), call.playbackSnapshot());
  const expiry = window.setTimeout(() => {
    if (prepared?.packet === packet) cancelPreparation();
  }, 8000);
  prepared = { packet, expiry };
  // 一旦预备请求已发出，首次提交也必须要求复用，直至服务端明确说未预备。
  requirePrepared.add(packet);
  call.mark('prepare_answer_start');
  void api.prepareAnswer(mid, packet).then(
    result => {
      if (result.prepared) requirePrepared.add(packet);
      else if (prepared?.packet === packet) {
        // 只有仍未提交时的明确未预备才可走普通路径；迟到回执不能改变在途或重试的承诺。
        requirePrepared.delete(packet);
        prepared.rejected = true;
      }
      call.mark(result.prepared ? 'prepare_answer_ready' : 'prepare_answer_skipped');
    },
    () => call.mark('prepare_answer_failed'),
  );
}
const deliveryDialog = ref<HTMLDialogElement>();
const delivery = useLocalDelivery(sid, video, (): boolean =>
  mic.value && !muted.value && !talking.value && (!busy.value || !!held.value) && !paused.value && !session.value.challenge &&
  !editing.value && !offered.value && !asking.value && !confirm.value && !askVoice.value &&
  !basisDialog.value?.open && !deliveryDialog.value?.open && !checking.value?.open,
);
const call = useCall(
  '/api/studio/live/' + mid + '/' + sid,
  (t) => {
    if (session.value.challenge) workDraft.value += t;
    else {
      const continuing = !!draft.value.trim();
      draft.value += t;
      spokenEnd = continuing ? { key: draftKey.value, draft: draft.value, length: [...t.trimEnd()].length } : undefined;
    }
  },
  () => {
    if (!session.value.challenge && !editing.value && !offered.value && !confirm.value && !askVoice.value && !basisDialog.value?.open && !deliveryDialog.value?.open)
      void sendAnswer(undefined, true);
  },
  (blob, seconds, submissionId) => {
    emit('clip', { sid, seconds, submissionId, url: URL.createObjectURL(blob) });
  },
  keepUnconfirmed,
  { stable: prepareStableAnswer, invalidate: cancelPreparation, holding: () => !!prepared && !prepared.rejected },
  delivery,
  // 自我介绍通常要讲一两分钟，才开了个头就停下，多半是在想下一句。
  () => ({ answer: draft.value, expected: now.value.stage.id === 'intro' && !now.value.last ? 45 : 0 }),
);
const { mic, camera, muted, level, phase, partial, talking, resumed, notice, auto, longPause, recording } = call;
watch(mic, enabled => { if (!enabled) delivery.stop(); }, { flush: 'sync' });
watch(camera, stream => { if (!stream) delivery.picture.value = false; }, { flush: 'sync' });
watch(prepareConsent, (allowed) => { if (!allowed) cancelPreparation(); }, { flush: 'sync' });
const markedTime = ref(false);
const role = computed(() => now.value.stage.round || '技术一面');
const transcript = computed(() => draft.value + partial.value);
const caption = ref<HTMLElement>();
let followTail = true;
function trackCaption() {
  const el = caption.value;
  if (el) followTail = el.scrollHeight - el.scrollTop - el.clientHeight < 24;
}
watch(
  transcript,
  (text) => {
    if (!text) followTail = true;
    if (caption.value && followTail) caption.value.scrollTop = caption.value.scrollHeight;
  },
  { flush: 'post' },
);
const bridge = computed<InterviewCallBridge>(() => ({
  active: mic.value,
  status: mic.value ? 'connected' : 'idle',
  muted: muted.value,
  latestInterviewerUtterance: {
    id: 'ask',
    text: now.value.question,
    timestamp: '',
  },
  candidateDraft: workDraft.value + partial.value,
  recentUtterances: turns.value.slice(-3).flatMap((t) =>
    t.control
      ? [
          { speaker: 'candidate' as const, id: 'a' + t.turn_id, text: t.control_text || t.control_label || '', timestamp: '' },
          { speaker: 'interviewer' as const, id: 'q' + t.turn_id, text: t.followup_question || '', timestamp: '' },
        ]
      : [
          { speaker: 'interviewer' as const, id: 'q' + t.turn_id, text: t.question, timestamp: '' },
          { speaker: 'candidate' as const, id: 'a' + t.turn_id, text: t.answer, timestamp: '' },
        ],
  ),
  toggleMute: call.mute,
  prepareVoice: call.prepareVoice,
}));
async function returned() {
  if (session.value.status === 'finished') {
    call.stop();
    emit('report', sid);
    return;
  }
  // 回场时正文已切换到下一问，先保留尚在转写的尾句，不以计时器自动提交。
  const tail = partial.value;
  call.block(false);
  if (workDraft.value || tail) {
    draft.value += workDraft.value + tail;
    workDraft.value = '';
    correct();
  }
  if (!mic.value && mode.value !== 'text') {
    notice.value = '实战结束，可点击接入语音继续。';
    return;
  }
  const wasOnCamera = leftOnCamera;
  leftOnCamera = false;
  if (mode.value === 'video' && mic.value && !camera.value) {
    const failed = wasOnCamera ? await call.resumeVideo() : '摄像头没开';
    if (failed) {
      mode.value = 'voice';
      notice.value = `${failed}，先用语音继续。要出镜可从“更多”里接入视频。`;
    }
  }
  if (mic.value) void read();
}
defineExpose({ bridge, returned });
const remainingHere = computed(
  () =>
    agenda.value.budget_seconds -
    agenda.value.spent_seconds -
    Math.max(0, elapsed.value - session.value.elapsed_seconds),
);
// 最后一轮反问可以直接结束。本人按键表达意愿，不必提交一句道别给面试官判断。
const concluding = computed(() => lastStage.value && (asking.value || now.value.last?.next_action === 'finish'));
const label = computed(() => {
  if (busy.value) return resumed.value ? '接着说，我在听' : busy.value;
  if (issue.value && mic.value && !partial.value && draft.value === failed.value?.answer) return '请先核对本次提交进度';
  if (connected.value) return '正在连接设备…';
  if (talking.value) return phase.value;
  if (muted.value) return '麦克风已关闭';
  if (now.value.waiting && !draft.value && !partial.value) return now.value.waiting;
  if (concluding.value && !correction.value) {
    if (asking.value) return mic.value && phase.value ? phase.value : '反问单独记录，没有问题可直接结束';
    return '可以结束面试，或再补充回答';
  }
  if (!mic.value) return asking.value ? '向招聘方提问' : '文字作答';
  return phase.value || (auto.value ? '请说话，答完后自动接话' : '手动交卷，说完后请点「说完了」');
});
watch(
  [camera, video],
  () => {
    if (video.value) video.value.srcObject = camera.value || null;
  },
  { flush: 'post' },
);
watch(draft, (text) => {
  cancelPreparation();
  if (knownPreparedFailure && text.trim() !== knownPreparedFailure.packet.answer) {
    knownPreparedFailure = undefined;
    retryOffer.value = undefined;
  }
  // 还没有回音时又接着说，提交记录要留着，刷新后靠它把话接回来。
  if (!failed.value || (held.value ? !text.trim().startsWith(failed.value.answer) : failed.value.answer !== text.trim())) {
    writeDraft(draftKey.value + '.submission');
  }
  writeDraft(draftKey.value, text);
}, { flush: 'sync' });
watch(correction, (id) => writeDraft(draftKey.value + '.correction', id), { flush: 'sync' });
function removeDraft(key: string) {
  writeDraft(key);
  writeDraft(key + '.pending');
  writeDraft(key + '.previous');
  writeDraft(key + '.correction');
  writeDraft(key + '.continues');
  writeDraft(key + '.submission');
}
// 录像开始时就锁定这份草稿的提交标识。暂停恢复可以迁移草稿，换题不能沿用。
let recordingDraft: { key: string; id: string } | undefined;
function moveDraft(key: string) {
  if (key === draftKey.value) return;
  if (recordingDraft?.key === key) recordingDraft.key = draftKey.value;
  writeDraft(draftKey.value, draft.value);
  writeDraft(draftKey.value + '.pending', unconfirmed.value);
  writeDraft(draftKey.value + '.previous', previousDraft.value ? '1' : '');
  writeDraft(draftKey.value + '.correction', correction.value);
  writeDraft(draftKey.value + '.continues', extending.value?.turn);
  removeDraft(key);
}
let reading = 0;
watch(
  [
    () => session.value.revision,
    () => now.value.question,
    () => session.value.challenge?.id,
    () => now.value.last?.turn_id,
    () => now.value.stage.id,
  ],
  ([, question, challenge, turn, stage], [, previousQuestion, previousChallenge, previousTurn, previousStage]) => {
    if (previousChallenge && !challenge) workDraft.value += partial.value;
    ++reading;
    // 暂停和恢复会增加revision，但没有换题；新话轮即使题面相同也不能沿用旧音频。
    const sameQuestion = question === previousQuestion && challenge === previousChallenge && turn === previousTurn && stage === previousStage;
    // 接着上一答说到一半，正在听写的话不能清。
    if (extending.value) {
      if (spokenEnd) spokenEnd.key = draftKey.value;
    } else {
      spokenEnd = undefined;
      call.changeTurn(sameQuestion);
      if (!sameQuestion) delivery.reset();
    }
    markedTime.value = false;
    base = performance.now();
    elapsed.value = session.value.elapsed_seconds;
  },
  { flush: 'sync' },
);
function resolveInterim(how: 'append' | 'restart' | 'discard') {
  if (how === 'append') draft.value += unconfirmed.value;
  if (how === 'restart') {
    askVoice.value = true;
    return;
  }
  keepUnconfirmed('');
  call.notice.value = '';
}
// 一句话被当成现场操作时，本人一键改回作答。
const reclaimable = computed(() => {
  const t = turns.value.at(-1);
  return agenda.value.plan.live && !extending.value && t?.control && t.control_text && t.stage_id === now.value.stage.id &&
    t.stage_id !== 'questions' && !session.value.challenge && !correction.value ? t : undefined;
});
// 答到一半停下来想，前半句放回输入框。本人接着说之前，也可以就此交上去。
const unfinished = computed(() => !!reclaimable.value?.decision?.unfinished && draft.value === reclaimable.value.decision.unfinished && !partial.value);
async function reclaim() {
  const t = reclaimable.value;
  if (!t?.turn_id || busy.value || paused.value || unconfirmed.value) return;
  const kept = unfinished.value ? draftKey.value : '';
  focusBoundary();
  const packet: StageAnswer = {
    session_id: sid, expected_revision: session.value.revision, client_submission_id: uid(),
    reclaim_of: t.turn_id, answer: t.control_text!, interaction_mode: 'text', concise_questions: true,
  };
  await task('面试官正在思考…', async () => {
    await api.answerStage(mid, packet);
    await props.reload();
    if (kept) clearDraft(kept);
  });
}
function fixLast() {
  const t = lastSubmitted.value;
  if (!t?.turn_id || t.challenge_receipt || t.source_check || transcript.value.trim()) return;
  call.endClip();
  recordingDraft = undefined;
  correction.value = t.turn_id;
  draft.value = t.answer;
  showConversation.value = false;
  correct();
}
// 鼠标和焦点都离开转写区，才重新开始交卷计时。
function unlinger(event: PointerEvent | FocusEvent) {
  const box = event.currentTarget as HTMLElement;
  const stays = event.type === 'focusout'
    ? box.contains(event.relatedTarget as Node | null) || box.matches(':hover')
    : box.contains(document.activeElement);
  if (!stays) call.linger(false);
}
function editWaitingTurn() {
  const turn = turns.value.at(-1);
  if (!now.value.waiting || turn?.next_action !== 'wait' || turn.control || transcript.value || unconfirmed.value) return;
  draft.value = turn.answer;
  correct();
}
function correct() {
  // 编辑接管当前话轮，取消迟到的播报并阻止旧read在结束后重新启动录制。
  ++reading;
  call.interrupt();
  call.disarm();
  editing.value = true;
  void nextTick(() => answerBox.value?.focus());
  if (mic.value && !muted.value) {
    pausedForEdit.value = true;
    call.mute();
  }
}
function clearDraft(key: string) {
  recordingDraft = undefined;
  keepUnconfirmed('');
  removeDraft(key);
  draft.value = '';
  failed.value = undefined;
  editing.value = false;
  correction.value = undefined;
  extending.value = undefined;
  if (pausedForEdit.value && muted.value) call.mute();
  pausedForEdit.value = false;
}
function clip() {
  if (wantsRecording.value && camera.value && !recording.value) {
    if (recordingDraft?.key !== draftKey.value) recordingDraft = { key: draftKey.value, id: uid() };
    call.startClip(recordingDraft.id);
  }
}
async function read(waitReply?: string) {
  if (mic.value && !paused.value) {
    const run = ++reading;
    const overlapped = await call.speak(waitReply || displayedQuestion.value, role.value, waitReply ? 'wait' : 'question');
    if (run !== reading || busy.value || !mic.value) return;
    if (overlapped && answered) extend(answered, true);
    clip();
  }
}
function announce() {
  void read(now.value.control?.followup_question || now.value.waiting);
}
// 刚自动交上去的一答。面试官出声前本人又接着说，就从它接起。
type Submitted = { turn: string; packet: StageAnswer; recording?: string };
let answered: Submitted | undefined;
function extend({ turn, packet, recording }: Submitted, revealed = false) {
  const key = draftKey.value;
  extending.value = { turn, said: packet.answer, playbacks: packet.voice_playbacks };
  held.value = undefined;
  answered = failed.value = undefined;
  delivery.resume();
  // 题面已经换过去时，草稿里只有新说的话。
  if (revealed) draft.value = packet.answer + draft.value;
  if (recording) recordingDraft = { key, id: recording };
  if (key === draftKey.value) writeDraft(key + '.continues', turn);
  else moveDraft(key);
}
// 新问题已经定好。等本人真的停下来再换题面、出声；又接着说了就先不问，返回false。
async function yieldFloor(state: StudioState, submitted: Submitted) {
  const next = current(state.interview_session!, turnsOf(state));
  const quiet = () => isFiller(draft.value.trim().slice(submitted.packet.answer.length) + unconfirmed.value);
  if (!quiet() ||
      !(await call.mayReply(next.control?.followup_question || next.waiting || next.question, next.stage.round || '技术一面')) ||
      !quiet()) {
    extend(submitted);
    return false;
  }
  call.endClip();
  answered = submitted;
  // 先放下上一答再换画面，换题该做的清理才会做。
  extending.value = undefined;
  held.value = undefined;
  return true;
}
function stopCamera() {
  call.stopVideo();
  mode.value = 'voice';
  wantsRecording.value = false;
  escapePopover();
}
async function connect(as: InterviewMode) {
  if (connected.value) return;
  connected.value = true;
  const restart = askVoice.value && !!unconfirmed.value;
  const record = askVoice.value ? recordSelection.value : wantsRecording.value;
  askVoice.value = false;
  mode.value = as;
  more.value = false;
  try {
    if (mic.value) call.takePartial();
    if (as === 'text') {
      call.stop();
      return;
    }
    if (await call.start(as === 'video')) {
      if (restart) {
        // 只有重说入口能在有未确认片段时接入。取消授权或连接失败仍保留原稿。
        draft.value = '';
        keepUnconfirmed('');
        editing.value = false;
      }
      if (as === 'video' && !camera.value) mode.value = 'voice';
      wantsRecording.value = !!camera.value && record;
      if (!draft.value && !now.value.waiting) void read();
      else clip();
    }
  } finally {
    connected.value = false;
  }
}
async function act(operation: 'finish' | 'pause' | 'resume' | 'next') {
  call.mark('session_' + operation);
  const key = draftKey.value;
  if (operation === 'next' && extending.value) {
    // 刚交的半句已经让场次进了下一环节，放弃续说就到了，不能再跳一个。
    const here = agenda.value.index;
    extending.value = undefined;
    if (agenda.value.index !== here) return clearDraft(key);
  }
  await api.interviewSession(mid, { operation, session_id: sid, expected_revision: session.value.revision });
  await props.reload();
  if (operation === 'pause' || operation === 'resume') {
    moveDraft(key);
    if (operation === 'pause') call.stop(true);
  } else clearDraft(key);
  if (operation === 'finish') {
    call.stop();
    workDraft.value = '';
    emit('report', sid);
  }
}
// fn返回false时，完事不念题。
async function task(title: string, fn: () => Promise<void | false>, play = true, kept = '已保留当前进度。可核对进度或修改回答后再发送。', listening = false) {
  if (busy.value) return;
  // 忙的时候输入框是禁用的，光标会掉出去。打字作答的人发完接着打，不用再找一遍框。
  const typing = !!answerBox.value && document.activeElement === answerBox.value && !matchMedia('(pointer: coarse)').matches;
  const priorTurn = turns.value.at(-1)?.turn_id;
  busy.value = title;
  issue.value = '';
  more.value = false;
  confirm.value = '';
  due.value = 0;
  if (listening) {
    held.value = shown.value;
    call.handOver();
  } else call.block(true);
  try {
    if ((await fn()) === false) play = false;
    if (session.value.status === 'finished') return;
    if (!listening) call.block(false);
    busy.value = '';
    if (play && !extending.value && !paused.value && mic.value) {
      if (!now.value.control?.followup_question && now.value.waiting && turns.value.at(-1)?.turn_id === priorTurn) clip();
      else announce();
    }
  } catch (e) {
    call.mark('request_failed');
    // 别的页面已经答过或结束了，再发一次也没用，先看现在问到哪。
    issue.value = errText(e) + ' ' + (e instanceof HttpError && e.status === 409 ? '你写的还在，点“核对进度”看现在问到哪了。' : kept);
    if (!listening) call.block(false);
  } finally {
    busy.value = '';
    if (listening) {
      held.value = undefined;
      call.release();
    }
    if (typing) void nextTick(() => {
      if (!document.activeElement || document.activeElement === document.body) answerBox.value?.focus({ preventScroll: true });
    });
  }
}
/** 面试官已经道别，就不再问一遍要不要结束。手上还有没发出去的话，仍先提醒。 */
function leaveRoom() {
  call.disarm();
  if (now.value.last?.next_action === 'finish' && !transcript.value && !unconfirmed.value && !correction.value) command('finish');
  else confirm.value = 'finish';
}
function command(op: 'next' | 'finish' | 'pause' | 'resume') {
  if (op === 'pause') call.takePartial();
  void task(
    op === 'finish' ? '正在整理报告' : '正在切换…',
    async () => {
      await act(op);
      if (op === 'resume') cameBackAt.value = turns.value.length || -1;
      if (op === 'resume' && mode.value !== 'text' && !unconfirmed.value) await connect(mode.value);
    },
    op !== 'resume',
  );
}
function submit() {
  return sendAnswer();
}
function makeAnswerPacket(answer: string, check: SourcePrediction | undefined, id: string, playback: StageAnswer['voice_playbacks']): StageAnswer {
  return {
    session_id: sid,
    answer,
    expected_revision: session.value.revision,
    interaction_mode: mic.value ? mode.value : 'text',
    client_submission_id: id,
    correction_of: correction.value,
    continues: extending.value?.turn,
    revised: extending.value && !answer.startsWith(extending.value.said) ? true : undefined,
    voice_playbacks: correction.value ? undefined : extending.value ? extending.value.playbacks : playback,
    concise_questions: true,
    final_segment_chars:
      mic.value && !editing.value && spokenEnd?.key === draftKey.value && spokenEnd.draft === draft.value
        ? spokenEnd.length
        : undefined,
    source_check: check,
  };
}
// automatic是停下来自动交的：可能只是在想，所以交了也接着听。自己点的“说完了”不再听。
async function sendAnswer(check?: SourcePrediction, automatic = false) {
  const answer =
    draft.value.trim() || (check ? (check.prediction === 'pass' ? '预测全部通过' : '预测有样例失败') : '');
  if (!answer || tooLong.value || busy.value || paused.value || offered.value || unconfirmed.value) return;
  const key = draftKey.value;
  if (answer === extending.value?.said) {
    // 没有新的话。上一答照旧，把已经定好的问题问出来。
    call.endClip();
    clearDraft(key);
    if (mic.value) announce();
    return;
  }
  if (!auto.value || check) cancelPreparation();
  const candidate = prepared;
  const currentPacket = makeAnswerPacket(answer, check,
    candidate?.packet.client_submission_id || (recordingDraft?.key === key ? recordingDraft.id : uid()),
    call.answerPlayback());
  const listening = automatic && mic.value && !!agenda.value.plan.live && !check;
  if (mic.value && !correction.value && !listening) call.acknowledge();
  const matches = candidate && JSON.stringify(candidate.packet) === JSON.stringify(currentPacket);
  if (candidate && !matches) cancelPreparation();
  const packet: StageAnswer =
    failed.value?.answer === answer &&
    failed.value.expected_revision === session.value.revision &&
    failed.value?.source_check?.prediction === check?.prediction
      ? failed.value
      : matches ? candidate.packet : candidate ? { ...currentPacket, client_submission_id: uid() } : currentPacket;
  // 正在提交的packet交给原有/answer路径，block()不得取消它。
  if (prepared) clearTimeout(prepared.expiry);
  prepared = undefined;
  failed.value = packet;
  if (mic.value && !correction.value) delivery.freeze(packet.client_submission_id, packet.answer);
  // 记下交了几个字、什么时候交的。没等到结果就刷新时，靠它接着等，也分得清哪些话是后来说的。
  const note = (waiting?: number) => writeDraft(key + '.submission', !packet.correction_of && !packet.source_check
    ? JSON.stringify({ ...packet, answer: undefined, said: answer.length, waiting, prepared: requirePrepared.has(packet) }) : undefined);
  note(Date.now());
  retryOffer.value = undefined;
  knownPreparedFailure = undefined;
  const failureAt: PreparedFailure = {
    packet, question: now.value.question, turn: now.value.last?.turn_id,
    stage: now.value.stage.id, challenge: session.value.challenge?.id,
  };
  await task(check ? '正在核对本场原函数…' : '面试官正在思考…', async () => {
    call.mark('answer_send');
    const q = agenda.value.plan.live
      ? undefined
      : props.state.scan_result?.counterfactual_probes?.[0] && now.value.stage.id === 'project'
        ? props.state.scan_result.counterfactual_probes[0]
        : undefined;
    const sentWithPreparation = requirePrepared.has(packet);
    let t;
    try {
      t = q
        ? await api.evalCounterfactual({
          ...packet,
          mission_id: mid,
          scan_id: agenda.value.plan.material.scan_id,
          probe_index: 0,
          probe_id: q.probe_id,
          skill_domain: q.skill_domain,
          question: now.value.question,
          unified_diff: q.unified_diff,
          deterministic_oracle: q.deterministic_oracle,
          expected_reasoning_points: q.expected_reasoning_points,
          evidence_id: q.probe_id,
          history: props.state.counterfactual_turns
            .filter((a) => a.session_id === sid && a.probe_id === q.probe_id)
            .map((a) => ({ question: a.question, answer: a.answer })),
          })
        : await api.answerStage(mid, packet, {requirePrepared: sentWithPreparation});
    } catch (error) {
      if (error instanceof HttpError && readDraft(key + '.submission')) note();
      if (sentWithPreparation && error instanceof HttpError &&
          ((error.status === 409 && error.preparationState === 'missing') ||
           ((error.status === 429 || (error.status >= 500 && error.status < 600)) && error.preparationState === 'failed'))) {
        knownPreparedFailure = failureAt;
      }
      throw error;
    }
    call.mark('question_received');
    // 回执已由本次回答提交；若同题进入等待，不应随后续回答重复提交。
    call.playbackSubmitted();
    const refreshed = await props.reload();
    if (listening && t.turn_id && !(await yieldFloor(refreshed, { turn: t.turn_id, packet, recording: recordingDraft?.id }))) return;
    delivery.commit(t);
    if (!('session_id' in t) && t.turn_id) {
      delivery.commit(refreshed.counterfactual_turns.find(row => row.turn_id === t.turn_id && row.session_id === sid));
    }
    clearDraft(key);
    if (reclaimable.value?.decision?.unfinished) draft.value = reclaimable.value.decision.unfinished;
    if (
      !agenda.value.plan.live &&
      ('next_action' in t ? t.next_action : '') !== 'challenge' &&
      (remainingHere.value <= 0 || ('next_action' in t && t.next_action === 'advance')) &&
      !lastStage.value
    ) {
      await act('next');
    }
  }, true, '回答还在，恢复后直接再发一次。', listening);
}
function challenge(enter: boolean) {
  const turn = now.value.last;
  if (!turn || !turn.turn_id) return;
  call.takePartial();
  const oldKey = draftKey.value;
  void task(
    enter ? '正在打开实战…' : '继续口述…',
    async () => {
      const s = await post<InterviewSession>('/api/studio/interview-session/' + mid + '/challenge', {
        turn_id: turn.turn_id,
        expected_revision: session.value.revision,
        mode: now.value.stage.id,
        decision: enter ? 'enter' : 'decline',
        workbench: true,
      });
      await props.reload();
      if (enter && s.challenge) enterWorkspace(s.challenge.id, oldKey);
      else moveDraft(oldKey);
    },
    !enter,
  );
}
// 进工作台时关掉摄像头，回场要接回来。
let leftOnCamera = false;
function enterWorkspace(id: string, oldKey: string) {
  leftOnCamera ||= mode.value === 'video' && !!camera.value;
  workDraft.value = draft.value + workDraft.value;
  draft.value = '';
  removeDraft(oldKey);
  call.stopVideo();
  emit('work', id);
}
async function recover() {
  call.takePartial();
  await task(
    '正在核对本场记录…',
    async () => {
      const key = draftKey.value;
      const question = now.value.question;
      const turn = now.value.last?.turn_id;
      const stage = now.value.stage.id;
      const data = await props.reload();
      await nextTick();
      const latest = data.interview_session;
      if (!latest || latest.session_id !== sid) return;
      const sent = failed.value;
      const accepted = sent && turnsOf(data).find((t) =>
        t.client_submission_id === sent.client_submission_id && t.turn_id !== sent.continues);
      const latestTurn = latest.status === 'running' && !latest.challenge ? turnsOf(data).at(-1)?.turn_id : undefined;
      const said = accepted && (accepted.control_text || accepted.answer);
      if (sent && said && latestTurn && sent.interaction_mode !== 'text' && accepted.turn_id === latestTurn && draft.value.trim() !== said &&
          draft.value.trim().startsWith(said)) {
        // 其实已经收到，本人后来又接着说了。
        extend({ turn: latestTurn, packet: { ...sent, answer: said }, recording: recordingDraft?.id });
        return;
      }
      if (extending.value && !accepted && latestTurn && extending.value.turn !== latestTurn) {
        // 那一答已经有了新进展，接不上了。新说的话单独留给本人处理。
        const rest = draft.value.trim().replace(extending.value.said, '');
        clearDraft(key);
        call.stop();
        keepUnconfirmed(rest, true);
        return;
      }
      if (accepted) delivery.commit(accepted);
      if (accepted && (!draft.value.trim() || draft.value.trim() === sent.answer) && !unconfirmed.value) {
        clearDraft(key);
      } else if (question !== now.value.question || turn !== now.value.last?.turn_id || stage !== now.value.stage.id) {
        // 另一页已经提交，或发送后的草稿又被修改。不能把旧答自动挂到新追问上。
        const previous = draft.value + unconfirmed.value;
        clearDraft(key);
        if (previous) {
          call.stop();
          keepUnconfirmed(previous, true);
        }
      }
      const known = knownPreparedFailure;
      if (!accepted && known && known.packet === sent && retryStillCurrent(known)) retryOffer.value = known;
      if (latest?.status === 'finished') {
        call.stop();
        emit('report', sid);
      } else if (latest.challenge?.workbench) {
        enterWorkspace(latest.challenge.id, key);
      } else if (latest.status === 'paused') {
        call.stop();
        moveDraft(key);
      } else moveDraft(key);
    },
    false,
  );
}
function retryStillCurrent(offer: PreparedFailure) {
  return failed.value === offer.packet && session.value.session_id === sid && session.value.status === 'running' &&
    session.value.revision === offer.packet.expected_revision && now.value.question === offer.question &&
    now.value.last?.turn_id === offer.turn && now.value.stage.id === offer.stage &&
    session.value.challenge?.id === offer.challenge && !unconfirmed.value && draft.value.trim() === offer.packet.answer &&
    !props.state.counterfactual_turns.some(t => t.session_id === sid && t.client_submission_id === offer.packet.client_submission_id);
}
function regenerateOriginal() {
  const offer = retryOffer.value;
  if (!offer || busy.value || !retryStillCurrent(offer)) return;
  retryOffer.value = undefined;
  knownPreparedFailure = undefined;
  // 仅由用户明确选择后生成新标识，原回答与已听回执保持不变。
  failed.value = { ...offer.packet, client_submission_id: uid() };
  void sendAnswer();
}
let syncTimer: number | undefined;
let leaving = false;

// 刷新可能早于服务端提交完成。只读状态，不重放旧答案，不触发新推理。
async function syncTextReceipt(packet: StageAnswer, attempt = 0) {
  if (leaving || failed.value !== packet || session.value.revision !== packet.expected_revision) return;
  if (!busy.value) {
    try {
      const data = await api.getStudioState(mid);
      if (leaving || failed.value !== packet || busy.value || session.value.revision !== packet.expected_revision) return;
      if (data.interview_session?.revision !== packet.expected_revision ||
          data.interview_session.session_id !== sid) {
        await recover();
        return;
      }
    } catch (error) {
      if (error instanceof HttpError && error.status === 401) return;
    }
  }
  if (attempt < 6) syncTimer = window.setTimeout(() => void syncTextReceipt(packet, attempt + 1), 1100);
  else issue.value = '尚未确认上次提交结果，已保留草稿。请核对进度。';
}

// 自动交上去、还没有回音就刷新了：接着等，麦克风照样听，结果到了就和没刷新一样往下走。
async function awaitReply(packet: StageAnswer) {
  const key = draftKey.value;
  let elsewhere = false;
  await task('面试官正在思考…', async () => {
    for (let attempt = 0; ; attempt++) {
      if (attempt) await new Promise((resolve) => { syncTimer = window.setTimeout(resolve, 1100); });
      const latest = await api.getStudioState(mid).catch((error) => {
        if (error instanceof HttpError && error.status === 401) throw error;
      });
      if (leaving) return false;
      if (!latest || latest.interview_session?.revision === packet.expected_revision) {
        if (attempt < 18) continue;
        throw new Error('尚未确认上次提交结果。');
      }
      const turn = turnsOf(latest).find((t) =>
        t.client_submission_id === packet.client_submission_id && t.turn_id !== packet.continues);
      if (!turn?.turn_id || latest.interview_session?.status !== 'running') {
        elsewhere = true;
        return false;
      }
      if (!(await yieldFloor(await props.reload(), { turn: turn.turn_id, packet, recording: recordingDraft?.id }))) return;
      clearDraft(key);
      if (reclaimable.value?.decision?.unfinished) draft.value = reclaimable.value.decision.unfinished;
      return;
    }
  }, true, '草稿还在，请核对进度。', true);
  if (elsewhere) await recover();
}

const deadlineKey = 'lz.deadline.' + sid;
let deadlineShown = readDraft(deadlineKey) === '1';
function remindAtDeadline() {
  if (remain.value || paused.value || deadlineShown || confirm.value || askVoice.value || busy.value || basisDialog.value?.open ||
      checking.value?.open || session.value.challenge || session.value.status !== 'running') return;
  deadlineShown = true;
  writeDraft(deadlineKey, '1');
  confirm.value = 'deadline';
}

// 作答时常已滚到下面，面试官一开口就回到题面。
const center = ref<HTMLElement>();
watch(() => turns.value.length, () => center.value?.scrollTo?.({ top: 0 }), { flush: 'post' });
onMounted(() => {
  // 准备页和工作台可能在滚动状态下进入。只在首次挂载时复位。
  window.scrollTo({ top: 0, behavior: 'instant' });
  timer = window.setInterval(() => {
    if (!paused.value) elapsed.value = session.value.elapsed_seconds + (performance.now() - base) / 1000;
    if (busy.value) due.value++;
    remindAtDeadline();
  }, 1000);
  if (failed.value?.interaction_mode === 'text') void syncTextReceipt(failed.value);
  if (workDraft.value && !session.value.challenge) void returned();
  // 接着录的还是那一答。
  if (unanswered?.client_submission_id) recordingDraft = { key: draftKey.value, id: unanswered.client_submission_id };
  if (mode.value !== 'text' && !paused.value && !unconfirmed.value) void connect(mode.value);
  if (unanswered) void awaitReply(unanswered);
});
onBeforeUnmount(() => {
  leaving = true;
  clearInterval(timer);
  clearTimeout(syncTimer);
});
</script>
<template>
  <main class="lz-room" :class="{ 'with-book': showBook }" @pointerdown="closePopovers" @focusin="closePopovers" @keydown.esc="escapePopover">
    <header>
      <InterviewBrand />
      <p>{{ role }} · {{ now.stage.title }}</p>
      <span role="timer" :aria-label="'面试建议剩余时间 ' + clock"><Clock />{{ clock }}</span>
    </header>
    <div class="lz-track">
      <i
        v-for="(segment, i) in agenda.plan.stages"
        :title="segment.title"
        :style="{ flex: segment.minutes }"
        :class="{ done: i <= agenda.index }"
      />
    </div>
    <div class="room-strip">
      <p class="room-where">
        <span class="sr-only">{{ where.spoken }}，</span><span aria-hidden="true">{{ where.here }}</span><span>{{ where.left }}</span><span v-if="where.next" class="room-next">下一段是{{ where.next }}</span>
      </p>
      <button ref="historyButton" class="conversation-link" aria-label="面试安排与对话" @click="showConversation = !showConversation" :aria-expanded="showConversation">
        <CalendarDays /><span class="book-word">面试安排与对话</span><span class="book-short">对话</span><ChevronDown />
      </button>
      <button ref="bookButton" class="conversation-link" aria-label="面试官的本子" title="面试官的本子" @click="showBook = !showBook" :aria-expanded="showBook">
        <NotebookPen /><span class="book-word">本子</span>
      </button>
      <p class="room-shift" role="status">{{ paused ? '' : shift }}</p>
      <p v-if="verifying" class="room-verify"><i aria-hidden="true"></i><span>正在核对：“{{ verifying.text }}”</span></p>
    </div>
    <template v-if="showBook">
      <div class="book-veil" aria-hidden="true" @click="closeBook"></div>
      <Notebook :mission="mid" :session="session" :turns="turns" :stage-id="now.stage.id" @close="closeBook" @keydown.esc.stop="closeBook" />
    </template>
    <section ref="historyPanel" class="live-history" v-if="showConversation" aria-label="面试安排与对话">
      <div class="lz-split">
        <h2>面试安排</h2>
        <button class="lz-link" @click="escapePopover">收起</button>
      </div>
      <div class="live-path">
        <span v-for="(part, i) in agenda.plan.stages" :aria-current="i === agenda.index ? 'step' : undefined" :class="{ now: i === agenda.index }"
          >{{ part.title }} · {{ part.minutes }}分</span
        >
      </div>
      <p v-if="!turns.length" class="lz-note">提交后可以在这里回看问答。</p>
      <article v-for="t in turns" :key="t.turn_id">
        <template v-if="t.control">
          <small>{{ t.decision?.help?.level ? '面试官给了提示' : t.decision?.help?.told ? '面试官讲了关键的一步' : t.decision?.explain ? '面试官的解释' : t.control_text ? '现场操作 · ' + t.control_label : '现场操作' }}</small>
          <p v-if="t.control_text">{{ t.control_text }}</p>
          <b v-else>{{ t.control_label }}</b>
          <p v-if="t.followup_question">面试官：{{ t.followup_question }}</p>
          <button v-if="t.turn_id === reclaimable?.turn_id" class="lz-link" :disabled="!!busy || paused" @click="reclaim">
            这是我的回答
          </button>
        </template>
        <template v-else-if="t.next_action === 'wait'">
          <small>思考暂停</small>
          <p>{{ t.answer }}</p>
        </template>
        <template v-else-if="t.stage_id === 'questions'">
          <small>我的反问{{ t.reply_source ? ' · ' + replyLabels[t.reply_source] : '' }}{{ t.muted && !t.withdrawn ? ' · 已停用' : '' }}</small>
          <b v-if="!t.withdrawn">{{ t.answer }}</b>
          <p v-else class="lz-note">这一问你撤回了。</p>
          <p v-if="t.followup_question">{{ t.followup_question }}</p>
        </template>
        <template v-else>
          <small v-if="t.correction_of || t.first_said || t.assisted || t.muted">{{ [(t.correction_of || t.first_said) && '更正后的回答', t.assisted && '提示后答出', t.muted && !t.withdrawn && '已停用'].filter(Boolean).join(' · ') }}</small>
          <b>{{ t.question.replaceAll('`', '') }}</b>
          <p v-if="t.withdrawn" class="lz-note">这一答你撤回了。</p>
          <p v-else>{{ t.answer }}</p>
        </template>
        <button
          class="lz-link"
          v-if="
            agenda.plan.live &&
            t.turn_id === lastSubmitted?.turn_id &&
            !t.muted &&
            !offered &&
            !t.challenge_receipt &&
            !t.source_check &&
            t.stage_id !== 'questions' &&
            !unconfirmed &&
            !correction &&
            !extending &&
            !busy &&
            !paused
          "
          :disabled="!!transcript"
          :title="transcript ? '请先发送或清空当前草稿后更正' : undefined"
          @click="fixLast"
        >
          <PencilLine />更正这次回答<span v-if="transcript">（请先发送或清空草稿）</span>
        </button>
      </article>
    </section>
    <section ref="center" class="lz-center">
      <div v-if="paused" class="lz-pause">
        <h1>面试已暂停</h1>
        <p>已停止录制和收音，你的回答仍在。</p>
        <dl v-if="spot" class="room-spot">
          <dt>上次聊到{{ spot.stage }}，你说</dt><dd>{{ spot.quote }}</dd>
          <dt>回来接着答</dt><dd>{{ shorten(now.question.replaceAll('`', ''), 60) }}</dd>
        </dl>
        <div class="lz-row">
          <button class="lz-primary" :disabled="!!busy" @click="command('resume')"><Play />继续面试</button
          ><button class="lz-secondary" :disabled="!!busy" @click="emit('home')">稍后继续</button>
        </div>
      </div>
      <template v-else>
        <div v-if="camera" class="lz-self">
          <video ref="video" autoplay playsinline muted /><span>{{ recording ? '● 本机录制中' : '仅自己可见' }}</span>
        </div>
        <div class="room-mark" v-else-if="!probe && !mic" aria-hidden="true">
          <img src="/lychee-glass.webp" alt="" width="84" height="84" />
        </div>
        <CallWave
          v-else-if="!probe"
          :active="mic"
          :speaking="talking"
          :paused="(!!busy && !held) || (muted && !talking)"
          :mic-level="level"
          :bands="call.bands"
        />
        <div class="lz-person">
          <template v-if="correctedTurn">更正第{{ numberedTurns.indexOf(correctedTurn) + 1 }}问</template>
          <template v-else-if="asking">候选人反问<template v-if="now.last?.reply_source"> · {{ replyLabels[now.last.reply_source] }}</template></template>
          <template v-else-if="now.waiting">{{ now.stage.host }} · 继续回答原题</template>
          <template v-else>{{ now.stage.host }} · 第{{ numberedTurns.length + 1 }}问</template>
          <span v-if="!ai">本地练习</span>
          <SpeechTag v-if="speech && !aside" :speech="speech" />
        </div>
        <h1 aria-live="polite"><small v-if="leadIn">{{ leadIn }}</small>{{ displayedQuestion.slice(leadIn.length).replaceAll('`', '') }}</h1>
        <p v-if="speech?.original && !aside" class="room-origin">原题：{{ speech.original.replaceAll('`', '') }}</p>
        <div v-if="!turns.length && controlsOpen" class="room-opening">
          <p>答不上可以要提示，没听懂可以反过来问我。</p>
          <p v-if="session.tryout?.notice">{{ session.tryout.notice }}</p>
          <p v-if="habits.length && session.tryout?.notice">其余照你的习惯来。<button class="lz-link" @click="showBook = true">看看是哪{{ habits.length }}条</button></p>
          <p v-else-if="habits.length">这场按你的习惯来：{{ habits[0].line.replace(/[。.]$/, '') }}。<button v-if="habits.length > 1" class="lz-link" @click="showBook = true">还有{{ habits.length - 1 }}条</button></p>
        </div>
        <p v-if="spot && cameBackAt === turns.length && !draft && !speech && !told" class="room-origin">上次聊到{{ spot.stage }}，你说：{{ spot.quote }}</p>
        <div v-if="aside" class="room-aside" role="status">
          <SpeechTag :speech="aside" />
          <p>{{ aside.show }}</p>
        </div>
        <CheckCard v-if="told" :check="told" />
        <p v-if="firstHint" class="lz-note">有提示再答出来也算数，复盘里会单独标明。</p>

        <p v-if="unfinished" class="room-control-reply">
          前半句还留着，接着说就行。<button class="lz-link" :disabled="!!busy" @click="reclaim">就答到这里</button>
        </p>
        <p v-else-if="reclaimable && !reclaimable.decision?.unfinished" class="room-control-reply quiet">
          刚才那句话没有算作回答。<button class="lz-link" :disabled="!!busy" @click="reclaim">这是我的回答</button>
        </p>
        <p v-if="turns.at(-1)?.decision?.intent === 'switch_project'" class="room-control-reply" role="status">
          换到你说的项目了，草稿还在。
        </p>
        <!-- 有的题调不了难易，后端原题照旧，把要求记到下一问。不把题面再念一遍，只说怎么处理的。 -->
        <p v-else-if="now.control?.followup_question && now.control.followup_question === now.question && ['easier', 'harder'].includes(now.control.decision?.intent || '')" class="room-control-reply quiet" role="status">
          {{ now.control.decision?.reply || '这一问调不了难易，照原样答就行。到下一问可以再点一次。' }}
        </p>
        <p v-else-if="now.control?.followup_question && now.control.followup_question !== aside?.text && now.control.followup_question !== now.question" class="room-control-reply" role="status">
          {{ now.control.followup_question }}
          <button v-if="now.control.decision?.intent === 'suggest_next' && !lastStage"
            class="lz-link" :disabled="!!busy" @click="confirm = 'next'">切换环节</button>
        </p>
        <div v-if="controlsOpen" class="room-controls" aria-label="现场操作" :inert="!!extending">
          <div class="lz-row">
            <!-- 无障碍名称不随窄屏短标签变化；矮屏只缩短可见文字。 -->
            <button class="lz-secondary" :aria-label="hintLabel(hinted)" :disabled="!!busy || hinted > 2" @click="control('hint')">
              <Lightbulb /><span class="control-wide">{{ hintLabel(hinted) }}</span><span class="control-tight">提示</span>
            </button>
            <button class="lz-secondary" aria-label="这题想问什么？" :disabled="!!busy" @click="control('clarify_goal')">
              <span class="control-wide">这题想问什么？</span><span class="control-tight">题意</span>
            </button>
            <button class="lz-secondary" aria-label="让我想一下" :disabled="!!busy" @click="control('wait')">
              <span class="control-wide">让我想一下</span><span class="control-tight">等一下</span>
            </button>
            <template v-if="now.stage.id !== 'intro'">
              <button class="lz-secondary" aria-label="简单一点" :disabled="!!busy" @click="control('easier')">
                <span class="control-wide">简单一点</span><span class="control-tight">简单点</span>
              </button>
              <button class="lz-secondary" aria-label="难一点" :disabled="!!busy" @click="control('harder')">
                <span class="control-wide">难一点</span><span class="control-tight">难点</span>
              </button>
            </template>
            <button
              class="lz-link"
              aria-label="更多…"
              :aria-expanded="moreControls"
              @click="
                moreControls = !moreControls;
                controlChoice = '';
              "
            >
              <span class="control-wide">更多…</span><span class="control-tight">更多</span>
            </button>
          </div>
          <div v-if="moreControls" class="lz-row">
            <button class="lz-secondary" :disabled="!!busy" @click="control('clarify_scope')">指哪个项目？</button>
            <button class="lz-secondary" :disabled="!!busy" @click="control('dispute')">你说得不对</button>
            <button class="lz-secondary" :disabled="!!busy" @click="showBasis">看提问依据</button>
            <button v-if="ai" class="lz-secondary" :disabled="!!busy" @click="control('rephrase')">换个说法</button>
            <button class="lz-secondary" :disabled="!!busy" @click="controlChoice = 'role'">这不是我负责的</button>
            <button v-if="projects.length > 1 && !probe" class="lz-secondary" :disabled="!!busy" @click="controlChoice = 'project'">
              我指的是另一个项目
            </button>
            <button class="lz-secondary" :disabled="!!busy || !!unconfirmed" @click="control('change_topic')">换个方向</button>
            <button v-if="!lastStage" class="lz-secondary" :disabled="!!busy" @click="moreControls = false; confirm = 'next'">换到下一环节</button>
          </div>
          <p v-if="unconfirmed" class="lz-note" role="status">可以先问清楚，或者再听一遍。还没确认的那段话单独留着，换题前看一眼。</p>
          <div v-if="moreControls && controlChoice === 'role'" class="lz-row" role="group" aria-label="说明分工">
            <template v-if="!probe && projects.length">
              <p class="lz-note">改了以后，这道题和本场复盘都按新的分工来。</p>
              <button class="lz-secondary" :disabled="!!busy" @click="control('correct_role', { ownership: 'teammate', responsibility: '我只负责前端页面的结果确认，后端由队友负责。' })">我只负责前端结果确认</button>
              <label>我的实际分工<input v-model="roleCorrection" maxlength="800" placeholder="也可以直接说明自己的部分" /></label>
              <button class="lz-secondary" :disabled="!!busy || roleCorrection.trim().length < 2" @click="control('correct_role', { ownership: 'teammate', responsibility: roleCorrection.trim() })">按这个分工继续</button>
            </template>
            <button class="lz-secondary" :disabled="!!busy" @click="control('correct_role', { ownership: 'teammate' })">
              这部分由队友负责
            </button>
            <button class="lz-secondary" :disabled="!!busy" @click="control('correct_role', { ownership: 'excluded' })">
              这个方向先不聊
            </button>
          </div>
          <div v-if="moreControls && controlChoice === 'project'" class="lz-row" role="group" aria-label="选择项目">
            <button
              v-for="(p, i) in projects"
              :key="i"
              class="lz-secondary"
              :disabled="!!busy"
              @click="control('switch_project', { project_index: i })"
            >
              {{ p.name }}<template v-if="projects.filter(entry => entry.name === p.name).length > 1"> · 第{{ i + 1 }}项 · {{ p.contribution?.slice(0, 24) || '分工待确认' }}</template>
            </button>
          </div>
        </div>
        <details v-if="now.stage.task_summary" class="lz-source" open>
          <summary>{{ now.stage.lab_title || '编程题' }} · 题面</summary>
          <p>{{ now.stage.task_summary }}</p>
        </details>
        <details v-if="probe" class="lz-source" :open="!camera && codeInPlay">
          <summary>
            {{ probe.path }} · {{ probe.after_code ? '查看改动' : '第' + probe.line_start + '行起 · 查看原函数' }}
          </summary>
          <pre tabindex="0" aria-label="本题源码"><span v-for="(line, i) in sourceLines" :key="i"
            :class="{ add: probe.after_code && line.startsWith('+'), removed: probe.after_code && line.startsWith('-'), where: PLACE.test(line) }"
          >{{ line }}<br/></span></pre>
          <details v-if="probe.after_code && probe.before_code">
            <summary>对照完整题面</summary>
            <b>原版</b><pre tabindex="0">{{ probe.before_code }}</pre>
            <b>改版</b><pre tabindex="0">{{ probe.after_code }}</pre>
          </details>
        </details>
        <div v-if="eligibleCheck" class="source-options">
          <button :disabled="!!busy || !!unconfirmed" class="lz-secondary" @click="openCheck">
            <Code2 />用样例核对预测
          </button>
          <span class="lz-note">也可以直接口述</span>
        </div>
        <BoundaryPanel v-if="boundaryTurn?.rule_offer?.mode === 'explicit' && !offered && boundaryTurn.turn_id"
          :key="boundaryTurn.turn_id" :offer="boundaryTurn.rule_offer" :turn="boundaryTurn.turn_id"
          :disabled="!!busy || paused || !!unconfirmed || !!draft.trim()" @interact="focusBoundary" @choose="decideBoundary" />
        <p v-else-if="boundaryTurn?.boundary_status === 'no_witness'" class="lz-note">没找到能分出这两种说法的例子。</p>
        <details v-else-if="boundaryTurn?.boundary_of" class="lz-source run-result" open>
          <summary>{{ boundaryTurn.control_label }} · {{ boundaryTurn.boundary_call }}</summary>
          <p>{{ boundaryTurn.summary }}</p>
                  </details>
        <details class="lz-source run-result" v-if="previousCheck" open>
          <summary>刚才运行的结果</summary>
          <template v-if="previousCheck.execution === 'completed' && previousCheck.tests.length">
            <p v-for="row in previousCheck.tests" :key="row.name">
              <strong :class="row.passed ? 'add' : 'removed'">{{ row.passed ? '通过' : '不符' }}</strong>
              <span>{{ row.name }} · 预期 {{ row.expected_preview }}，实际 {{ row.actual_preview }}</span>
            </p>
          </template>
          <p v-else>{{ previousCheck.feedback }}</p>
        </details>
        <div v-if="delivery.sound.value && delivery.hint.value && !talking && !busy" class="local-prompt" role="status">
          {{ delivery.hint.value }}
          <button v-if="auto && !longPause" class="lz-link" @click="longPause = true; delivery.hint.value = ''">多等我一会</button>
          <button class="lz-link" @click="delivery.hint.value = ''">知道了</button>
        </div>
        <div class="lz-state" role="status">
          <span v-if="mic && !muted" class="lz-dot" :style="{ transform: 'scale(' + (1 + level) + ')' }"></span
          >{{ label }}<small v-if="busy && !resumed && due > 4">已等待{{ due }}秒</small>
        </div>
        <button
          v-if="now.waiting && !turns.at(-1)?.control && !transcript && !unconfirmed && !correction"
          class="lz-link"
          :disabled="!!busy"
          @click="editWaitingTurn"
        >
          <PencilLine />继续编辑刚才的话
        </button>
        <div v-if="concluding && !correction" class="lz-row">
          <button
            class="lz-primary"
            :disabled="!!busy"
            @click="leaveRoom"
          >
            结束并复盘
          </button>
        </div>
        <p v-if="correction" class="lz-note correcting">
          改完发出去，面试官会重新问下一问。原来的回答还留着，只按改后的算一次。
          <button class="lz-link" :disabled="!!busy" @click="clearDraft(draftKey)">取消更正</button>
        </p>
        <div v-if="now.last?.verify_prompt && !correction" class="lz-row">
          <button
            v-for="item in now.last.verify_prompt.choices"
            :disabled="!!busy || !!unconfirmed || !!transcript"
            class="lz-secondary"
            @click="
              draft = item.label;
              submit();
            "
          >
            {{ item.label }}
          </button>
        </div>
        <div v-if="unconfirmed" class="lz-input">
          <div class="interim">
            <strong>{{ previousDraft ? '题目已更新，请先处理上一问的草稿' : '连接中断时，这部分还没确认' }}</strong>
            <p>{{ unconfirmed }}</p>
            <div class="lz-row">
              <button class="lz-link" @click="resolveInterim('append')">加入草稿再修改</button>
              <button class="lz-link" @click="resolveInterim('discard')">
                {{ previousDraft ? '舍弃上一问草稿' : '仅保留已确认内容' }}
              </button>
              <button v-if="voice && !offered && !previousDraft" class="lz-link" @click="resolveInterim('restart')">重说这题</button>
            </div>
          </div>
        </div>
        <div v-if="offered" class="lz-row">
          <p v-if="transcript" class="lz-note">可先保留口述草稿：{{ transcript }}</p>
          <button class="lz-secondary" :disabled="!!busy || !!unconfirmed" @click="challenge(false)">继续口述</button>
          <button class="lz-primary" :disabled="!!busy || !!unconfirmed" @click="challenge(true)">
            <Code2 />进入{{ now.stage.id === 'vibe' ? 'Vibe Coding' : '代码实战' }}
          </button>
        </div>
        <div v-else-if="mode === 'text' || editing || !mic" class="lz-input">
          <textarea
            ref="answerBox"
            v-model="draft"
            rows="3"
            :aria-invalid="tooLong"
            :aria-describedby="tooLong ? 'answer-length-warning' : undefined"
            aria-label="你的回答"
            :disabled="!!busy"
            @focus="call.disarm()"
            @keydown.ctrl.enter.prevent="submit()"
            @keydown.meta.enter.prevent="submit()"
            :placeholder="asking ? '输入你想向招聘方了解的问题' : '说说你的思路…'"
          ></textarea>
          <small class="response-length">{{ answerLength.toLocaleString() }} / 8,000<span> · Ctrl + Enter 发送</span></small>
          <button class="lz-primary" :disabled="!draft.trim() || tooLong || !!busy || !!unconfirmed" @click="submit()">
            <Send />发送
          </button>
        </div>
        <div v-else class="lz-captions" @pointermove="call.linger(true)" @pointerleave="unlinger"
          @focusin="call.linger(true)" @focusout="unlinger">
          <p ref="caption" @scroll="trackCaption">
            {{ draft }}<span>{{ partial }}</span>
          </p>
          <button v-if="transcript" class="lz-link" :disabled="!!busy" @click="correct()">修正转写</button>
          <button v-if="draft" class="lz-secondary" @click="submit()" :disabled="!!busy || !!partial">说完了</button>
        </div>
        <p v-if="tooLong" id="answer-length-warning" role="alert" class="lz-error">已超出 {{ answerLength - 8000 }} 个字符。草稿已完整保留，请精简后发送。</p>
        <p v-if="remainingHere <= 0 && !busy && (now.stage.id !== 'intro' || now.last)" class="lz-note">
          {{ lastStage ? '时间差不多了，说完就可以结束。' : '这一段的时间到了，答完就进下一段。' }}
        </p>
      </template>
      <div
        v-if="issue || notice || markedTime"
        class="room-message"
        :role="issue || notice ? 'alert' : 'status'"
        :class="issue || notice ? 'lz-error' : 'timing-confirmation'"
      >
        {{ issue || notice || '已标记在本机时序中。结束前可从更多菜单下载。' }}
        <button v-if="!issue && mic && notice.startsWith('播报未完成')" :disabled="!!busy" @click="connect('text')">继续文字作答</button>
        <button v-if="issue" :disabled="!!busy" @click="recover">核对进度</button>
        <button v-else @click="notice = ''; markedTime = false">关闭</button>
      </div>
      <div v-if="retryOffer && retryStillCurrent(retryOffer)" class="lz-note" role="status">
        <p>这一答还没存上。重新生成要再用一次模型，可能多花一点钱。</p>
        <button class="lz-secondary" :disabled="!!busy" @click="regenerateOriginal">用原回答重新生成</button>
      </div>
    </section>
    <footer>
      <button
        v-if="voice && !paused"
        @click="mic ? call.mute() : (askVoice = true)"
        :disabled="!!busy || connected || !!unconfirmed"
      >
        <component :is="mic && !muted ? Mic : MicOff" />{{ mic ? (muted ? '开麦' : '静音') : '接入语音' }}
      </button>
      <button v-if="mic" @click="talking ? call.interrupt() : relisten()" :disabled="!!busy">
        <Volume2 />{{ talking ? '打断' : relistening ? '准备重听' : '重听' }}
      </button>
      <button v-if="!paused" @click="command('pause')" :disabled="!!busy"><Pause />暂停</button>
      <button
        class="hangup"
        @click="leaveRoom"
        :disabled="!!busy"
      >
        <PhoneOff />结束
      </button>
      <button ref="moreButton" class="more-button" :disabled="!!busy" @click="more = !more" :aria-expanded="more"><Ellipsis />更多</button>
      <div class="lz-menu" v-if="more">
        <button v-if="mic && !session.challenge" @click="call.disarm(); more = false; deliveryDialog?.showModal()">
          {{ delivery.sound.value ? '管理表达辅助' : '本机表达辅助' }}
        </button>
        <div v-if="mic && auto" class="pace-choice">
          <label><input v-model="longPause" type="checkbox" />留出思考时间</label>
          <p>每段话转写完成后等4秒再接话。想立即提交时，点「说完了」。</p>
        </div>
        <div v-if="voice && agenda.plan.live" class="prepare-choice">
          <p v-if="agenda.plan.evidence_mode === 'bounded'">这场你让面试官自己去翻代码，所以等你说完才开始，不会提前发你的话。</p>
          <label v-else><input v-model="prepareConsent" type="checkbox" aria-label="提前准备追问" />提前准备追问</label>
          <p v-if="agenda.plan.evidence_mode !== 'bounded'">停顿时先把听到的话交给模型，追问来得更快。接着说会作废重想，不会提前保存；开启录制时不提前。</p>
        </div>
        <button
          v-if="mic && !camera"
          @click="
            askVoice = true;
            more = false;
          "
        >
          <Video />接入视频
        </button>
        <button v-if="camera" @click="stopCamera"><Video />关闭摄像头</button>
        <button v-if="mic" @click="connect('text')"><Keyboard />改为文字</button>
        <button
          v-if="mic"
          @click="
            call.disarm();
            auto = !auto;
            escapePopover();
          "
        >
          {{ auto ? '改为手动交卷' : '恢复自动接话' }}
        </button>
        <button
          v-if="!lastStage && !paused"
          @click="
            call.disarm();
            confirm = 'next';
          "
        >
          <ArrowRight />下一环节
        </button>
        <button
          v-if="debug"
          @click="
            call.mark('user_flag');
            more = false;
            markedTime = true;
          "
        >
          在本机时序中标记此刻
        </button>
        <button v-if="debug" @click="call.download(); escapePopover()">下载脱敏通话时序</button>
        <ThemePicker />
      </div>
    </footer>
    <dialog ref="checking" class="lz-card original-check" aria-label="核对原函数" @cancel.prevent="closeCheck">
      <div class="lz-split">
        <h2>核对原函数</h2>
        <button class="lz-link" @click="closeCheck">取消</button>
      </div>
      <p>{{ probe?.path }} · 本场版本 {{ agenda.plan.material.commit?.slice(0, 8) }}</p>
      <pre>{{
        probe?.mutation_type === 'project_example'
          ? probe.lab_prompt?.split('\n').slice(1).join('\n')
          : probe?.lab_prompt
      }}</pre>
      <p>你预计这些样例会怎样？</p>
      <label class="lz-agree"><input type="radio" v-model="prediction" value="pass" />全部通过</label>
      <label class="lz-agree"><input type="radio" v-model="prediction" value="fail" />至少一项不通过</label>
      <p class="lz-note" v-if="draft">会一起提交你的解释</p>
      <p v-if="draft" class="explanation">{{ draft }}</p>
      <p class="lz-note">只运行选中的函数和样例。</p>
      <button class="lz-primary" :disabled="!prediction || !!busy" @click="verify">运行并提交预测</button>
    </dialog>
    <dialog ref="deliveryDialog" class="room-decision basis-dialog" aria-labelledby="delivery-title">
      <div class="lz-card">
        <h2 id="delivery-title">本机表达辅助</h2>
        <p class="lz-note">在本机记录说话节奏和停顿，摘要保存在当前标签页。可在复盘中查看或清除。</p>
        <label class="lz-agree"><input type="checkbox" v-model="delivery.sound.value" />分析我的声音节奏</label>
        <label v-if="camera" class="lz-agree"><input type="checkbox" v-model="delivery.picture.value" :disabled="!delivery.sound.value" />同时观察画面中的动作变化</label>
        <p class="basis-kicker" role="status">{{ delivery.status.value }}</p>
        <p class="lz-note">这里不会开启录制或上传分析摘要。面试语音仍按你选择的方式转写，摄像头预览与录像各自控制。</p>
        <form method="dialog" class="lz-row"><button class="lz-primary">回到面试</button></form>
      </div>
    </dialog>
    <dialog ref="basisDialog" @close="clearBasis" class="room-decision basis-dialog" aria-labelledby="basis-title">
      <div class="lz-card">
        <h2 id="basis-title">这道题为什么问我？</h2>
        <p v-if="basisError" role="alert">{{ basisError }}</p>
        <p v-else-if="!basis" role="status">正在核对本题材料…</p>
        <template v-else>
          <p class="basis-kicker">{{ now.stage.title }}<template v-if="basis.project"> · {{ basis.project.name }}</template></p>
          <p><b>{{ basis.goal }}</b></p>
          <figure v-if="basis.because" class="basis-because">
            <figcaption>{{ basis.because.title }}里写着</figcaption>
            <blockquote class="basis-quote">{{ basis.because.quote }}</blockquote>
            <p v-if="basis.because.reason">{{ basis.because.reason }}</p>
          </figure>
          <template v-else>
            <p v-if="basis.reason !== basis.goal">{{ basis.reason }}</p>
            <p v-if="basis.project?.contribution" class="basis-quote">{{ basis.project.contribution }}</p>
          </template>
          <p v-if="basis.project?.repository">看的代码 · {{ basis.project.repository }}，版本{{ basis.project.version?.slice(0, 7) }}</p>
          <p class="lz-note">{{ basis.scope }}</p>
          <details v-for="source in basis.sources" :key="source.kind + source.label">
            <summary>{{ source.label }}</summary>
            <p class="basis-jd">{{ source.text }}</p>
          </details>
          <details v-if="basis.discussed.length || basis.remaining.length">
            <summary>这一段聊到哪了</summary>
            <p v-if="basis.discussed.length">聊过 · {{ basis.discussed.join('、') }}</p>
            <p v-if="basis.remaining.length">还没聊到 · {{ basis.remaining.join('、') }}</p>
          </details>
          <details v-if="basis.trace?.mode">
            <summary>面试官看了哪些材料</summary>
            <p v-if="!['delegated', 'direct'].includes(basis.trace.mode)">没有连接AI面试官，按提纲问的。</p>
            <p v-if="basis.trace.available?.length">手上有{{ basis.trace.available.length }}份：{{ materialNames(basis.trace.available) }}。</p>
            <p v-if="basis.trace.read?.length">又去翻了：{{ materialNames(basis.trace.read) }}。</p>
            <p v-if="basis.trace.excluded_project_turns">你讲别的项目的{{ basis.trace.excluded_project_turns }}段回答没有拿来用。</p>
            <p v-if="basis.trace.stop_reason === 'session_limit'">这一问没有再去翻代码。一场最多翻两次。</p>
            <p v-if="basis.trace.stop_reason === 'no_distinct_reference'">没有别的代码可以对照，先不下结论。</p>
            <p v-if="basis.trace.stop_reason === 'near_end'">这一段快结束了，没有再去翻代码。</p>
            <p v-if="basis.trace.cited?.length">这一问用到：{{ materialNames(basis.trace.cited) }}。</p>
          </details>
          <RepositoryShelf v-if="basis.project && !probe && agenda.plan.material.origin !== 'example'"
            :mission="mid" :links="agenda.plan.material.dossier?.links || []" :current="basis.project.name" :bound="basis.project.scan_id"
            @attach="id => { basisDialog?.close(); control('use_repository', { repository_scan: id }); }" />
          <ObservationDemo :mid="mid" :sid="sid" v-if="!['intro', 'questions', 'match'].includes(now.stage.id)" />
        </template>
        <form method="dialog" class="lz-row basis-return"><button class="lz-primary">回到题目</button></form>
      </div>
    </dialog>
    <dialog ref="decision" class="room-decision" aria-labelledby="room-decision-title" @cancel.prevent="closeDecision">
      <div class="lz-card" v-if="askVoice">
        <h2 id="room-decision-title">{{ unconfirmed ? '重说这题' : '接入语音' }}</h2>
        <p v-if="unconfirmed">接通后会清空这题没发出的草稿。取消了或者没接上，草稿还在。</p>
        <p>百炼实时转写麦克风声音。你停顿时会先把听到的话交给模型准备追问，不想这样可以在「更多」里关掉。视频仅在本机展示，不上传。</p>
        <label class="lz-agree"
          ><input type="checkbox" v-model="recordSelection" />视频模式下临时录制本人，刷新清除</label
        >
        <div class="lz-row">
          <button class="lz-secondary" autofocus @click="closeDecision">取消</button
          ><button class="lz-primary" @click="connect('voice')">同意并开麦</button
          ><button class="lz-secondary" @click="connect('video')">同意并开启视频</button>
        </div>
      </div>
      <div class="lz-card" v-else-if="confirm === 'deadline'">
        <h2 id="room-decision-title">本场面试时间已到</h2>
        <p>{{ transcript || unconfirmed ? '可以继续说完。现在结束的话，还没发送的草稿不会计入面试。' : '已提交的回答都在。可以继续说完，也可以现在结束。' }}</p>
        <div class="lz-row">
          <button class="lz-secondary" autofocus @click="closeDecision">继续说完</button>
          <button class="lz-primary" @click="command('finish')">结束并查看复盘</button>
        </div>
      </div>
      <div class="lz-card" v-else-if="confirm">
        <h2 id="room-decision-title">{{ confirm === 'finish' ? '结束并查看复盘？' : '进入下一环节？' }}</h2>
        <p>
          {{
            transcript || unconfirmed
              ? '还没发出的草稿不算进面试，继续就不要它了。'
              : confirm === 'finish' && !numberedTurns.length
                ? '还没有答过。现在结束，复盘里就没有内容可看。'
                : '已提交的回答会保留在本场记录中。'
          }}
        </p>
        <div class="lz-row">
          <button class="lz-secondary" autofocus @click="closeDecision">{{ paused ? '保持暂停' : '继续作答' }}</button
          ><button class="lz-primary" @click="command(confirm === 'finish' ? 'finish' : 'next')">
            确认{{ confirm === 'finish' ? '结束' : '切换' }}
          </button>
        </div>
      </div>
    </dialog>
  </main>
</template>

<style scoped>
.room-mark {
  width: clamp(64px, 10dvh, 96px);
  aspect-ratio: 1;
  filter: drop-shadow(0 7px 8px #af0e391a);
  margin-bottom: -5px;
}
.room-mark img { width: 100%; transform: translateX(6%); }
@media (max-width: 680px), (max-height: 760px) {
  .room-mark { width: clamp(45px, 8dvh, 68px); }
}
@media (max-height: 500px) { .room-mark { display: none; } }

h1 small {
  display: block;
  margin-bottom: 8px;
  color: var(--sub);
  font-size: 15px;
  font-weight: 400;
  line-height: 1.7;
  letter-spacing: 0;
}
.room-controls[inert] { opacity: 0.45; }
/* 进度、节奏都在题面外面，用小字；题面和回答始终是最大的。 */
.room-strip { flex: none; display: flex; flex-wrap: wrap; align-items: center; gap: 0 4px; margin-top: 12px; }
.room-strip .conversation-link { margin-top: 0; align-self: center; }
.room-where { flex: 1; min-width: 0; margin: 0; display: flex; gap: 10px; color: var(--sub); font-size: 13px; white-space: nowrap; }
.room-where > span:nth-child(2) { color: var(--ink); font-weight: 550; }
.room-next { min-width: 0; overflow: hidden; text-overflow: ellipsis; }
.room-shift { flex: 1 0 100%; margin: 2px 0 0; color: var(--lz-accent); font-size: 13px; }
.room-shift:empty { display: none; }
.room-verify { flex: 1 0 100%; min-width: 0; display: flex; align-items: center; gap: 8px; margin: 2px 0 0; color: var(--sub); font-size: 13px; }
.room-verify span { min-width: 0; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.room-verify i { flex: none; width: 7px; height: 7px; border-radius: 50%; background: var(--lz-accent); animation: verifying 1.6s ease-in-out infinite; }
@keyframes verifying { 50% { opacity: .25; } }
@media (prefers-reduced-motion: reduce) { .room-verify i { animation: none; } }
.room-origin, .room-opening { max-width: 640px; margin: 0; color: var(--sub); font-size: 14px; line-height: 1.65; text-align: center; overflow-wrap: anywhere; }
.room-opening p { margin: 0; }
.lz .room-opening button { display: inline-flex; min-height: 0; margin: -10px 0 -10px 4px; padding: 10px 0; vertical-align: baseline; }
.room-aside { width: min(640px, 100%); padding: 12px 16px 14px; border-radius: 16px; background: var(--lz-surface); border: 1px solid var(--lz-line); }
.room-aside p { margin: 8px 0 0; font-size: 16px; line-height: 1.7; white-space: pre-wrap; overflow-wrap: anywhere; }
.room-control-reply .lz-link { display: inline-flex; min-height: 0; vertical-align: baseline; }
/* 核对结果摆出来时题面长，图标让位、字收小，回答框和发送键留在首屏。 */
.lz-room .lz-center:has(.check-card) .room-mark { display: none; }
.lz-room .lz-center:has(.check-card) h1 { font-size: clamp(18px, 1.6vw, 24px); line-height: 1.5; }
/* 面试官插话时先收矮代码，回答框留在首屏。 */
.lz-room .lz-center:has(.room-aside, .check-card, .speech-tag) .lz-source pre { max-height: 13dvh; }
.lz-room .lz-center:has(.check-card) .lz-source pre { max-height: 9dvh; }
.room-spot { display: grid; gap: 2px; max-width: 520px; margin: 0 auto 28px; padding: 14px 20px; border-radius: 16px; background: var(--lz-surface); text-align: left; }
.room-spot dt { color: var(--sub); font-size: 13px; }
.room-spot dd { margin: 0 0 8px; overflow-wrap: anywhere; }
.room-spot dd:last-child { margin: 0; }
.book-short { display: none; }
.book-veil { position: fixed; inset: 0; z-index: 7; background: #10214433; }
/* 够宽时本子停在右边，题面和回答挪到左边，一样看得全。 */
@media (min-width: 1180px) {
  .book-veil { display: none; }
  .with-book { width: calc(100vw - 396px); max-width: 1000px; margin-left: max(0px, calc((100vw - 380px - 1000px) / 2)); margin-right: 0; }
}
@media (max-width: 640px) {
  .room-where { gap: 8px; }
  .book-word { display: none; }
  .lz .book-short { display: inline; }
  /* 小屏上面试官话多的时候，先让出图的位置，页脚留在首屏。 */
  .lz-center:has(.room-aside, .check-card, .room-opening, .room-origin) .room-mark { display: none; }
}
.timing-confirmation {
  color: var(--lz-blue);
  font-size: 14px;
  line-height: 1.65;
}
.timing-confirmation button {
  color: inherit;
  text-decoration: underline;
  padding: 7px 10px;
}
.room-decision {
  margin: auto;
  border: 0;
  padding: 0;
  width: min(430px, calc(100vw - 32px));
  max-height: calc(100dvh - 32px);
  border-radius: var(--lz-panel);
  color: var(--ink);
  background: var(--lz-paper);
}
.room-decision .lz-card {
  display: grid;
  gap: 18px;
}
.room-decision .lz-row {
  justify-content: flex-end;
}
.lz-person,
.correcting {
  display: flex;
  align-items: center;
  justify-content: center;
  flex-wrap: wrap;
  gap: 8px;
}
.lz-person > span:not(.speech-tag) {
  background: var(--lz-surface);
  border: 1px solid var(--lz-line);
  border-radius: 8px;
  font-size: 12px;
  color: var(--sub);
  padding: 1px 7px;
  letter-spacing: 0;
}
.live-history article small {
  display: block;
  font-size: 13px;
  color: var(--blue);
  margin-bottom: 5px;
}
.live-history article p {
  white-space: pre-wrap;
}
.live-history article .lz-link,
.live-history .lz-split .lz-link,
.correcting button {
  min-height: 32px;
}
.lz-room .lz-center .lz-input textarea {
  font-size: 16px;
  padding: 14px 18px 8px;
  scroll-margin-bottom: 105px;
}
.lz-room .lz-center :is(button, summary) {
  scroll-margin-bottom: 105px;
}
.lz-room footer .lz-menu {
  max-height: calc(100dvh - 120px);
  overflow-y: auto;
}
:is(.prepare-choice, .pace-choice) { padding: 10px 12px; max-width: 290px; }
:is(.prepare-choice, .pace-choice) label { display: flex; align-items: center; gap: 8px; font-weight: 600; cursor: pointer; }
:is(.prepare-choice, .pace-choice) input { width: 18px; height: 18px; accent-color: var(--lz-blue); }
:is(.prepare-choice, .pace-choice) p { margin: 6px 0 0; font-size: 13px; line-height: 1.45; color: var(--lz-sub); }
.lz-source pre .where { opacity: .72; font-family: system-ui, 'Microsoft YaHei', sans-serif; }
.lz-source pre:focus-visible {
  outline: 2px solid var(--lz-focus);
  outline-offset: -3px;
}
.run-result p {
  display: flex;
  gap: 12px;
  border-top: 1px solid #384663;
  padding: 9px 18px;
  font-size: 14px;
}
.run-result p strong {
  flex: none;
}
@media (max-width: 640px) {
  .lz-room .lz-center {
    padding: 18px 0;
  }
  .lz-room:has(.lz-source) .lz-center {
    gap: 10px;
  }
  .lz-source pre {
    padding: 10px 12px;
    white-space: pre-wrap;
    overflow-wrap: anywhere;
    font-size: 13px;
  }
  .lz-room .lz-center h1 {
    text-wrap: pretty;
  }
  .room-decision .lz-card {
    padding: 18px;
  }
  .room-decision .lz-row button {
    flex: auto;
  }
  .lz-room .lz-center .lz-input textarea {
    padding: 12px 14px 6px;
  }
  .response-length span {
    display: none;
  }
}
.source-options {
  display: flex;
  align-items: center;
  justify-content: center;
  gap: 10px;
  flex-wrap: wrap;
  margin-top: 14px;
}
/* 现场控制条：紧跟题面，回应单独一行；按钮沿用次要样式，不与“发送”争主操作。 */
.room-control-reply {
  margin: -10px 0 0;
  max-width: 640px;
  color: var(--lz-blue);
  font-size: 15px;
  line-height: 1.6;
  text-align: center;
  overflow-wrap: anywhere;
}
/* 这行只是说明，能点的是后半句。 */
.room-control-reply.quiet { color: var(--sub); font-size: 14px; }
.room-controls {
  display: grid;
  justify-items: center;
  gap: 10px;
  margin-top: -6px;
}
.room-controls .lz-row {
  justify-content: center;
  flex-wrap: wrap;
  gap: 8px;
}
.room-controls :is(.lz-secondary, .lz-link) {
  min-height: 38px;
  font-size: 14px;
}
.control-tight {
  display: none;
}
/* 矮屏（横屏手机、小窗）：控制条收成一行短标签，并让出品牌图的位置，页脚的暂停与结束仍留在首屏。 */
@media (max-height: 640px) {
  .lz-center:has(.room-controls) .room-mark {
    display: none;
  }
  .room-controls {
    gap: 4px;
    margin-top: -4px;
  }
  .room-controls > .lz-row:first-child {
    flex-wrap: nowrap;
    gap: 6px;
  }
  .room-controls :is(.lz-secondary, .lz-link) {
    min-height: 30px;
    padding: 3px 10px;
    font-size: 13px;
  }
  .control-wide {
    display: none;
  }
  .control-tight {
    display: inline;
  }
}
.lz .original-check {
  margin: auto;
  max-height: 88dvh;
  width: min(520px, 94vw);
  line-height: 1.65;
  color: var(--ink);
  background: var(--lz-paper);
}
.original-check::backdrop,
.room-decision::backdrop {
  background: #10214466;
  backdrop-filter: blur(5px);
}
.original-check p,
.original-check label,
.original-check pre {
  margin: 11px 0;
  text-align: left;
}
.lz .original-check label.lz-agree {
  padding: 10px 12px;
  border: 1px solid var(--line);
  border-radius: var(--lz-control);
  display: flex;
  align-items: center;
  gap: 10px;
  cursor: pointer;
  color: var(--ink);
  font-size: 15px;
}
.lz .original-check label:has(:checked) {
  background: var(--sky);
  border-color: var(--lz-focus);
}
.lz .original-check .lz-agree input {
  margin: 0;
}
.original-check button.lz-primary {
  width: 100%;
  margin-top: 10px;
}
.explanation {
  max-height: 8em;
  overflow: auto;
  overflow-wrap: anywhere;
}
.local-prompt { background: var(--lz-sky); border-radius: 12px; padding: 8px 12px; font-size: 14px; }
.local-prompt button { margin-inline-start: 10px; }
.lz-room footer .lz-menu { max-height: min(72dvh, 550px); overflow-y: auto; }
.basis-dialog .lz-card { max-height: 82dvh; overflow: auto; overflow-wrap: anywhere; }
.basis-dialog details { margin: 12px 0; padding: 12px; background: var(--lz-tint); border-radius: 10px; }
.basis-dialog summary { cursor: pointer; }
.basis-return { position: sticky; bottom: -1px; padding: 8px 0; background: var(--lz-surface, white); }
.basis-kicker { color: var(--lz-accent); font-weight: 600; }
.basis-quote { padding: 12px; border-left: 3px solid var(--lz-accent); background: var(--lz-sky); }
.basis-because { margin: 14px 0; }
.basis-because figcaption { margin-bottom: 6px; color: var(--lz-sub); font-size: 14px; }
.basis-because blockquote { margin: 0; white-space: pre-wrap; }
.basis-because p { margin: 10px 0 0; }
.basis-jd { white-space: pre-wrap; overflow-wrap: anywhere; max-height: 32dvh; overflow: auto; }
.lz-center > .room-message {
  position: sticky;
  bottom: 0;
  z-index: 2;
  max-width: 100%;
  overflow-wrap: anywhere;
  background: var(--lz-surface, white);
  padding: 6px 10px;
  border-radius: 10px;
}
.room-message button { flex-shrink: 0; }
</style>
