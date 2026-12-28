/**
 * 脑内代码的挑题和判断，照packages/mindiff/src/mindiff/infer.py写成，常数、先后和取舍都和它一样。
 * 题目、选项和每种误解的结果由scripts/export_site.py真跑出来，这里一句也不编。
 * tests/siteEngine.test.mjs拿几百遍随机作答和Python那边逐题核对。
 */
import type { Answered, DiffLine, Mark, Outcome, Question, Say, Verdict } from '../product/mind';

export type Deck = {
  path: string; code: { text: string; line: number }; explored: number; skipped: string[]; statements: number[];
  variants: { prior: number; family: string; family_name: string; belief: string; fact: string; line: number; diff: DiffLine[] }[];
  scenarios: {
    when: string[]; cost: number; long: number; base: number;
    /** 读着别扭的有几处：一段的结尾排在开头前面，或者有的选项一眼看不完。 */
    flaws: number;
    /** 真实代码走过的行。 */
    lines: number[];
    /** 哪种误解在这里会露馅：第几种、结果是哪个、走过的行。 */
    cells: [number, number, number[]][];
    /** 几种结果，按出题的先后。 */
    outcomes: { id: number; view: Outcome; text: string }[];
    says: Record<string, Say>;
  }[];
};
export type Choice = number | 'unsure' | 'none';
export type Reply = { scenario: number; options: number[]; choice: Choice; sure: boolean; peeked: boolean; say?: Say };
type Judged = Pick<Verdict, 'kind' | 'confidence' | 'firm' | 'evidence' | 'slips'> & { variant?: number; against?: number[]; rivals?: number[] };

/** 各种理解排成一列：第0个和真实代码一致，第1个“都不是”，往后依次是各种误解。 */
const SELF = 0, OTHER = 1, FIRST = 2;
const SLIP = { sure: 0.07, guess: 0.3 };
const MAX_QUESTIONS = 7, MIN_QUESTIONS = 3, MAX_OPTIONS = 4;

/** Python的sum会把舍掉的零头补回来。同样加法，最后一位才对得上。 */
function sum(values: number[]): number {
  let all = 0, lost = 0;
  for (const x of values) {
    const next = all + x;
    lost += Math.abs(all) >= Math.abs(x) ? all - next + x : x - next + all;
    all = next;
  }
  return all + lost;
}
const heat = (p: number) => (p > 0 ? p * Math.log2(p) : 0);
const known = (values: number[]) => sum(values.filter((_, h) => h !== OTHER));

/** 抱着这种理解的人，在这个情形里以为会得到哪个结果。 */
function outcomeOf(deck: Deck, scenario: number, h: number): number {
  const row = deck.scenarios[scenario];
  return row.cells.find(([v]) => v === h - FIRST)?.[1] ?? row.base;
}
function expected(deck: Deck, item: Pick<Reply, 'scenario' | 'options'>, h: number): Choice {
  const outcome = outcomeOf(deck, item.scenario, h);
  return item.options.includes(outcome) ? outcome : 'none';
}

export function posterior(deck: Deck, answers: Reply[]): number[] {
  let belief = [0.5, 0.06, ...deck.variants.map((v) => v.prior)];
  for (const item of answers) {
    if (item.choice === 'unsure') continue;
    const slip = SLIP[item.sure ? 'sure' : 'guess'], size = item.options.length + 1;
    belief = belief.map((p, h) => p * (h === OTHER ? 1 / size : expected(deck, item, h) === item.choice ? 1 - slip : slip / (size - 1)));
    const all = sum(belief) || 1;
    belief = belief.map((p) => p / all);
  }
  return belief;
}

/** 问完这一题，不确定性预计减少多少。 */
function gain(deck: Deck, scenario: number, belief: number[], heats: number[], whole: number, warmth: number): number {
  const { base, cells } = deck.scenarios[scenario];
  const mass = new Map([[base, whole]]), warm = new Map([[base, warmth]]);
  const add = (to: Map<number, number>, key: number, x: number) => to.set(key, (to.get(key) ?? 0) + x);
  for (const [v, outcome] of cells) {
    if (outcome === base) continue;
    add(mass, outcome, belief[v + FIRST]);
    add(warm, outcome, heats[v + FIRST]);
    add(mass, base, -belief[v + FIRST]);
    add(warm, base, -heats[v + FIRST]);
  }
  if (mass.size < 2) return 0;
  const size = mass.size + 1;
  const hit = 1 - SLIP.sure, miss = SLIP.sure / (size - 1), lost = belief[OTHER] * (1 / size);
  let after = 0;
  for (const [outcome, inside] of mass) {
    const outside = whole - inside, all = inside * hit + (whole - inside) * miss + lost, w = warm.get(outcome)!;
    after += heat(all) - (hit * w + inside * heat(hit) + miss * (warmth - w) + outside * heat(miss) + heat(lost));
  }
  return -warmth - heats[OTHER] - after;
}

/** 条件里去掉数以后的样子，和去掉的那些数。 */
function figures(deck: Deck, i: number) {
  const text = deck.scenarios[i].when.join('\n'), number = /-?\d+(?:\.\d+)?/g;
  return { shape: text.replace(number, '#'), numbers: text.match(number) ?? [] };
}

/** 下一题问哪个情形。读起来费劲的往后放，开头几题尤其要简单。 */
function pick(deck: Deck, answers: Reply[], belief: number[]): number | undefined {
  const asked = new Set(answers.map((a) => a.scenario));
  const told = (i: number) => deck.scenarios[i].when.join('\n');
  const heard = new Set([...asked].map(told));
  const heats = belief.map(heat), whole = known(belief), warmth = known(heats);
  const hard = [0.2, 0.13, 0.09][Math.min(answers.length, 2)], past = [...asked].map((i) => figures(deck, i));
  const queue = deck.scenarios
    .map((row, i) => ({ i, gain: asked.has(i) ? 0 : gain(deck, i, belief, heats, whole, warmth), cost: hard * row.cost + row.long }))
    .filter((s) => s.gain > 0.004)
    .map((s) => ({ ...s, score: s.gain - s.cost }))
    .sort((a, b) => b.score - a.score || b.gain - a.gain || b.i - a.i);
  const spare: ((typeof queue)[number] & { flaws: number })[] = [];
  for (const s of queue) {
    if (spare.length && s.gain < Math.max(0.02, spare[0].gain * 0.3)) continue;
    if (heard.has(told(s.i))) continue;
    const { shape, numbers } = figures(deck, s.i);
    // 和问过的只差一两个数，读起来像同一题又出了一遍
    const echoes = past.filter((p) => p.shape === shape && p.numbers.filter((x, n) => x !== numbers[n]).length <= 2).length;
    if (echoes > 1) continue;
    const flaws = Number(echoes > 0) + deck.scenarios[s.i].flaws;
    if (!flaws) return s.i;
    spare.push({ ...s, flaws });
  }
  return spare.sort((a, b) => a.flaws - b.flaws || b.score - a.score || a.gain - b.gain || a.i - b.i)[0]?.i;
}

export function nextQuestion(deck: Deck, answers: Reply[]): Question | undefined {
  const belief = posterior(deck, answers), scenario = pick(deck, answers, belief);
  if (scenario === undefined || judge(deck, answers, belief, answers.length >= MAX_QUESTIONS)) return;
  const row = deck.scenarios[scenario], mass = new Map<number, number>();
  belief.forEach((p, h) => {
    if (h === OTHER) return;
    const outcome = outcomeOf(deck, scenario, h);
    mass.set(outcome, (mass.get(outcome) ?? 0) + p);
  });
  // 真实结果必定在内，其余取最可能被选的几个。摆放的先后与对错无关。
  const shown = [...mass.keys()].sort((a, b) => Number(b === row.base) - Number(a === row.base) || mass.get(b)! - mass.get(a)!).slice(0, MAX_OPTIONS);
  return {
    scenario, number: answers.length + 1, conditions: row.when,
    options: row.outcomes.filter((o) => shown.includes(o.id)).map((o) => ({ id: o.id, ...o.view })),
  };
}

/** 哪些作答偏离真实结果又符合这种误解，哪些和它矛盾。 */
function support(deck: Deck, answers: Reply[], h: number) {
  const agree: number[] = [], clash: number[] = [];
  answers.forEach((item, n) => {
    if (item.choice === 'unsure') return;
    const guess = expected(deck, item, h);
    if (item.choice !== guess) clash.push(n);
    else if (guess !== deck.scenarios[item.scenario].base) agree.push(n);
  });
  return { agree, clash };
}

/** ended表示没有题可问了。返回空表示还要接着问。 */
function judge(deck: Deck, answers: Reply[], belief: number[], ended: boolean): Judged | undefined {
  const decided = answers.filter((a) => a.choice !== 'unsure').length;
  const ranked = belief.map((_, h) => h).slice(FIRST).sort((a, b) => belief[b] - belief[a]);
  const slips = answers.flatMap((a, n) => (a.choice === 'unsure' || a.choice === deck.scenarios[a.scenario].base ? [] : n));
  const round = (p: number) => Number(p.toFixed(3));
  const best = ranked[0], { agree, clash } = support(deck, answers, best);
  const firm = belief[best] >= 0.72 && agree.length >= 2;
  if (firm || (ended && agree.length && belief[best] >= 0.42 && belief[best] > belief[SELF] && agree.length > clash.length))
    return { kind: 'gap', variant: best - FIRST, confidence: round(belief[best]), evidence: agree, against: clash, firm, rivals: ranked.slice(1, 4).filter((h) => belief[h] >= 0.08) };
  const aligned: Judged = { kind: 'aligned', confidence: round(belief[SELF]), slips };
  if (belief[SELF] >= 0.9 && decided >= MIN_QUESTIONS && !(slips.length && answers.length < 5)) return aligned;
  if (!ended) return;
  if (belief[SELF] >= 0.6 && decided >= 2) return aligned;
  return { kind: 'unclear', confidence: round(Math.max(...belief)), slips, rivals: ranked.slice(0, 3).filter((h) => belief[h] >= 0.05) };
}

/** 到这里为止的结论。variant是第几种误解，没找到时为空。 */
export const conclude = (deck: Deck, answers: Reply[]) => judge(deck, answers, posterior(deck, answers), true)!;

export function verdict(deck: Deck, answers: Reply[]): Verdict & { against?: number[] } {
  const { variant, rivals = [], ...rest } = conclude(deck, answers);
  const named = rivals.map((h) => deck.variants[h - FIRST]).map(({ belief, fact, line }) => ({ belief, fact, line }));
  if (variant === undefined) return { ...rest, rivals: named };
  const { belief, fact, family, family_name, line, diff } = deck.variants[variant];
  return { ...rest, rivals: named, belief, fact, family, family_name, own: false, line, diff };
}

/** 答对过能把某种误解区分开的题，才算排除了它。没把握的、说不准的都不算。 */
export function coverage(deck: Deck, answers: Reply[]) {
  const after = posterior(deck, answers);
  const rows = deck.variants.map(({ line, family, family_name, belief, fact }, v): Mark => {
    const proof: number[] = [];
    let tempted = false;
    answers.forEach((item, n) => {
      const real = deck.scenarios[item.scenario].base, trap = expected(deck, item, v + FIRST);
      if (item.choice === 'unsure' || trap === real) return;
      if (item.choice === trap) tempted = true;
      else if (item.choice === real && item.sure) proof.push(n);
    });
    const state = tempted && after[v + FIRST] > 0.15 ? 'suspected' : proof.length && !tempted ? 'ruled_out' : 'open';
    return { line, family, family_name, belief, fact, state, proof };
  });
  const asked = new Set(answers.flatMap((a) => deck.scenarios[a.scenario].cells.map(([v]) => deck.variants[v].line)));
  return { total: rows.length, ruled_out: rows.filter((r) => r.state === 'ruled_out').length, rows, unasked: deck.statements.filter((n) => !asked.has(n)) };
}

export function history(deck: Deck, answers: Reply[]): Answered[] {
  return answers.map(({ scenario, options, choice, sure, peeked, say }) => {
    const row = deck.scenarios[scenario], found = (id: Choice) => row.outcomes.find((o) => o.id === id);
    const real = found(row.base)!, said = found(choice);
    const said_text = said?.text ?? (choice === 'unsure' ? '说不准' : '都不是');
    const plain = (id: Choice) => say!.options[options.indexOf(id as number)];
    return {
      conditions: row.when, scenario, sure, peeked, choice, matched: choice === row.base, said: said?.view ?? null, real: real.view, said_text, real_text: real.text,
      say: say ? { scene: say.scene, said: plain(choice) ?? said_text, real: plain(row.base) ?? real.text } : null,
    };
  });
}
