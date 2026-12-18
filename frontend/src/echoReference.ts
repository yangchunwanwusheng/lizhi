// Both inputs share a 16 kHz rendering clock. Delay estimation only sees the current and earlier samples.
const BLOCK = 1024
const WINDOW = 512
const MAX_DELAY = 3200
type Path = { offset: number; gain: number }

export class EchoReference {
  private history = new Float32Array(MAX_DELAY + WINDOW)
  private tail = 0
  private paths: Path[] = []

  clean(mic: Float32Array, render: Float32Array): { samples: Float32Array; delay?: number } {
    if (mic.length !== BLOCK || render.length !== BLOCK) throw new RangeError('Expected a 64 ms capture pair')
    const samples = mic.slice()
    let delay: number | undefined
    for (let i = 0; i < BLOCK; i += WINDOW) {
      const far = render.subarray(i, i + WINDOW)
      this.history.copyWithin(0, WINDOW)
      this.history.set(far, MAX_DELAY)
      if (far.some(x => x !== 0)) this.tail = MAX_DELAY + WINDOW
      else this.tail -= WINDOW
      if (this.tail <= 0) { this.paths = []; continue }
      const frame = samples.subarray(i, i + WINDOW)
      const offset = this.subtract(frame)
      if (offset != null) delay = MAX_DELAY - offset
    }
    return { samples, delay }
  }

  private subtract(frame: Float32Array) {
    const ref = this.history
    let power = 0
    for (const x of frame) power += x * x
    if (power < 1e-7) return

    // A reliable previous path avoids re-fitting the candidate's speech during double talk.
    const residual = this.project(frame, this.paths)
    if (this.paths.length && residual.power < .0001 * power) {
      frame.set(residual.samples)
      return this.paths[0].offset
    }
    const first = this.findPath(frame, power)
    if (first) {
      const candidate = [first]
      const single = this.project(frame, candidate)
      if (single.power > .0001 * power) {
        const second = this.findPath(single.samples, single.power)
        if (second && second.offset !== first.offset) {
          // Solve the two correlated projections together.
          let a = 0, b = 0, c = 0
          for (let j = 0; j < WINDOW; j++) {
            const x = ref[first.offset+j], y = ref[second.offset+j]
            a += x * x; b += x * y; c += y * y
          }
          const det = a*c - b*b
          if (det > .1 * a*c) {
            const g2 = second.gain * a*c / det
            const g1 = first.gain - g2*b/a
            if (Math.abs(g1) <= 2 && Math.abs(g2) <= 2) {
              first.gain = g1
              candidate.push({ offset: second.offset, gain: g2 })
            }
          }
        }
      }
      const fit = candidate.length === 1 ? single : this.project(frame, candidate)
      if (fit.power < .65 * power && fit.power < .95 * residual.power) {
        if (fit.power < .025 * power) this.paths = candidate
        frame.set(fit.samples)
        return first.offset
      }
    }
    if (this.paths.length && residual.power < .98 * power) {
      frame.set(residual.samples)
      return this.paths[0].offset
    }
  }

  private project(frame: Float32Array, paths: Path[]) {
    const samples = frame.slice()
    for (const path of paths) {
      for (let i = 0; i < samples.length; i++) samples[i] -= path.gain * this.history[path.offset+i]
    }
    let power = 0
    for (const x of samples) power += x*x
    return { samples, power }
  }

  private findPath(frame: Float32Array, power: number): Path | undefined {
    const ref = this.history
    let best = 0, offset = 0
    for (let k = 0; k <= MAX_DELAY; k++) {
      let xx = 0, xy = 0
      for (let j = 0; j < WINDOW; j += 8) {
        const x = ref[k + j]
        xx += x*x
        xy += x*frame[j]
      }
      if (xx < .00001) continue
      const score = xy*xy / xx
      if (score > best) { best = score; offset = k }
    }
    let xx = 0, xy = 0
    for (let j = 0; j < WINDOW; j++) {
      const x = ref[offset+j]
      xx += x*x
      xy += x*frame[j]
    }
    if (xx < .0001 || xy*xy < .55 ** 2 * power * xx || Math.abs(xy) > 2*xx) return
    return { offset, gain: xy / xx }
  }
}
