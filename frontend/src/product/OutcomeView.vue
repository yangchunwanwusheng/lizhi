<script setup lang="ts">
/** 一次执行会依次发生什么，最后怎样结束。连着调用时，先说前几次各是什么表现。 */
import RichText from './RichText.vue';
import type { Outcome } from './mind';
withDefaults(defineProps<{ value: Outcome; dim?: number }>(), { dim: 0 });
</script>

<template>
  <span class="outcome">
    <template v-if="value.before?.length">
      <span v-for="(text, i) in value.before" :key="i" class="outcome-past"><RichText :text="text" /></span>
      <span class="outcome-round">最后一次</span>
    </template>
    <span v-if="value.again" class="outcome-round">第一次</span>
    <span class="outcome-flow">
      <span v-for="(step, i) in value.steps" :key="i" class="outcome-step" :class="{ dim: i < dim }"><RichText :text="step" /></span>
      <strong class="outcome-end" :data-kind="value.kind"><RichText :text="value.head" /></strong>
    </span>
    <span v-for="text in value.changed" :key="text" class="outcome-note"><RichText :text="text" /></span>
    <template v-if="value.again">
      <span class="outcome-round">第二次</span>
      <span class="outcome-flow">
        <span v-for="(step, i) in value.again.steps" :key="i" class="outcome-step"><RichText :text="step" /></span>
        <strong class="outcome-end" :data-kind="value.again.kind"><RichText :text="value.again.head" /></strong>
      </span>
      <span v-for="text in value.again.changed" :key="text" class="outcome-note"><RichText :text="text" /></span>
    </template>
  </span>
</template>
