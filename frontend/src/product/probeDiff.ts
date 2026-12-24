/** 本题的改动给人看：去掉重复的文件名，把“@@ -10,5 +10,5 @@”换成在原文件的第几行附近。 */
export const PLACE = /^第\d+行附近$/;
export function plainDiff(diff: string, start = 1) {
  const lines = diff.split('\n');
  const body = lines[0]?.startsWith('--- ') && lines[1]?.startsWith('+++ ') ? lines.slice(2) : lines;
  return body.map((line) => {
    const at = line.match(/^@@ -(\d+)(?:,\d+)? \+\d+(?:,\d+)? @@/);
    return at ? '第' + (start + Math.max(1, +at[1]) - 1) + '行附近' : line;
  });
}
