<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue';

const props = defineProps<{
  active: boolean;
  speaking: boolean;
  paused: boolean;
  micLevel: number;
  bands: () => Uint8Array | undefined;
}>();
const wave = ref<HTMLElement>();
const reduced = matchMedia('(prefers-reduced-motion: reduce)');
const points = new Float32Array(31);
const scale = (index: number) => Math.sin(((index + 1) * Math.PI) / 32);
let frame = 0,
  last = 0;
function idle() {
  cancelAnimationFrame(frame);
  points.fill(0);
  wave.value?.querySelectorAll('i').forEach((bar, i) => {
    bar.style.height = (props.paused ? 5 : 10 + Math.abs(Math.sin((i + 1) * 0.62)) * 44 * scale(i)) + 'px';
  });
}
function measure(now: number) {
  if (!wave.value || !props.active || props.paused || reduced.matches) return;
  frame = requestAnimationFrame(measure);
  if (now - last < 48) return;
  last = now;
  const samples = props.speaking ? props.bands() : undefined;
  if (!props.speaking) {
    points.copyWithin(0, 1);
    points[points.length - 1] = Math.min(1, props.micLevel * 1.7);
  }
  const bars = wave.value.children;
  for (let i = 0; i < points.length; i++) {
    // 对话时显示正在播放的频谱，回答时显示最近一段输入的真实能量。
    const value = props.speaking ? (samples?.[1 + Math.floor(i ** 1.26)] || 0) / 255 : points[i];
    const height = 5 + Math.min(1, value * 1.15) * (16 + 52 * scale(i));
    (bars[i] as HTMLElement).style.height = height + 'px';
  }
}
function resume() {
  idle();
  if (props.active && !props.paused && !reduced.matches) frame = requestAnimationFrame(measure);
}
watch(() => [props.active, props.paused, props.speaking], resume);
onMounted(() => {
  resume();
  reduced.addEventListener('change', resume);
});
onBeforeUnmount(() => {
  cancelAnimationFrame(frame);
  reduced.removeEventListener('change', resume);
});
</script>
<template>
  <div
    ref="wave"
    aria-hidden="true"
    class="lz-waves"
    :class="{ listening: active && !speaking && !paused, muted: paused }"
  >
    <i v-for="n in 31" :key="n" />
  </div>
</template>
<style scoped>
.lz-waves {
  height: 88px;
  width: min(305px, 100%);
  display: flex;
  align-items: center;
  justify-content: center;
  gap: clamp(3px, 1vw, 5px);
}
.lz-waves i {
  width: 5px;
  border-radius: 5px;
  min-height: 5px;
  transition: height 0.08s ease-out;
  background: linear-gradient(165deg, #ff9aa8, #c92357 85%);
}
.lz-waves.listening i {
  background: linear-gradient(#63c1aa, #229681);
}
.lz-waves.muted i {
  background: #aaa3ae;
}
@media (prefers-reduced-motion: reduce) {
  .lz-waves i {
    transition: none;
  }
}
</style>
