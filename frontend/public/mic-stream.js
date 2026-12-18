// 16kHz 单声道。80ms 一包，电平仅在浏览器中使用。
class LizhiMicrophone extends AudioWorkletProcessor {
  constructor() {
    super()
    this.frame = new Int16Array(1280)
    this.i = 0
    this.energy = 0
  }
  process(inputs) {
    const input = inputs[0]?.[0]
    if (input) for (const v of input) {
      this.energy += v * v
      this.frame[this.i++] = Math.round(Math.max(-1, Math.min(1, v)) * 32767)
      if (this.i === this.frame.length) {
        const copy = this.frame.slice().buffer
        this.port.postMessage({pcm: copy, rms: Math.sqrt(this.energy / this.i)}, [copy])
        this.i = this.energy = 0
      }
    }
    return true
  }
}
registerProcessor('lizhi-mic', LizhiMicrophone)
