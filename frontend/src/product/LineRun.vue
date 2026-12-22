<script setup lang="ts">
/** 按真实执行走过的行逐行点亮。减少动态效果时直接给出走过的行。没有执行记录时就是一份带行号的代码。 */
import { computed, onBeforeUnmount, ref, watch } from 'vue';
const props = defineProps<{ code: string; start: number; lines: number[]; label: string; mark?: number[]; tone: 'real' | 'mine' }>();
const at = ref(-1);
let timer = 0;
const rows = computed(() => props.code.split('\n'));
const active = computed(() => props.lines[at.value]);
const visits = computed(() => {
  const count: Record<number, number> = {};
  for (const n of props.lines.slice(0, at.value + 1)) count[n] = (count[n] || 0) + 1;
  return count;
});
function play() {
  clearInterval(timer);
  if (matchMedia('(prefers-reduced-motion: reduce)').matches) {
    at.value = props.lines.length - 1;
    return;
  }
  at.value = -1;
  const pace = Math.max(70, Math.min(320, 5200 / Math.max(1, props.lines.length)));
  timer = window.setInterval(() => {
    at.value++;
    if (at.value >= props.lines.length - 1) clearInterval(timer);
  }, pace);
}
watch(() => props.lines, play, { immediate: true });
onBeforeUnmount(() => clearInterval(timer));
defineExpose({ play });
</script>

<template>
  <figure class="line-run" :class="{ still: !lines.length }" :data-tone="tone">
    <figcaption>{{ label }}</figcaption>
    <ol :aria-label="lines.length ? label + '，共走过' + lines.length + '行' : label">
      <li v-for="(text, i) in rows" :key="i" :class="{ on: active === i + 1, seen: visits[i + 1], mark: mark?.includes(i + 1) }">
        <span class="line-no">{{ start + i }}</span><code>{{ text || ' ' }}</code>
        <span v-if="(visits[i + 1] || 0) > 1" class="line-times">{{ visits[i + 1] }}次</span>
      </li>
    </ol>
  </figure>
</template>
