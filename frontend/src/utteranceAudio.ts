// Keep only recent microphone samples in memory. Vosk word times refer to this recognizer's timeline.
export class UtteranceAudio {
  private readonly buffer = new Int16Array(20 * 16000)
  private written = 0

  push(frame: Float32Array) {
    for (const sample of frame) {
      this.buffer[this.written++ % this.buffer.length] = Math.max(-32768, Math.min(32767, Math.round(sample * 32768)))
    }
  }

  slice(startSeconds: number, endSeconds: number): Blob | undefined {
    const first = Math.max(0, Math.floor(startSeconds * 16000))
    const end = Math.min(this.written, Math.ceil(endSeconds * 16000))
    if (!Number.isFinite(first + end) || first < this.written - this.buffer.length || end <= first) return
    const result = new Uint8Array((end - first) * 2)
    const view = new DataView(result.buffer)
    for (let i = first; i < end; i++) view.setInt16((i - first) * 2, this.buffer[i % this.buffer.length], true)
    return new Blob([result], { type: 'application/octet-stream' })
  }
}
