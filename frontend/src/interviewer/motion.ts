/** All signals describe the interviewer. No camera frames, transcripts or facial classifications. */
export type HostState = 'listening' | 'considering' | 'speaking' | 'yielding'
export interface HostInput {
  state: HostState
  opening?: number
  visemes?: Readonly<Record<string, number>>
  reducedMotion: boolean
  /** Monotonic turn cue. Contains no text, attributions, audio samples or assessment. */
  listeningCue?: number
}

const clamp = (value: number) => Math.max(0, Math.min(1, value))
const approach = (value: number, target: number, dt: number, rate: number) =>
  value + (target - value) * (1 - Math.exp(-rate * dt))
const pulse = (x: number) => x >= 0 && x <= 1 ? Math.sin(Math.PI * x) ** 2 : 0

/** A single clock coordinates eye saccades, head follow-through, speech and listening. */
export class HostMotion {
  readonly weights: Record<string, number> = {}
  yaw = 0
  pitch = 0
  roll = 0
  gazeX = 0
  gazeY = 0
  breath = 0
  private phase = 0
  private prior: HostState = 'listening'
  private blinkAt = 2.7
  private blinkIndex = 0
  private gazeAt = 1.8
  private glance = 0
  private activity = 0
  private accentAt = -1
  private accent = 0
  private cue?: number
  private nodAt = -10

  update(t: number, dt: number, input: HostInput) {
    const {state, reducedMotion} = input
    if (state !== this.prior) {
      this.prior = state
      this.phase = t
      this.glance = 0
      this.gazeAt = t + 1.9
    }
    const age = t - this.phase
    const speaking = state === 'speaking'
    const thinking = state === 'considering'
    const yielding = state === 'yielding'
    const quiet = reducedMotion ? 0 : 1
    if (this.cue !== input.listeningCue) {
      if (this.cue != null && state === 'listening' && !reducedMotion && t - this.nodAt > 2.6) {
        this.nodAt = t + .10
      }
      this.cue = input.listeningCue
    }
    if (state !== 'listening' || reducedMotion) this.nodAt = -10
    const ack = pulse((t - this.nodAt) / .51)
    const settle = pulse((t - this.nodAt - .41) / .36)
    const amplitude = speaking ? clamp((input.opening ?? 1.6) / 3) : 0
    if (speaking && amplitude-this.activity>.36 && t-this.accentAt>.77) this.accentAt=t
    this.activity = approach(this.activity, amplitude, dt, 14)
    this.accent=approach(this.accent, speaking ? pulse((t-this.accentAt)/.38) : 0,dt,17)
    this.breath = Math.sin(t * 1.43) * quiet
    // Short, infrequent off-axis glances. The head follows the eyes rather than moving in lockstep.
    if (t > this.gazeAt) {
      this.glance = Math.sin(t * 2.7) < 0 ? -1 : 1
      this.gazeAt = t + 2.3 + 2.5 * Math.abs(Math.sin(t * 1.83))
    }
    const glance = this.glance * pulse((this.gazeAt - t) / .6)
    const eyeX = (thinking ? -.115 : .079 * glance * (1-ack)) * quiet
    const eyeY = (thinking ? .135 : .026 * Math.abs(glance) * (1-ack)) * quiet
    const nod = yielding ? .095 * pulse(age / .52) : thinking ? .048 : .026 * pulse(age / .61) + .087*ack - .021*settle
    this.yaw = approach(this.yaw,(eyeX * .52 + .025 * Math.sin(t * .85)) * quiet,dt,3.6)
    this.pitch = approach(this.pitch,(nod + this.activity * .018 + this.breath * .008 + this.accent*.034) * quiet,dt,8)
    this.roll = approach(this.roll,(thinking ? -.04 : .018 * Math.sin(.72*t) + (speaking ? 0 : .018)) * quiet,dt,3.4)
    this.gazeX = approach(this.gazeX,eyeX - this.yaw * .76,dt,28)
    this.gazeY = approach(this.gazeY,eyeY - this.pitch * .66,dt,28)
    if (t > this.blinkAt + .22) {
      this.blinkIndex++
      this.blinkAt = t + 2.2 + 2.95 * Math.abs(Math.sin(this.blinkIndex*2.55))
    }
    const blink = pulse((t - this.blinkAt) / .195)
    const expression = .24 + (thinking ? .24 : 0) + .14 * pulse(age / .9) + this.accent * .31 * quiet + ack*.16
    const smile = (thinking ? .075 : speaking ? .125 : .24) + .075*pulse(age/.9) + .085*ack
    const w = this.weights
    for (const side of ['Left','Right']) {
      w['eyeBlink'+side] = blink
      w['eyeSquint'+side] = approach(w['eyeSquint'+side] || 0,thinking ? .13 : .05,dt,5)
      w['mouthSmile'+side] = approach(w['mouthSmile'+side] || 0,smile,dt,6)
      w['cheekSquint'+side] = w['mouthSmile'+side] * .45
      w['browOuterUp'+side] = expression * (side === 'Left' ? .38 : .31)
    }
    w.browInnerUp = approach(w.browInnerUp || 0,expression * .48,dt,5)
    let voiced = 0
    for (const label of ['aa','O','E','I','U','CH','RR','PP','FF','kk','nn','DD','TH','SS']) {
      const key = 'viseme_' + label
      const weight = speaking ? clamp(input.visemes?.[key] ?? 0) * .86 : 0
      w[key] = weight
      voiced += weight
    }
    // A browser voice may not expose its audio signal. In that mode animate speaking only.
    const fallback = input.opening == null ? .25 * (.4 + .6 * Math.abs(Math.sin(11.8*t))) : .29 * amplitude
    w.jawOpen = speaking ? fallback * (1 - clamp(voiced * 1.45)) : 0
  }
}
