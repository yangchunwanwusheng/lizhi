<script setup lang="ts">
import { onBeforeUnmount, onDeactivated, ref, watch } from 'vue';
import { Settings2, Mic, Square, Volume2 } from 'lucide-vue-next';
import { request } from '../api';

const props = defineProps<{ video: boolean; active: boolean }>();
const role = ref('技术一面');
const video = ref<HTMLVideoElement>();
const state = ref<'idle' | 'opening' | 'checking' | 'loading' | 'playing'>('idle');
const message = ref(''),
  heard = ref(false),
  level = ref(0);
let sequence = 0;
let timer = 0,
  frame = 0;
let stream: MediaStream | undefined, ctx: AudioContext | undefined, requestClip: AbortController | undefined;

function stop(note = '') {
  sequence++;
  requestClip?.abort();
  requestClip = undefined;
  clearTimeout(timer);
  cancelAnimationFrame(frame);
  stream?.getTracks().forEach((t) => t.stop());
  stream = undefined;
  if (video.value) video.value.srcObject = null;
  void ctx?.close();
  ctx = undefined;
  state.value = 'idle';
  level.value = 0;
  message.value = note;
}

async function check() {
  if (!props.active || state.value !== 'idle') return;
  stop();
  heard.value = false;
  state.value = 'opening';
  const seq = sequence;
  try {
    const context = (ctx = new AudioContext());
    await context.resume();
    if (sequence !== seq) return;
    const media = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true },
      video: props.video ? { width: { ideal: 640 }, height: { ideal: 360 } } : false,
    });
    if (sequence !== seq) {
      media.getTracks().forEach((t) => t.stop());
      return;
    }
    stream = media;
    for (const track of media.getTracks()) {
      track.onended = () => {
        if (seq !== sequence) return;
        const device = track.kind === 'video' ? '摄像头' : '麦克风';
        stop(device + '已断开，设备检查已停止。请重新连接后再试。');
      };
    }
    if (video.value) video.value.srcObject = media;
    const analyzer = context.createAnalyser();
    analyzer.fftSize = 1024;
    context.createMediaStreamSource(media).connect(analyzer);
    const samples = new Float32Array(analyzer.fftSize);
    state.value = 'checking';
    timer = window.setTimeout(
      () => stop(heard.value ? '检测到声音，检查已结束。' : '没检测到声音，请检查系统输入设备和音量。'),
      10000,
    );
    function measure() {
      if (seq !== sequence) return;
      analyzer.getFloatTimeDomainData(samples);
      let sum = 0;
      for (const x of samples) sum += x * x;
      const rms = Math.sqrt(sum / samples.length);
      level.value = Math.min(1, rms * 10);
      if (rms > 0.012) heard.value = true;
      frame = requestAnimationFrame(measure);
    }
    measure();
  } catch (error) {
    if (seq !== sequence) return;
    const device = props.video ? '摄像头或麦克风' : '麦克风';
    if (error instanceof DOMException && error.name === 'NotAllowedError')
      stop('没有获得' + device + '权限。请检查站点权限，或选择文字作答。');
    else if (error instanceof DOMException && error.name === 'NotFoundError')
      stop('找不到' + device + '。请检查设备连接，或选择文字作答。');
    else stop(device + '暂时无法使用。请检查其他应用是否正在占用设备，或选择文字作答。');
  }
}
async function preview() {
  if (!props.active || state.value !== 'idle') return;
  stop();
  state.value = 'loading';
  const seq = sequence;
  const controller = (requestClip = new AbortController());
  try {
    const context = (ctx = new AudioContext());
    await context.resume();
    if (seq !== sequence) return;
    const bytes = await request<ArrayBuffer>('/api/studio/live/preview?role=' + encodeURIComponent(role.value), {
      headers: { Accept: 'audio/mpeg' },
      signal: controller.signal,
    });
    if (seq !== sequence) return;
    const decoded = await context.decodeAudioData(bytes);
    if (seq !== sequence) return;
    const node = context.createBufferSource();
    node.buffer = decoded;
    node.connect(context.destination);
    node.onended = () => {
      if (seq === sequence) stop(role.value + '试听已结束。');
    };
    state.value = 'playing';
    node.start();
  } catch {
    if (seq === sequence) stop('暂时无法试听。请检查语音服务，或先使用文字练习。');
  }
}
watch([() => props.video, () => props.active], () => stop());
onDeactivated(() => stop());
onBeforeUnmount(() => stop());
</script>
<template>
  <details class="device-check" @toggle="!($event.target as HTMLDetailsElement).open && stop()">
    <summary><Settings2 />设备与声音</summary>
    <div class="lz-row speaker-row">
      <select aria-label="试听角色" v-model="role" :disabled="!active || state !== 'idle'">
        <option>技术一面</option>
        <option>技术二面</option>
        <option>综合面</option>
      </select>
      <button v-if="state === 'playing' || state === 'loading'" class="lz-link" @click="stop()">
        <Square />{{ state === 'playing' ? '停止试听' : '取消试听' }}
      </button>
      <button v-else class="lz-link" @click="preview" :disabled="!active || state !== 'idle'"><Volume2 />试听</button>
    </div>
    <p class="lz-note">试听由百炼播报固定问句。本机检查不上传声音或画面，10秒后自动停止。</p>
    <video v-if="props.video" v-show="state === 'checking'" ref="video" muted autoplay playsinline />
    <div class="lz-row">
      <button v-if="state === 'checking' || state === 'opening'" class="lz-link" @click="stop('设备检查已停止。')">
        <Square />结束检查
      </button>
      <button v-else class="lz-link" @click="check" :disabled="!active || state !== 'idle'"><Mic />本机检查</button>
      <meter v-if="state === 'checking'" aria-label="麦克风音量" :value="level" min="0" max="1" />
    </div>
    <p class="lz-note" role="status">
      {{
        state === 'checking'
          ? heard
            ? '检测到声音'
            : '请说一句话，观察音量'
          : state === 'opening'
            ? '请允许使用设备'
            : state === 'loading'
              ? '正在准备试听…'
              : state === 'playing'
                ? '正在播放' + role + '示例'
                : message
      }}
    </p>
  </details>
</template>
<style scoped>
.lz-card .device-check {
  margin: 0;
  border-radius: var(--lz-control);
  font-size: 14px;
}
.device-check[open] {
  padding: 12px;
  background: var(--lz-tint);
}
.device-check summary {
  display: flex;
  align-items: center;
  gap: 7px;
  color: var(--blue);
  font-weight: 550;
}
.device-check summary,
.device-check .lz-link {
  min-height: 36px;
}
.device-check summary::after {
  content: '＋';
  margin-left: auto;
}
.device-check[open] summary::after {
  content: '−';
}
.device-check .lz-row {
  margin-top: 10px;
}
.device-check .speaker-row {
  flex-wrap: nowrap;
}
.lz .device-check select {
  width: auto;
  min-width: 0;
  flex: 1;
  font-size: 14px;
  padding: 8px 10px;
}
.device-check meter {
  flex: 1;
  min-width: 0;
  height: 15px;
}
.device-check video {
  width: 100%;
  max-height: 23dvh;
  background: #18233e;
  object-fit: contain;
  max-width: 100%;
  border-radius: var(--lz-control);
  transform: scaleX(-1);
  margin-top: 8px;
}
.device-check p:not(:empty) {
  margin-top: 7px;
}
</style>
