<script setup lang="ts">
/** 面试官的本子：这一问参考了什么、记下了哪几句原话、节奏和时间怎么变的。只记原话，不写评价。 */
import { computed, defineAsyncComponent, nextTick, onMounted, ref } from 'vue';
import { NotebookPen, X } from 'lucide-vue-next';
import type { InterviewSession, InterviewTurn } from '../api';
import { jottings, refsOf, replanLine } from './guide';

const CaseList = defineAsyncComponent(() => import('./CaseList.vue'));
const props = defineProps<{ mission: string; session: InterviewSession; turns: InterviewTurn[]; stageId: string }>();
defineEmits<{ close: [] }>();
const tab = ref<'book' | 'case'>('book');
const stages = computed(() => props.session.agenda!.plan.stages);
const refs = computed(() => refsOf(props.turns, props.stageId));
const rows = computed(() => jottings(props.turns, stages.value).reverse());
const plans = computed(() => (props.session.replans || []).map(replanLine).filter(Boolean).reverse());
const GEAR = { slow: '现在放慢了，问得更具体。', steady: '现在是平常的节奏。', deep: '现在问得更深一些。' };
const tempo = computed(() => props.session.tempo && GEAR[props.session.tempo.gear]);
const habits = computed(() => props.session.approaches || []);
const empty = computed(() => !refs.value.length && !rows.value.length && !plans.value.length && !habits.value.length && !props.session.tryout);
const closer = ref<HTMLButtonElement>();
onMounted(() => nextTick(() => closer.value?.focus({ preventScroll: true })));
</script>

<template>
  <aside class="room-book" aria-labelledby="book-title">
    <header>
      <h2 id="book-title"><NotebookPen aria-hidden="true" />面试官的本子</h2>
      <button ref="closer" class="book-close" aria-label="收起本子" title="收起本子" @click="$emit('close')"><X /></button>
    </header>
    <div class="lz-segment" role="group" aria-label="本子里看什么">
      <button :aria-pressed="tab === 'book'" @click="tab = 'book'">这一场</button>
      <button :aria-pressed="tab === 'case'" @click="tab = 'case'">面试官知道什么</button>
    </div>
    <div v-if="tab === 'book'" class="book-page">
      <p v-if="empty" class="lz-note">还没记东西。你答过的要点会用你的原话记在这里。</p>
      <section v-if="refs.length">
        <h3>这一问参考了</h3>
        <ul class="book-refs"><li v-for="item in refs" :key="item.id">{{ item.title }}</li></ul>
      </section>
      <section v-if="rows.length">
        <h3>记下的原话</h3>
        <ol>
          <li v-for="row in rows" :key="row.id">
            <small>{{ row.stage }}<em v-if="row.aided">提示后答出</em></small>
            <blockquote>{{ row.quote }}</blockquote>
            <details v-if="row.full !== row.quote"><summary>看完整回答</summary><p>{{ row.full }}</p></details>
          </li>
        </ol>
      </section>
      <section v-if="tempo || plans.length">
        <h3>节奏和时间</h3>
        <p v-if="tempo">{{ tempo }}</p>
        <p v-for="line in plans" :key="line">{{ line }}</p>
      </section>
      <section v-if="habits.length">
        <h3>这场按你的习惯来</h3>
        <p v-for="item in habits" :key="item.id">{{ item.line }}</p>
      </section>
      <section v-if="session.tryout">
        <h3>这场先试试</h3>
        <p>{{ session.tryout.line }}</p>
      </section>
    </div>
    <div v-else class="book-page">
      <p class="lz-note">停用、更正和撤回，下一问就生效，复盘也照这里的来。</p>
      <CaseList :mission="mission" :session="session.session_id" :role="session.agenda?.plan.profile.role" compact />
    </div>
  </aside>
</template>

<style scoped>
.room-book { position: fixed; inset: 0 0 0 auto; z-index: 8; width: min(380px, 100vw); display: flex; flex-direction: column; gap: 14px; padding: 18px 20px 0; border-left: 1px solid var(--lz-line); background: var(--lz-paper); color: var(--ink); }
.room-book header { display: flex; align-items: center; justify-content: space-between; height: auto; }
.room-book h2 { display: flex; align-items: center; gap: 8px; margin: 0; font-size: 17px; }
.room-book h2 svg { width: 18px; height: 18px; color: var(--lz-accent); }
.book-close { width: 38px; height: 38px; display: grid; place-items: center; border-radius: 10px; color: var(--sub); }
.book-close:hover { background: var(--lz-tint); color: var(--ink); }
.book-page { flex: 1; min-height: 0; overflow-y: auto; margin-right: -12px; padding: 2px 12px 24px 0; font-size: 14px; line-height: 1.65; overflow-wrap: anywhere; }
.book-page > .lz-note { margin: 0 0 16px; }
.book-page section + section { margin-top: 20px; padding-top: 18px; border-top: 1px solid var(--lz-line); }
.book-page h3 { margin: 0 0 8px; font-size: 14px; color: var(--sub); font-weight: 550; }
.book-page section > p { margin: 4px 0; }
.book-page :is(ul, ol) { margin: 0; padding: 0; list-style: none; }
.book-refs li { padding: 4px 0; }
.book-page ol li + li { margin-top: 14px; }
.book-page small { color: var(--sub); font-size: 13px; }
.book-page small em { margin-left: 8px; color: var(--lz-warning); font-style: normal; }
.book-page blockquote { margin: 2px 0 0; }
.book-page details { color: var(--sub); font-size: 13px; }
.book-page details p { margin: 4px 0 0; white-space: pre-wrap; }
.book-page summary { cursor: pointer; }
@media (max-width: 640px) { .room-book { padding: 12px 16px 0; } }
</style>
