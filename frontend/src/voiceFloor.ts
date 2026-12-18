// State is scoped to one stretch of interviewer playback.
export interface PlaybackTrace {
  completed_chars?: number
  first_signal_ms?: number
  first_text_ms?: number
  first_ack_ms?: number
  first_playback_match_ms?: number
  reference_blocks?: number
  reduced_blocks?: number
  intent_frames?: number
  peak_intent_milli?: number
  end_ms: number
  outcome: 'ended' | 'cancelled' | 'command' | 'words' | 'syllable' | 'articulation' | 'sustained' | 'intent' | 'reply' | 'error'
}

export const compactSpeech = (s: string) => s.replace(/[\s，。！？、,.!?]/g, '')

// Four visual poses. The caller supplies only the synthesized playback channel.
export function playbackOpening(render: Float32Array): 0 | 1 | 2 | 3 {
  if (!render.length) return 0
  let energy = 0
  for (const sample of render) energy += sample * sample
  const rms = Math.sqrt(energy / render.length)
  return rms < .004 ? 0 : rms < .038 ? 1 : rms < .1 ? 2 : 3
}

export function closedBeforeRequest(firstWord?: number, finalizedAt?: number, requested?: number) {
  return firstWord != null && finalizedAt != null && requested != null &&
    firstWord <= finalizedAt && finalizedAt < requested
}

// Only yield on a time-aligned response. Consent and submission require an explicit user action.
export function isReplyToConfirmation(text: string, firstWord: number | undefined, requested: number | undefined) {
  return requested != null && firstWord != null && firstWord >= requested &&
    /^(?:对[的呀啊]?|是[的呀啊]?|没错|是这个意思)+$/.test(compactSpeech(text))
}

// A second, constrained decoder can only stop the host during this short confirmation window.
// Neither the command parser nor the answer editor receives its recognition text.
export const replyGrammar = JSON.stringify(['对','嗯','嗯嗯','是','没错','好','哦','啊','不是','不对','[unk]'])
export function shortReplyInWindow(text: string, onset: number, confidence: number, boundary: number) {
  return confidence >= .55 && onset - boundary <= 2.5 && isReplyToConfirmation(text, onset, boundary)
}

/** A partial hypothesis has no word clock. If a sound crosses the prompt boundary, wait for the timed result. */
export class ReplyOnset {
  private started?:number
  private lastSignal?:number
  private confirming?:{word:string;at:number}
  private at=0
  private readonly boundary:number
  constructor(boundary:number) { this.boundary=boundary }

  observe(frame:Float32Array, start:number) {
    this.at=start
    let power=0
    for(const s of frame) power+=s*s
    if (!frame.length || power/frame.length < .01 ** 2) return
    if(this.lastSignal===undefined || start-this.lastSignal>.24) {
      this.started=start
      this.confirming=undefined
    }
    this.lastSignal=start
  }

  mayYield(partial:string) {
    const word=compactSpeech(partial)
    if(this.started==null || this.started-this.boundary>2.5 ||
       !isReplyToConfirmation(word,this.started,this.boundary)){
      this.confirming=undefined
      return false
    }
    if(this.confirming?.word!==word){
      this.confirming={word,at:this.at}
      return false
    }
    // Worker callbacks can arrive in batches, including two identical early hypotheses
    // for a nasal backchannel. Require fresh audio, not just multiple callbacks.
    return this.at-this.started>=.38 && this.at-this.confirming.at>=.12
  }
}

export function matchesPlayback(text: string, spoken: string) {
  const s = compactSpeech(text)
  if (s.length < 2 || !spoken || /^(等等|等下|先别|不是|我想补充)/.test(s)) return false
  const played = compactSpeech(spoken).slice(-32)
  if (played.includes(s)) return true
  // The next TTS word may already have played when a trailing “对” reaches ASR.
  for (let split = s.length - 1; split >= 2 && split >= s.length - 4; split--) {
    if (played.includes(s.slice(0, split)) && isAcknowledgement(s.slice(split))) return true
  }
  return false
}

export function isAcknowledgement(text: string) {
  const s = compactSpeech(text)
  return /^(?:嗯哼|嗯|啊|哦|噢|呃|好的?|对[的呀啊]?|是[的呀啊]?|没错|可以的?|行|明白了?|了解了|知道了|我在听|(?:你|您)继续说?)+$/.test(s) || (s.length >= 2 && '对对我在听'.startsWith(s))
}

class VoicedRun {
  activeMs = 0
  private quietMs = 0
  lowCrossing = 1
  highCrossing = 0
  private previous = 0
  rises = 0

  reset() {
    this.lowCrossing = 1
    this.highCrossing = 0
    this.activeMs = this.quietMs = this.rises = this.previous = 0
  }

  update(rms: number, ms: number, crossing: number, threshold: number, gapMs: number) {
    if (rms < threshold) {
      this.quietMs += ms
      if (this.quietMs > gapMs) this.reset()
    } else {
      this.lowCrossing = Math.min(this.lowCrossing, crossing)
      this.highCrossing = Math.max(this.highCrossing, crossing)
      this.activeMs += ms
      this.quietMs = 0
      if (rms > 1.45 * this.previous) this.rises++
    }
    this.previous = rms
  }

  get contrast() { return this.highCrossing - this.lowCrossing }
}

export class VoiceFloor {
  private voice = new VoicedRun()
  private accents = new VoicedRun()
  private previousText = ''
  private continuingMs = 0
  private acknowledgement = false
  private patches: { rms: number; crossing: number }[] = []
  decision?: 'syllable' | 'articulation' | 'sustained' | 'words'

  reset() {
    this.voice.reset()
    this.accents.reset()
    this.continuingMs = 0
    this.acknowledgement = false
    this.previousText = ''
    this.patches.length = 0
    this.decision = undefined
  }

  audio(rms: number, ms: number, crossing: number, confirmation = false) {
    // In four 64ms microphone blocks, look for two voiced nuclei around a fricative.
    // A sustained nasal acknowledgement can be loud without this transition.
    if (rms < 0.005 || ms !== 64) this.patches.length = 0
    else {
      this.patches.push({ rms, crossing })
      if (this.patches.length > 4) this.patches.shift()
    }
    this.voice.update(rms, ms, crossing, 0.018, 160)
    this.accents.update(rms, ms, crossing, 0.024, 128)
    if (!this.voice.activeMs) this.acknowledgement = false
    // Alternating consonant and vowel energy lets us yield before the first partial transcript.
    const articulated = this.voice.activeMs >= 384 && this.voice.contrast >= 0.1 && this.voice.lowCrossing <= 0.075
    const hasAccents = this.accents.activeMs >= 256 && this.accents.contrast >= 0.06 && this.accents.rises >= 3
    this.continuingMs = hasAccents && rms >= 0.024 ? this.continuingMs + ms : 0
    const early = this.continuingMs >= 192
    if (this.acknowledgement) return false
    // Require audible energy on both sides of the transition. A weak nasal tail
    // and microphone noise alone can also produce large changes in zero crossings.
    const shifted = this.patches.length === 4 && crossing <= 0.1 && rms >= 0.018 &&
      this.patches.some((patch, i, span) => i > 0 && i < 3 && patch.crossing >= 0.13 &&
        rms >= patch.rms && span.slice(0, i).some(first => first.crossing <= 0.1 && first.rms >= 0.014))
    const last = this.patches.slice(-3)
    const release = last.length === 3 && crossing >= 0.085 && rms >= 0.007 &&
      last[0].crossing <= 0.035 && last[1].crossing <= 0.035 &&
      Math.min(last[0].rms, last[1].rms) >= 0.014 &&
      Math.max(last[0].rms, last[1].rms) >= Math.max(0.09, 2 * rms)
    // During an explicit confirmation, a short acoustic release may be only a backchannel.
    // Wait for a time-aligned response, a command or sustained articulation.
    if (!confirmation && (shifted || release)) this.decision = 'syllable'
    else if (early || articulated) this.decision = 'articulation'
    else if (this.voice.activeMs >= 640 && this.voice.rises >= 3) this.decision = 'sustained'
    else return false
    return true
  }

  text(value: string, spoken = '', confirmation = false) {
    const s = compactSpeech(value)
    if (matchesPlayback(s, spoken)) return false
    const prior = this.previousText
    this.previousText = s
    this.acknowledgement = isAcknowledgement(s)
    if (this.acknowledgement) return false
    const content = s.replace(/^(?:嗯|啊|哦|呃|对)+/, '')
    // A softly spoken explanation can be clear to ASR before it crosses the
    // articulation threshold. A continuer may also grow into a real turn.
    const explicitContent = /^(什么|怎么|为什么|因为|如果|所以|比如|其实|首先|我指|我用|我想补充)/.test(content)
    const interruption = /^(等等|等一?下|不是|不对|先别|但是|打断一下|我不同意|我补充|我更正|请停)/.test(content)
    // A brief overlap may decode as several unrelated characters. In a confirmation
    // wait for a timed reply or a growing utterance, but honor a clear correction.
    if (confirmation && content.length <= 4 && !explicitContent && !interruption) return false
    const growingContent = prior.length > 0 && s.startsWith(prior) && s.length > prior.length &&
      !isAcknowledgement(s.slice(prior.length)) &&
      content.length >= 2 && !['您继续说', '你继续说', '我在听', '我知道了', '我明白了'].some(reply => reply.startsWith(content))
    const demonstrative = content === '这' && this.voice.activeMs >= 192 && this.voice.contrast >= 0.1
    if (explicitContent || growingContent || demonstrative || interruption || content.length >= 3 || (content.length >= 2 && this.voice.activeMs >= 192)) {
      this.decision = 'words'
      return true
    }
    return false
  }
}

export function uncertainWords(words: { word: string; conf: number }[]) {
  return [...new Set(words.filter(w => w.conf < 0.72 && w.word.length >= 2 && w.word.length <= 32)
    .sort((a, b) => a.conf - b.conf).map(w => w.word))].slice(0, 6)
}
