<script setup lang="ts" generic="T extends string">
import { onBeforeUnmount, onMounted, ref, watch } from 'vue'

const props = defineProps<{ modelValue: T; options: Record<T, string>; tabs?: boolean; disabled?: boolean }>()
const emit = defineEmits<{ 'update:modelValue': [value: T] }>()
const track = ref<HTMLElement>()
const pill = ref<HTMLElement>()
let animation: Animation | undefined
let observer: ResizeObserver

function position(previous?: T) {
  const row = track.value
  const bubble = pill.value
  const toBtn = row?.querySelector<HTMLElement>('.active')
  if (!bubble || !toBtn) return
  const fromBtn = row?.querySelector<HTMLElement>(`[data-value="${previous}"]`)
  animation?.cancel()
  const toLeft = toBtn.offsetLeft
  const toWidth = toBtn.offsetWidth
  bubble.style.width = toWidth + 'px'
  bubble.style.transform = `translateX(${toLeft}px)`
  if (!fromBtn || matchMedia('(prefers-reduced-motion: reduce)').matches || !bubble.animate) return
  const borderRadius = getComputedStyle(bubble).borderRadius
  const fromLeft = fromBtn.offsetLeft
  const fromWidth = fromBtn.offsetWidth
  const minW = Math.min(fromWidth, toWidth)
  const neckW = Math.round(minW * 0.84)
  const centerNeckLeft = (fromLeft + fromWidth / 2 + toLeft + toWidth / 2) / 2 - neckW / 2
  const approachLeft = fromLeft + (centerNeckLeft - fromLeft) * 0.48
  const exitLeft = centerNeckLeft + (toLeft - centerNeckLeft) * 0.72

  animation = bubble.animate(
    [
      { width: fromWidth + 'px', borderRadius, transform: `translateX(${fromLeft}px) scale(1, 1)` },
      {
        width: Math.round(fromWidth * 1.06) + 'px',
        borderRadius: '16px',
        transform: `translateX(${approachLeft}px) scale(1.12, 0.74)`,
        offset: 0.28,
      },
      {
        width: neckW + 'px',
        borderRadius: '999px',
        transform: `translateX(${centerNeckLeft}px) scale(1.26, 0.52)`,
        offset: 0.52,
      },
      {
        width: Math.round(toWidth * 0.94) + 'px',
        borderRadius: '14px',
        transform: `translateX(${exitLeft}px) scale(0.92, 1.12)`,
        offset: 0.78,
      },
      { width: toWidth + 'px', borderRadius, transform: `translateX(${toLeft}px) scale(1, 1)` },
    ],
    {
      duration: 430,
      easing: 'cubic-bezier(0.25, 0.9, 0.3, 1)',
    }
  )
}

watch(
  () => props.modelValue,
  (_, previous) => position(previous),
  { flush: 'post' }
)
onMounted(() => {
  observer = new ResizeObserver(() => position())
  observer.observe(track.value!)
  position()
})
onBeforeUnmount(() => observer.disconnect())
</script>

<template>
  <div ref="track" :class="tabs ? 'tab-row' : 'seg'" role="group">
    <span ref="pill" :class="tabs ? 'tab-bubble' : 'seg-bubble'" />
    <button
      v-for="key in Object.keys(options) as T[]"
      :key="key"
      :disabled="disabled"
      :data-value="key"
      :aria-pressed="modelValue === key"
      :class="[tabs ? 'tab-btn' : 'seg-btn', { active: modelValue === key }]"
      @click="emit('update:modelValue', key)"
    >
      {{ options[key] }}
    </button>
  </div>
</template>
