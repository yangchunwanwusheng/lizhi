<script setup lang="ts">
/** 一条材料用还是不用。开着是默认样子，关了才显眼。
    等结果时不真的禁用，焦点才不会丢。 */
defineProps<{ on: boolean; label: string; disabled?: boolean; word?: string }>();
defineEmits<{ change: [on: boolean] }>();
</script>

<template>
  <button type="button" class="lz-toggle" role="switch" :aria-checked="on" :aria-label="label" :aria-disabled="disabled || undefined" @click="disabled || $emit('change', !on)">
    <span>{{ on ? word || '在用' : '停用' }}</span><i aria-hidden="true" />
  </button>
</template>

<style scoped>
.lz .lz-toggle { flex: none; display: inline-flex; align-items: center; gap: 8px; min-height: 32px; padding: 0 2px; color: var(--sub); font-size: 13px; white-space: nowrap; }
.lz-toggle i { position: relative; width: 34px; height: 20px; border-radius: 20px; background: var(--lz-placeholder); transition: background-color .16s; }
.lz-toggle i::after { content: ''; position: absolute; top: 3px; left: 3px; width: 14px; height: 14px; border-radius: 50%; background: #fff; transition: transform .16s; }
.lz-toggle[aria-checked='true'] i { background: var(--lz-success); }
.lz-toggle[aria-checked='true'] i::after { transform: translateX(14px); background: var(--lz-paper); }
@media (prefers-reduced-motion: reduce) { .lz-toggle i, .lz-toggle i::after { transition: none; } }
@media (forced-colors: active) { .lz-toggle i { border: 1px solid ButtonText; } .lz-toggle i::after { background: ButtonText; } }
</style>
