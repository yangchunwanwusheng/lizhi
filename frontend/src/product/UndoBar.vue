<script setup lang="ts">
import { nextTick, ref, watch } from 'vue';
import { failure, pause, pending, resume, undo } from './undo';

const button = ref<HTMLButtonElement>();
// 删除按钮随条目一起消失了，焦点交给撤销。
watch(pending, async (item) => {
  if (!item) return;
  await nextTick();
  if (document.activeElement === document.body) button.value?.focus({ preventScroll: true });
});
</script>

<template>
  <div v-if="pending || failure" class="lz-undo" role="status" @pointerenter="pause" @pointerleave="resume" @focusin="pause" @focusout="resume">
    <template v-if="pending">
      <span>已删除{{ pending.label }}</span>
      <button ref="button" type="button" @click="undo">撤销</button>
    </template>
    <template v-else>
      <span>{{ failure }}</span>
      <button type="button" @click="failure = ''">知道了</button>
    </template>
  </div>
</template>
