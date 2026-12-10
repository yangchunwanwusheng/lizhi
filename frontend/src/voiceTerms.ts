export interface VoiceTermSuggestion {
  start: number
  heard: string
  term: string
}

// Every suggestion needs confirmation. Never propose a change to a quantity or a negation.
const protectedChars = /[零一二三四五六七八九十百千万两俩不无非没未]/u

export function suggestVoiceTerms(draft: string, question: string, choices: string[] = []): VoiceTermSuggestion[] {
  const quoted = Array.from(question.matchAll(/[「“『]([^「」“”『』]{4,32})[」”』]/gu), match => match[1])
  const terms = [...new Set([...quoted, ...choices])].filter(term => /^[\p{Script=Han}]{4,32}$/u.test(term))
  if (!terms.length) return []
  const found: VoiceTermSuggestion[] = []
  // A corrected span is offered only if the other listed interpretations do not fit equally well.
  for (const term of terms) {
    const radius = term.length >= 8 ? 2 : 1
    let closest = radius + 1
    let best: VoiceTermSuggestion | undefined
    for (let start = 0; start <= draft.length - term.length; start++) {
      const heard = draft.slice(start, start + term.length)
      if (!/^[\p{Script=Han}]+$/u.test(heard)) continue
      const changed = [...heard].filter((c, i) => c !== term[i])
      if (!changed.length || changed.length > radius || changed.length > closest) continue
      if (changed.some(c => protectedChars.test(c)) || [...term].some((c, i) => c !== heard[i] && protectedChars.test(c))) continue
      if (terms.some(other => other !== term && draft.startsWith(other, start))) continue
      if (terms.some(other => other !== term && other.length === heard.length &&
          [...other].filter((c, i) => c !== heard[i]).length <= changed.length)) continue
      if (changed.length === closest) { best = undefined; continue }
      closest = changed.length
      best = { start, heard, term }
    }
    if (best) found.push(best)
  }
  return found.filter(item => !found.some(other => other !== item &&
    item.start < other.start + other.heard.length && other.start < item.start + item.heard.length)).slice(0, 2)
}
