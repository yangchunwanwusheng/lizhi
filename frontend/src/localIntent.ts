import { env, InferenceSession, Tensor } from 'onnxruntime-web/wasm'
import wasmUrl from 'onnxruntime-web/ort-wasm-simd-threaded.wasm?url'
import { IntentGate, floorProbability } from './intentGate'

const modelUrl = '/voice/pipecat-backchannel-fp32.onnx'
const FRAME = 640

// A fresh state is required for every utterance, including replay of the same question.
export async function openLocalIntent(signal: AbortSignal) {
  env.wasm.numThreads = 1
  env.wasm.wasmPaths = { wasm: new URL(wasmUrl, window.location.href).href }
  const response = await fetch(modelUrl, { signal })
  if (!response.ok || response.headers.get('content-type')?.includes('text/html')) {
    throw new Error('未部署快速让话模型。可先关闭此选项，或由部署者运行frontend/scripts/prepare_intent.py。')
  }
  const data = await response.arrayBuffer()
  signal.throwIfAborted()
  const model = await InferenceSession.create(data, { executionProviders: ['wasm'] })
  if (signal.aborted) { await model.release(); signal.throwIfAborted() }
  const cache = model.inputMetadata.slice(2)
  let state: Record<string, Tensor> = {}
  let gate = new IntentGate()
  let tail = new Float32Array(0)
  let elapsed = 0
  let active: number | undefined
  let chain = Promise.resolve()
  let closed = false

  function reset(playback: number, elapsedMs: number) {
    active = playback
    elapsed = elapsedMs
    gate = new IntentGate()
    tail = new Float32Array(0)
    for (const meta of cache) {
      if (!meta.isTensor) throw new Error('声学模型缓存类型错误')
      const shape = meta.shape.map(Number)
      state[meta.name] = new Tensor('float32', new Float32Array(shape.reduce((a,b) => a*b, 1)), shape)
    }
  }

  async function step(chunk: Float32Array) {
    elapsed += 40
    const bot = new Float32Array(16)
    for (const i of [0,1]) {
      const time = Math.min(1, (elapsed - 20 + i*20) / 5000)
      bot[8*i] = 1
      bot[8*i+1] = bot[8*i+2] = time
    }
    const out = await model.run({
      chunk: new Tensor('float32', chunk, [1, FRAME]),
      bot_state: new Tensor('float32', bot, [1, 2, 8]), ...state,
    })
    for (const meta of cache) state[meta.name] = out[meta.name + '_out']
    return floorProbability(out.intent.data as Float32Array)
  }

  // Run serially so the recurrent state never skips or reorders capture blocks.
  function feed(samples: Float32Array, playback: number, current: () => number | undefined,
                result: (score: number, yieldFloor: boolean) => void, failed: (message: string) => void,
                elapsedAtStart = 0) {
    const block = samples.slice()
    chain = chain.then(async () => {
      if (closed || playback !== current()) return
      if (active !== playback) reset(playback, elapsedAtStart)
      const audio = new Float32Array(tail.length + block.length)
      audio.set(tail)
      audio.set(block, tail.length)
      let i = 0
      for (; i + FRAME <= audio.length; i += FRAME) {
        const score = await step(audio.subarray(i, i+FRAME))
        if (closed || playback !== current()) return
        result(score, gate.push(score))
        if (playback !== current()) return
      }
      tail = audio.slice(i)
    }).catch(() => {
      if (!closed && playback === current()) failed('本地声学模型运行失败，请关闭快速让话后重试。')
    })
    return chain
  }

  return {
    feed,
    close() {
      if (closed) return
      closed = true
      void chain.then(() => model.release())
    },
  }
}
