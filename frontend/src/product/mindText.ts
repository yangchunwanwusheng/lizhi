/** 脑内代码里不依赖界面和网络的小规则，便于单独测试。 */
import type { Gap, Mark, Outcome } from './mind';

/** 几个选项开头相同的步骤数。相同的部分变淡，读的人只需要比较后面。 */
export function sharedSteps(options: Outcome[]): number {
  if (options.length < 2) return 0;
  const shortest = Math.min(...options.map((o) => o.steps.length));
  let n = 0;
  while (n < shortest && options.every((o) => o.steps[n] === options[0].steps[n])) n++;
  return n;
}

/** 可以放心说的事实：答对过能区分对应误解的那一题，而且当时有把握。去掉重复。 */
export function speakable(rows: Mark[]): Mark[] {
  const seen = new Set<string>();
  const proven = rows.filter((row) => row.state === 'ruled_out' && !seen.has(row.fact) && seen.add(row.fact));
  // 同一行已经有更完整的说法时，不再重复“条件是什么”“这里写的是几”。
  const bare = (row: Mark) => row.family === 'negate' || (row.family === 'count' && /^(这里写的是|it says)/.test(row.fact));
  const rich = new Set(proven.filter((row) => !bare(row)).map((row) => row.line));
  return proven.filter((row) => !bare(row) || !rich.has(row.line)).sort((a, b) => a.line - b.line);
}

/** “明天”“今天”这样的说法，比日期更容易照着做。 */
export function dueText(gap: Gap, now = new Date()): string {
  if (gap.state === 'held') return '三次隔天再验都没再看错';
  if (gap.due || !gap.due_at) return '今天该再验一次';
  const day = (d: Date) => Math.floor((d.getTime() + 8 * 3600000) / 86400000);
  const left = day(new Date(gap.due_at)) - day(now);
  return left <= 1 ? '明天再验' : left + '天后再验';
}
