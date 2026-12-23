<script setup lang="ts">
/** 错位清单单独一页。该再验的在最上面，解决了的留在最后。 */
import { onMounted, ref } from 'vue';
import GapList from './GapList.vue';
import { gapBook, mind, type Gap, type Session } from './mind';
import { errText } from './model';
import './mind.css';

const props = defineProps<{ signed: boolean }>();
const emit = defineEmits<{ (e: 'find'): void; (e: 'start', value: Session): void; (e: 'retell' | 'claim', gap: Gap): void }>();
const ready = ref(!props.signed || gapBook.value.length > 0);
const issue = ref('');
async function refresh() {
  if (!props.signed) return;
  try {
    await mind.gaps();
    issue.value = '';
  } catch (e) {
    issue.value = errText(e);
  }
  ready.value = true;
}
onMounted(refresh);
</script>

<template>
  <main class="lz-board gaps-home">
    <header class="mind-intro">
      <h1>找到的错位，都在这里</h1>
      <p>过几天换一道题再验，连着过了才算解决。</p>
    </header>
    <p v-if="issue" class="lz-error" role="alert">{{ issue }}<button @click="refresh">再读一次</button></p>
    <GapList v-if="gapBook.length" :gaps="gapBook" title="" @start="emit('start', $event)" @retell="emit('retell', $event)" @claim="emit('claim', $event)" @changed="refresh" />
    <section v-else-if="ready && !issue" class="lz-card gaps-empty">
      <img src="/lychee-glass.webp" alt="" width="84" height="84" />
      <h2>还没有记下错位</h2>
      <p class="lz-note">猜错代码、说错一句、话没传到，由你确认后会记在这里，过几天再验一次。</p>
      <button class="lz-primary" @click="emit('find')">去找第一处</button>
    </section>
  </main>
</template>

<style scoped>
.gaps-empty { display: grid; justify-items: center; gap: 10px; padding: 56px 20px; text-align: center; }
.gaps-empty .lz-primary { margin-top: 10px; }
.lz-error button { margin-left: 12px; }
</style>
