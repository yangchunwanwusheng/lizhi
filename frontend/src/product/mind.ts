/** 脑内代码与错位清单的数据结构和请求。题目与结论都由后端真实执行得到。 */
import { shallowRef } from 'vue';
import { request } from '../api';
import { post, uid } from './model';

/** before是一连串调用里前几次的表现，已经合并成句子。 */
export type Outcome = { head: string; kind: string; steps: string[]; changed?: string[]; again?: Outcome; before?: string[] };
export type Option = Outcome & { id: number };
/** 口语版的题面。写的人看不到函数体，也不知道哪个结果是真的。 */
export type Say = { scene: string; options: string[] };
export type Question = { scenario: number; number: number; conditions: string[]; options: Option[] };
export type DiffLine = { kind: 'same' | 'mine' | 'real'; text: string; mine?: number; real?: number };
export type Origin = { kind: 'paste' | 'scan' | 'sample'; path?: string; name?: string; repository?: string; commit?: string };
export type Rival = { belief: string; fact: string; line: number };
export type Verdict = {
  kind: 'gap' | 'aligned' | 'unclear'; confidence: number; firm?: boolean; belief?: string; fact?: string; family?: string;
  family_name?: string; own?: boolean; line?: number; diff?: DiffLine[]; evidence?: number[]; slips?: number[]; rivals: Rival[];
  retest?: 'held' | 'practised' | 'slipped' | 'undecided';
};
export type Answered = {
  scenario: number; conditions: string[]; matched: boolean; sure: boolean; peeked: boolean; choice: number | 'unsure' | 'none';
  said: Outcome | null; real: Outcome; said_text: string; real_text: string; say: { scene: string; said: string; real: string } | null;
};
export type Mark = { line: number; family: string; family_name: string; belief: string; fact: string; state: 'ruled_out' | 'suspected' | 'open'; proof: number[] };
export type Resolution =
  | { choice: 'memory'; gap_id: string }
  | { choice: 'code'; patch: string; expect: { when: string[]; then: string; now: string }[] }
  | { choice: 'other'; note: string };
export type Session = {
  id: string; state: 'asking' | 'done'; title: string; entry: string; mode: 'closed' | 'open'; origin: Origin; mission_id: string | null;
  code: { text: string; line: number }; explored: number; versions: number; skipped: string[]; answered: number; focus: string[];
  retest_of: string | null; question?: Question; words?: boolean; verdict?: Verdict; history?: Answered[];
  coverage?: { total: number; ruled_out: number; rows: Mark[]; unasked: number[] }; resolution?: Resolution | null;
};
export type Brief = {
  id: string; title: string; entry: string; state: Session['state']; kind: Verdict['kind'] | null; origin: Origin; answered: number;
  resolved: boolean; created_at: string;
};
export type Fn = { name: string; line_start: number; lines: number; summary: string; owner: string };
export type ProjectFn = {
  scan_id: string; path: string; entry: string; line: number; at?: number; lines: number; summary: string; cited: boolean; repository: string; example: boolean;
};
export type Sample = { name: string; entry: string; topic: string; title: string; lines: number };
export type Gap = {
  id: string; kind: 'code' | 'claim' | 'retell'; thought: string; actual: string; state: 'open' | 'practising' | 'held' | 'archived';
  step: number; steps: number; seen: number; due: boolean; due_at: string | null;
  source: { type?: string; id?: string; board?: string; title?: string; path?: string; line?: number };
  evidence: { when?: string[]; said?: string; real?: string }[];
  history?: { event: string }[];
  /** 目录里原来没有，是从本人说错的话里学来的。 */
  learned?: boolean;
  /** 来历里那一答后来停用或改过口，这里写明。 */
  basis_note?: string;
};
export type Trace = { scenario: number; version: 'real' | 'mine'; lines: number[]; code: string };
export type Pick = { entry: string; source?: string; path?: string; sample?: string; scan_id?: string; mission_id?: string; mode?: 'closed' | 'open'; plain?: boolean };

/** 最近一次读到的错位清单。哪一页读过、验过、删过，顶栏和子标签上的条数都跟着变。 */
export const gapBook = shallowRef<Gap[]>([]);
let reader = 0;
/** 换账号时清空。上一个账号还在路上的结果作废，不会显示给下一个人。 */
export function emptyBook() {
  reader++;
  gapBook.value = [];
}

const base = '/api/mind/sessions';
let shelf: Promise<Sample[]> | undefined;
export const mind = {
  samples: () => (shelf ??= request<{ items: Sample[] }>('/api/mind/samples').then((r) => r.items).catch((e) => {
    shelf = undefined;
    throw e;
  })),
  functions: (source: string) => post<{ items: Fn[] }>('/api/mind/functions', { source }).then((r) => r.items),
  project: (mission: string) => request<{ items: ProjectFn[] }>('/api/mind/project/' + mission).then((r) => r.items),
  recent: () => request<{ items: Brief[] }>(base).then((r) => r.items),
  read: (id: string) => request<Session>(base + '/' + id),
  start: (pick: Pick, request_id = uid()) => post<Session>(base, { ...pick, request_id }),
  words: (id: string, number: number) => request<{ say: Say | null }>(base + '/' + id + '/words?number=' + number).then((r) => r.say),
  answer: (id: string, body: { number: number; scenario: number; choice: number | string; sure: boolean; peeked: boolean; plain: boolean; ms: number }) =>
    post<Session>(base + '/' + id + '/answers', body),
  finish: (id: string) => post<Session>(base + '/' + id + '/finish', {}),
  again: (id: string, mode: 'closed' | 'open') => post<Session>(base + '/' + id + '/again', { mode, request_id: uid() }),
  run: (id: string, scenario: number, version: 'real' | 'mine') => post<Trace>(base + '/' + id + '/run', { scenario, version }),
  resolve: (id: string, choice: Resolution['choice'], note = '') => post<Session>(base + '/' + id + '/resolve', { choice, note }),
  remove: (id: string, init?: RequestInit) => request<void>(base + '/' + id, { ...init, method: 'DELETE' }),
  gaps: async () => {
    const asked = reader;
    const book = await request<{ items: Gap[]; due: number }>('/api/gaps');
    if (asked === reader) gapBook.value = book.items;
    return book;
  },
  retest: (id: string) => post<Session>('/api/gaps/' + id + '/retest', { request_id: uid() }),
  dropGap: (id: string, init?: RequestInit) => request<void>('/api/gaps/' + id, { ...init, method: 'DELETE' }),
};

export * from './mindText';
