<script setup lang="ts">
/** 面试官知道什么：手上的材料、怎么面你，都在这一页看、改、补。 */
import { ref } from 'vue';
import { ArrowLeft } from 'lucide-vue-next';
import type { Dossier } from './model';
import CaseIntake from './CaseIntake.vue';
import CaseList from './CaseList.vue';
import Habits from './Habits.vue';

defineProps<{ mission: string; profile: Dossier; title: string; session?: string; save: () => Promise<void> }>();
defineEmits<{ prepare: [] }>();
const list = ref<InstanceType<typeof CaseList>>();
</script>

<template>
  <main class="lz-board case-board">
    <button class="lz-link case-back" @click="$emit('prepare')"><ArrowLeft aria-hidden="true" />回到面试准备</button>
    <header>
      <h1>面试官知道什么</h1>
      <p>{{ title }}。面试官只会用到这里的内容。停用、更正和撤回，下一问就生效，复盘也照这里的来。新补的材料从下一场开始用。</p>
    </header>
    <div class="lz-cols">
      <section class="lz-card" aria-label="面试官手上的材料"><CaseList ref="list" :mission="mission" :session="session" :role="profile.role" /></section>
      <div class="lz-stack">
        <CaseIntake :key="mission" :mission="mission" :profile="profile" :save="save" @added="list?.load()" @files="$emit('prepare')" />
        <Habits :mission="mission" />
      </div>
    </div>
  </main>
</template>

<style scoped>
.case-board header { margin: 6px 0 22px; }
.lz .case-board h1 { margin: 0 0 6px; }
.case-board header p { margin: 0; color: var(--sub); max-width: 46em; }
.lz .case-back { display: inline-flex; align-items: center; gap: 6px; font-size: 14px; }
.case-back svg { width: 16px; height: 16px; }
@media (min-width: 981px) { .lz .case-board .lz-cols { grid-template-columns: minmax(0, 1fr) 400px; } }
@media (max-width: 980px) { .lz .case-board .lz-stack { order: -1; } }
</style>
