export type QuestionVoice = 'native' | 'english' | 'neural' | 'melo' | 'steady'
export type Timbre = 'auto' | QuestionVoice
export interface VoiceOptions {
  native: boolean
  english: boolean
  neural: boolean
  melo: boolean
}

/** Technical identifiers in a Chinese question must not switch the whole sentence to English. */
export function voiceFor(text: string, choice: Timbre, available: VoiceOptions): QuestionVoice {
  if (choice !== 'auto') return choice
  if (available.english && !/\p{Script=Han}/u.test(text) && /[a-z]{2}/i.test(text)) return 'english'
  return soundChoicesFor(available)[0]?.key ?? 'english'
}

/** Shape only the spoken copy. Leave code, measurements in records and the prompt untouched. */
export function sayQuestion(text: string, voice: QuestionVoice) {
  if (voice === 'english' || !/\p{Script=Han}/u.test(text)) return text
  return text.split(/(`[^`]*`)/g).map((part, i) => i % 2 ? part : part
    // The bundled Mandarin neural lexicon reads standalone 重 as zhòng, including in 重试.
    .replace(/重试/g, voice === 'neural' || voice === 'melo' || voice === 'steady' ? '重新尝试' : '重试')
    .replace(/\bAgent\s*应用开发/g,'智能体应用开发')
    .replace(/\bTop[ -]?(\d+)\s*的\s*(Hit[ -]?Rate|Recall|Precision)\s*@\s*\1\b/gi, '$2@$1')
    .replace(/\bHit[ -]?Rate\s*@\s*(\d+)\b/gi, '前$1位的命中率')
    .replace(/\bPrecision\s*@\s*(\d+)\b/gi, '前$1位的精确率')
    .replace(/\bRecall\s*@\s*(\d+)\b/gi, '前$1位的召回率')
    .replace(/\bTop[ -]?(\d+)\b/gi, '前$1名')
    .replace(/(?<![\w.])(\d+(?:\.\d+)?)\s*[%％](?!\w)/g,'百分之$1')
    .replace(/\b(API|SQL|HTTP|RPC|SDK|LLM|GPU|CPU|ID)\b/g, name => name.split('').join(' '))
  ).join('')
}

export function auditionText(voice?: QuestionVoice) {
  return voice === 'english' ? 'What would you check if the request times out?' : '你好，咱们先从你最熟悉的项目聊起吧。'
}

// The local neural renderer accepts 240 characters per request. Split after pronunciation
// expansion and keep the semantic confirmation boundary separate from transport chunks.
export function planUtterance(parts: string[], voice: QuestionVoice) {
  const limit = voice === 'native' || voice === 'english' ? 1500 : 240
  const chunks: string[] = []
  let confirmationChunks = 0
  for (const [i, part] of parts.entries()) {
    if (i === 1) confirmationChunks = chunks.length
    const chars = Array.from(sayQuestion(part, voice))
    for (let start = 0; start < chars.length;) {
      let end = Math.min(start + limit, chars.length)
      if (end < chars.length) {
        let split = end
        while (split > start + limit / 2 && !/[。？！；，、,;!?\s]/u.test(chars[split - 1])) split--
        if (split > start + limit / 2) end = split
      }
      const piece = chars.slice(start, end).join('')
      if (piece.trim()) chunks.push(piece)
      start = end
    }
  }
  return { chunks, confirmationChunks: confirmationChunks < chunks.length ? confirmationChunks : 0 }
}

export type SpeechSpeed='slow'|'normal'|'fast'
export const lobbySoundKey='pp_interview_draft:voice-lobby'
export function soundChoicesFor(available:VoiceOptions){
  const options:{key:QuestionVoice;label:string}[]=[]
  if(available.melo)options.push({key:'melo',label:'清亮女声'})
  else if(available.native)options.push({key:'native',label:'系统中文'})
  if(available.neural)options.push({key:'neural',label:'柔和女声'},{key:'steady',label:'沉稳男声'})
  if(!options.length&&available.english)options.push({key:'english',label:'本机英语'})
  return options
}

export function preferredVoice(available:VoiceOptions,key?:string) {
  const options=soundChoicesFor(available)
  let saved:{voice?:QuestionVoice;speed?:SpeechSpeed}={}
  try{
    saved=JSON.parse((key && sessionStorage.getItem(key))||sessionStorage.getItem(lobbySoundKey)||'{}')||{}
  }catch{ /* Preferences are optional. */ }
  return {
    voice: options.some(x=>x.key===saved.voice)?saved.voice:undefined,
    speed: saved.speed && ['slow','normal','fast'].includes(saved.speed)?saved.speed:'normal' as SpeechSpeed,
  }
}
