<script setup lang="ts">
/** 找错位里的子标签。每一项各有网址，条数跟着错位清单走。 */
import { computed } from 'vue';
import { ListChecks } from 'lucide-vue-next';
import { gapBook, tally } from './mind';
import { removing } from './undo';
import { ways } from './ways';
import type { FindPage } from './route';

defineProps<{ here: FindPage }>();
const emit = defineEmits<{ (e: 'visit', page: FindPage): void }>();
const tabs = computed(() => {
  const left = tally(gapBook.value.filter((gap) => !removing.has('gap:' + gap.id)));
  return [...ways.map((way) => ({ ...way, left: left[way.kind] })), { page: 'gaps' as const, name: '错位清单', icon: ListChecks, left: left.all }];
});
</script>

<template>
  <nav class="find-tabs" aria-label="找错位">
    <template v-for="tab in tabs" :key="tab.page">
      <button :aria-current="here === tab.page ? 'page' : undefined" :aria-describedby="tab.left ? 'left-' + tab.page : undefined" @click="emit('visit', tab.page)">
        <component :is="tab.icon" aria-hidden="true" /><span>{{ tab.name }}<i v-if="tab.left" aria-hidden="true">{{ tab.left }}</i></span>
      </button>
      <span :id="'left-' + tab.page" hidden>还有{{ tab.left }}条没解决</span>
    </template>
    <slot />
  </nav>
</template>

<style scoped>
.find-tabs {
  display: flex;
  align-items: stretch;
  width: min(1130px, 92%);
  margin: 4px auto 0;
  border-bottom: 1px solid var(--line);
}
.lz .find-tabs > button {
  position: relative;
  display: flex;
  align-items: center;
  gap: 8px;
  height: 46px;
  /* 右侧一直留着条数的位置，数字晚到也不会把后面的标签挤走。 */
  padding-right: 44px;
  color: var(--sub);
  font-size: 15px;
  white-space: nowrap;
}
.find-tabs > button:hover { color: var(--ink); }
.find-tabs > button svg { width: 17px; height: 17px; }
.find-tabs > button > span { position: relative; }
.find-tabs i {
  position: absolute;
  left: calc(100% + 6px);
  top: 50%;
  translate: 0 -50%;
  min-width: 20px;
  padding: 0 6px;
  border-radius: 10px;
  background: var(--lz-sky);
  color: var(--lz-accent);
  font: 600 12px/20px var(--lz-sans);
  font-variant-numeric: tabular-nums;
  text-align: center;
}
.find-tabs > button[aria-current] { color: var(--ink); font-weight: 600; }
.find-tabs > button[aria-current] svg { color: var(--lz-accent); }
.find-tabs > button[aria-current]::after {
  content: "";
  position: absolute;
  inset: auto 44px -1px 0;
  height: 2px;
  border-radius: 2px;
  background: var(--lz-accent);
}
.find-tabs > button:focus-visible { border-radius: 8px; }
@media (max-width: 640px) {
  .lz .find-tabs > button { flex: 1; justify-content: center; padding-right: 0; font-size: 14px; }
  .find-tabs > button svg { display: none; }
  .find-tabs > button[aria-current]::after { inset-inline: 12%; }
  .find-tabs i { left: calc(100% - 3px); top: -1px; min-width: 16px; padding: 0 4px; font-size: 11px; line-height: 16px; }
}
@media (forced-colors: active) {
  .find-tabs > button[aria-current]::after { background: Highlight; }
}
</style>
