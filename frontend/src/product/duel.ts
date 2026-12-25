/** 当场对质：接口、类型，以及把结论说成人话。结论都由后端按真实执行重新算出。 */
import { request } from '../api';
import type { DiffLine, Outcome, Pick } from './mind';
import { post, uid } from './model';

/** 没看代码的几位对着一条记录怎么说：对不上、对得上、原话没说到。 */
export type Votes = { breaks: number; fits: number; silent: number };
export type Case = { conditions: string[]; view: Outcome; remark: string; scenario: number; text?: string; should?: string; votes?: Votes };
export type Prop = { line: number; count: number; belief: string; example: string; conditions: string[] };
/** 心里那一版：哪一行记成了什么样，同一种情形下两边各会怎样。 */
export type Mend = { line: number; belief: string; fact: string; diff: DiffLine[]; scenario: number; conditions: string[]; real: Outcome; mine: Outcome };
/** 还原他以为的代码。猜得对不对由本人说，places是还有几段示例代码里也会这样看错。 */
export type Belief = {
  state: 'running' | 'done' | 'failed'; stance: '' | 'mine' | 'other'; gap_id?: string | null;
  mend?: Mend; places?: number; step?: 'think' | 'look'; tries?: number; why?: string;
};
export type Kind = 'pending' | 'holds' | 'partial' | 'fails' | 'ask' | 'unclear' | 'unchecked' | 'opinion' | 'lost';
export type Part = {
  id: string; text: string; kind: Kind; step?: 'read' | 'plan' | 'run' | 'review' | 'weigh'; ran?: number; about?: string; said?: string;
  should?: string; because?: string; doubted?: boolean; tried?: number; designed?: number; fits?: number;
  proof?: Case[]; spared?: string[]; unsaid?: Case[]; props?: Prop[]; belief?: Belief;
  /** 查的经过，按情形归拢。real是真实代码的结果，否则是把代码改掉一处之后的。 */
  records?: { conditions: string[]; rows: { text: string; real: boolean; votes: Votes }[] }[];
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
  run: (id: string, scenario: number, from?: { claim: string; part: string }) => post<{ scenario: number; lines: number[]; text: string }>(boards + '/' + id + '/run', { scenario, ...from }),
  round: (id: string, gap_id?: string) => post<Round>(boards + '/' + id + '/rounds', gap_id ? { gap_id } : {}),
  answer: (id: string, round: string, item: number, agree: boolean) => post<Round>(boards + '/' + id + '/rounds/' + round + '/answers', { item, agree }),
  keepSaid: (id: string, round: string, item: number) => post<{ id: string }>(boards + '/' + id + '/rounds/' + round + '/keep', { item }),
  say: (id: string, text: string, bet: Duel['bet'], previous_id?: string, request_id = uid()) =>
    post<Duel>(boards + '/' + id + '/claims', { text, bet, previous_id, request_id }),
  claim: (id: string) => request<Duel>(claims + id),
  /** 只说明眼前这一种情形算不算在内，别的反例照样算数。 */
  scope: (id: string, part: string, covers: boolean, scenario: number) => post<Duel>(claims + id + '/scope', { part, covers, scenario }),
  keep: (id: string, part: string) => post<Duel>(claims + id + '/keep', { part }),
  /** 心里是不是那样写的，本人说了算。点头才记进错位清单，才拿它出题。 */
  own: (id: string, part: string, mine: boolean) => post<Duel>(claims + id + '/belief', { part, mine }),
  mend: (id: string, part: string) => post<Duel>(claims + id + '/mend', { part }),
  stop: (id: string) => post<Duel>(claims + id + '/stop', {}),
};

export const kindText: Record<Kind, string> = {
  pending: '正在核对', holds: '站得住', partial: '差个前提', fails: '站不住', ask: '你的意思是？', unclear: '没核出来',
  unchecked: '运行看不出来', opinion: '不核对', lost: '没核完',
};
/** 等的时候说清楚走到哪一步，已经真的跑过几种情形。 */
export function stepText({ step = 'read', ran }: Part) {
  const done = ran ? '已经真的跑了' + ran + '种情形，' : '';
  return {
    read: '审读员正在读代码，想这句话站不站得住', plan: done + '检查员正在挑最能分出对错的情形', run: done + '正在跑新安排的几组输入',
    review: done + '没看代码的几位正在对着结果看', weigh: done + '正在把结果和各人的看法对到一起',
  }[step];
}
/** 还原到哪一步了。 */
export function mendText({ step, tries = 0 }: Belief) {
  if (step === 'look') return '照那样改，已经真的跑过了，没看代码的几位正在看像不像你说的';
  return tries ? '试了' + tries + '种写法都不像，正在换一种猜' : '还原员正在猜，你心里的那份代码是怎么写的';
}
/** 几位没看代码的人怎么看，说成一句话。 */
export function heard(votes?: Votes) {
  if (!votes) return '';
  const said = [votes.breaks && votes.breaks + '位说对不上', votes.fits && votes.fits + '位说对得上', votes.silent && votes.silent + '位说原话没提到'].filter(Boolean);
  return said.join('，');
}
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
