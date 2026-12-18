// Types for the bundled MIT HeadAudio module. See /licenses/HeadAudio-MIT.txt.
export class HeadAudio extends AudioWorkletNode {
  constructor(context: BaseAudioContext, options: { visemeMinMs: number; visemeRampMs: number; parameterData: Record<string, number> })
  loadModel(url: string): Promise<void>
  update(milliseconds: number): void
  stop(): void
  onvalue: (name: string, value: number) => void
}
