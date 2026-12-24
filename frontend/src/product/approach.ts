/** 下一场会怎样面这个人：学到了什么、依据哪句原话、换了之后问法有什么不同。 */
import { request } from '../api';
import { post } from './model';

export type Trial = { wins?: number; ties?: number; losses?: number; before?: string; after?: string };
export type Approach = {
  id: string; knob?: string; line: string; why?: string; quotes?: string[]; state: 'on' | 'off' | 'rejected';
  trial?: Trial | null; effect?: { line?: string } & Record<string, unknown>; session_id?: string;
};
type Found = string | { id?: string; line?: string; why?: string };
export type Learning = {
  state: 'none' | 'running' | 'done' | 'failed'; step?: 'reading' | 'trying' | 'judging'; reason?: string; // 没学成、或者没什么可改时的原因
  found?: Found[]; kept?: Found[]; dropped?: Found[];
  /** 记进案卷、下一场面试官看得到的话。整句由服务给。 */
  noted?: string[];
};
export type Pulse = {
  pace?: 'slow' | 'ok' | 'fast'; depth?: 'easy' | 'ok' | 'hard'; help?: 'less' | 'ok' | 'more';
  best_turn?: string; worst_turn?: string; note?: string;
};
const at = (id: string) => '/api/approaches/' + encodeURIComponent(id);
const session = (sid: string) => '/api/approaches/sessions/' + encodeURIComponent(sid);
export const approaches = {
  list: (mission: string) => request<{ items: Approach[] }>('/api/approaches?mission_id=' + encodeURIComponent(mission)).then((r) => r.items),
  set: (id: string, action: 'on' | 'off' | 'forget', init: RequestInit = {}) =>
    request<Approach>(at(id), { ...init, method: 'POST', body: JSON.stringify({ action }) }),
  learning: (sid: string) => request<Learning>(session(sid)),
  pulse: (sid: string, value: Pulse) => post<unknown>(session(sid) + '/feedback', value),
};

export const STEPS = [
  { id: 'reading', name: '重看这一场' },
  { id: 'trying', name: '换几种问法试试' },
  { id: 'judging', name: '比一比哪种更适合你' },
] as const;
export const lineOf = (row: Found) => (typeof row === 'string' ? row : row.line || '');
export const whyOf = (row: Found) => (typeof row === 'string' ? '' : row.why || '');
/** 这一场留下的几条。进度里有编号就按编号对，没有就按出自哪一场。 */
export function keptOf(items: Approach[], learning: Learning | undefined, sid: string) {
  const ids = new Set((learning?.kept || []).flatMap((row) => (typeof row === 'object' && row.id ? [row.id] : [])));
  const mine = items.filter((item) => item.state !== 'rejected' && item.session_id === sid), named = items.filter((item) => item.state !== 'rejected' && ids.has(item.id));
  return named.length ? named : mine;
}
/** 没采用的：进度里写了原因就用它，没有时看列表里被否掉的。 */
export function droppedOf(items: Approach[], learning: Learning | undefined, sid: string) {
  const rows = (learning?.dropped || []).map((row) => ({ line: lineOf(row), why: whyOf(row) }));
  const rest = items.filter((item) => item.state === 'rejected' && item.session_id === sid).map(({ line, why }) => ({ line, why: why || '' }));
  return (rows.length ? rows : rest).filter((row) => row.line);
}
/** 试过几次、几次更合适。没有试的（本人明说的）返回空。 */
export function trialText(trial?: Trial | null) {
  const { wins = 0, ties = 0, losses = 0 } = trial || {}, total = wins + ties + losses;
  if (!total) return '';
  return '拿这场的' + total + '个时刻两种问法各问一遍，' + [wins && wins + '次看起来新的更合适', ties && ties + '次差不多', losses && losses + '次看起来原来的更合适'].filter(Boolean).join('，') + '。';
}
