<script setup lang="ts">
/** 改标题和删除一场的两个弹窗，复盘页的菜单和投递列表共用。关掉后焦点回到打开它的按钮。 */
import { computed, ref } from 'vue';
import { api, HttpError, type SessionRemoval } from '../api';
import { createBackdropDismiss } from '../backdropDismiss';
import { reviewError } from './reviewError';

export type Chosen = { mid: string; sid: string; label: string; title: string };
const emit = defineEmits<{ renamed: [item: Chosen]; removed: [item: Chosen] }>();
const LIMIT = 40;
const chosen = ref<Chosen>(),
  title = ref(''),
  cost = ref<SessionRemoval>(),
  failure = ref(''),
  busy = ref(false);
const naming = ref<HTMLDialogElement>(),
  removing = ref<HTMLDialogElement>();
const besideName = createBackdropDismiss(() => naming.value?.close(), () => !busy.value),
  besideRemoval = createBackdropDismiss(() => removing.value?.close(), () => !busy.value);

function pick(item: Chosen) {
  chosen.value = item;
  title.value = item.title;
  cost.value = undefined;
  failure.value = '';
}
defineExpose({
  rename(item: Chosen) {
    pick(item);
    naming.value?.showModal();
  },
  remove(item: Chosen) {
    pick(item);
    removing.value?.showModal();
    void look();
  },
});
/** 先问清楚会带走什么。没问到之前不让删。 */
async function look() {
  const item = chosen.value!;
  failure.value = '';
  try {
    const seen = await api.sessionRemoval(item.mid, item.sid);
    if (chosen.value === item) cost.value = seen;
  } catch (e) {
    if (chosen.value === item) failure.value = reviewError(e);
  }
}
const lost = computed(() => {
  const c = cost.value;
  return !c ? [] : [
    c.answers ? c.answers + '问回答和讲评' : '这一场的安排和对话记录',
    c.retries && c.retries + '次重新回答',
    c.submissions && c.submissions + '次代码提交',
    c.saved && '从这场存下的' + c.saved + '条经历或练习目标',
    c.retells && c.retells + '次“你走之后”的试听',
    c.gaps && '只在这场试听里发现的' + c.gaps + '条错位',
    c.corrections.length && '“' + c.corrections.join('”“') + '”在这场更正过的分工，档案里还没改',
  ].filter(Boolean);
});
const kept = computed(() => [cost.value?.others && '同一投递的另外' + cost.value.others + '场', '档案和原文件', '别处找到的错位'].filter(Boolean).join('、'));
const beyond = computed(() => {
  const c = cost.value;
  return !c ? [] : [
    '已经导出的文件，和面试时发给模型的内容',
    c.followed && '后来接着它练的' + c.followed + '场里，引用过的题目和没答清的那一点',
    c.submissions && '做过哪几道题的记号，免得旧题被当成新题再测',
  ].filter(Boolean);
});
async function act(fn: (item: Chosen) => Promise<void>, what: string) {
  if (busy.value) return;
  busy.value = true;
  failure.value = '';
  try {
    await fn(chosen.value!);
  } catch (e) {
    failure.value = what + reviewError(e);
  } finally {
    busy.value = false;
  }
}
const rename = () => act(async (item) => {
  const saved = await api.renameSession(item.mid, item.sid, title.value);
  naming.value?.close();
  emit('renamed', { ...item, title: saved.title });
}, '标题没存上。');
const remove = () => act(async (item) => {
  if (cost.value?.unfinished) await end(item);
  try {
    await api.removeSession(item.mid, item.sid);
  } catch (e) {
    // 在别的页面已经删掉了，结果是一样的。
    if (!(e instanceof HttpError && e.status === 404)) throw e;
  }
  removing.value?.close();
  emit('removed', item);
}, '没删掉。');
async function end({ mid, sid }: Chosen) {
  const { interview_session: now } = await api.getStudioState(mid);
  if (now?.session_id === sid && now.status !== 'finished')
    await api.interviewSession(mid, { operation: 'finish', session_id: sid, expected_revision: now.revision });
}
</script>

<template>
  <dialog ref="naming" class="lz-modal" aria-labelledby="naming-title" v-on="besideName.listeners" @cancel="busy && $event.preventDefault()" @close="besideName.reset()">
    <form class="lz-card session-tool" @submit.prevent="rename">
      <h2 id="naming-title">给这一场起个标题</h2>
      <p class="which">{{ chosen?.label }}</p>
      <label>标题<input v-model="title" autofocus :maxlength="LIMIT" :readonly="busy" autocomplete="off" placeholder="例如：一面前测" aria-describedby="naming-note" /></label>
      <p id="naming-note" class="lz-note">最多{{ LIMIT }}个字，选场次和导出笔记时都用它。留空就恢复原来的叫法。</p>
      <p v-if="failure" class="lz-error" role="alert">{{ failure }}</p>
      <div class="lz-row">
        <button type="button" class="lz-secondary" :disabled="busy" @click="naming?.close()">取消</button>
        <button class="lz-primary" :disabled="busy">{{ busy ? '正在保存…' : '保存' }}</button>
      </div>
    </form>
  </dialog>
  <dialog ref="removing" class="lz-modal" aria-labelledby="removing-title" aria-describedby="removing-body" v-on="besideRemoval.listeners" @cancel="busy && $event.preventDefault()" @close="besideRemoval.reset()">
    <section class="lz-card session-tool">
      <h2 id="removing-title">{{ cost?.blocked ? '这一场现在还不能删' : '删除这一场？' }}</h2>
      <p class="which">{{ chosen?.label }}</p>
      <div id="removing-body" class="cost">
        <p v-if="cost?.blocked">{{ cost.blocked }}</p>
        <template v-else-if="cost">
          <p v-if="cost.unfinished">这一场还没结束，删除会先替你结束它。</p>
          <h3>会一起删掉，找不回来</h3>
          <ul class="lost"><li v-for="line in lost" :key="String(line)">{{ line }}</li></ul>
          <h3>留着不动</h3>
          <p>{{ kept }}。</p>
          <h3>删不掉</h3>
          <ul><li v-for="line in beyond" :key="String(line)">{{ line }}</li></ul>
        </template>
        <p v-else-if="!failure" role="status">正在看这一场留下了什么…</p>
      </div>
      <p v-if="failure" class="lz-error" role="alert">{{ failure }}</p>
      <div class="lz-row">
        <button class="lz-secondary" autofocus :disabled="busy" @click="removing?.close()">{{ cost?.blocked ? '知道了' : '留着' }}</button>
        <button v-if="!cost && failure" class="lz-secondary" @click="look">重试</button>
        <button v-if="!cost?.blocked" class="lz-danger" :disabled="busy || !cost" @click="remove">
          {{ busy ? '正在删除…' : cost?.unfinished ? '结束并删除' : '删除这一场' }}
        </button>
      </div>
    </section>
  </dialog>
</template>

<style scoped>
.session-tool { gap: 14px; }
.session-tool > :is(h2, p) { margin: 0; }
.session-tool h2 { font-size: 20px; }
.which { color: var(--sub); font-size: 14px; line-height: 1.6; overflow-wrap: anywhere; }
.session-tool > .lz-row { justify-content: flex-end; margin-top: 6px; }
.cost { display: grid; gap: 5px; font-size: 14px; line-height: 1.7; }
.cost > * { margin: 0; }
.cost h3 { margin-top: 9px; font-size: 14px; }
.cost > h3:first-child { margin-top: 0; }
.cost :is(p, ul) { color: var(--lz-ink-2); }
.cost ul { padding-left: 18px; list-style: disc; }
.cost li::marker { color: var(--lz-sub); }
.cost .lost li::marker { color: var(--lz-error); }
</style>
