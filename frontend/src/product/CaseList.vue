<script setup lang="ts">
/** 面试官手上的材料，一条条列出来。每条写明从哪来，能停用、更正、撤回。面试间的本子和“面试官知道什么”共用。 */
import { computed, inject, nextTick, onBeforeUnmount, ref, watch } from 'vue';
import { HttpError } from '../api';
import { errText } from './model';
import { can, caseChanges, casefile, materials, pastOf, sourceText, sourceUrl, STANDING, standing, type CaseGroup, type CaseItem, type Choice } from './casefile';
import Toggle from './Toggle.vue';

const props = defineProps<{ mission: string; session?: string; compact?: boolean; role?: string }>();
const changes = inject(caseChanges)!;
const groups = ref<CaseGroup[]>();
const problem = ref('');
const kind = ref('');
const open = ref(new Set<string>());
const editing = ref(''), text = ref(''), leaving = ref('');
const busy = ref('');
const wrong = ref<{ id: string; why: string }>();
const said = ref('');
const list = ref<HTMLElement>();
let turn = 0;
async function load(quiet = false) {
  const mine = ++turn;
  problem.value = '';
  try {
    const { groups: rows } = await casefile.read(props.mission, props.session);
    if (mine !== turn) return;
    const next = materials(rows);
    if (editing.value) {
      const edited = (items: CaseGroup[]) => items.flatMap(g => g.items).find(i => i.id === editing.value);
      const current = edited(next);
      if (!current || !can(current, 'correct') || current.text !== edited(groups.value || [])?.text) {
        editing.value = text.value = '';
      }
    }
    groups.value = next;
  } catch (e) {
    // 改完以后的刷新没成，手上这份还能看。
    if (mine === turn && !quiet) problem.value = e instanceof HttpError && e.status === 404 ? '这份投递的材料还看不到。' : '材料没读出来。' + errText(e);
  }
}
onBeforeUnmount(() => turn++);
watch(() => [props.mission, props.session], () => {
  groups.value = undefined;
  editing.value = leaving.value = text.value = said.value = '';
  void load();
}, { immediate: true });
watch(changes.revision, () => {
  leaving.value = said.value = '';
  void load();
});
defineExpose({ load });

const sorted = computed(() => groups.value?.map((g) => ({ ...g, ...pastOf(g.items, props.role) })) || []);
const total = computed(() => sorted.value.reduce((n, g) => n + g.count, 0));
const shown = computed(() => sorted.value.filter((g) => !kind.value || g.kind === kind.value));
const long = (item: CaseItem) => item.text.length > (props.compact ? 60 : 110) || item.text.trim().split('\n').length > 2;
function flip(id: string) {
  const next = new Set(open.value);
  if (!next.delete(id)) next.add(id);
  open.value = next;
}
const focus = (selector: string) => nextTick(() => list.value?.querySelector<HTMLElement>(selector)?.focus());
function edit(item: CaseItem) {
  leaving.value = '';
  editing.value = item.id;
  text.value = item.text;
  void focus('.case-edit textarea');
}
function ask(item: CaseItem) {
  editing.value = '';
  leaving.value = item.id;
  void focus('.case-leave button');
}
async function choose(item: CaseItem, action: Choice, value?: string) {
  if (busy.value) return;
  busy.value = item.id;
  wrong.value = undefined;
  said.value = '';
  try {
    const mission = props.mission;
    const next = await casefile.choose(mission, item.id, action, value);
    changes.announce(mission);
    Object.assign(item, next, next.id ? {} : { id: item.id });
    editing.value = leaving.value = '';
    // 停用一个项目、打开往期，会牵动别的条目。
    void load(true);
    said.value = { mute: '已停用', use: '已启用', correct: '已更正', forget: '已撤回' }[action] + '：' + item.title;
  } catch (e) {
    wrong.value = { id: item.id, why: errText(e) };
  } finally {
    busy.value = '';
  }
}
</script>

<template>
  <div ref="list" class="case-list" :class="{ compact }">
    <p v-if="problem" class="lz-error" role="alert">{{ problem }} <button class="lz-link" @click="load()">再读一次</button></p>
    <p v-else-if="!groups" class="lz-note" role="status">正在翻看材料…</p>
    <p v-else-if="!sorted.length" class="lz-note">还没有材料。补上简历、招聘信息或项目链接，面试官才问得到点上。</p>
    <template v-else>
      <div v-if="!compact && sorted.length > 1" class="case-kinds" role="group" aria-label="只看一种">
        <button :aria-pressed="!kind" @click="kind = ''">全部<small>{{ total }}</small></button>
        <button v-for="g in sorted" :key="g.kind" :aria-pressed="kind === g.kind" @click="kind = g.kind">{{ g.title }}<small>{{ g.count }}</small></button>
      </div>
      <section v-for="g in shown" :key="g.kind" :aria-label="g.title">
        <h3>{{ g.title }}</h3>
        <div v-if="g.master" class="case-master">
          <div class="case-head">
            <b>{{ g.open ? '把以前的面试带给面试官' : g.count ? '以前的面试聊了' + g.count + '段' : '以前的面试' }}</b>
            <Toggle v-if="can(g.master, g.open ? 'mute' : 'use')" :on="g.open" :disabled="!!busy" label="把以前的面试带给面试官" @change="choose(g.master, $event ? 'use' : 'mute')" />
          </div>
          <p class="case-note">{{ g.open ? '下一问起，会按相关程度带上你讲过的内容。不想带的单条停用，那一场的复盘不受影响。' : '打开后，面试官会按相关程度带上。也可以只打开下面的某几段。' }}</p>
          <p v-if="wrong?.id === g.master.id" class="case-wrong" role="alert">没改成。{{ wrong.why }}</p>
        </div>
        <component :is="part.title ? 'details' : 'div'" v-for="part in g.parts" :key="part.key" class="case-part" :open="part.key === 'alone' || undefined">
        <summary v-if="part.title">{{ part.title }}<small>{{ part.items.length }}{{ part.key === 'gaps' ? '处' : '段' }}</small></summary>
        <ul>
          <li v-for="item in part.items" :key="item.id" :class="standing(item.state)">
            <div class="case-head">
              <b>{{ item.title }}</b>
              <span v-if="STANDING[standing(item.state)] && standing(item.state) !== 'muted' && !(standing(item.state) === 'next' && can(item, 'mute'))" class="case-state">{{ STANDING[standing(item.state)] }}</span>
              <!-- 更正过的旧条目已经不用了，再摆一个“在用”的开关会自相矛盾。 -->
              <Toggle v-if="standing(item.state) !== 'corrected' && can(item, standing(item.state) === 'muted' ? 'use' : 'mute')" :on="standing(item.state) !== 'muted'" :word="standing(item.state) === 'next' ? STANDING.next : ''" :disabled="!!busy"
                :label="'让面试官用这条：' + item.title" @change="choose(item, $event ? 'use' : 'mute')" />
            </div>
            <form v-if="editing === item.id" class="case-edit" @submit.prevent="choose(item, 'correct', text.trim())" @keydown.esc.stop.prevent="editing = ''">
              <textarea v-model="text" rows="4" maxlength="1200" :aria-label="'更正：' + item.title" />
              <div class="lz-row"><button class="lz-secondary" :disabled="!text.trim() || text.trim() === item.text.trim() || !!busy">改成这样</button><button type="button" class="lz-link" @click="editing = ''">不改了</button></div>
            </form>
            <template v-else>
              <p v-if="item.text && item.text !== item.title" class="case-text" :class="{ clamp: long(item) && !open.has(item.id) }">{{ item.text }}</p>
              <p v-if="item.note" class="case-note">{{ item.note }}</p>
              <div v-if="leaving === item.id" class="case-leave" role="group" :aria-label="'撤回：' + item.title" @keydown.esc.stop.prevent="leaving = ''">
                <span>撤回后哪里都不再用它，复盘里也不再显示，找不回来。</span>
                <button class="lz-link" @click="leaving = ''">先留着</button><button class="lz-link drop" :disabled="!!busy" @click="choose(item, 'forget')">确定撤回</button>
              </div>
              <div v-else class="case-foot">
                <span v-if="sourceText(item)"><a v-if="sourceUrl(item)" :href="sourceUrl(item)" target="_blank" rel="noopener noreferrer">{{ sourceText(item) }}</a><template v-else>{{ sourceText(item) }}</template></span>
                <button v-if="long(item)" class="lz-link" :aria-expanded="open.has(item.id)" :aria-label="(open.has(item.id) ? '收起：' : '展开：') + item.title" @click="flip(item.id)">{{ open.has(item.id) ? '收起' : '展开' }}</button>
                <button v-if="can(item, 'correct')" class="lz-link" :aria-label="'更正：' + item.title" @click="edit(item)">更正</button>
                <button v-if="can(item, 'forget')" class="lz-link" :aria-label="'撤回：' + item.title" @click="ask(item)">撤回</button>
              </div>
            </template>
            <p v-if="wrong?.id === item.id" class="case-wrong" role="alert">没改成。{{ wrong.why }}</p>
          </li>
        </ul>
        </component>
      </section>
    </template>
    <p class="sr-only" role="status">{{ said }}</p>
  </div>
</template>

<style scoped>
.case-list { display: grid; gap: 22px; min-width: 0; }
.case-kinds { display: flex; flex-wrap: wrap; gap: 6px; }
.case-kinds button { display: inline-flex; align-items: center; gap: 6px; min-height: 34px; padding: 4px 13px; border-radius: 34px; border: 1px solid var(--lz-line); color: var(--sub); font-size: 14px; }
.case-kinds small { font-size: 12px; font-variant-numeric: tabular-nums; }
.case-kinds button:hover { background: var(--sky); }
.case-kinds [aria-pressed='true'] { border-color: var(--lz-choice-border); background: var(--sky); color: var(--blue); font-weight: 550; }
.lz .case-list h3 { margin: 0 0 4px; font-size: 14px; font-weight: 550; color: var(--sub); }
.case-list ul { margin: 0; padding: 0; list-style: none; }
.case-list li { padding: 13px 0; border-top: 1px solid var(--lz-line); min-width: 0; overflow-wrap: anywhere; }
.case-master { padding: 11px 0; border-top: 1px solid var(--lz-line); }
.case-part summary { display: list-item; padding: 10px 0; border-top: 1px solid var(--lz-line); cursor: pointer; font-size: 14px; overflow-wrap: anywhere; }
.case-part summary small { margin-left: 8px; color: var(--sub); font-size: 13px; }
.case-part[open] > summary { font-weight: 550; }
.case-head { display: flex; align-items: center; gap: 10px; min-height: 32px; }
.case-head b { flex: 1; min-width: 0; color: var(--ink); font-size: 15px; font-weight: 600; line-height: 1.5; }
.case-state { flex: none; padding: 1px 8px; border-radius: 8px; background: var(--lz-tint); border: 1px solid var(--lz-line); color: var(--sub); font-size: 12px; }
.case-text { margin: 2px 0 0; color: var(--lz-ink-2); font-size: 14px; line-height: 1.65; white-space: pre-wrap; }
.case-note { margin: 2px 0 0; color: var(--sub); font-size: 13px; line-height: 1.6; }
.clamp { display: -webkit-box; -webkit-box-orient: vertical; -webkit-line-clamp: 2; overflow: hidden; }
.muted :is(b, .case-text), .withdrawn :is(b, .case-text), .outside :is(b, .case-text) { color: var(--sub); }
.withdrawn b { text-decoration: line-through; }
.case-foot, .case-leave { display: flex; flex-wrap: wrap; align-items: center; gap: 0 14px; margin-top: 4px; color: var(--sub); font-size: 13px; }
.case-foot > span { min-width: 0; }
.case-foot a { color: inherit; text-decoration: underline; text-underline-offset: 3px; }
.lz .case-list .lz-link { min-height: 28px; font-size: 13px; }
.lz .case-foot .lz-link { color: var(--sub); }
.lz .case-foot .lz-link:hover { color: var(--blue); }
.case-leave { padding: 8px 12px; border-radius: 10px; background: var(--lz-error-bg); color: var(--lz-error); }
.lz .case-leave .drop { color: var(--lz-error); }
.case-edit { display: grid; gap: 8px; margin-top: 6px; }
.lz .case-edit textarea { width: 100%; padding: 10px 12px; border: 1px solid var(--lz-line); border-radius: var(--lz-control); background: var(--lz-field); color: var(--ink); font-size: 14px; line-height: 1.6; }
.case-wrong { margin: 6px 0 0; color: var(--lz-error); font-size: 13px; }
.compact { gap: 16px; }
.compact .case-head b { font-size: 14px; }
.compact li { padding: 9px 0; }
@media (max-width: 640px) { .case-kinds { flex-wrap: nowrap; overflow-x: auto; margin-inline: -4px; padding: 0 4px 4px; } .case-kinds button { flex: none; } }
</style>
