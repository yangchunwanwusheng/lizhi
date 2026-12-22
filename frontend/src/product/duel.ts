/** 当场对质：接口、类型，以及把结论说成人话。结论都由后端按真实执行重新算出。 */
import { request } from '../api';
import type { DiffLine, Outcome, Pick } from './mind';
import { post, uid } from './model';

export type Case = { conditions: string[]; view: Outcome; remark: string; scenario: number; text: string };
export type Prop = { line: number; count: number; belief: string; example: string; conditions: string[] };
export type Mend = { line: number; belief: string; fact: string; family: string; diff: DiffLine[] };
export type Kind = 'pending' | 'holds' | 'partial' | 'fails' | 'ask' | 'unclear' | 'unchecked' | 'opinion' | 'lost';
export type Part = {
  id: string; text: string; kind: Kind; why?: string; step?: 'write' | 'lab' | 'run' | 'review' | 'rewrite'; about?: string; said?: string;
  reading?: string; when?: string; expect?: string; matched?: number; total?: number; broken?: number; drafts?: number; designed?: number;
  proof?: Case[]; limits?: string[]; spared?: string[]; unsaid?: Case[]; props?: Prop[]; mend?: Mend;
  review?: { text: string; label: string; real: boolean; again: boolean }[];
};
export type Duel = {
  id: string; board_id: string; state: 'running' | 'done' | 'failed'; text: string; bet: '' | 'holds' | 'breaks'; previous: string | null;
  parts: Part[]; why: string; model?: string; created_at: string; score?: { holds: number; checked: number }; kept?: string[];
  before?: { text: string; holds: number; checked: number };
};
export type Said = {
  n: number; text: string; stance?: boolean; truth?: boolean; line?: number; matched?: number; props?: Prop[]; proof?: Case; belief?: string; fact?: string;
};
export type Round = { id: string; gap_id: string | null; items: Said[]; done: boolean; settled?: 'held' | 'practised' | 'slipped' | null; nodded?: number; denied?: number };
export type DuelBrief = { id: string; text: string; state: Duel['state']; holds: number; checked: number; created_at: string };
export type Board = {
  id: string; title: string; entry: string; mission_id: string | null; origin: { kind: string; path?: string; name?: string };
  code: { text: string; line: number }; scenarios: number; versions: number; skipped: string[]; hints: string[];
  round: Round | null; rounds: number; duels: DuelBrief[];
};
export type BoardBrief = { id: string; title: string; mission_id: string | null; said: number; updated_at: string };

const boards = '/api/duel/boards';
const claims = '/api/duel/claims/';
export const duel = {
  recent: () => request<{ items: BoardBrief[] }>(boards).then((r) => r.items),
  open: ({ entry, source, path, sample, scan_id, mission_id }: Pick) => post<Board>(boards, { entry, source, path, sample, scan_id, mission_id }),
  read: (id: string) => request<Board>(boards + '/' + id),
  remove: (id: string, init?: RequestInit) => request<void>(boards + '/' + id, { ...init, method: 'DELETE' }),
  /** 检查员自己设计的输入只存在于那次核对里，要说明是哪次的哪一句。 */
  run: (id: string, scenario: number, from?: { claim: string; part: string }) => post<{ scenario: number; lines: number[] }>(boards + '/' + id + '/run', { scenario, ...from }),
  round: (id: string, gap_id?: string) => post<Round>(boards + '/' + id + '/rounds', gap_id ? { gap_id } : {}),
  answer: (id: string, round: string, item: number, agree: boolean) => post<Round>(boards + '/' + id + '/rounds/' + round + '/answers', { item, agree }),
  keepSaid: (id: string, round: string, item: number) => post<{ id: string }>(boards + '/' + id + '/rounds/' + round + '/keep', { item }),
  say: (id: string, text: string, bet: Duel['bet'], previous_id?: string, request_id = uid()) =>
    post<Duel>(boards + '/' + id + '/claims', { text, bet, previous_id, request_id }),
  claim: (id: string) => request<Duel>(claims + id),
  /** 只说明眼前这一种情形算不算在内，别的反例照样算数。 */
  scope: (id: string, part: string, covers: boolean, scenario: number) => post<Duel>(claims + id + '/scope', { part, covers, scenario }),
  keep: (id: string, part: string) => post<Duel>(claims + id + '/keep', { part }),
  stop: (id: string) => post<Duel>(claims + id + '/stop', {}),
};

export const kindText: Record<Kind, string> = {
  pending: '正在核对', holds: '站得住', partial: '差个前提', fails: '站不住', ask: '你的意思是？', unclear: '没核出来',
  unchecked: '运行看不出来', opinion: '不核对', lost: '没核完',
};
export const stepText: Record<NonNullable<Part['step']>, string> = {
  write: '检查员正在把它写成检查', lab: '现有情形分不出对错，正在设计新的输入去试', run: '正在全部情形里核对', review: '复核员没看代码，正在看表现', rewrite: '两人看法不一，正在重写检查',
};
/** 要不要放进错位清单、能不能改口，都只看这两类。 */
export const shaky = (part: Part) => part.kind === 'fails' || part.kind === 'partial';

export function headline(run: Duel) {
  if (run.state === 'failed') return '这次没有核完';
  if (run.state === 'running') return run.parts.length ? '拿代码一句一句对' : '先听清你说了几件事';
  const { holds, checked } = run.score!;
  if (!checked) return '这段话里没有代码能作证的事';
  const rest = run.parts.length - checked;
  if (checked === 1 && !rest) {
    const kind = run.parts[0].kind;
    return kind === 'holds' ? '这句话站得住' : kind === 'fails' ? '这句话站不住' : kind === 'partial' ? '这句话缺一个前提' : kind === 'ask' ? '要先弄清你的意思' : '这句话没核出来';
  }
  const lead = rest ? run.parts.length + '句里核了' + checked + '句，' : checked + '句里，';
  return holds === checked ? (rest ? lead + (checked === 1 ? '站得住' : '都站得住') : checked + '句都站得住') : lead + holds + '句站得住';
}
export function versus(run: Duel) {
  if (run.state !== 'done' || !run.score!.checked) return '';
  const all = run.score!.holds === run.score!.checked;
  if (all && run.parts.length > run.score!.checked) return '其余的，代码证明不了。';
  if (run.bet === 'holds') return all ? '和你押的一样。' : '你押的是站得住。';
  if (run.bet === 'breaks') return all ? '你原本没把握。' : '你的担心是对的。';
  return '';
}
export function tally(round: Round) {
  const wrong = round.items.filter((x) => x.truth === false).length;
  if (round.nodded) return round.items.length + '句里TA说错了' + wrong + '句，你跟着点了' + round.nodded + '次头';
  return round.denied ? 'TA说错的你都听出来了，但有' + round.denied + '句对的被你否了' : 'TA说错的' + wrong + '句，你一句都没放过';
}
