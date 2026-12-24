import type { AskedQuestion, FeedbackPoint, FeedbackTurn } from '../api';

type Covered = { turn_id: string; turn_ids?: string[] };
type Answered = { turn_id: string; question: string; answer: string; root?: AskedQuestion };
/** 同一道题的一次回答。cue是他这次开口之前面试官说的话，hint表示那句话是新给的提示。 */
export interface Step { turn_id: string; said: string; cue: string; hint: boolean }

/** 讲评里的一条说的是哪几次回答。旧讲评一条只说一次。 */
export const turnsOf = (row: Covered) => (row.turn_ids?.length ? row.turn_ids : [row.turn_id]);
export const covers = (row: Covered, id: string) => turnsOf(row).includes(id);

const plain = (text = '') => text.replaceAll('`', '');
/** 卡片标题用的原题，不带面试官的接话。 */
export const titleOf = (t: Pick<Answered, 'question' | 'root'>) => plain(t.root?.question || t.question);
/** 这一次面试官实际怎么问的。 */
export const askedOf = (t: Pick<Answered, 'question' | 'root'>) => plain(t.root?.asked || t.root?.question || t.question);

/** 和这一问同属一道题的几次有效回答，按先后。 */
export function sameQuestion<T extends Answered>(t: T, rows: T[]): string[] {
  const key = t.root?.question_id;
  const ids = key ? rows.filter((row) => row.root?.question_id === key).map((row) => row.turn_id) : [];
  return ids.includes(t.turn_id) ? ids : [t.turn_id];
}

/** 先怎么答、给了什么提示、后来怎么答。只答过一次又没给过提示的，没有过程可讲，返回空。 */
export function stepsOf(ids: string[], rows: Answered[]): Step[] {
  const found = ids.flatMap((id) => rows.find((row) => row.turn_id === id) || []);
  if (found.length !== ids.length) return [];
  let level = 0;
  const steps = found.map((row, i) => {
    const given = row.root?.hint || 0, hint = given > level;
    level = Math.max(level, given);
    return { turn_id: row.turn_id, said: row.answer.trim(), cue: i || (hint && row.root?.asked) ? askedOf(row) : '', hint };
  });
  return steps.length > 1 || steps[0]?.cue ? steps : [];
}

/** 给过提示以后答出来的。没答出来就不这么写。 */
export const answeredWithHelp = (row?: Pick<FeedbackTurn, 'grade' | 'assisted'>) =>
  !!row && (row.assisted?.level || 0) > 0 && ['clear', 'partial'].includes(row.grade);

/** 没讲评成的和没复核成的分开说，后一种讲评还在。 */
export function unfinished(failures: { turns: string[]; reason: string; check?: boolean }[] = []) {
  const reasons = (check: boolean) => [...new Set(failures.filter((f) => !!f.check === check).map((f) => f.reason.replace(/[。；]+$/, '')))];
  return { unread: reasons(false), unchecked: reasons(true) };
}

/** 要点卡片的标题：讲评自带原题就用它，旧讲评从对话里取。 */
export const pointTitle = (p: Pick<FeedbackPoint, 'question'>, fallback = '') => plain(p.question || fallback);
