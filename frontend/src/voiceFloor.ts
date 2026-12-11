// State is scoped to one stretch of interviewer playback.
export const compactSpeech = (s: string) => s.replace(/[\s，。！？、,.!?]/g, '')

export function isAcknowledgement(text: string) {
  const s = compactSpeech(text)
  return /^(?:嗯哼|嗯|啊|哦|噢|呃|好的?|对的?|是的?|明白了?|知道了|我在听)+$/.test(s) || (s.length >= 2 && '对对我在听'.startsWith(s))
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
  private continuingMs = 0
  private acknowledgement = false

  reset() {
    this.voice.reset()
    this.accents.reset()
    this.continuingMs = 0
    this.acknowledgement = false
  }

  audio(rms: number, ms: number, crossing: number) {
    this.voice.update(rms, ms, crossing, 0.018, 160)
    this.accents.update(rms, ms, crossing, 0.024, 128)
    if (!this.voice.activeMs) this.acknowledgement = false
    // Alternating consonant and vowel energy lets us yield before the first partial transcript.
    const articulated = this.voice.activeMs >= 384 && this.voice.contrast >= 0.1 && this.voice.lowCrossing <= 0.075
    const hasAccents = this.accents.activeMs >= 256 && this.accents.contrast >= 0.06 && this.accents.rises >= 3
    this.continuingMs = hasAccents && rms >= 0.024 ? this.continuingMs + ms : 0
    const early = this.continuingMs >= 192
    return !this.acknowledgement && (early || articulated || (this.voice.activeMs >= 640 && this.voice.rises >= 3))
  }

  text(value: string) {
    const s = compactSpeech(value)
    this.acknowledgement = isAcknowledgement(s)
    if (this.acknowledgement) return false
    const content = s.replace(/^(?:嗯|啊|哦|呃|对)+/, '')
    return /^(等等|等下|不是|先别|但是)/.test(content) || content.length >= 3 || (content.length >= 2 && this.voice.activeMs >= 192)
  }
}

export function uncertainWords(words: { word: string; conf: number }[]) {
  return [...new Set(words.filter(w => w.conf < 0.72 && w.word.length >= 2 && w.word.length <= 32)
    .sort((a, b) => a.conf - b.conf).map(w => w.word))].slice(0, 6)
}
