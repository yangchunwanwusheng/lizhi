import type { InterviewReceipt, ReviewAttempt, ReviewOriginalTurn, ReviewTurn } from '../api';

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
  if (!turn?.session_id || !turn.client_submission_id || turn.retracted || turn.next_action === 'wait') return [];
  return clips.filter((clip) => clip.sid === turn.session_id && clip.submissionId === turn.client_submission_id);
}

// 交卷时回执挂在发出邀请的回答上。回场后以同一场次、邀请轮次和提交编号
// 定位对应追问；没有匹配的作答时仍从原题回看，不改写原始对话和练习关联。
export function reviewPlayback<T extends LinkedTurn>(turns: T[]) {
  // 等待不单独编号，也不能成为回场回执的归属题。
  const rows = turns.filter(t => !t.retracted && t.next_action !== 'wait').map(t => ({
    ...t, runs: [] as Run[], submissions: [] as DisplayAttempt[],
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
  return rows;
}

export function submissionLabel(a: DisplayAttempt) {
  if (a.interview) {
    const mode = a.interview.mode === 'vibe' ? ' · Vibe Coding' : a.interview.mode === 'code' ? ' · 独立编程' : '';
    const help = a.review_phase === 'guided' || a.interview.hinted ? ' · 获得帮助' : '';
    return '面试实战' + mode + help;
  }
  return a.review_phase === 'independent' ? '独立复测' : a.review_phase === 'guided' ? '获得帮助' : '练习';
}

const topics = new Map([
  ['hiring', '招聘流程'],
  ['mentoring', '导师与带教'],
  ['onboarding', '入职任务'],
  ['assessment', '考核标准'],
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
  if (t.reply_source === 'hypothetical') return '模拟举例';
  if (t.reply_source === 'unknown' || t.engine === 'local') return '待确认';
  return '对话记录';
}

// Retain all turns for playback. Only active answers count towards feedback.
export function groupInterviewTurns<T extends ReviewOriginalTurn>(rows: T[]) {
  const visible = rows.filter((t) => !t.retracted);
  const replaced = new Set(visible.map((t) => t.correction_of).filter(Boolean));
  const active = visible.filter(
    (t) =>
      !replaced.has(t.turn_id) &&
      t.next_action !== 'wait' &&
      !['rephrase', 'no_questions', 'withdraw', 'thinking'].includes(t.decision?.intent || ''),
  );
  const answered = active.filter((t) => t.stage_id !== 'questions' && t.answer.trim() &&
    !['clarify_question', 'ask_employer'].includes(t.decision?.intent || ''));
  const asked = active.filter((t) => t.stage_id === 'questions');
  const groups = new Map<string, PendingGroup>();
  for (const t of asked) {
    if (replyLabel(t) !== '待确认') continue;
    const title = topics.get(t.followup_topic || '') || '其他问题';
    const group = groups.get(title) || { title, items: [] };
    group.items.push(t);
    groups.set(title, group);
  }
  return { answered, asked, pending: Array.from(groups.values()) };
}

export function confirmationLines(groups: PendingGroup[]) {
  if (!groups.length) return [];
  const lines = ['## 待向招聘方确认'];
  for (const group of groups) {
    lines.push('### ' + group.title);
    for (const t of group.items) lines.push('- [ ] ' + t.answer.replace(/\s*\n\s*/g, ' '));
  }
  return lines;
}


// 入参为本场对话。等待轮本身不是回答，其显式撤回的旧回答也不可再次更正。
export function latestStageAnswer<T extends {
  turn_id?: string; stage_id?: string; retracted?: boolean; correction_of?: string; next_action?: string;
}>(turns: T[], stageId: string) {
  const visible = turns.filter((t) => !t.retracted);
  const replaced = new Set(visible.map((t) => t.correction_of).filter(Boolean));
  return visible.reverse().find((t) =>
    !!t.turn_id && t.stage_id === stageId && t.next_action !== 'wait' && !replaced.has(t.turn_id),
  );
}
