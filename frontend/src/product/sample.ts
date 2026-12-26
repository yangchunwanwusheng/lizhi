/**
 * 录下来的一场面试，换成页面上一行行的对话。两边的话照抄，旁注只从记录里的字段推出来：
 * 记录里没有的事不写，读到新的一场也不用改这里。
 */
import type { InterviewTurn, LiveCheck, ReportCheck } from '../api';
import type { Approach, Tryout } from './approach.ts';
import { speaking, type Speech } from './guide.ts';
import { effectiveAnswers } from './reviewTurns.ts';

export type SampleTurn = Partial<InterviewTurn> & { turn_id: string; stage_id: string; question: string; at: number };
export type SampleCode = { path: string; symbol: string; line_start?: number; unified_diff?: string; before_code?: string; after_code?: string };
export type SampleStage = { id: string; title: string; host: string; seconds: number; code?: SampleCode };
type Graded = { turn_id: string; label: string; stage: string; grade: string; note?: string; assisted?: boolean };
type Gap = { turn_id: string; label: string; question: string; quote: string; note: string; practice?: string; know?: string; assisted?: boolean };
export type SampleSession = {
  seconds: number; stages: SampleStage[]; turns: SampleTurn[];
  review: { conclusion: { level: string; headline: string; basis: string }; gaps: Gap[]; turns: Graded[] };
  checks: (Partial<ReportCheck> & Pick<ReportCheck, 'id' | 'kind' | 'text'>)[];
  learning: { trying: Omit<Approach, 'id'>[]; dropped: { line: string; why?: string }[]; tryout?: Omit<Tryout, 'id'> };
};
export type SampleRecord = {
  recorded: string; models: string[]; role: string; jd: string;
  project: { name: string; duty: string }; sessions: SampleSession[];
};

/** 值得停下来看的地方。名字就是按钮上的字。 */
export const PLACES = {
  explain: '听不懂，先讲明白',
  hint: '答不上来，先给提示',
  deep: '答得好，往深里问',
  check: '说错了，真跑一遍',
  slow: '嫌难，换个简单的',
  ask: '他反问，照实说',
} as const;
export type Place = keyof typeof PLACES;
/** flaw是录的时候面试官自己出的毛病，不是他这样说的道理。 */
export type Note = { place?: Place; title: string; text: string; flaw?: boolean };
export type Line = {
  id: string; who: 'host' | 'guest'; text: string; notes: Note[];
  /** 候选人这一句：第几问、答完时过了几秒、是不是只按了按钮、是不是给过提示才答出来的。 */
  order?: number; at?: number; pressed?: boolean; assisted?: boolean;
  /** 面试官这一句：在提示、在解释还是换了个说法，有没有当场核对的结果，是不是照新问法问的。 */
  speech?: Speech; check?: LiveCheck; fresh?: boolean;
};
export type Scene = SampleStage & { lines: Line[]; left: boolean };

const CHECKS: Record<LiveCheck['kind'], Note> = {
  fails: { place: 'check', title: '他说错了一句', text: '这种话跑一遍就知道对不对。面试官不急着说他错，把代码真跑了一遍，拿结果问他。' },
  partial: { place: 'check', title: '有一种情形他没说到', text: '大体对，只有一种情形不一样。这个结果也是真跑出来的。' },
  holds: { place: 'check', title: '他说对了', text: '真跑过，和他说的一致，当面告诉他。' },
};
const HINTS = ['', '先把问题缩小一步，不说答案。', '给一条线索，答案还是留给他。', '讲明白，再换个条件让他试。'];
const EXPLAINS: Record<string, Note> = {
  term: { place: 'explain', title: '他问了个词', text: '先讲明白，再回到原来那一问。不算作答，也不影响评价。' },
  method: { place: 'explain', title: '他问这题怎么答', text: '讲怎么组织，不替他编内容。' },
  which: { place: 'explain', title: '他问指的是哪一种', text: '当场说清想听哪一种，不让他猜。' },
  usual: { place: 'explain', title: '他问一般怎么做', text: '讲通行的做法。听过以后答出来的，复盘里带标记。' },
  past: { place: 'explain', title: '他问上一场', text: '有记录就照原话念，没有就直说没找到。' },
  other: { place: 'explain', title: '他顺口问了一句', text: '答得上的当场回他。' },
  employer: { place: 'ask', title: '他反问', text: '招聘信息里写了的照着说，没写的直说没写。' },
};
/** 录的时候面试官说错、说重的几句，按场次排。话一个字不改，在旁边写明。换了录像，这里跟着换。 */
export const FLAWS: Record<string, { seen: string; title: string; text: string }>[] = [
  {
    t2: { seen: '系统只执行一次扣款', title: '说错一个词', text: '这里该说“退款”，他说成了“扣款”。话没有改。' },
    t13: { seen: '回头说一句', title: '没换成', text: '他请面试官换个说法，面试官把原话又念了一遍。录完以后改了。' },
  },
  {
    t2: { seen: '重复点击退款时只退一笔', title: '问重了', text: '这件事上一问刚说过，换了环节又问一遍。录完以后改了。' },
    t6: { seen: '既然钱没退成', title: '听反了', text: '他刚说钱退成了，面试官当成没退成。话没有改。后面的试用结果里，这一问不该算数。' },
  },
];
const bare = (text = '') => text.trim().replace(/[。.，,；;！!]+$/, '');

/** 面试官这一句为什么这样说。普通追问不注。 */
export function notesOf(turn: SampleTurn): Note[] {
  const { help, explain, tempo, pace, intent } = turn.decision || {}, notes: Note[] = [];
  if (turn.live_check) notes.push(CHECKS[turn.live_check.kind]);
  if (help?.let_go) notes.push({ title: '这题先放下', text: '提示到头了还没答上来，记一笔，换下一问。' });
  else if (help?.told) notes.push({ place: 'hint', title: '到点了他还没答上来', text: '先告诉他关键的一步，再换环节。' });
  else if (help?.last) notes.push({ place: 'hint', title: '到点了他还没答上来', text: '多留一轮，把这题讲明白再往下走。' });
  else if (help?.level) notes.push({ place: 'hint', title: help.asked ? '他要了提示' : '他答不上来', text: HINTS[Math.min(3, help.level)] });
  if (explain?.kind === 'check') {
    notes.push({ place: 'explain', title: '他问自己说得对不对', text: explain.source === 'none' ? '手上的材料定不了对错，就说定不了。' : '答应过的，跑完一定回他一句准话。' });
  } else if (explain) notes.push(EXPLAINS[explain.kind]);
  if (intent === 'ask_employer' && !explain) notes.push(EXPLAINS.employer);
  if (intent === 'rephrase' && turn.followup_question !== turn.question) {
    notes.push({ place: 'explain', title: '他没听懂', text: '换个说法再问，问的还是同一件事。' });
  }
  if (pace === 'easier') notes.push({ place: 'slow', title: '他嫌难', text: '换一个好上手的，接下来也问得更具体。' });
  else if (tempo?.changed) {
    const why = bare(tempo.why);
    if (tempo.gear === 'deep') notes.push({ place: 'deep', title: '他连着答好了', text: why + '，往深里问。' });
    else if (tempo.gear === 'slow') notes.push({ place: 'slow', title: '他连着没答好', text: why + '，放慢一点，问得更具体。' });
    else notes.push({ title: '他又答上来了', text: why + '，回到平常的节奏。' });
  }
  if (turn.next_action === 'wait') notes.push({ title: '他要想一想', text: '不催，等他想好。' });
  return notes;
}

/** 按环节排好的对话。换环节的那句话里已经带着下一段的第一问，归到下一段去。 */
export function scenesOf({ stages, turns }: Pick<SampleSession, 'stages' | 'turns'>, flaws: (typeof FLAWS)[number] = {}): Scene[] {
  const scenes: Scene[] = stages.map((stage) => ({ ...stage, lines: [], left: false }));
  const at = (id: string) => scenes.find((scene) => scene.id === id)!;
  const answers = effectiveAnswers(turns as never[]) as SampleTurn[];
  /** 还等着他答的话。中间问个词、要个提示，原来那一问一直在，不再摆一遍。 */
  let open: string[] = [], from: Scene | undefined;
  turns.forEach((turn, i) => {
    const scene = at(turn.stage_id), pressed = !turn.answer && !turn.control_text;
    if (!open.includes(turn.question)) {
      // 上一段最后那一问还没答就换了段。
      if (from && from !== scene && from.lines.at(-1)?.who === 'host') from.left = true;
      scene.lines.push({ id: turn.turn_id + '-q', who: 'host', text: turn.question, notes: [] });
    }
    scene.lines.push({
      id: turn.turn_id, who: 'guest', text: turn.answer || turn.control_text || '按了“' + turn.control_label + '”', notes: [],
      at: turn.at, pressed, assisted: !!turn.assisted, order: answers.indexOf(turn) + 1 || undefined,
    });
    const said = turn.followup_question || '';
    open = turn.answer ? [said] : [...open, turn.question, said];
    from = turn.move_to ? at(turn.move_to) : scene;
    if (!said) return;
    const flaw = flaws[turn.turn_id];
    from.lines.push({
      id: turn.turn_id + '-a', who: 'host', text: said, notes: flaw ? [...notesOf(turn), { title: flaw.title, text: flaw.text, flaw: true }] : notesOf(turn), check: turn.live_check, fresh: turn.decision?.tryout?.used,
      // 换环节时带着的那句应答不是在提示，也不是在解释。
      speech: turn.move_to ? undefined : speaking(turns.slice(0, i + 1) as never[], turn.stage_id),
    });
  });
  return scenes.filter((scene) => scene.lines.length);
}

/** 这一场里有哪几处可看，各在哪几句。没发生的不列。 */
export function placesOf(scenes: Scene[]) {
  const found = new Map<Place, string[]>();
  for (const line of scenes.flatMap((scene) => scene.lines)) {
    for (const { place } of line.notes) if (place && !found.get(place)?.includes(line.id)) found.set(place, [...(found.get(place) || []), line.id]);
  }
  return [...found].map(([place, lines]) => ({ place, name: PLACES[place], lines }));
}

/** 一共问了几问。和复盘里“第几问”的数法一样。 */
export const asked = (session: Pick<SampleSession, 'turns'>) => effectiveAnswers(session.turns as never[]).length;
export const clock = (seconds: number) => Math.floor(seconds / 60) + ':' + String(Math.floor(seconds % 60)).padStart(2, '0');
export const lasted = (seconds: number) => (seconds >= 60 ? Math.floor(seconds / 60) + '分' : '') + (seconds % 60 ? (seconds % 60) + '秒' : '');
export const dayOf = (date: string) => date.replace(/^(\d+)-0?(\d+)-0?(\d+)$/, '$1年$2月$3日');
/** 模型名后面的日期是版本号，说给人听时不带。 */
export const modelNames = (models: string[]) => [...new Set(models.map((name) => name.replace(/-\d{4}-\d{2}-\d{2}$/, '')))].join('和');
export const GRADES: Record<string, string> = { clear: '讲清了', partial: '缺关键一步', missing: '没答到', unsure: '没答出来', void: '不计' };
