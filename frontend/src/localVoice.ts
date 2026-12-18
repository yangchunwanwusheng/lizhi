import type { KaldiRecognizer, Model } from 'vosk-browser/dist/model'

import { UtteranceAudio } from './utteranceAudio'
import { playbackOpening, ReplyOnset, replyGrammar, shortReplyInWindow, uncertainWords } from './voiceFloor'
import { EchoReference } from './echoReference'

interface VoiceEvents {
  onAudio?(samples:Float32Array,rate:number):void
  onText(text: string, final: boolean, uncertain: string[], clip?: Blob, firstWord?: number): void
  onLevel?(rms: number, ms: number, crossing: number, blockStart: number): void
  onReference?(endFrame: number, reduced: boolean): void
  onOpening?(level: number): void
  onShortReply?(): void
  onSpeechSource?(source:AudioBufferSourceNode, signal:AbortSignal):Promise<void>
  intent?: {
    playback: () => number | undefined
    score: (value: number, yieldFloor: boolean) => void
  }
  onError(message: string): void
}

const modelUrl = '/voice/vosk-model-small-cn-0.22.tar.gz'

/** 语音面试期间复用模型，关闭或离开页面时释放。 */
export class LocalVoiceModel {
  private model?: Model
  private fail?: (message: string) => void
  release() {
    const model = this.model
    this.model = undefined
    this.fail = undefined
    if (model?.ready) model.terminate()
    else if (model) {
      // vosk-browser 0.0.8在初始化期间调用terminate会尝试销毁尚未创建的WASM模型。
      const worker: Worker = Reflect.get(model, 'worker')
      worker.terminate()
    }
  }
  async acquire(signal: AbortSignal, failed: (message: string) => void): Promise<Model> {
    signal.throwIfAborted()
    if (this.model?.ready) {
      this.fail = failed
      return this.model
    }
    const head = await fetch(modelUrl, { method: 'HEAD', signal })
    if (!head.ok || head.headers.get('content-type')?.includes('text/html')) {
      throw new Error('本部署尚未安装中文听写模型。部署者可运行 python frontend/scripts/prepare_voice.py 后重新构建前端。')
    }
    const { Model: BrowserModel } = await import('vosk-browser/dist/vosk.js')
    signal.throwIfAborted()
    const engine = new BrowserModel(modelUrl, -1)
    this.model = engine
    this.fail = failed
    await new Promise<void>((resolve,reject) => {
      const aborted = () => { if (this.model === engine) this.release(); reject(signal.reason) }
      signal.addEventListener('abort', aborted, {once:true})
      engine.on('load', m => {
        signal.removeEventListener('abort', aborted)
        if (m.event === 'load' && m.result) resolve()
        else reject(new Error('本地听写模型加载失败。'))
      })
      engine.on('error', () => {
        if (this.model !== engine) return
        signal.removeEventListener('abort', aborted)
        const message = '本地听写引擎发生错误，请重新开启。'
        const callback = this.fail
        this.release()
        reject(new Error(message))
        callback?.(message)
      })
    })
    return engine
  }
}

export async function openLocalVoice(events: VoiceEvents, signal: AbortSignal, model: LocalVoiceModel) {
  signal.throwIfAborted()
  if (!navigator.mediaDevices?.getUserMedia || !window.AudioWorkletNode) {
    throw new Error('本地语音需要在HTTPS或本机地址打开，并允许浏览器使用麦克风。')
  }
  const context = new AudioContext({ sampleRate: 16000 })
  let recognizer: KaldiRecognizer | undefined
  let confirmation: {boundary:number; onset:ReplyOnset; decoder?:KaldiRecognizer} | undefined
  let stream: MediaStream | undefined
  let capture: AudioWorkletNode | undefined
  let captureOrigin: number | undefined
  let playing: AudioBufferSourceNode | undefined
  let filter: EchoReference | undefined
  let detector: Awaited<ReturnType<typeof import('./localIntent').openLocalIntent>> | undefined
  function endConfirmation() {
    confirmation?.decoder?.remove()
    confirmation=undefined
  }
  function stopReference() {
    endConfirmation()
    if (!playing) return
    playing.onended = null
    playing.stop()
    playing.disconnect()
    playing = undefined
  }
  async function playReference(parts: ArrayBuffer[], confirmationChunks: number, signal: AbortSignal, onStart: (requested?: number) => void, onEnd: () => void) {
    if (context.sampleRate !== 16000) throw new Error('参考音频需要16kHz采集时钟。')
    const decoded = await Promise.all(parts.map(bytes => context.decodeAudioData(bytes)))
    signal.throwIfAborted()
    if (closed || !capture) return
    stopReference()
    const source = context.createBufferSource()
    if (decoded.length === 1) source.buffer = decoded[0]
    else {
      const joined = context.createBuffer(1, decoded.reduce((n, clip) => n + clip.length, 0), context.sampleRate)
      let offset = 0
      for (const clip of decoded) {
        joined.copyToChannel(clip.getChannelData(0), 0, offset)
        offset += clip.length
      }
      source.buffer = joined
    }
    await events.onSpeechSource?.(source, signal)
    signal.throwIfAborted()
    if (closed) return
    source.connect(context.destination)
    source.connect(capture, 0, 1)
    filter = new EchoReference()
    playing = source
    source.onended = () => {
      source.disconnect()
      if (source !== playing) return
      endConfirmation()
      playing = undefined
      onEnd()
    }
    const start = context.currentTime
    source.start(start)
    if (confirmationChunks > 0 && confirmationChunks < decoded.length) {
      const boundary = start + decoded.slice(0, confirmationChunks).reduce((n, clip) => n + clip.duration, 0)
      confirmation={boundary,onset:new ReplyOnset(boundary)}
    }
    onStart(confirmation?.boundary)
  }
  let closed = false
  function close() {
    if (closed) return
    closed = true
    detector?.close()
    stopReference()
    signal.removeEventListener('abort', close)
    stream?.getTracks().forEach(track => track.stop())
    capture?.disconnect()
    capture?.port.close()
    recognizer?.remove()
    void context.close()
  }
  function failed(message: string) {
    if (!closed) { close(); events.onError(message) }
  }
  signal.addEventListener('abort', close, { once: true })
  try {
    await context.resume()
    if (events.intent) {
      if (context.sampleRate !== 16000) throw new Error('快速让话需要16kHz采集时钟。')
      const { openLocalIntent } = await import('./localIntent')
      signal.throwIfAborted()
      detector = await openLocalIntent(signal)
      if (closed) { detector.close(); signal.throwIfAborted() }
    }
    const engine = await model.acquire(signal, failed)
    signal.throwIfAborted()
    await context.audioWorklet.addModule('/voice/capture.js')
    signal.throwIfAborted()
    const acquired = await navigator.mediaDevices.getUserMedia({
      audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
      video: false,
    })
    if (closed) {
      acquired.getTracks().forEach(track => track.stop())
      throw new DOMException('语音已关闭', 'AbortError')
    }
    stream = acquired
    recognizer = new engine.KaldiRecognizer(context.sampleRate)
    recognizer.setWords(true)
    const recent = context.sampleRate === 16000 ? new UtteranceAudio() : undefined
    function text(value: string, final: boolean, uncertain: string[] = [], clip?: Blob, firstWord?: number) {
      const cleaned = value.trim().replace(/([\p{Script=Han}])\s+(?=[\p{Script=Han}])/gu, '$1')
      if (!closed && cleaned) events.onText(cleaned, final, uncertain, clip, firstWord)
    }
    recognizer.on('result', m => {
      if (m.event !== 'result') return
      const words = m.result.result ?? []
      const clip = words.length ? recent?.slice(words[0].start - 0.12, words[words.length - 1].end + 0.12) : undefined
      const firstWord = words.length && captureOrigin != null ? captureOrigin + words[0].start : undefined
      text(m.result.text, true, uncertainWords(words), clip, firstWord)
    })
    recognizer.on('partialresult', m => { if (m.event === 'partialresult') text(m.result.partial, false) })
    recognizer.on('error', () => failed('本地听写中断，请重新开启。'))
    function observeConfirmation(samples:Float32Array, at:number) {
      const window=confirmation
      if (!window || at < window.boundary-1.1) return
      if (at > window.boundary+3.8) { endConfirmation(); return }
      if (!window.decoder) {
        const decoder = window.decoder = new engine.KaldiRecognizer(context.sampleRate, replyGrammar)
        decoder.setWords(true)
        decoder.on('partialresult', m=>{
          if (closed || !playing || window!==confirmation || m.event!=='partialresult') return
          if (window.onset.mayYield(m.result.partial)) events.onShortReply?.()
        })
        decoder.on('result', m=>{
          if (closed || !playing || window!==confirmation || m.event!=='result') return
          const word = m.result.result?.[0]
          if (word && shortReplyInWindow(m.result.text, at+word.start, word.conf, window.boundary)) {
            events.onShortReply?.()
          }
        })
        decoder.on('error',()=>{if (window===confirmation) endConfirmation()})
      }
      window.onset.observe(samples,at)
      window.decoder.acceptWaveformFloat(samples.slice(),context.sampleRate)
    }
    stream.getAudioTracks()[0].addEventListener('ended', () => failed('麦克风已断开。'), { once: true })
    capture = new AudioWorkletNode(context, 'proofpilot-voice-capture', { numberOfInputs: 2 })
    capture.port.onmessage = ({ data: pair }: MessageEvent<{ mic: Float32Array; render: Float32Array; endFrame: number }>) => {
      if (closed) return
      captureOrigin ??= (pair.endFrame - pair.mic.length) / context.sampleRate
      const cleaned = filter?.clean(pair.mic, pair.render)
      const data = cleaned?.samples ?? pair.mic
      const playback = events.intent?.playback()
      if (playback != null && events.intent) {
        void detector?.feed(data, playback, events.intent.playback, events.intent.score, failed)
      }
      if (filter && pair.render.some(x => x !== 0)) events.onReference?.(pair.endFrame, cleaned?.delay != null)
      if (playing) events.onOpening?.(playbackOpening(pair.render))
      if (events.onLevel && data.length) {
        let energy = 0
        let crossings = 0
        for (let i = 0; i < data.length; i++) {
          energy += data[i] * data[i]
          if (i && (data[i] < 0) !== (data[i - 1] < 0)) crossings++
        }
        events.onLevel(Math.sqrt(energy / data.length), 1000 * data.length / context.sampleRate,
          crossings / data.length, (pair.endFrame - data.length) / context.sampleRate)
      }
      events.onAudio?.(data,context.sampleRate)
      recent?.push(data)
      if (confirmation) observeConfirmation(data,(pair.endFrame-data.length)/context.sampleRate)
      recognizer?.acceptWaveformFloat(data, context.sampleRate)
    }
    context.createMediaStreamSource(stream).connect(capture)
    capture.connect(context.destination)
    return { close, playReference, stopReference, audioTime: () => context.currentTime }
  } catch (error) {
    close()
    throw error
  }
}
