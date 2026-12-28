import type { InterviewReceipt, ReviewAttempt, ReviewOriginalTurn, ReviewTurn, StudioState } from '../api';

type LinkedTurn = ReviewOriginalTurn & {
  parent_turn_id?: string;
  return_receipt_id?: string;
  review?: ReviewTurn;
};
type SubmittedAttempt = ReviewAttempt & {
  challenge_turn_id?: string;
  challenge_receipt?: InterviewReceipt;
  entry_source?: string;
};
type DisplayAttempt = ReviewAttempt & { interview?: InterviewReceipt };
type Run = { originId: string; receipt: InterviewReceipt };
export type PlaybackTurn = ReviewOriginalTurn & { runs: Run[] };
export type LocalClip = { sid: string; submissionId: string; url: string; seconds: number };

// 录像可能迟于下一问才就绪，只有本场已确认的同一次提交可以取回它。
export function clipsForAnswer(clips: LocalClip[], turn?: ReviewOriginalTurn): LocalClip[] {
  if (!turn?.session_id || !turn.client_submission_id || turn.retracted || turn.control || turn.next_action === 'wait')
    return [];
  return clips.filter((clip) => clip.sid === turn.session_id && clip.submissionId === turn.client_submission_id);
}

// 交卷时回执挂在发出邀请的回答上。回场后以同一场次、邀请轮次和提交编号
// 定位对应追问；没有匹配的作答时仍从原题回看，不改写原始对话和练习关联。
export function reviewPlayback<T extends LinkedTurn>(turns: T[]) {
  // 手动转场也能挂实战回执。转给回场那一答后再拿掉按钮。
  const rows = turns.filter(t => !t.retracted && (!t.control || t.review_note || t.challenge_receipt) && t.next_action !== 'wait').map(t => ({
    ...t, ...(t.control && t.review_note ? {answer: t.control_text || ''} : {}), runs: [] as Run[], submissions: [] as DisplayAttempt[],
  }));
  for (const owner of rows) {
    const targets = new Map<string, typeof owner>();
    function attach(receipt: InterviewReceipt) {
      if (!receipt.attempt_id || (receipt.session_id && receipt.session_id !== owner.session_id)) return;
      const existing = targets.get(receipt.attempt_id);
      if (existing) return existing;
      let target = rows.find(t => owner.session_id && t.session_id === owner.session_id &&
        t.parent_turn_id === owner.turn_id && t.return_receipt_id === receipt.attempt_id) ?? owner;
      // 更正的是回场口述，不是原始提交。只沿同一环节、同一场次的后续更正移动展示位置。
      if (target !== owner) {
        for (const next of rows.slice(rows.indexOf(target) + 1)) {
          if (next.correction_of !== target.turn_id || next.session_id !== owner.session_id ||
              next.stage_id !== target.stage_id || next.next_action === 'wait') continue;
          if (next.parent_turn_id && next.parent_turn_id !== owner.turn_id) continue;
          if (next.return_receipt_id && next.return_receipt_id !== receipt.attempt_id) continue;
          target = next;
        }
      }
      target.runs.push({ originId: owner.turn_id, receipt });
      targets.set(receipt.attempt_id, target);
      return target;
    }
    const original = owner.challenge_receipt;
    for (const attempt of (owner.review?.attempts || []) as SubmittedAttempt[]) {
      const receipt = attempt.challenge_receipt ||
        (original?.attempt_id === attempt.id ? original : undefined);
      if (!receipt || attempt.entry_source === 'report') {
        owner.submissions.push(attempt);
        continue;
      }
      if (receipt.attempt_id !== attempt.id ||
        (attempt.challenge_turn_id && attempt.challenge_turn_id !== owner.turn_id)) continue;
      attach(receipt)?.submissions.push({ ...attempt, interview: receipt });
    }
    // 较早的场次可能只保留了判题回执。
    if (original) attach(original);
  }
  return rows.filter(t => !t.control || t.review_note || t.runs.length);
}

export function submissionLabel(a: DisplayAttempt) {
  if (a.interview) {
    const mode = a.interview.mode === 'vibe' ? ' · Vibe Coding' : a.interview.mode === 'code' ? ' · 独立编程' : '';
    const help = a.review_phase === 'guided' || a.interview.hinted ? ' · 获得帮助' : '';
    return '面试实战' + mode + help;
  }
  if (a.review_phase === 'retest_practice') return '复测题练习';
  return a.review_phase === 'independent' ? '独立复测' : a.review_phase === 'guided' ? '获得帮助' : '练习';
}

const topics = new Map([
  ['team_size', '团队规模'],
  ['hiring', '招聘流程'],
  ['mentoring', '导师与带教'],
  ['onboarding', '入职任务'],
  ['assessment', '考核标准'],
  ['tool_outcome', '工具与任务成功率'],
  ['retrieval_quality', '检索与回答质量'],
  ['service_quality', '服务质量指标'],
  ['technical_process', '工程实践'],
  ['pay', '薪酬与福利'],
  ['oncall', '值班安排'],
  ['work', '岗位分工'],
  ['collaboration', '团队协作'],
  ['growth', '个人成长'],
]);

interface PendingGroup {
  title: string;
  items: ReviewOriginalTurn[];
}

export function replyLabel(t: ReviewOriginalTurn) {
  if (t.reply_source === 'posting') return '岗位原文';
  if (t.reply_source === 'company') return '公司背景';
  if (t.reply_source === 'hypothetical') return '模拟举例';
  if (t.reply_source === 'unknown' || t.engine === 'local') return '待确认';
  return '对话记录';
}

type StageRow = Pick<PlaybackTurn, 'turn_id' | 'stage_id' | 'stage_title' | 'runs'>;
type StageRun = {
  plan?: { stages: { id: string; title: string }[] };
  stage_history?: { id: string; seconds?: number; execution_turn_id?: string }[];
};

/**
 * 按环节归拢对话，列表筛选和环节用时共用。
 * 实战提交挂在发起它的那一问或回场的追问上，两种都算进实战环节，不然筛“独立编程”会漏掉真正交过的代码。
 */
export function stageGroups(rows: StageRow[], timeline?: StageRun) {
  const planned = (timeline?.plan?.stages || []).map(({ id, title }) => ({ id, title }));
  const known = new Set(planned.map((s) => s.id));
  for (const t of rows) {
    if (!t.stage_id || known.has(t.stage_id)) continue;
    known.add(t.stage_id);
    planned.push({ id: t.stage_id, title: t.stage_title || '其他对话' });
  }
  return planned.map((stage) => {
    const history = timeline?.stage_history?.find((s) => s.id === stage.id);
    const submitted = (t: StageRow) => t.runs.some(({ originId, receipt }) => history?.execution_turn_id
      ? originId === history.execution_turn_id && (!receipt.mode || receipt.mode === stage.id)
      : receipt.mode === stage.id);
    return {
      ...stage,
      seconds: history?.seconds || 0,
      turns: rows.filter((t) => t.stage_id === stage.id || submitted(t)).map((t) => t.turn_id),
      submitted: rows.find(submitted)?.turn_id,
    };
  });
}
export type StageGroup = ReturnType<typeof stageGroups>[number];

// Retain all turns for playback. Only active answers count towards feedback.
// 停用、撤回的几答仍占一问，编号才和服务端一致。拿去评、重答、对比之前再用muted筛掉。
export function effectiveAnswers<T extends StageViewTurn & { answer?: string; muted?: boolean }>(rows: T[]) {
  const replaced = new Set(rows.filter(t => !t.retracted).map(t => t.correction_of).filter(Boolean));
  return rows.filter(t => !t.retracted && !t.control && !replaced.has(t.turn_id) &&
    t.next_action !== 'wait' && t.stage_id !== 'questions' && (t.answer?.trim() || t.muted) &&
    !['rephrase','withdraw','thinking','clarify_question','ask_employer','no_questions'].includes(t.decision?.intent || ''));
}

// 没指定看哪场时，停在最近一场结束了且有作答的上面。刚开场就结束的空场次仍可在下拉框里选。
export function defaultSession(
  report: { interview_timelines: { session_id: string; finished_at?: string | null }[]; turns: ReviewOriginalTurn[] },
  newestFirst: string[],
) {
  const finished = new Set(report.interview_timelines.filter(s => s.finished_at).map(s => s.session_id));
  const answered = (sid: string) => effectiveAnswers(report.turns.filter(t => t.session_id === sid)).length > 0;
  return newestFirst.find(sid => finished.has(sid) && answered(sid)) || newestFirst.find(answered) || newestFirst[0] || '';
}

export function groupInterviewTurns<T extends ReviewOriginalTurn>(rows: T[]) {
  const visible = rows.filter((t) => !t.retracted);
  const replaced = new Set(visible.map((t) => t.correction_of).filter(Boolean));
  const active = visible.filter(
    (t) =>
      !replaced.has(t.turn_id) &&
      !t.control &&
      t.next_action !== 'wait' &&
      !['rephrase', 'no_questions', 'withdraw', 'thinking'].includes(t.decision?.intent || ''),
  );
  const answered = effectiveAnswers(rows);
  const asked = active.filter((t) => t.stage_id === 'questions');
  const groups = new Map<string, PendingGroup>();
  for (const t of asked) {
    if (t.muted || replyLabel(t) !== '待确认') continue;
    const title = topics.get(t.followup_topic || '') || '其他问题';
    const group = groups.get(title) || { title, items: [] };
    group.items.push(t);
    groups.set(title, group);
  }
  return { answered, asked, pending: Array.from(groups.values()) };
}

type StageTurn = {
  turn_id?: string; stage_id?: string; retracted?: boolean; correction_of?: string; next_action?: string; control?: boolean;
};

// 当前题面的承载轮次：等待与纯控制不换题；换方向的控制轮带着新题面，仍是当前题。
// 与服务端 last_live_turn 的口径一致，双端对“现在问的是哪一句”不能有分歧。
export function currentQuestion<T extends StageTurn>(turns: T[], stageId: string) {
  const visible = turns.filter((t) => !t.retracted);
  const replaced = new Set(visible.map((t) => t.correction_of).filter(Boolean));
  return [...visible].reverse().find((t) =>
    !!t.turn_id && t.stage_id === stageId && t.next_action !== 'wait' && t.next_action !== 'control' && !replaced.has(t.turn_id),
  );
}

// 入参为本场对话。等待轮本身不是回答，其显式撤回的旧回答也不可再次更正。现场按钮同样不是回答。
export function latestStageAnswer<T extends StageTurn>(turns: T[], stageId: string) {
  const visible = turns.filter((t) => !t.retracted);
  const replaced = new Set(visible.map((t) => t.correction_of).filter(Boolean));
  return [...visible].reverse().find((t) =>
    !!t.turn_id && t.stage_id === stageId && t.next_action !== 'wait' && !t.control && !replaced.has(t.turn_id),
  );
}

// 交卷后本人又接着说，那一答就还没说完：题面、题号和环节都按没交时的样子给。环节可能已经往后走，退回它所在的那一个。
export function beforeAnswer(state: StudioState, turnId?: string): StudioState {
  const turn = turnId ? state.counterfactual_turns.find((t) => t.turn_id === turnId) : undefined;
  const session = state.interview_session, agenda = session?.agenda;
  if (!turn || !agenda) return state;
  const index = agenda.plan.stages.findIndex((stage) => stage.id === turn.stage_id);
  // 交接时问的那句只跟着当前环节走。退回来以后，这个环节的第一问要看那一答自己记的题面。
  const stages = agenda.plan.stages.map((stage, i) => (i === index ? { ...stage, opening: turn.question || stage.opening } : stage));
  return {
    ...state,
    counterfactual_turns: state.counterfactual_turns.filter((t) => t !== turn),
    interview_session: index < 0 || index === agenda.index ? session : {
      ...session!, agenda: {
        ...agenda, index, plan: { ...agenda.plan, stages }, spent_seconds: 0, budget_seconds: 60 * stages[index].minutes,
      },
    },
  };
}

type StageViewTurn = StageTurn & { answer?: string; followup_question?: string; decision?: { intent?: string } };

// 面试间对“本环节现在是什么状态”的一次取值，房间与刷新恢复共用同一口径：
// - latest：最后一条记录，等待提示只看它；
// - carrier：当前题面的承载轮次；
// - last：最近一条真实回答，更正与实战邀请只认它；
// - control：面试官对按钮的回应，只在它仍是最新一条时给出。重听、换说法与换方向的控制轮本身就是题面，不另给回应；
// - answered：已作答轮数，控制与等待不计。
export function stageTurns<T extends StageViewTurn>(relevant: T[], stageId: string) {
  const latest = relevant.at(-1);
  const asked = latest?.control && latest.decision?.intent === 'repeat';
  return {
    latest,
    carrier: currentQuestion(relevant, stageId),
    last: latestStageAnswer(relevant, stageId),
    control: latest?.control && latest.next_action === 'control' && !asked ? latest : undefined,
    answered: effectiveAnswers(relevant).length,
  };
}
