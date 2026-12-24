<script setup lang="ts">
/** 开始之前两句话：能怎么用面试官，这场会按哪些习惯来。读不到习惯就只说前一句。 */
import { computed, ref, watch } from 'vue';
import { MessagesSquare } from 'lucide-vue-next';
import { approaches, type Approach } from './approach';
import type { TryoutNotice } from '../api';
const props = defineProps<{ mission: string; tryout?: TryoutNotice | null }>();
defineEmits<{ manage: [] }>();
const items = ref<Approach[]>([]);
let turn = 0;
watch(() => props.mission, async (mission) => {
  const mine = ++turn;
  items.value = [];
  if (!mission) return;
  const rows = await approaches.list(mission).catch(() => []);
  if (mine === turn) items.value = rows;
}, { immediate: true });
const on = computed(() => items.value.filter((item) => item.state === 'on'));
</script>

<template>
  <div class="how-goes">
    <p><MessagesSquare aria-hidden="true" />答不上可以要提示，题没听懂可以反问，也能随时让面试官问简单点、难一点。</p>
    <template v-if="on.length">
      <b>这场会按你的习惯来</b>
      <ul><li v-for="item in on.slice(0, 3)" :key="item.id">{{ item.line }}</li></ul>
    </template>
    <p v-if="tryout?.notice" class="first-try">{{ tryout.notice }}</p>
    <template v-if="on.length">
      <button class="lz-link" @click="$emit('manage')">{{ on.length > 3 ? '看全部' + on.length + '条' : '看依据，或者关掉' }}</button>
    </template>
  </div>
</template>

<style scoped>
.how-goes { display: grid; gap: 6px; padding: 12px 14px; border-radius: var(--lz-control); background: var(--lz-sky); font-size: 14px; line-height: 1.65; }
.how-goes p { display: flex; gap: 8px; margin: 0; }
.how-goes svg { flex: none; width: 17px; height: 17px; margin-top: 3px; color: var(--lz-accent); }
.how-goes b { margin-top: 4px; font-weight: 600; }
.how-goes ul { margin: 0; padding-left: 1.2em; }
.lz .how-goes .lz-link { justify-self: start; font-size: 13px; }
</style>
