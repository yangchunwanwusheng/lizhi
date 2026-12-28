/** 下一场会怎样面这个人：学到了什么、依据哪句原话、换了之后问法有什么不同。 */
import { request } from '../api';
import { post } from './model';

/** 问了几问，各答得怎么样。 */
export type Count = { asked: number; clear?: number; half?: number; stuck?: number; unclear?: number };
type Went = 'clear' | 'half' | 'stuck' | 'unclear' | 'helped' | 'revised' | 'none';
/** 这一场试过的那条新问法。note和verdict是服务给的整句。 */
export type Tryout = {
  id: string; line: string; why?: string; quotes?: string[]; state: Approach['state']; used?: Count; plain?: Count;
  rows?: { question: string; used: boolean; went: Went }[]; note?: string; verdict?: string; can?: ('keep' | 'drop')[];
};
export type Trial = { wins?: number; ties?: number; losses?: number; before?: string; after?: string };
export type Approach = {
  id: string; knob?: string; line: string; why?: string; quotes?: string[]; state: 'on' | 'off' | 'rejected' | 'trying';
  /** 正在试用时才有：开场前那段话、是不是在等他定、已经试过的几场。question是还没试过、先问他一句的那种。 */
  tryout?: { notice?: string; ask?: boolean; question?: { when: string; saw: string; rank: number } | null; tries?: { session_id: string; used: Count; plain: Count }[] } | null;
  trial?: Trial | null; effect?: { line?: string } & Record<string, unknown>; session_id?: string;
};
type Found = string | { id?: string; line?: string; why?: string };
export type Learning = {
  state: 'none' | 'running' | 'done' | 'failed'; step?: 'reading' | 'trying' | 'judging'; reason?: string; // 没学成、或者没什么可改时的原因
  found?: Found[]; kept?: Found[]; dropped?: Found[];
  /** 记进案卷、下一场面试官看得到的话。整句由服务给。 */
  noted?: Found[];
  /** 这一场新学到、下一场要先试试的。 */
  trying?: { id: string; line: string }[];
  /** 拿不准、等他点头的。 */
  asking?: { id: string; line: string }[];
  /** 这一场试的那条，结束后马上就有，不等学习跑完。 */
  tryout?: Tryout | null;
};
export type Pulse = {
  pace?: 'slow' | 'ok' | 'fast'; depth?: 'easy' | 'ok' | 'hard'; help?: 'less' | 'ok' | 'more';
  best_turn?: string; worst_turn?: string; note?: string;
};
const at = (id: string) => '/api/approaches/' + encodeURIComponent(id);
const session = (sid: string) => '/api/approaches/sessions/' + encodeURIComponent(sid);
type Choice = Approach & { related?: Approach[] };
/** 换掉或恢复的那一条也一起更新。 */
export function applyChoice(items: Approach[], { related = [], ...row }: Choice) {
  for (const change of [row, ...related]) {
    const item = items.find((one) => one.id === change.id);
    if (item) Object.assign(item, change);
  }
}
export const approaches = {
  list: (mission: string) => request<{ items: Approach[] }>('/api/approaches?mission_id=' + encodeURIComponent(mission)).then((r) => r.items),
  set: (id: string, action: 'on' | 'off' | 'forget' | 'keep' | 'drop', init: RequestInit = {}) =>
    request<Choice>(at(id), { ...init, method: 'POST', body: JSON.stringify({ action }) }),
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
  const settled = items.filter((item) => item.state !== 'rejected' && item.state !== 'trying');
  const mine = settled.filter((item) => item.session_id === sid), named = settled.filter((item) => ids.has(item.id));
  // 试用中的那条他已经定了，也还在这一场的名下，不能点完就不见。
  const decided = settled.filter((item) => [...(learning?.trying || []), ...(learning?.asking || [])].some((row) => row.id === item.id));
  return [...new Set([...(named.length ? named : mine), ...decided])];
}
/** 这一场新学到、下一场先试试的。列表里还没读到的，先把那句话摆出来。 */
export function tryingOf(items: Approach[], learning: Learning | undefined, sid: string): Approach[] {
  const named = learning?.trying || [], rows = items.filter((item) => item.state === 'trying' && !item.tryout?.question);
  if (!named.length) return rows.filter((item) => item.session_id === sid && item.id !== learning?.tryout?.id);
  return named.flatMap((row) => {
    const item = items.find((one) => one.id === row.id);
    return !item ? { ...row, state: 'trying' as const } : item.state === 'trying' ? item : [];
  });
}
/** 在哪儿问：面完的复盘页、开场之前、习惯那一页。 */
type Place = 'after' | 'before' | 'book';
/** 拿不准的一次只问一条，要紧的先问。写了场次就只问那一场看出来的。 */
export const askOf = (items: Approach[], sid?: string) =>
  items.filter((item) => item.state === 'trying' && item.tryout?.question && (!sid || item.session_id === sid)).sort((a, b) => a.tryout!.question!.rank - b.tryout!.question!.rank)[0];
/** 先说看到了什么，再问要不要。看到的事由服务按记录数好，这里不替他说喜欢什么。 */
export function askText(item: Approach, place: Place) {
  const { when = '', saw = '' } = item.tryout?.question || {};
  return (place === 'after' ? '这一场' : when) + saw + '。' + { after: '下一场', before: '这场', book: '以后' }[place] + item.line + '，行吗？';
}
export const answeredText = (state: Approach['state'], place: Place) =>
  state === 'on' ? '好，' + (place === 'before' ? '这场就' : '下一场起就') + '这样问。' : state === 'trying' ? '' : '好，照旧。这一条以后不再问你。';
/** 没采用的：进度里写了原因就用它，没有时看列表里被否掉的。 */
export function droppedOf(items: Approach[], learning: Learning | undefined, sid: string) {
  const rows = (learning?.dropped || []).map((row) => ({ line: lineOf(row), why: whyOf(row) }));
  const rest = items.filter((item) => item.state === 'rejected' && item.session_id === sid).map(({ line, why }) => ({ line, why: why || '' }));
  return (rows.length ? rows : rest).filter((row) => row.line);
}
const WENT: Record<Went, string> = { clear: '讲清了', half: '说了一半', stuck: '没说上来', unclear: '问回了题意', helped: '提示后回答', revised: '已更正', none: '没有答' };
/** 两种问法各问了哪几问，答得怎么样。只摆原样，不算比例。 */
export function sidesOf(tryout: Tryout) {
  const side = (used: boolean) => (tryout.rows || []).filter((row) => row.used === used)
    .map((row) => ({ question: row.question.replaceAll('`', ''), went: WENT[row.went] || WENT.none, tone: row.went }));
  return [{ id: 'new', title: '照新问法问的', rows: side(true) }, { id: 'old', title: '照原来问的', rows: side(false) }];
}
/** 依据连成一句：说过的话加引号，按过的按钮照写。 */
export function becauseText(quotes: string[] = []) {
  // 复盘里点的感受，后端记作“你点了：题目太难”，那也是按的，不是说的。
  const two = quotes.slice(0, 2).map((q) => q.replace(/^你点了：(.+)$/, '点了“$1”')), pressed = (q: string) => /^[按点]了“.*”$/.test(q);
  const said = two.filter((q) => !pressed(q)).map((q) => '“' + q + '”').join(''), did = two.filter(pressed).join('，');
  return two.length ? '因为你' + [said && '说过' + said, did].filter(Boolean).join('，还') + '。' : '';
}
/** 记进案卷的话。服务给的是带编号的一行，早先存下的是整句。 */
export const notedOf = (now?: Learning) => (now?.noted || []).map((row) => (typeof row === 'string' ? row : row.line || '')).filter(Boolean);
/** 他定了以后回一句准话。 */
export const settledText = (state: Approach['state']) => (state === 'on' ? '好，下一场起都这样问。' : state === 'trying' ? '' : '好，以后不这样问了。');
/** 有没有可对照的两种问法：两边都有，而且真的不一样。 */
export const pairOf = (trial?: Trial | null) => !!trial?.before?.trim() && !!trial.after?.trim() && trial.before.trim() !== trial.after.trim();
/** 试过几场、一共这样问过几问。还没试过返回空。 */
export function triedText(item: Approach) {
  const tries = item.tryout?.tries || [], asked = tries.reduce((n, t) => n + (t.used?.asked || 0), 0);
  return tries.length ? `试了${tries.length}场，这样问过${asked}问。` : '';
}
/** 试过几次、几次更合适。没有试的（本人明说的）返回空。 */
export function trialText(trial?: Trial | null) {
  const { wins = 0, ties = 0, losses = 0 } = trial || {}, total = wins + ties + losses;
  if (!total) return '';
  return '拿这场的' + total + '个时刻两种问法各问一遍，' + [wins && wins + '次看起来新的更合适', ties && ties + '次差不多', losses && losses + '次看起来原来的更合适'].filter(Boolean).join('，') + '。';
}
