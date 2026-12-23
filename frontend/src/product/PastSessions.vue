<script setup lang="ts">
/** 投递下面的历次复盘。先列最近三场，其余点开再看。只有一场且已经结束时，上面的“复盘”就够了。 */
import { computed, ref } from 'vue';
import { ChevronRight, PencilLine, Trash2 } from 'lucide-vue-next';
import type { PastSession, Target } from './model';
import { SESSION_KINDS } from './sessionIndex';
import type { Chosen } from './SessionTools.vue';

const props = defineProps<{ target: Target }>();
defineEmits<{ open: [session: PastSession]; rename: [item: Chosen]; remove: [item: Chosen] }>();
const SHOWN = 3;
const all = ref(false);
function when(at: string) {
  const date = new Date(at), year = date.getFullYear() === new Date().getFullYear() ? undefined : 'numeric';
  return date.toLocaleString('zh-CN', { year, month: 'numeric', day: 'numeric', hour: '2-digit', minute: '2-digit' });
}
const rows = computed(() => (props.target.sessions || []).map((session, i, list) => {
  const no = '第' + (list.length - i) + '场', at = when(session.started_at), name = session.title || SESSION_KINDS[session.kind];
  const open = session.status !== 'finished';
  return {
    session, name, open, note: [no, at].join(' · '),
    item: { mid: props.target.mission, sid: session.id, title: session.title, label: [no, name, at].join(' · ') },
  };
}));
const shown = computed(() => all.value ? rows.value : rows.value.slice(0, SHOWN));
</script>

<template>
  <section v-if="rows.length > 1 || rows[0]?.open" class="past" :aria-label="target.title + '的历次复盘'">
    <ul>
      <li v-for="row in shown" :key="row.session.id">
        <button class="past-open" @click="$emit('open', row.session)">
          <b :title="row.name">{{ row.name }}</b><em v-if="row.open">还没结束</em><small>{{ row.note }}</small><ChevronRight aria-hidden="true" />
        </button>
        <button class="past-tool" :aria-label="'改标题：' + row.item.label" title="改标题" @click="$emit('rename', row.item)"><PencilLine /></button>
        <button class="past-tool drop" :aria-label="'删除这一场：' + row.item.label" title="删除这一场" @click="$emit('remove', row.item)"><Trash2 /></button>
      </li>
    </ul>
    <button v-if="rows.length > SHOWN" class="lz-link" :aria-expanded="all" @click="all = !all">{{ all ? '只看最近' + SHOWN + '场' : '再看更早的' + (rows.length - SHOWN) + '场' }}</button>
  </section>
</template>

<style scoped>
.past { grid-column: 2 / -1; min-width: 0; margin-top: -4px; padding: 4px; border-radius: var(--lz-control); background: var(--lz-tint); }
.past ul { margin: 0; padding: 0; list-style: none; }
.past li { display: flex; align-items: center; border-radius: 9px; }
.past li + li { margin-top: 1px; }
.past li:is(:hover, :focus-within) { background: var(--sky); }
.past-open { flex: 1; min-width: 0; min-height: 42px; display: flex; align-items: center; gap: 10px; padding: 8px 8px 8px 14px; border-radius: 9px; text-align: left; }
.past-open b { min-width: 0; overflow: hidden; font-size: 14px; font-weight: 550; text-overflow: ellipsis; white-space: nowrap; }
.past-open em { flex: none; color: var(--lz-accent); font-size: 13px; font-style: normal; }
.past-open small { flex: none; margin-left: auto; color: var(--sub); font-size: 13px; font-variant-numeric: tabular-nums; }
.past-open svg { flex: none; width: 16px; height: 16px; color: var(--sub); }
.past-tool { flex: none; width: 38px; height: 42px; display: grid; place-items: center; border-radius: 9px; color: var(--sub); }
.past-tool svg { width: 16px; height: 16px; }
.past-tool:hover { color: var(--ink); }
.past-tool.drop:hover { color: var(--lz-error); }
.past > .lz-link { min-height: 36px; margin-left: 14px; font-size: 13px; }
@media (max-width: 720px) {
  .past { grid-column: 1 / -1; order: 1; margin-top: 0; }
  .past-open { flex-wrap: wrap; row-gap: 0; padding-left: 10px; }
  .past-open b { flex: 1 1 60%; }
  .past-open small { order: 1; flex: 1 0 100%; margin: 0; }
  .past-open svg { display: none; }
  .past > .lz-link { margin-left: 10px; }
}
</style>
