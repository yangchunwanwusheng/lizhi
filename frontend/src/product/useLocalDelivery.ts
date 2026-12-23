import type { InterviewTurn } from '../api'
import { computed, onBeforeUnmount, ref, watch, type Ref } from 'vue'
import { inspectCamera } from '../delivery/camera'
import { keepReport, latestReport } from '../delivery/journal'
import { DeliveryMeter, type DeliveryReport } from '../delivery/meter'
import { hintCopy, paceHint } from '../delivery/pace'

type AcceptedTurn = Pick<InterviewTurn,
  'session_id' | 'turn_id' | 'client_submission_id' | 'stage_id' | 'control' | 'next_action' | 'decision' | 'retracted'>

/** Reuse the already authorized capture. No transport, model call, additional device or recording. */
export function useLocalDelivery(
  session: string, video: Ref<HTMLVideoElement | undefined>, maySample: () => boolean,
) {
  const sound = ref(false)
  const picture = ref(false)
  const vision = ref<'off' | 'starting' | 'active' | 'failed'>('off')
  const hint = ref('')
  const seconds = ref(0)
  let meter = new DeliveryMeter()
  let suggested = false
  let previous: DeliveryReport | undefined
  let camera: ReturnType<typeof inspectCamera> | undefined
  let pending: { key: string; report: DeliveryReport } | undefined

  function reset() {
    meter = new DeliveryMeter()
    hint.value = ''
    suggested = false
    seconds.value = 0
    camera?.reset()
  }
  function active() {
    return sound.value && !document.hidden && maySample()
  }
  function audio(pcm: ArrayBuffer, rate: number) {
    if (!active()) return
    const block = new Int16Array(pcm)
    const values = Float32Array.from(block, v => v / 32768)
    meter.audio(values, rate)
    if (Math.trunc(meter.seconds) === seconds.value) return
    seconds.value = Math.trunc(meter.seconds)
    if (!suggested) {
      const key = paceHint(meter.pacing(previous))
      if (key) {
        hint.value = hintCopy[key]
        suggested = true
      }
    }
  }
  function transcript(text: string) {
    if (active()) meter.transcript(text)
  }
  function pause() {
    if (sound.value) meter.interrupt()
    camera?.reset()
  }

  // Collect the pending snapshot before the HTTP round trip. Persist only on a matching receipt.
  function freeze(key?: string, answer?: string) {
    if (!sound.value || !key || pending?.key === key) return
    const report = meter.snapshot(answer)
    pending = report ? { key, report } : undefined
  }
  /** 本人又接着说，这一答还没完，等说完再截取。 */
  function resume() {
    pending = undefined
  }
  function commit(turn?: AcceptedTurn) {
    if (!pending || !turn?.turn_id || turn.session_id !== session || turn.client_submission_id !== pending.key) return
    if (!turn.control && !turn.retracted && turn.next_action !== 'wait' && turn.stage_id !== 'questions' &&
        !['rephrase', 'withdraw', 'thinking', 'clarify_question', 'ask_employer'].includes(turn.decision?.intent || '')) {
      keepReport(session, turn.turn_id, pending.report)
      previous = pending.report
    }
    pending = undefined
    reset()
  }

  function stop() {
    pending = undefined
    previous = undefined
    picture.value = sound.value = false
    camera?.close()
    camera = undefined
    vision.value = 'off'
    reset()
  }

  watch(sound, enabled => {
    if (!enabled) stop()
    else {
      previous = latestReport(session)
      reset()
    }
  }, { flush: 'sync' })
  watch([picture, video], ([enabled, source], _, cleanup) => {
    if (!enabled || !source || !sound.value) {
      vision.value = 'off'
      return
    }
    const tracker = inspectCamera(
      source, frame => meter.picture(frame), state => { vision.value = state },
      () => active() && picture.value,
    )
    camera = tracker
    cleanup(() => {
      tracker.close()
      if (camera === tracker) camera = undefined
    })
  }, { flush: 'post' })
  function visibility() { if (document.hidden) pause() }
  document.addEventListener('visibilitychange', visibility)
  onBeforeUnmount(() => {
    document.removeEventListener('visibilitychange', visibility)
    stop()
  })
  const status = computed(() => {
    if (vision.value === 'failed') return '画面分析不可用，仍可使用声音辅助'
    if (vision.value === 'starting') return '正在加载本机画面分析'
    if (vision.value === 'active') return '声音与画面辅助已开启'
    return sound.value ? '本机声音辅助已开启' : '本机表达辅助'
  })
  return { sound, picture, status, hint, audio, transcript, freeze, commit, resume, pause, reset, stop }
}
