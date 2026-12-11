// State is scoped to one stretch of interviewer playback.
export const compactSpeech = (s: string) => s.replace(/[\s，。！？、,.!?]/g, '')

export function isAcknowledgement(text: string) {
  const s = compactSpeech(text)
  return /^(?:嗯|啊|哦|呃|好|对|是|的)+$/.test(s) || /^对+我在听$/.test(s) || (s.length >= 2 && '对对我在听'.startsWith(s))
}

export class VoiceFloor {
  private activeMs = 0
  private quietMs = 0
  private lowCrossing = 1
  private highCrossing = 0
  private previous = 0
  private rises = 0
  private acknowledgement = false

  reset() {
    this.lowCrossing = 1
    this.highCrossing = 0
    this.activeMs = this.quietMs = this.rises = this.previous = 0
    this.acknowledgement = false
  }

  audio(rms: number, ms: number, crossing: number) {
    if (rms < 0.018) {
      this.quietMs += ms
      if (this.quietMs > 160) this.reset()
    } else {
      this.lowCrossing = Math.min(this.lowCrossing, crossing)
      this.highCrossing = Math.max(this.highCrossing, crossing)
      this.activeMs += ms
      this.quietMs = 0
      if (rms > 1.45 * this.previous) this.rises++
    }
    this.previous = rms
    // Alternating consonant and vowel energy lets us yield before the first partial transcript.
    const articulated = this.activeMs >= 384 && this.highCrossing - this.lowCrossing >= 0.1 && this.lowCrossing <= 0.075
    return !this.acknowledgement && (articulated || (this.activeMs >= 640 && this.rises >= 3))
  }

  text(value: string) {
    const s = compactSpeech(value)
    this.acknowledgement = isAcknowledgement(s)
    if (this.acknowledgement) return false
    const content = s.replace(/^(?:嗯|啊|哦|呃|对)+/, '')
    return content.length >= 3 || (content.length >= 2 && this.activeMs >= 192)
  }
}

export function uncertainWords(words: { word: string; conf: number }[]) {
  return [...new Set(words.filter(w => w.conf < 0.72 && w.word.length >= 2 && w.word.length <= 32)
    .sort((a, b) => a.conf - b.conf).map(w => w.word))].slice(0, 6)
}
