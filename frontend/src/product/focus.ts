// 练习重点可以多选，按点选顺序存成一行一条。
export const FOCUS_LIMIT = 5;
export const focusList = (value?: string) => (value || '').split('\n').map(line => line.trim()).filter(Boolean);
export const focusKey = (line: string) => line.trim().slice(0, 240);

export function toggleFocus(value: string | undefined, line: string): string {
  const key = focusKey(line), chosen = focusList(value);
  if (chosen.includes(key)) return chosen.filter(item => item !== key).join('\n');
  return chosen.length >= FOCUS_LIMIT ? chosen.join('\n') : [...chosen, key].join('\n');
}

// 只有真正排进某个环节的重点才算覆盖，其余如实列为本场未单独安排。
export function focusTradeoff(value: string | undefined, quotes: string[]) {
  const chosen = focusList(value);
  const covered = chosen.filter(line => quotes.some(quote => !!quote && line.includes(quote)));
  return { covered, deferred: chosen.filter(line => !covered.includes(line)) };
}
