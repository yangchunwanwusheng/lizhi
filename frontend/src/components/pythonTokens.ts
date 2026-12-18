// 编辑器只负责文本着色。保留每个字符，语法和正确性仍由服务端判定。
const keywords = new Set(
  'and as assert async await break class continue def del elif else except finally for from global if import in is lambda nonlocal not or pass raise return try while with yield'.split(
    ' ',
  ),
);
const builtin = new Set(
  'True False None bool dict enumerate float int len list max min range set sorted str sum tuple zip'.split(' '),
);
const match = /#.*|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|\b(?:\d+(?:\.\d+)?)\b|[a-zA-Z_]\w*/g;
export function pythonTokens(text: string) {
  const tokens: { type: string; text: string }[] = [];
  let end = 0;
  for (const item of text.matchAll(match)) {
    const token = item[0];
    const start = item.index!;
    const type = token.startsWith('#')
      ? 'comment'
      : /^["']/.test(token)
        ? 'string'
        : /^\d/.test(token)
          ? 'number'
          : keywords.has(token)
            ? 'keyword'
            : builtin.has(token)
              ? 'builtin'
              : text[start + token.length] === '('
                ? 'method'
                : '';
    if (!type) continue;
    if (start > end) tokens.push({ type: '', text: text.slice(end, start) });
    tokens.push({ type, text: token });
    end = start + token.length;
  }
  if (end < text.length) tokens.push({ type: '', text: text.slice(end) });
  return tokens;
}
