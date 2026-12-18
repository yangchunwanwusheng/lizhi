// Consume consecutive 40 ms intent scores only within the same playback.
export class IntentGate {
  private high = 0

  push(score: number) {
    this.high = score >= 0.85 ? this.high + 1 : 0
    return this.high >= 2
  }
}

export function floorProbability(intent: ArrayLike<number>) {
  // Two 20 ms frames; each predicts continuer, assessment, negative, floor_take, non_speech.
  return Math.max(intent[2] + intent[3], intent[7] + intent[8])
}
