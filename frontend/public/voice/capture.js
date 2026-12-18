class VoiceCapture extends AudioWorkletProcessor {
  constructor() {
    super()
    this.samples = new Float32Array(1024)
    this.render = new Float32Array(1024)
    this.used = 0
  }
  process(inputs) {
    const channel = inputs[0]?.[0]
    const reference = inputs[1]?.[0]
    if (channel) {
      let offset = 0
      while (offset < channel.length) {
        const count = Math.min(this.samples.length - this.used, channel.length - offset)
        this.samples.set(channel.subarray(offset, offset + count), this.used)
        if (reference) this.render.set(reference.subarray(offset, offset + count), this.used)
        this.used += count
        offset += count
        if (this.used === this.samples.length) {
          this.port.postMessage({ mic: this.samples, render: this.render, endFrame: currentFrame + offset },
            [this.samples.buffer, this.render.buffer])
          this.samples = new Float32Array(1024)
          this.render = new Float32Array(1024)
          this.used = 0
        }
      }
    }
    return true
  }
}
registerProcessor('proofpilot-voice-capture', VoiceCapture)
