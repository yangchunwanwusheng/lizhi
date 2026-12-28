/** 脑内代码里不依赖界面和网络的小规则，便于单独测试。 */
import type { DiffLine, Gap, Mark, Outcome } from './mind';

/** 几个选项开头相同的步骤数。相同的部分变淡，读的人只需要比较后面。 */
export function sharedSteps(options: Outcome[]): number {
  if (options.length < 2) return 0;
  const shortest = Math.min(...options.map((o) => o.steps.length));
  let n = 0;
  while (n < shortest && options.every((o) => o.steps[n] === options[0].steps[n])) n++;
  return n;
}

export type Side = { text: string; hot: boolean; hint?: 'absent' | 'skip' | 'pad' };
/** 两版代码并排看，只留改动处和上下各一行。一边少了几行就留空位，两边始终对齐。上下摆时空位（pad）用不着，由样式收起来。 */
export function sides(diff: DiffLine[], around = 1): { mine: Side[]; real: Side[] } {
  const near = new Set<number>();
  diff.forEach((line, i) => {
    if (line.kind !== 'same') for (let k = i - around; k <= i + around; k++) near.add(k);
  });
  const kept = diff.map((line, i) => ({ line, i })).filter(({ i }) => near.has(i));
  const indents = kept.filter(({ line }) => line.text.trim()).map(({ line }) => line.text.length - line.text.trimStart().length);
  const cut = indents.length ? Math.min(...indents) : 0;
  const has = (side: 'mine' | 'real', text: string) => diff.some((l) => l.kind === side && l.text.trim() === text.trim());
  const out = { mine: [] as Side[], real: [] as Side[] };
  for (let n = 0; n < kept.length;) {
    if (n && kept[n].i !== kept[n - 1].i + 1) for (const side of ['mine', 'real'] as const) out[side].push({ text: '⋯', hot: false, hint: 'skip' });
    if (kept[n].line.kind === 'same') {
      for (const side of ['mine', 'real'] as const) out[side].push({ text: kept[n].line.text.slice(cut), hot: false });
      n++;
      continue;
    }
    let end = n;
    while (end < kept.length && kept[end].line.kind !== 'same' && (end === n || kept[end].i === kept[end - 1].i + 1)) end++;
    const block = kept.slice(n, end).map(({ line }) => line);
    const tall = Math.max(...(['mine', 'real'] as const).map((side) => block.filter((l) => l.kind === side).length));
    for (const [side, other] of [['mine', 'real'], ['real', 'mine']] as const) {
      const rows: Side[] = block.filter((l) => l.kind === side).map((l) => ({ text: l.text.slice(cut), hot: true }));
      // 挪了位置的行在另一处还会出现，这里只留空位，不说“没有”。
      const absent = !rows.length && block.some((l) => l.kind === other && l.text.trim() && !has(side, l.text));
      while (rows.length < tall) rows.push({ text: '', hot: false, hint: absent && !rows.length ? 'absent' : 'pad' });
      out[side].push(...rows);
    }
    n = end;
  }
  return out;
}

export function alignedTitle(rows: { matched: boolean }[]): string {
  const right = rows.filter((row) => row.matched).length;
  return `问到的${rows.length}题，你${right === rows.length ? '都没看错' : `答对了${right}题`}`;
}

/** 答对过能区分对应误解的那一题，而且当时有把握。去掉重复。 */
export function speakable(rows: Mark[]): Mark[] {
  const seen = new Set<string>();
  const proven = rows.filter((row) => row.state === 'ruled_out' && !seen.has(row.fact) && seen.add(row.fact));
  // 同一行已经有更完整的说法时，不再重复“条件是什么”“这里写的是几”。
  const bare = (row: Mark) => row.family === 'negate' || (row.family === 'count' && /^(这里写的是|it says)/.test(row.fact));
  const rich = new Set(proven.filter((row) => !bare(row)).map((row) => row.line));
  return proven.filter((row) => !bare(row) || !rich.has(row.line)).sort((a, b) => a.line - b.line);
}

/** 开始之前读了多久。只留在本机，揭晓时用来对照“觉得懂了”。 */
export function readSeconds(id: string, value?: number): number {
  try {
    if (value) sessionStorage.setItem('lz.read.' + id, String(value));
    return Number(sessionStorage.getItem('lz.read.' + id)) || 0;
  } catch {
    return value || 0;
  }
}

/** 清单里还没解决的有几条，其中今天该再验的有几条。已经验过关的不再算。 */
export function tally(gaps: Pick<Gap, 'kind' | 'state' | 'due'>[]) {
  const left = { code: 0, claim: 0, retell: 0, all: 0, due: 0 };
  for (const gap of gaps) {
    if (gap.state === 'held' || gap.state === 'archived') continue;
    left[gap.kind]++;
    left.all++;
    if (gap.due) left.due++;
  }
  return left;
}

/** “明天”“今天”这样的说法，比日期更容易照着做。 */
export function dueText(gap: Gap, now = new Date()): string {
  if (gap.state === 'held') return '三次隔天再验都没再看错';
  if (gap.due || !gap.due_at) return '今天该再验一次';
  const day = (d: Date) => Math.floor((d.getTime() + 8 * 3600000) / 86400000);
  const left = day(new Date(gap.due_at)) - day(now);
  return left <= 1 ? '明天再验' : left + '天后再验';
}
