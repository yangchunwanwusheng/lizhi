/**
 * 面试官这句话是在提问、给提示、解释，还是换了个说法；节奏怎么变、上次聊到哪，都在这里换成给人看的话。
 * 只认后端写在记录里的字段。旧场次没有这些字段，一律当普通提问。
 */
import type { InterviewSession, InterviewTurn, Replan, StageDecision } from '../api';
import { effectiveAnswers } from './reviewTurns.ts';

type Turn = Pick<InterviewTurn, 'turn_id' | 'stage_id' | 'question' | 'followup_question' | 'retracted' | 'decision' | 'next_action' | 'control' | 'answer' | 'assisted' | 'correction_of' | 'origin' | 'muted' | 'withdrawn'> & { evidence_ids?: string[] };
export type Speech = {
  kind: 'hint' | 'explain' | 'rephrase';
  level: number;
  /** 小标签上的字。 */
  tag: string;
  about: string;
  /** 解释的依据来自哪。提示没有。 */
  source: string;
  text: string;
  /** 单列一块时显示的话。解释只留解释，末尾那句题不摆，上面已经有正在答的题。 */
  show: string;
  /** 正在答的那一问。话里已经带着原题时留空。 */
  original: string;
};

const HINTS = ['', '先缩小一步', '给你一条线索', '讲明白了，换个条件再试'];
const ABOUT = { term: '说清意思', check: '核对你的说法', method: '这题怎么答', which: '想听的是哪一种', usual: '一般怎么做', past: '关于上一场', other: '回你一句', employer: '关于公司' };
const SOURCES = { material: '依据你的材料', general: '通用知识', run: '跑完告诉你', none: '材料里没写' };
/** 问他说得对不对时，拿不准就是拿不准，不关材料的事。问上一场的，照记录念的写明，没找到的话里已经说了。 */
const sourceOf = (e?: StageDecision['explain']) => {
  if (e?.kind === 'past') return e.source === 'material' ? '照当时的记录' : '';
  return e?.kind === 'check' && e.source === 'none' ? '' : SOURCES[e?.source as keyof typeof SOURCES] || '';
};
const plain = (text = '') => text.replace(/[\s`？?。.！!，,：:“”"]/g, '');
const bare = (text = '') => text.trim().replace(/[。.，,；;！!]+$/, '');

/** 带到头了、把这题放下的那一句不是提示，后面接的是新问题。 */
const hinting = (d?: StageDecision) => (d?.help && !d.help.let_go && d.help.level > 0 ? d.help : undefined);

/** 核对完只顺口说一声的那句：对的说对，没跑出结论的照实说，自己说错了的认下来。不对的那句本身就是要答的，不算顺口。 */
const CHECKED = /^(?:(?:你刚才问|刚才你说)[^]*?(?:确实是这样|先不算对，也不算错)|你说得对，这处是我说错了。我实际跑过[^。]*)。(?=.)/;
/** 问句前面先说的那几句：应他一声、换环节时的过渡、核对完说一声。后面才是题。 */
export function openingWords(question: string, asker?: Turn, bridge = '') {
  let rest = question;
  for (const cut of [bridge, asker?.decision?.reply || '']) {
    if (cut && rest.startsWith(cut) && rest.length > cut.length) rest = rest.slice(cut.length);
    rest = rest.replace(CHECKED, '');
  }
  return question.slice(0, question.length - rest.length);
}
/** 一路提示下来，问题一次次换小。先认后端记着的最初那一问，没记再往回找。只留题，不带前面顺口说的话。
    他答完顺带问了一句的，回话后面接的是新题，到这里就算找到了。 */
function rootQuestion(turns: Turn[], from: Turn, bridge: string) {
  const known = from.origin?.text;
  if (known) return known.slice(openingWords(known, turns.filter((t) => t.followup_question === known).at(-1), bridge).length);
  let question = from.question || '', asker: Turn | undefined;
  for (let i = turns.indexOf(from) - 1; i >= 0; i--) {
    const t = turns[i];
    if (t.followup_question !== question) continue;
    asker = t;
    if (!hinting(t.decision) && !(t.decision?.explain && t.control)) break;
    question = t.question || question;
    asker = undefined;
  }
  return question.slice(openingWords(question, asker, bridge).length);
}
/** 这个环节里面试官现在说的那句。普通提问返回undefined。 */
export function speaking(turns: Turn[], stageId: string, bridge = ''): Speech | undefined {
  const rows = turns.filter((t) => t.stage_id === stageId && !t.retracted);
  let latest = true;
  for (const t of [...rows].reverse()) {
    // 要时间想一想，不改变面试官刚说的话。
    if (t.next_action === 'wait') continue;
    const help = hinting(t.decision), { explain, reply } = t.decision || {};
    const aside = t.control && t.next_action === 'control';
    if ((help || (explain && (latest || !aside))) && t.followup_question) {
      const text = t.followup_question, question = rootQuestion(rows, t, bridge);
      const asks = /[？?]\s*$/.test(text);
      // 解释的末尾已经带着一句题，就不再把原题摆第二遍。
      const original = plain(text).includes(plain(question)) || (explain && !help && asks) ? '' : question;
      const level = Math.min(3, help?.level || 1);
      const show = explain && !help ? reply || text.replace(/(?:[^。！!；;\n？?]*[？?]\s*)+$/, '').trim() || text : text;
      return help
        ? { kind: 'hint', level, tag: '提示', about: HINTS[level], source: '', text, show: text, original }
        : { kind: 'explain', level: 0, tag: '面试官解释', about: ABOUT[explain!.kind] || '', source: sourceOf(explain), text, show, original };
    }
    // 换了个说法，问的还是同一件事。一字没换的不算。
    if (t.control && t.decision?.intent === 'rephrase' && (latest || !aside) && t.followup_question && plain(t.followup_question) !== plain(t.question)) {
      const text = t.followup_question;
      return { kind: 'rephrase', level: 0, tag: '换个说法', about: '', source: '', text, show: text, original: rootQuestion(rows, t, bridge) };
    }
    if (!aside) return;
    latest = false;
  }
}
/** 现在这题提示到第几级了。中间插着解释、换说法、要时间，都还是同一题。 */
export function hintLevel(turns: Turn[], stageId: string) {
  for (const t of turns.filter((t) => t.stage_id === stageId && !t.retracted).reverse()) {
    const help = hinting(t.decision);
    if (help) return Math.min(3, help.level);
    if (t.next_action !== 'wait' && !(t.control && t.next_action === 'control')) return 0;
  }
  return 0;
}
/** 现在问的还是不是屏幕上那段代码。换过话题、之后又没再引用它，就算离开了。 */
export function onCode(turns: Turn[], stageId: string, symbol = '') {
  for (const t of turns.filter((t) => t.stage_id === stageId && !t.retracted).reverse()) {
    if (t.evidence_ids?.some((id) => id === 'code' || id === 'src') || (symbol && t.followup_question?.includes(symbol))) return true;
    if (t.decision?.probe === 'pivot' || t.decision?.intent === 'pivot') return false;
  }
  return true;
}
/** 提示按钮上的字跟着级别走，要到第几步一眼看得出来。 */
export const hintLabel = (level = 0) => ['给点提示', '再提示一点', '直接讲给我听', '这题讲过了'][level] || '给点提示';

const GEARS = { deep: '接下来聊深一点', slow: '接下来放慢一点，问得更具体', steady: '回到平常的节奏' };
export function tempoLine(tempo?: StageDecision['tempo']) {
  return tempo?.changed && GEARS[tempo.gear] ? [bare(tempo.why), GEARS[tempo.gear]].filter(Boolean).join('，') + '。' : '';
}
/** 重排只说多给了谁。全是缩短时才说缩短了哪段。 */
export function replanLine(plan?: Replan) {
  const moved = (plan?.changes || []).map((c) => ({ title: c.title, by: c.to - c.from }));
  const more = moved.filter((c) => c.by > 0).map((c) => c.title + '多留' + c.by + '分钟');
  const less = moved.filter((c) => c.by < 0).map((c) => c.title + '少聊' + -c.by + '分钟');
  const what = more.length ? more : less;
  return what.length ? [bare(plan!.why), what.join('、')].filter(Boolean).join('，') + '。' : '';
}

/** 现在第几段、后面还有几段、下一段聊什么。 */
export function progress(session: Pick<InterviewSession, 'agenda' | 'outlook'>) {
  const { plan, index } = session.agenda!;
  const left = plan.stages.length - index - 1;
  return {
    here: '第' + (index + 1) + '段',
    left: left ? '还剩' + left + '段' : '最后一段',
    next: left ? session.outlook?.next || plan.stages[index + 1].title : '',
    // 本场共几段，朗读时给全。
    spoken: '第' + (index + 1) + '段，共' + plan.stages.length + '段',
  };
}
export const clip = (text: string, limit: number) => {
  const line = text.replace(/\s+/g, ' ').trim();
  return line.length > limit ? line.slice(0, limit) + '……' : line;
};
/** 回来时先说上次聊到哪：哪一段、本人最后一句原话。还没开口就没有。 */
export function lastSpot(turns: Turn[], stages: { id: string; title: string }[]) {
  const last = effectiveAnswers(turns).filter((t) => !t.muted).at(-1);
  if (!last) return;
  return { stage: stages.find((s) => s.id === last.stage_id)?.title || '', quote: clip(last.answer || '', 42) };
}

const MATERIALS: Record<string, string> = { reply: '你刚说的话', job: '招聘信息', cv: '你的档案', src: '这道题的代码', scope: '项目分工', case: '面试官知道的事', run: '运行结果', task: '题目' };
/** 面试官手上那几份材料叫什么。同一类只说一次。 */
export const materialNames = (keys: string[] = []) => [...new Set(keys.map((key) =>
  key.startsWith('code') ? '项目代码' : /^h\d+$/.test(key) ? '前面聊过的' : MATERIALS[key] || '别的材料'))].join('、');

/** 本子上只记原话。长回答挑带数字、名称或因果的两句，其余点开看。 */
export function jot(answer: string) {
  const parts = answer.split(/(?<=[。！？!?；;\n])/).map((s) => s.trim()).filter(Boolean);
  if (parts.length < 3 && answer.length <= 90) return answer.trim();
  const weight = (s: string) => (/\d|[一二三四五六七八九十百千]+[次个条倍秒毫天]/.test(s) ? 2 : 0) + (/[A-Za-z_]{3,}/.test(s) ? 1 : 0)
    + (/因为|所以|否则|如果|负责|先.+再/.test(s) ? 2 : 0) + Math.min(1, s.length / 40);
  const kept = new Set([...parts].sort((a, b) => weight(b) - weight(a)).slice(0, 2));
  // 中间跳过的话用省略号隔开，不把两句说成连着的一句。
  return parts.map((s, i) => (kept.has(s) ? (i && !kept.has(parts[i - 1]) && parts.slice(0, i).some((x) => kept.has(x)) ? '……' : '') + clip(s, 80) : '')).join('');
}
export type Jotting = { id: string; stage: string; quote: string; full: string; aided: boolean };
export function jottings(turns: Turn[], stages: { id: string; title: string }[]): Jotting[] {
  return effectiveAnswers(turns).filter((t) => !t.withdrawn).map((t) => ({
    id: t.turn_id!, stage: stages.find((s) => s.id === t.stage_id)?.title || '', quote: jot(t.answer || ''), full: (t.answer || '').trim(), aided: !!t.assisted,
  }));
}
/** 这一问是谁带着什么材料问出来的：看承载它的那一轮。 */
export function refsOf(turns: Turn[], stageId: string) {
  const rows = turns.filter((t) => t.stage_id === stageId && !t.retracted && t.next_action !== 'wait');
  return rows.at(-1)?.decision?.case_refs || [];
}
