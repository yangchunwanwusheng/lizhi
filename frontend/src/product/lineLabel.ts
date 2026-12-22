// 源码链接有时只有文件没有行号，行号缺失时不拼出“第–行”。
export function lineLabel(start?: number | null, end?: number | null): string {
  if (!start) return '';
  return end && end !== start ? `第${start}–${end}行` : `第${start}行`;
}
