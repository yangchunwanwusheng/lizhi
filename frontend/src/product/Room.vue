<script setup lang="ts">
import { latestStageAnswer, type LocalClip } from './reviewTurns';
import { computed, nextTick, onMounted, onBeforeUnmount, ref, shallowRef, watch } from 'vue';
import {
  ArrowRight,
  CalendarDays,
  PencilLine,
  ChevronDown,
  Clock,
  Code2,
  Ellipsis,
  Keyboard,
  Mic,
  MicOff,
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
  type StudioState,
  type StageAnswer,
  type SourcePrediction,
} from '../api';
import { current, errText, uid, post } from './model';
import type { InterviewCallBridge } from '../workbench';
import { useCall } from './useCall';
import CallWave from './CallWave.vue';
import InterviewBrand from '../components/InterviewBrand.vue';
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
const session = computed(() => props.state.interview_session!),
  agenda = computed(() => session.value.agenda!);
const mid = props.state.mission.id,
  sid = session.value.session_id;
const turns = computed(() => props.state.counterfactual_turns.filter((t) => t.session_id === sid && !t.retracted));
const now = computed(() => current(session.value, turns.value));
const numberedTurns = computed(() => turns.value.filter((t) => t.next_action !== 'wait'));
const probe = computed(() =>
  now.value.stage.id === 'project'
    ? now.value.stage.probe || props.state.scan_result?.counterfactual_probes?.[0]
    : undefined,
);
const sourceLines = computed(() => {
  const lines = probe.value?.unified_diff.split('\n') ?? [];
  // 文件名已在标题显示。省去重复路径，窄屏下优先展示变更行。
  return lines[0]?.startsWith('--- ') && lines[1]?.startsWith('+++ ') ? lines.slice(2) : lines;
});
const lastStage = computed(() => agenda.value.index === agenda.value.plan.stages.length - 1);
const checking = ref<HTMLDialogElement>();
const prediction = ref<'pass' | 'fail'>();
const eligibleCheck = computed(
  () =>
    agenda.value.plan.live &&
    probe.value?.assessment_snapshot &&
    ['project_example', 'source_run'].includes(probe.value.mutation_type) &&
    !turns.value.some((t) => t.stage_id === 'project'),
);
const previousCheck = computed(() => now.value.last?.source_check);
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
}
function escapePopover() {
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
  try {
    if (text) sessionStorage.setItem(key, text);
    else sessionStorage.removeItem(key);
  } catch {
    notice.value = '无法在此标签页保存草稿，刷新前请先复制。';
  }
}
const unconfirmed = ref(sessionStorage.getItem(draftKey.value + '.pending') || '');
const previousDraft = ref(!!unconfirmed.value && sessionStorage.getItem(draftKey.value + '.previous') === '1');
function keepUnconfirmed(text: string, previous = false) {
  unconfirmed.value = text;
  previousDraft.value = !!text && previous;
  writeDraft(draftKey.value + '.pending', text);
  writeDraft(draftKey.value + '.previous', previousDraft.value ? '1' : '');
}
const workKey = 'lz.workdraft.' + sid;
const workDraft = ref(sessionStorage.getItem(workKey) || '');
watch(workDraft, (value) => writeDraft(workKey, value), { flush: 'sync' });
const draft = ref(sessionStorage.getItem(draftKey.value) || '');
// 思考和撤回不进入后端有效回答。更正入口与草稿恢复必须用同一个有效目标。
const lastSubmitted = computed(() => latestStageAnswer(turns.value, now.value.stage.id));
const savedCorrection = sessionStorage.getItem(draftKey.value + '.correction');
const correction = ref(savedCorrection && savedCorrection === lastSubmitted.value?.turn_id ? savedCorrection : undefined);
const correctedTurn = computed(() =>
  correction.value ? turns.value.find((t) => t.turn_id === correction.value) : undefined,
);
const displayedQuestion = computed(() => correctedTurn.value?.question || now.value.question);
const asking = computed(() => now.value.stage.id === 'questions' && !correction.value);
const replyLabels = { posting: '来自岗位说明', hypothetical: '模拟示例', unknown: '待向招聘方确认' };
const pausedForEdit = ref(false);
const showConversation = ref(false);
const failed = shallowRef<StageAnswer>(),
  connected = ref(false);
const elapsed = ref(session.value.elapsed_seconds),
  due = ref(0);
let timer: number,
  base = performance.now();
const remain = computed(() => Math.max(0, session.value.duration_minutes * 60 - Math.floor(elapsed.value)));
const clock = computed(() => Math.floor(remain.value / 60) + ':' + String(remain.value % 60).padStart(2, '0'));
let spokenEnd: { key: string; draft: string; length: number } | undefined;
// 授权仅存于当前Room实例，离场后默认关闭。
const prepareConsent = ref(false);
let prepared: { packet: StageAnswer; expiry: number } | undefined;
type PreparedFailure = { packet: StageAnswer; question: string; turn?: string; stage: string; challenge?: string };
let knownPreparedFailure: PreparedFailure | undefined;
const retryOffer = shallowRef<PreparedFailure>();
const requirePrepared = new WeakSet<StageAnswer>();
// 刷新后恢复已确认但未收到结果的提交。只保存提交元数据，正文沿用同题草稿。
// 不恢复预备授权，也不会在挂载时发起请求。
const savedSubmission = sessionStorage.getItem(draftKey.value + '.submission');
if (savedSubmission && draft.value.trim() && !correction.value) {
  try {
    const saved = JSON.parse(savedSubmission);
    if (saved?.session_id === sid && saved.expected_revision === session.value.revision &&
        (saved.interaction_mode === 'voice' || saved.interaction_mode === 'video') &&
        typeof saved.client_submission_id === 'string' && /^[0-9a-f]{32}$/.test(saved.client_submission_id)) {
      const packet: StageAnswer = {
        session_id: sid, expected_revision: session.value.revision, answer: draft.value.trim(),
        interaction_mode: saved.interaction_mode, client_submission_id: saved.client_submission_id,
        voice_playbacks: saved.voice_playbacks, final_segment_chars: saved.final_segment_chars, concise_questions: true,
      };
      requirePrepared.add(packet);
      failed.value = packet;
    }
  } catch {
    // 无法解析的本地缓存不是新提交的依据。
    sessionStorage.removeItem(draftKey.value + '.submission');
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
  if (!prepareConsent.value || !agenda.value.plan.live || !mic.value || !auto.value ||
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
      }
      call.mark(result.prepared ? 'prepare_answer_ready' : 'prepare_answer_skipped');
    },
    () => call.mark('prepare_answer_failed'),
  );
}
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
    if (!session.value.challenge && !editing.value && !offered.value && !confirm.value && !askVoice.value)
      void submit();
  },
  (blob, seconds, submissionId) => {
    emit('clip', { sid, seconds, submissionId, url: URL.createObjectURL(blob) });
  },
  keepUnconfirmed,
  { stable: prepareStableAnswer, invalidate: cancelPreparation },
);
const { mic, camera, muted, level, phase, partial, talking, notice, auto, longPause, recording } = call;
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
  recentUtterances: turns.value.slice(-3).flatMap((t) => [
    { speaker: 'interviewer' as const, id: 'q' + t.turn_id, text: t.question, timestamp: '' },
    { speaker: 'candidate' as const, id: 'a' + t.turn_id, text: t.answer, timestamp: '' },
  ]),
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
  if (mode.value === 'video' && mic.value && !camera.value) {
    mode.value = 'voice';
    notice.value = '已保留语音。如需再次出镜，请从更多操作接入视频。';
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
  if (busy.value) return busy.value;
  if (issue.value && mic.value && !partial.value && draft.value === failed.value?.answer) return '请先核对本次提交进度';
  if (connected.value) return '正在连接设备…';
  if (talking.value) return phase.value;
  if (muted.value) return '麦克风已关闭';
  if (now.value.waiting && !draft.value && !partial.value) return now.value.waiting;
  if (concluding.value && !correction.value) {
    if (asking.value) return mic.value && phase.value ? phase.value : '反问单独记录，没有问题可直接结束';
    return '可以结束面试，或再补充回答';
  }
  if (!mic.value) return asking.value ? '你的反问单独记录，不计入作答' : '文字作答';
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
  if (failed.value?.answer !== text.trim()) writeDraft(draftKey.value + '.submission');
  writeDraft(draftKey.value, text);
}, { flush: 'sync' });
watch(correction, (id) => writeDraft(draftKey.value + '.correction', id), { flush: 'sync' });
function removeDraft(key: string) {
  writeDraft(key);
  writeDraft(key + '.pending');
  writeDraft(key + '.previous');
  writeDraft(key + '.correction');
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
    spokenEnd = undefined;
    // 暂停和恢复会增加revision，但没有换题；新话轮即使题面相同也不能沿用旧音频。
    call.changeTurn(question === previousQuestion && challenge === previousChallenge && turn === previousTurn && stage === previousStage);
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
function editWaitingTurn() {
  const turn = turns.value.at(-1);
  if (!now.value.waiting || turn?.next_action !== 'wait' || transcript.value || unconfirmed.value) return;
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
    await call.speak(waitReply || displayedQuestion.value, role.value, waitReply ? 'wait' : 'question');
    if (run === reading && !busy.value && mic.value) clip();
  }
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
  await api.interviewSession(mid, { operation, expected_revision: session.value.revision });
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
async function task(title: string, fn: () => Promise<void>, play = true) {
  if (busy.value) return;
  const priorTurn = turns.value.at(-1)?.turn_id;
  busy.value = title;
  issue.value = '';
  more.value = false;
  confirm.value = '';
  due.value = 0;
  call.block(true);
  try {
    await fn();
    if (session.value.status === 'finished') return;
    call.block(false);
    busy.value = '';
    if (play && !paused.value && mic.value) {
      if (now.value.waiting && turns.value.at(-1)?.turn_id === priorTurn) clip();
      else void read(now.value.waiting);
    }
  } catch (e) {
    call.mark('request_failed');
    issue.value = errText(e) + ' 已保留当前进度。可核对进度或修改回答后再发送。';
    call.block(false);
  } finally {
    busy.value = '';
  }
}
function command(op: 'next' | 'finish' | 'pause' | 'resume') {
  if (op === 'pause') call.takePartial();
  void task(
    op === 'finish' ? '正在整理报告' : '正在切换…',
    async () => {
      await act(op);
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
    voice_playbacks: correction.value ? undefined : playback,
    concise_questions: true,
    final_segment_chars:
      mic.value && !editing.value && spokenEnd?.key === draftKey.value && spokenEnd.draft === draft.value
        ? spokenEnd.length
        : undefined,
    source_check: check,
  };
}
async function sendAnswer(check?: SourcePrediction) {
  const answer =
    draft.value.trim() || (check ? (check.prediction === 'pass' ? '预测全部通过' : '预测有样例失败') : '');
  if (!answer || busy.value || paused.value || offered.value || unconfirmed.value) return;
  const key = draftKey.value;
  if (!auto.value || check) cancelPreparation();
  const candidate = prepared;
  const currentPacket = makeAnswerPacket(answer, check,
    candidate?.packet.client_submission_id || (recordingDraft?.key === key ? recordingDraft.id : uid()),
    call.answerPlayback());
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
  writeDraft(key + '.submission', requirePrepared.has(packet)
    ? JSON.stringify({ ...packet, answer: undefined }) : undefined);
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
    await props.reload();
    clearDraft(key);
    if (
      !agenda.value.plan.live &&
      ('next_action' in t ? t.next_action : '') !== 'challenge' &&
      (remainingHere.value <= 0 || ('next_action' in t && t.next_action === 'advance')) &&
      !lastStage.value
    ) {
      await act('next');
    }
  });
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
function enterWorkspace(id: string, oldKey: string) {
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
      const accepted = sent && data.counterfactual_turns.some((t) =>
        t.session_id === sid && t.client_submission_id === sent.client_submission_id);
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
onMounted(() => {
  // 准备页和工作台可能在滚动状态下进入。只在首次挂载时复位。
  window.scrollTo({ top: 0, behavior: 'instant' });
  timer = window.setInterval(() => {
    if (!paused.value) elapsed.value = session.value.elapsed_seconds + (performance.now() - base) / 1000;
    if (busy.value) due.value++;
  }, 1000);
  if (workDraft.value && !session.value.challenge) void returned();
  if (mode.value !== 'text' && !paused.value && !unconfirmed.value) void connect(mode.value);
});
onBeforeUnmount(() => clearInterval(timer));
</script>
<template>
  <main class="lz-room" @pointerdown="closePopovers" @focusin="closePopovers" @keydown.esc="escapePopover">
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
    <button ref="historyButton" class="conversation-link" @click="showConversation = !showConversation" :aria-expanded="showConversation">
      <CalendarDays />面试安排与对话<ChevronDown />
    </button>
    <section class="live-history" v-if="showConversation" aria-label="面试安排与对话">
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
      <article v-for="t in [...turns].reverse()" :key="t.turn_id">
        <template v-if="t.next_action === 'wait'">
          <small>思考暂停 · 不计作答</small>
          <p>{{ t.answer }}</p>
        </template>
        <template v-else-if="t.stage_id === 'questions'">
          <small>我的反问{{ t.reply_source ? ' · ' + replyLabels[t.reply_source] : '' }}</small>
          <b>{{ t.answer }}</b>
          <p v-if="t.followup_question">{{ t.followup_question }}</p>
        </template>
        <template v-else>
          <small v-if="t.correction_of">更正后的回答</small>
          <b>{{ t.question.replaceAll('`', '') }}</b>
          <p>{{ t.answer }}</p>
        </template>
        <button
          class="lz-link"
          v-if="
            agenda.plan.live &&
            t.turn_id === lastSubmitted?.turn_id &&
            !offered &&
            !t.challenge_receipt &&
            !t.source_check &&
            t.stage_id !== 'questions' &&
            !transcript &&
            !unconfirmed &&
            !correction &&
            !busy &&
            !paused
          "
          @click="fixLast"
        >
          <PencilLine />更正这次回答
        </button>
      </article>
    </section>
    <section class="lz-center">
      <div v-if="paused" class="lz-pause">
        <h1>面试已暂停</h1>
        <p>已停止录制和收音，你的回答仍在。</p>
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
          :paused="!!busy || (muted && !talking)"
          :mic-level="level"
          :bands="call.bands"
        />
        <div class="lz-person">
          <template v-if="correctedTurn">更正第{{ numberedTurns.indexOf(correctedTurn) + 1 }}问</template>
          <template v-else-if="asking">候选人反问<template v-if="now.last?.reply_source"> · {{ replyLabels[now.last.reply_source] }}</template></template>
          <template v-else-if="now.waiting">{{ now.stage.host }} · 继续回答原题</template>
          <template v-else>{{ now.stage.host }} · 第{{ numberedTurns.length + 1 }}问</template>
          <span v-if="!ai">本地练习</span>
        </div>
        <h1 aria-live="polite">{{ displayedQuestion.replaceAll('`', '') }}</h1>
        <details v-if="probe" class="lz-source" :open="!camera">
          <summary>
            {{ probe.path }} · 第{{ probe.line_start }}行起 · {{ probe.after_code ? '查看改动' : '查看原函数' }}
          </summary>
          <pre tabindex="0" aria-label="本题源码"><span v-for="(line, i) in sourceLines" :key="i"
            :class="{ add: probe.after_code && line.startsWith('+'), removed: probe.after_code && line.startsWith('-') }"
          >{{ line }}<br/></span></pre>
        </details>
        <div v-if="eligibleCheck" class="source-options">
          <button :disabled="!!busy || !!unconfirmed" class="lz-secondary" @click="openCheck">
            <Code2 />用样例核对预测
          </button>
          <span class="lz-note">也可以直接口述</span>
        </div>
        <details class="lz-source run-result" v-if="previousCheck" open>
          <summary>本轮运行结果 · {{ previousCheck.source_hash.slice(0, 8) }}</summary>
          <template v-if="previousCheck.execution === 'completed' && previousCheck.tests.length">
            <p v-for="row in previousCheck.tests" :key="row.name">
              <strong :class="row.passed ? 'add' : 'removed'">{{ row.passed ? '通过' : '不符' }}</strong>
              <span>{{ row.name }} · 预期 {{ row.expected_preview }}，实际 {{ row.actual_preview }}</span>
            </p>
          </template>
          <p v-else>{{ previousCheck.feedback }}</p>
        </details>
        <div class="lz-state" role="status">
          <span v-if="mic && !muted" class="lz-dot" :style="{ transform: 'scale(' + (1 + level) + ')' }"></span
          >{{ label }}<small v-if="busy && due > 4">已等待{{ due }}秒</small>
        </div>
        <button v-if="now.waiting && !transcript && !unconfirmed && !correction" class="lz-link"
          :disabled="!!busy" @click="editWaitingTurn">
          <PencilLine />继续编辑刚才的话
        </button>
        <div v-if="concluding && !correction" class="lz-row">
          <button
            class="lz-primary"
            :disabled="!!busy"
            @click="
              call.disarm();
              confirm = 'finish';
            "
          >
            结束并复盘
          </button>
        </div>
        <p v-if="correction" class="lz-note correcting">
          正在更正上一轮。原答保留，以本次提交为准。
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
            maxlength="8000"
            aria-label="你的回答"
            :disabled="!!busy"
            @focus="call.disarm()"
            @keydown.ctrl.enter.prevent="submit()"
            @keydown.meta.enter.prevent="submit()"
            :placeholder="asking ? '输入你想向招聘方了解的问题' : '说说你的思路…'"
          ></textarea>
          <small class="response-length">{{ draft.length.toLocaleString() }} / 8,000<span> · Ctrl + Enter 发送</span></small>
          <button class="lz-primary" :disabled="!draft.trim() || !!busy || !!unconfirmed" @click="submit()">
            <Send />发送
          </button>
        </div>
        <div v-else class="lz-captions">
          <p ref="caption" @scroll="trackCaption">
            {{ draft }}<span>{{ partial }}</span>
          </p>
          <button v-if="transcript" class="lz-link" :disabled="!!busy" @click="correct()">修正转写</button>
          <button v-if="draft" class="lz-secondary" @click="submit()" :disabled="!!busy || !!partial">说完了</button>
        </div>
        <p v-if="remainingHere <= 0 && !busy" class="lz-note">
          {{ lastStage ? '建议收尾，可在说完后结束面试。' : '本环节建议用时已到，答完后会进入下一环节。' }}
        </p>
      </template>
      <div
        v-if="issue || notice || markedTime"
        :role="issue || notice ? 'alert' : 'status'"
        :class="issue || notice ? 'lz-error' : 'timing-confirmation'"
      >
        {{ issue || notice || '已标记在本机时序中。结束前可从更多菜单下载。' }}
        <button v-if="issue" :disabled="!!busy" @click="recover">核对进度</button>
        <button v-else @click="notice = ''; markedTime = false">关闭</button>
      </div>
      <div v-if="retryOffer && retryStillCurrent(retryOffer)" class="lz-note" role="status">
        <p>已核对本题尚未保存。重新生成会再次请求模型，可能额外计费。</p>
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
      <button v-if="mic" @click="talking ? call.interrupt() : read()" :disabled="!!busy">
        <Volume2 />{{ talking ? '打断' : '重听' }}
      </button>
      <button v-if="!paused" @click="command('pause')" :disabled="!!busy"><Pause />暂停</button>
      <button
        class="hangup"
        @click="
          call.disarm();
          confirm = 'finish';
        "
        :disabled="!!busy"
      >
        <PhoneOff />结束
      </button>
      <button ref="moreButton" class="more-button" :disabled="!!busy" @click="more = !more" :aria-expanded="more"><Ellipsis />更多</button>
      <div class="lz-menu" v-if="more">
        <div v-if="mic && auto" class="pace-choice">
          <label><input v-model="longPause" type="checkbox" />留出思考时间</label>
          <p>每段话转写完成后等4秒再接话。想立即提交时，点「说完了」。</p>
        </div>
        <div v-if="voice && agenda.plan.live" class="prepare-choice">
          <label><input v-model="prepareConsent" type="checkbox" aria-label="提前准备追问" />提前准备追问</label>
          <p>仅本场生效。未交卷的完整语音终稿会提前送给模型；续说可能额外计费，不会提前保存。开启录制时使用普通接话。</p>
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
          @click="
            call.mark('user_flag');
            more = false;
            markedTime = true;
          "
        >
          在本机时序中标记此刻
        </button>
        <button @click="call.download(); escapePopover()">下载脱敏通话时序</button>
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
      <p class="lz-note">仅在判题环境中运行本场保存的这个函数，不加载其他项目代码。仅核对样例，不计为独立成绩。</p>
      <button class="lz-primary" :disabled="!prediction || !!busy" @click="verify">运行并提交预测</button>
    </dialog>
    <dialog ref="decision" class="room-decision" aria-labelledby="room-decision-title" @cancel.prevent="closeDecision">
      <div class="lz-card" v-if="askVoice">
        <h2 id="room-decision-title">{{ unconfirmed ? '重说这题' : '接入语音' }}</h2>
        <p v-if="unconfirmed">接通后会清空本题草稿和未确认片段。取消或连接失败会保留原稿。</p>
        <p>百炼实时转写麦克风声音。视频仅在本机展示，不上传。</p>
        <label class="lz-agree"
          ><input type="checkbox" v-model="recordSelection" />视频模式下临时录制本人，刷新清除</label
        >
        <div class="lz-row">
          <button class="lz-secondary" autofocus @click="closeDecision">取消</button
          ><button class="lz-primary" @click="connect('voice')">同意并开麦</button
          ><button class="lz-secondary" @click="connect('video')">同意并开启视频</button>
        </div>
      </div>
      <div class="lz-card" v-else-if="confirm">
        <h2 id="room-decision-title">{{ confirm === 'finish' ? '结束并查看复盘？' : '进入下一环节？' }}</h2>
        <p>
          {{
            transcript || unconfirmed
              ? '尚未发送的草稿不会计入面试，继续将放弃草稿。'
              : confirm === 'finish' && !numberedTurns.length
                ? '还没有提交回答。现在结束，复盘中将没有可回看的问答。'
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
  background: white;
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
.lz-person span {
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
.lz .original-check {
  margin: auto;
  max-height: 88dvh;
  width: min(520px, 94vw);
  line-height: 1.65;
  color: var(--ink);
  background: white;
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
</style>
