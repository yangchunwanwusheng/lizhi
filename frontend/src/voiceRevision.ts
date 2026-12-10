/** Vosk final segments are editable paragraphs. Interim hypotheses never change the confirmed answer. */
const cue = /(?:等等[，,、 ]*)?(?:我说错了|我刚才说错了|上一句改为|更正一下)[，,、：:。\s]*/u
export function awaitingCorrection(draft: string) {
  const last = draft.trimEnd().split('\n').at(-1) ?? ''
  return last.split(cue).at(-1) === '' && cue.test(last) && !/[“「"『]|例如|比如|如果|(?:他说|她说|不是)我说错了/u.test(last)
}

export function reviseSpokenDraft(draft: string, segment: string): { text: string; revised: boolean } {
  if (awaitingCorrection(draft)) {
    const lines = draft.split('\n')
    const waiting = lines.pop()
    return reviseSpokenDraft(lines.join('\n'), waiting + segment)
  }
  const parts = segment.trim().split(cue)
  if (parts.length < 2 || !parts.at(-1)?.trim() || /[“「"『]|例如|比如|如果|(?:他说|她说|不是)我说错了/u.test(segment)) {
    return { text: [draft, segment].filter(Boolean).join('\n'), revised: false }
  }
  const prefix = parts[0].trim()
  const old = draft.trimEnd().split('\n')
  const superseded = (prefix || old.pop() || '').replace(/[。！？；]+$/u, '')
  const complete = superseded.match(/^([\s\S]*[。！？；])[^。！？；]*$/u)?.[1]
  if (complete) old.push(complete)
  old.push(parts.at(-1)!.trim())
  return { text: old.filter(Boolean).join('\n'), revised: true }
}
