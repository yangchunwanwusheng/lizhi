/** 你走之后：接口、类型，以及把“丢在哪一步”说成人话。 */
import { request, tokenKey } from '../api';
import { post, uid } from './model';

export type Who = 'lead' | 'hr' | 'peer';
export type Span = { line: number; start: number; end: number };
export type Said = { id: number; who: 'me' | 'them'; text: string };
export type Note = {
  listener: Who; name: string; lines: { say: string; spans: Span[] }[]; puzzled: string;
  /** 本人没说过、转述里却多出来的说法。 */
  over: { claim: string; at: number[]; spans: Span[] }[];
};
export type Stage = 'landed' | 'thinned' | 'dropped' | 'unclear' | 'unsaid' | 'reversed';
export type Row = {
  id: string; text: string; stage: Stage; said: 'full' | 'partly' | 'no' | null; spans: Span[]; full: number; understood: number;
  heard: Partial<Record<Who, 'right' | 'wrong' | 'none' | 'void'>>;
  carried: Partial<Record<Who, { state: 'full' | 'partly' | 'no' | 'reversed' | 'disputed'; at: number[]; lost: string }>>;
  change?: 'same' | 'better' | 'worse';
};
export type Memory = { remember: string; ask: string };
export type Echo = {
  id: string; state: 'running' | 'done' | 'failed'; title: string; kind: 'session' | 'talk' | 'sample'; mission_id?: string | null;
  lines: Said[]; points: { id: string; text: string }[]; guess: number | null; notes: Note[]; previous?: string | null;
  heard: Who[]; carried: Who[]; memory?: Memory; why: string; created_at?: string;
  rows?: Row[]; landed?: number; lost?: string[]; model?: string; kept?: string[]; recorded?: string | boolean;
  before?: { id: string; memory?: Memory; rows: Row[]; landed: number };
  /** 这次听的那几答后来改过口，这里写明。 */
  basis_note?: string;
};
export type EchoBrief = { id: string; state: Echo['state']; title: string; total: number; landed: number; remember: string; created_at: string };
export type EchoSample = { name: string; title: string; summary: string; text: string; points: string[]; recorded: boolean };
export type Sources = {
  talks: { id: string; answers: number; chars: number; latest: boolean }[];
  ideas: { text: string; kind: 'mine' | 'result' | 'shared' | 'limit'; project: string }[];
};
export type StartEcho = {
  kind: Echo['kind']; mission_id?: string; session_id?: string; sample?: string; text?: string; points?: string[];
  guess?: number; previous_id?: string; gap_id?: string; edits?: { line: number; text: string }[];
};

const base = '/api/echo';
export const echo = {
  samples: () => request<{ items: EchoSample[] }>(base + '/samples').then((r) => r.items),
  recorded: (name: string) => request<Echo>(base + '/samples/' + name + '/recorded'),
  sources: (mission: string) => request<Sources>(base + '/sources/' + mission),
  recent: () => request<{ items: EchoBrief[] }>(base).then((r) => r.items),
  read: (id: string) => request<Echo>(base + '/' + id),
  start: (body: StartEcho, request_id = uid()) => post<Echo>(base, { ...body, request_id }),
  keep: (id: string, point: string) => post<Echo>(base + '/' + id + '/keep', { point }),
  dispute: (id: string, point: string, listener: Who) => post<Echo>(base + '/' + id + '/dispute', { point, listener }),
  stop: (id: string) => post<Echo>(base + '/' + id + '/stop', {}),
  remove: (id: string, init?: RequestInit) => request<void>(base + '/' + id, { ...init, method: 'DELETE' }),
  /** 语音要带登录信息，不能直接写进audio的地址。 */
  async voice(id: string, who: Who) {
    const reply = await fetch(base + '/' + id + '/voice/' + who, { headers: { Authorization: 'Bearer ' + (localStorage.getItem(tokenKey) || '') } });
    if (!reply.ok) throw new Error((await reply.json().catch(() => ({})))?.detail || '这段暂时念不出来，可以直接看文字。');
    return URL.createObjectURL(await reply.blob());
  },
};

export const listeners: Who[] = ['lead', 'hr', 'peer'];
export const names: Record<Who, string> = { lead: '技术负责人', hr: '招聘同事', peer: '隔壁组负责人' };
export const stageText: Record<Stage, string> = {
  landed: '传到了', thinned: '只传到一半', dropped: '听懂了，没人提', unclear: '说了，没听明白', unsaid: '没说出口', reversed: '和你想的相反',
};
/** 指出丢在哪、为什么，不替本人写话术。 */
export const stageHint: Record<Stage, string> = {
  landed: '至少两位听众把关键意思带了出去。',
  thinned: '他们提到了这件事，最该记住的那一点却没带到。',
  dropped: '他们听懂了，却没觉得值得转述。讲的时候说说它为什么重要。',
  unclear: '你提到了，但多数听众答不上来。把谁做的、怎么做、结果如何放在同一句里。',
  unsaid: '这件事没有讲出来。它在你脑子里很清楚，对方一个字也没听到。',
  reversed: '有人转述出来的和你想让他们记住的相反。先看原话里你是怎么说的，再讲清谁做的、做了还是没做。',
};
export const lostAt: Record<Stage, number> = { unsaid: 0, unclear: 1, reversed: 2, dropped: 2, thinned: 2, landed: 3 };

/** 把一段原话按引用位置切开，供高亮。相邻或重叠的引用合并。 */
export function pieces(text: string, spans: { start: number; end: number }[]) {
  const sorted = spans.filter((s) => s.end > s.start).sort((a, b) => a.start - b.start);
  const out: { text: string; on: boolean }[] = [];
  let at = 0;
  for (const span of sorted) {
    const start = Math.max(at, span.start);
    if (start >= span.end) continue;
    if (start > at) out.push({ text: text.slice(at, start), on: false });
    out.push({ text: text.slice(start, span.end), on: true });
    at = span.end;
  }
  if (at < text.length) out.push({ text: text.slice(at), on: false });
  return out;
}

/** 导出给自己留底的文字版。 */
export function summary(run: Echo) {
  const rows = (run.rows || []).map((r) => '- ' + r.text + '：' + stageText[r.stage] + '（听懂' + r.understood + '/3，带到' + r.full + '/3）');
  const notes = run.notes.map((n) => '**' + n.name + '**：' + n.lines.map((l) => l.say).join('') + (n.puzzled ? '\n\n没听明白：' + n.puzzled : '') + n.over.map((o) => '\n\n你没这样说过：' + o.claim).join(''));
  const said = run.lines.map((l) => (l.who === 'me' ? '我：' : '面试官：') + l.text);
  return ['# 你走之后', '', '最后拍板的人记下的是：' + (run.memory?.remember || ''), '', '最想追问：' + (run.memory?.ask || ''), '', '## 希望被记住的事', '', ...rows,
    '', '## 三段转述', '', notes.join('\n\n'), '', '## 当时的原话', '', said.join('\n\n'), '', '听众由模型扮演，只听过上面的原话。'].join('\n');
}
