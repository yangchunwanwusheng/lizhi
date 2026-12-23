export interface Weighted { weight?: number; min_minutes?: number; max_minutes?: number }

// 与服务端推荐安排同一规则：每个环节至少一分钟，余量按权重和最大余数分配。
function share(items: Weighted[], minutes: number) {
  const weights = items.map((s) => s.weight || 1);
  const total = weights.reduce((x, y) => x + y, 0);
  const space = minutes - items.length;
  const exact = weights.map((w) => (w * space) / total);
  const parts = exact.map((x) => 1 + Math.floor(x));
  const spare = minutes - parts.reduce((x, y) => x + y, 0);
  exact
    .map((x, i) => ({ i, rem: x - Math.floor(x) }))
    .sort((a, b) => b.rem - a.rem)
    .slice(0, spare)
    .forEach((x) => parts[x.i]++);
  return parts;
}

// 自我介绍有上下限，先定下它，其余环节再分剩下的时间。
export function splitMinutes(items: Weighted[], minutes: number) {
  const parts = share(items, minutes);
  const others = items.length - 1;
  for (const [i, item] of items.entries()) {
    const wanted = Math.min(Math.max(parts[i], item.min_minutes ?? 1), item.max_minutes ?? minutes, minutes - others);
    if (others && wanted !== parts[i]) {
      const rest = share(items.filter((_, k) => k !== i), minutes - wanted);
      return [...rest.slice(0, i), wanted, ...rest.slice(i)];
    }
  }
  return parts;
}
