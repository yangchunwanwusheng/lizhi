export interface DiffRow {
  before?: number
  after?: number
  kind: 'normal' | 'add' | 'del' | 'meta'
  code: string
}

// Studio diffs are made from function excerpts, so both coordinates start at
// the excerpt's original file offset. File headers and separators consume no lines.
export function diffRows(diff: string, startLine: number): DiffRow[] {
  let before = 0
  let after = 0
  let inHunk = false
  return diff.replace(/\r\n/g, '\n').replace(/\n$/, '').split('\n').map(line => {
    const range = /^@@ -(\d+)(?:,\d+)? \+(\d+)(?:,\d+)? @@/.exec(line)
    if (range) {
      before = startLine - 1 + Number(range[1])
      after = startLine - 1 + Number(range[2])
      inHunk = true
    }
    if (!inHunk || !/^[+ -]/.test(line)) return { kind: 'meta', code: line }
    const code = line.slice(1)
    if (line.startsWith('+')) return { kind: 'add', after: after++, code }
    if (line.startsWith('-')) return { kind: 'del', before: before++, code }
    return { kind: 'normal', before: before++, after: after++, code }
  })
}
