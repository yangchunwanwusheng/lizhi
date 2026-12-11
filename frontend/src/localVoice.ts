import type { KaldiRecognizer, Model } from 'vosk-browser/dist/model'

import { UtteranceAudio } from './utteranceAudio'
import { uncertainWords } from './voiceFloor'

interface VoiceEvents {
  onText(text: string, final: boolean, uncertain: string[], clip?: Blob): void
  onLevel?(rms: number, ms: number, crossing: number): void
  onError(message: string): void
}

const modelUrl = '/voice/vosk-model-small-cn-0.22.tar.gz'

export async function openLocalVoice(events: VoiceEvents, signal: AbortSignal) {
  signal.throwIfAborted()
  if (!navigator.mediaDevices?.getUserMedia || !window.AudioWorkletNode) {
    throw new Error('本地语音需要在HTTPS或本机地址打开，并允许浏览器使用麦克风。')
  }
  const context = new AudioContext({ sampleRate: 16000 })
  let model: Model | undefined
  let recognizer: KaldiRecognizer | undefined
  let stream: MediaStream | undefined
  let capture: AudioWorkletNode | undefined
  let closed = false
  function close() {
    if (closed) return
    closed = true
    signal.removeEventListener('abort', close)
    stream?.getTracks().forEach(track => track.stop())
    capture?.disconnect()
    capture?.port.close()
    recognizer?.remove()
    if (model?.ready) model.terminate()
    else if (model) {
      // vosk-browser 0.0.8's terminate message deletes an uninitialized WASM
      // model during startup. Terminate its dedicated worker directly here.
      const worker: Worker = Reflect.get(model, 'worker')
      worker.terminate()
    }
    void context.close()
  }
  function failed(message: string) {
    if (!closed) { close(); events.onError(message) }
  }
  signal.addEventListener('abort', close, { once: true })
  try {
    await context.resume()
    const head = await fetch(modelUrl, { method: 'HEAD', signal })
    if (!head.ok || head.headers.get('content-type')?.includes('text/html')) {
      throw new Error('本部署尚未安装中文听写模型。部署者可运行 python frontend/scripts/prepare_voice.py 后重新构建前端。')
    }
    const { Model: BrowserModel } = await import('vosk-browser/dist/vosk.js')
    signal.throwIfAborted()
    const engine = new BrowserModel(modelUrl, -1)
    model = engine
    await new Promise<void>((resolve, reject) => {
      const aborted = () => reject(signal.reason)
      const done = (error?: Error) => {
        signal.removeEventListener('abort', aborted)
        if (error) reject(error)
        else resolve()
      }
      signal.addEventListener('abort', aborted, { once: true })
      engine.on('load', m => done(m.event === 'load' && m.result ? undefined : new Error('本地听写模型加载失败。')))
      engine.on('error', () => {
        const error = '本地听写引擎发生错误，请重新开启。'
        if (recognizer) failed(error)
        else done(new Error(error))
      })
    })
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
    function text(value: string, final: boolean, uncertain: string[] = [], clip?: Blob) {
      const cleaned = value.trim().replace(/([\p{Script=Han}])\s+(?=[\p{Script=Han}])/gu, '$1')
      if (!closed && cleaned) events.onText(cleaned, final, uncertain, clip)
    }
    recognizer.on('result', m => {
      if (m.event !== 'result') return
      const words = m.result.result ?? []
      const clip = words.length ? recent?.slice(words[0].start - 0.12, words[words.length - 1].end + 0.12) : undefined
      text(m.result.text, true, uncertainWords(words), clip)
    })
    recognizer.on('partialresult', m => { if (m.event === 'partialresult') text(m.result.partial, false) })
    recognizer.on('error', () => failed('本地听写中断，请重新开启。'))
    stream.getAudioTracks()[0].addEventListener('ended', () => failed('麦克风已断开。'), { once: true })
    capture = new AudioWorkletNode(context, 'proofpilot-voice-capture')
    capture.port.onmessage = ({ data }: MessageEvent<Float32Array>) => {
      if (closed) return
      if (events.onLevel && data.length) {
        let energy = 0
        let crossings = 0
        for (let i = 0; i < data.length; i++) {
          energy += data[i] * data[i]
          if (i && (data[i] < 0) !== (data[i - 1] < 0)) crossings++
        }
        events.onLevel(Math.sqrt(energy / data.length), 1000 * data.length / context.sampleRate, crossings / data.length)
      }
      recent?.push(data)
      recognizer?.acceptWaveformFloat(data, context.sampleRate)
    }
    context.createMediaStreamSource(stream).connect(capture)
    capture.connect(context.destination)
    return { close }
  } catch (error) {
    close()
    throw error
  }
}
