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
  <nav class="lz-tabs find-tabs" aria-label="找错位">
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
.find-tabs { width: min(1130px, 92%); margin: 4px auto 0; }
</style>
