import type { ReviewOriginalTurn } from '../api';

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
