/** Audio-driven visemes are computed strictly on the synthesized speech source, never on microphone input. */
import type { HeadAudio } from './headaudio.mjs'

export class SpeechMotion {
  private node?: HeadAudio
  private loading?: AbortController
  private last = 0
  private weights:Record<string,number> = Object.create(null)

  async attach(source:AudioBufferSourceNode, signal:AbortSignal) {
    this.stop()
    const request=this.loading=new AbortController()
    const cancelled=()=> signal.aborted || request.signal.aborted
    const context=source.context
    const [lib] = await Promise.all([
      import('./headaudio.mjs'),
      context.audioWorklet.addModule('/interviewer/headworklet.js'),
    ])
    if (cancelled()) return
    const node=this.node=new lib.HeadAudio(context, {
      visemeMinMs:68,visemeRampMs:72,parameterData:{vadGateActiveDb:-38,vadGateInactiveDb:-55},
    })
    await node.loadModel('/interviewer/visemes.bin')
    if(cancelled() || this.node!==node) return
    node.onvalue=(key,value)=>{
      if(this.node===node) this.weights[key]=value
    }
    this.last=performance.now()
    source.connect(node)
  }

  sample() {
    if(!this.node) return
    const now=performance.now()
    this.node.update(Math.min(80, now-this.last))
    this.last=now
    return this.weights
  }

  stop() {
    this.loading?.abort()
    this.loading=undefined
    if (this.node) {
      this.node.stop()
      this.node.port.onmessage=null
      this.node.port.close()
      this.node.disconnect()
      this.node=undefined
    }
    this.weights=Object.create(null)
  }
}
