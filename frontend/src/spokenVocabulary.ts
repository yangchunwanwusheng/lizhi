import { pinyin } from 'pinyin-pro'
import type { VoiceTermSuggestion } from './voiceTerms'

// Compare short phrases in place. No phonetic matches are sent to the service.
const forbidden = /[零〇一二三四五六七八九十百千万亿两俩没不无非未勿别否莫仅只我他她你咱]/u
const width = 4
function* windows(text:string) {
  for (const part of text.matchAll(/[\u3400-\u9fff]{4,}/gu)) {
    const sounds=pinyin(part[0],{type:'array',toneType:'num'})
    if (sounds.length!==part[0].length) continue
    for (let i=0; i<=sounds.length-width; i++) {
      yield { start:part.index+i, phrase:part[0].slice(i,i+width), sound:sounds.slice(i,i+width).join('/') }
    }
  }
}

/** Offer a unique homophone only inside a phrase with at least two matching neighbours. */
export function vocabularyHints(heard:string, materials:string[]): VoiceTermSuggestion[] {
  if (heard.length<width || heard.length>1200) return []
  const terms = new Map<string,Set<string>>()
  for (const item of windows(materials.join('\n').slice(0,3600))) {
    const choices=terms.get(item.sound) ?? new Set<string>()
    choices.add(item.phrase)
    terms.set(item.sound,choices)
  }
  const candidates = new Map<number, VoiceTermSuggestion>()
  const rejected = new Set<number>()
  for (const {phrase,sound,start} of windows(heard)) {
    const choices=terms.get(sound)
    if (!choices) continue
    // If the original is also a valid reading, never prefer a competing spelling.
    if (choices.size!==1 || choices.has(phrase)) {
      for(let i=0;i<width;i++) rejected.add(start+i)
      continue
    }
    const [term]=choices
    const changed=Array.from(phrase, (c,i)=>c===term[i]?-1:i).filter(i=>i>=0)
    const first=changed[0],end=changed[changed.length-1]+1
    if (!changed.length || end-first>2 || changed.length!==end-first) continue
    const item={start:start+first,heard:phrase.slice(first,end),term:term.slice(first,end)}
    if (forbidden.test(item.heard+item.term)) continue
    const earlier=candidates.get(item.start)
    if (earlier && earlier.term!==item.term && !item.term.startsWith(earlier.term) && !earlier.term.startsWith(item.term)) {
      rejected.add(item.start)
    }
    if (!earlier || item.term.length>earlier.term.length) candidates.set(item.start,item)
  }
  const results:VoiceTermSuggestion[]=[]
  for (const item of [...candidates.values()].sort((a,b)=>b.term.length-a.term.length)) {
    if (Array.from(item.term,(_,j)=>item.start+j).some(i=>rejected.has(i))) continue
    if (results.some(other=>item.start<other.start+other.heard.length && other.start<item.start+item.heard.length)) continue
    results.push(item)
  }
  return results.slice(0,2)
}
