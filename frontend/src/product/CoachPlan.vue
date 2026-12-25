<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue';
import { Bookmark, Check, ChevronRight, Pencil, Trash2, X } from 'lucide-vue-next';
import { api, type StudioReport, type InterviewContext } from '../api';
import { getCoach, saveCoach, updateCoach, forgetCoach, lenses, type CoachItem, type Lens } from './coach';
import { sessionIndex } from './sessionIndex';
import { groupInterviewTurns } from './reviewTurns';
import { errText, uid } from './model';

const props = defineProps<{ mission: string }>();
const chosen = defineModel<InterviewContext>();
const modal = ref<HTMLDialogElement>();
const editor = ref<HTMLFormElement>();
const tab = ref<'fresh' | 'practice' | 'continuation' | 'library'>('fresh');
const items = ref<CoachItem[]>([]);
const report = ref<StudioReport>();
const message = ref('');
const loading = ref(false);
const selected = ref('');
const session = ref('');
const turns = ref<string[]>([]);
const remove = ref('');
const edit = ref('');
const title = ref('');
const note = ref('');
const lens = ref<Lens>('ownership');
const key = ref('');
const goals = computed(() => items.value.filter((i) => i.kind === 'goal'));
const pref = computed(() => items.value.find((i) => i.kind === 'preference'));
const stories = computed(() => items.value.filter((i) => i.kind === 'story'));
const past = computed(() => sessionIndex(report.value).filter(s => s.eligible));
const answers = computed(
  () => groupInterviewTurns((report.value?.turns || []).filter((t) => t.session_id === session.value)).answered,
);
function correctedScope(sid: string, keys: string[]) {
  const projectIds = new Set((report.value?.turns || []).filter(t => t.session_id === sid && keys.includes(t.turn_id))
    .map(t => t.decision?.project_id));
  return report.value?.session_readings?.[sid]?.corrections
    ?.filter(item => projectIds.has(item.project_id)) || [];
}
const tabs = [
  ['fresh', '全新面试'],
  ['practice', '专项练习'],
  ['continuation', '下一面'],
  ['library', '我的积累'],
] as const;
const status = { active: '练习中', paused: '已暂停', retired: '已完成' };
const label = computed(() => {
  const c = chosen.value;
  if (c?.mode === 'practice') {
    const g = items.value.find((i) => i.id === c.goal_id);
    return g?.kind === 'goal' ? '专项 · ' + lenses[g.payload.lens] : '请重新选择';
  }
  if (c?.mode === 'continuation') return '下一面 · 带入' + c.turns.length + '条回答';
  return '全新面试';
});
const pick = computed(() => goals.value.find((i) => i.status === 'active' && i.id === selected.value));
const allowed = computed(
  () =>
    tab.value === 'fresh' ||
    (tab.value === 'practice' && pick.value) ||
    (tab.value === 'continuation' &&
      turns.value.length &&
      turns.value.every((id) => answers.value.some((t) => t.turn_id === id))),
);
let serial = 0;
watch(
  () => props.mission,
  () => {
    serial++;
    items.value = [];
    report.value = undefined;
    chosen.value = undefined;
    loading.value = false;
    modal.value?.close();
  },
);
async function act(run?: (mid: string) => Promise<void>) {
  if (loading.value) return;
  const id = ++serial,
    mid = props.mission;
  loading.value = true;
  message.value = '';
  try {
    let data: CoachItem[];
    if (run) {
      await run(mid);
      if (id !== serial) return;
      data = await getCoach(mid);
    } else {
      const [entries, snapshot] = await Promise.all([getCoach(mid), api.getStudioReport(mid)]);
      if (id !== serial) return;
      data = entries;
      report.value = snapshot;
      if (!session.value) session.value = past.value[0]?.sid || '';
    }
    if (id !== serial) return;
    items.value = data;
    if (!pick.value) selected.value = goals.value.find((i) => i.status === 'active')?.id || '';
    const c = chosen.value;
    if (
      c?.mode === 'practice' &&
      !data.some((i) => i.id === c.goal_id && i.version === c.version && i.status === 'active')
    )
      chosen.value = undefined;
  } catch (e) {
    if (id === serial) message.value = errText(e);
  } finally {
    if (id === serial) loading.value = false;
  }
}
function show() {
  if (loading.value) return;
  const c = chosen.value;
  tab.value = c?.mode === 'practice' || c?.mode === 'continuation' ? c.mode : 'fresh';
  selected.value = c?.mode === 'practice' ? c.goal_id : '';
  session.value = c?.mode === 'continuation' ? c.source_session : '';
  turns.value = c?.mode === 'continuation' ? [...c.turns] : [];
  edit.value = remove.value = '';
  report.value = undefined;
  if (!modal.value?.open) modal.value?.showModal();
  void act();
}
function apply() {
  if (!allowed.value || loading.value) return;
  if (tab.value === 'practice' && pick.value)
    chosen.value = { mode: 'practice', goal_id: pick.value.id, version: pick.value.version };
  else if (tab.value === 'continuation')
    chosen.value = { mode: 'continuation', source_session: session.value, turns: [...turns.value] };
  else chosen.value = undefined;
  modal.value?.close();
}
function editing(item?: CoachItem) {
  remove.value = '';
  edit.value = item?.id || 'new';
  key.value = uid();
  title.value = item?.kind === 'story' ? item.payload.title : '';
  note.value = item?.kind === 'goal' || item?.kind === 'story' ? item.payload.note || '' : '';
  lens.value = item?.kind === 'goal' ? item.payload.lens : 'ownership';
  void nextTick(() => editor.value?.querySelector<HTMLElement>('input, select')?.focus());
}
function storeEdit() {
  void act(async (mid) => {
    const item = items.value.find((i) => i.id === edit.value);
    if (edit.value === 'new') {
      const g = await saveCoach(
        mid,
        { kind: 'goal', payload: { lens: lens.value, note: note.value } },
        [],
        key.value,
      );
      selected.value = g.id;
    } else if (item?.kind === 'story')
      await updateCoach(mid, item, { payload: { title: title.value, note: note.value } });
    else if (item?.kind === 'goal') await updateCoach(mid, item, { payload: { lens: lens.value, note: note.value } });
    edit.value = '';
  });
}
function preference(order: 'retry_first' | 'example_first') {
  void act(async (mid) => {
    if (pref.value) await updateCoach(mid, pref.value, { payload: { order } });
    else await saveCoach(mid, { kind: 'preference', payload: { order } });
  });
}
function sources(item: CoachItem) {
  return (report.value?.turns || []).filter((t) => item.source_refs.includes(t.turn_id));
}
</script>

<template>
  <button class="background" :disabled="loading" aria-haspopup="dialog" @click="show">
    <Bookmark /><span>本场背景</span><b>{{ label }}</b
    ><ChevronRight />
  </button>
  <template v-if="chosen?.mode === 'continuation'">
    <p class="lz-note" v-for="entry in correctedScope(chosen.source_session, chosen.turns)" :key="entry.project_id">
      这次沿用「{{ entry.name }}」更正后的分工 · {{ entry.duty }}
    </p>
  </template>
  <dialog ref="modal" class="plan-dialog" aria-labelledby="plan-title" @cancel="loading && $event.preventDefault()">
    <header>
      <h2 id="plan-title">带什么进入这次面试</h2>
      <button class="icon" aria-label="关闭背景设置" @click="modal?.close()"><X /></button>
    </header>
    <nav aria-label="训练设置">
      <button
        v-for="[id, name] in tabs"
        :key="id"
        :aria-pressed="tab === id"
        @click="
          tab = id;
          edit = remove = '';
        "
      >
        {{ name }}
      </button>
    </nav>
    <div class="coach-body">
      <p v-if="message" class="lz-error" role="alert">
        {{ message }} <button class="lz-link" @click="act()">重新读取</button>
      </p>
      <p v-if="loading" role="status">正在同步本次投递…</p>
      <template v-if="tab === 'fresh'">
        <h3>像第一次见面那样聊</h3>
        <p>面试官只看这次的档案、岗位和这场对话。以前的回答、评价和笔记都不带。</p>
        <p class="tip">想接着练某个问题？选「专项练习」。模拟同一公司的下一轮，可以在「下一面」挑选要交接的回答。</p>
      </template>
      <template v-if="tab === 'continuation'">
        <h3>你决定上一轮留下什么</h3>
        <p>只带你勾选的回答，最多3条。以前的评分和建议面试官看不到。</p>
        <select v-if="past.length" aria-label="交接来源" v-model="session" @change="turns = []">
          <option v-for="s of past" :key="s.sid" :value="s.sid">{{ s.label }}</option>
        </select>
        <p v-if="!answers.length && !loading && !message" class="tip">
          {{ past.length > 1 ? '这场没有可以带过去的回答，换一场看看。' : '这份投递还没有可以带过去的回答，先面完一场。' }}
        </p>
        <label v-for="t in answers" :key="t.turn_id" class="answer">
          <input
            type="checkbox"
            v-model="turns"
            :value="t.turn_id"
            :disabled="turns.length >= 3 && !turns.includes(t.turn_id)"
          />
          <span
            ><strong>{{ t.question }}</strong
            >{{ t.answer }}<small v-for="change in correctedScope(session, [t.turn_id])" :key="change.project_id">
              一起带入的分工 · {{ change.duty }}
            </small></span
          >
        </label>
      </template>
      <template v-if="tab === 'practice' || tab === 'library'">
        <template v-if="tab === 'practice'">
          <h3>这一次，集中练一个角度</h3>
          <p>只把练习方向交给面试官，你的备注与旧答案留在这里。</p>
          <button v-if="!edit" class="lz-link" :disabled="loading" @click="editing()">＋ 添加训练目标</button>
        </template>
        <template v-else>
          <h3>教练怎样给你反馈</h3>
          <p>只对当前投递生效。可随时更改或移除。</p>
          <div class="options">
            <button
              v-for="o in ['retry_first', 'example_first'] as const"
              :key="o"
              :aria-pressed="pref?.kind === 'preference' && pref.payload.order === o"
              :disabled="loading"
              @click="preference(o)"
            >
              {{ o === 'retry_first' ? '先自己重答' : '先看参考表达' }}
            </button>
            <button
              v-if="pref"
              class="lz-link"
              :disabled="loading"
              @click="
                act(async (mid) => {
                  if (pref) await forgetCoach(mid, pref);
                })
              "
            >
              恢复默认
            </button>
          </div>
          <h3>我保存的项目经历</h3>
          <p class="tip" v-if="!stories.length">复盘时，把属于同一件事的回答整理到这里。只有你能在本投递中查看。</p>
        </template>
        <article
          v-for="item in tab === 'practice' ? goals : stories"
          :key="item.id"
          :class="{ active: tab === 'practice' && pick?.id === item.id }"
        >
          <template v-if="item.kind === 'goal'">
            <label class="answer"
              ><input
                v-model="selected"
                :disabled="item.status !== 'active'"
                :value="item.id"
                type="radio"
                name="goal"
              />
              <span
                ><strong>{{ lenses[item.payload.lens] }} · {{ status[item.status] }}</strong
                >{{ item.payload.note }}</span
              ></label
            >
          </template>
          <template v-if="item.kind === 'story'"
            ><strong>{{ item.payload.title }}</strong>
            <p>{{ item.payload.note }}</p></template
          >
          <p v-if="item.basis_note" class="tip">{{ item.basis_note }}</p>
          <details v-if="item.source_refs.length">
            <summary>查看原话 · {{ item.source_refs.length }}段</summary>
            <p v-for="t in sources(item)" :key="t.turn_id">
              <b>{{ t.question }}</b
              ><br />{{ t.answer }}
            </p>
          </details>
          <div class="tools">
            <button
              v-if="item.kind === 'goal'"
              :disabled="loading"
              @click="
                act(async (mid) => {
                  await updateCoach(mid, item, { status: item.status === 'active' ? 'paused' : 'active' });
                })
              "
            >
              {{ item.status === 'active' ? '暂停' : '恢复练习' }}
            </button>
            <button
              v-if="item.kind === 'goal' && item.status === 'active'"
              :disabled="loading"
              @click="
                act(async (mid) => {
                  await updateCoach(mid, item, { status: 'retired' });
                })
              "
            >
              <Check />完成
            </button>
            <button :disabled="loading" @click="editing(item)"><Pencil />修改</button
            ><button
              :disabled="loading"
              @click="
                remove = item.id;
                edit = '';
              "
            >
              <Trash2 />遗忘
            </button>
          </div>
          <div class="tip" v-if="remove === item.id">
            遗忘这条教练记录？原场次仍保留。
            <div class="tools">
              <button @click="remove = ''">取消</button
              ><button
                :disabled="loading"
                @click="
                  act(async (mid) => {
                    await forgetCoach(mid, item);
                    remove = '';
                  })
                "
              >
                确认遗忘
              </button>
            </div>
          </div>
        </article>
        <form v-if="edit" ref="editor" @submit.prevent="storeEdit">
          <label v-if="tab === 'practice'"
            >练习方向<select v-model="lens">
              <option v-for="(v, k) in lenses" :key="k" :value="k">{{ v }}</option>
            </select></label
          >
          <label v-else>经历标题<input maxlength="80" v-model.trim="title" required /></label>
          <label
            >{{ tab === 'practice' ? '私人备注（可选）' : '我的经历'
            }}<textarea
              :maxlength="tab === 'practice' ? 400 : 1400"
              rows="3"
              :required="tab === 'library'"
              v-model.trim="note"
            />
          </label>
          <div class="tools">
            <button type="button" @click="edit = ''">取消</button
            ><button type="submit" :disabled="loading">保存记录</button>
          </div>
        </form>
      </template>
    </div>
    <footer>
      <button class="lz-link" @click="modal?.close()">关闭</button>
      <small v-if="tab === 'continuation' && answers.length" aria-live="polite">
        已选{{ turns.length }}/3条
      </small>
      <button v-if="tab !== 'library'" class="lz-primary" :disabled="!allowed || loading || !!edit" @click="apply">
        采用本场设置
      </button>
    </footer>
  </dialog>
</template>
<style scoped>
.background {
  display: flex;
  align-items: center;
  gap: 7px;
  width: 100%;
  background: var(--lz-tint);
  padding: 11px 12px;
  border-radius: 12px;
  font-size: 13px;
  color: var(--lz-sub);
}
.background b {
  margin-left: auto;
  color: var(--lz-blue);
}
.background svg,
.icon svg,
.tools svg {
  width: 16px;
  height: 16px;
}
.plan-dialog {
  margin: auto;
  color: var(--lz-ink);
  padding: 0;
  border: 1px solid var(--lz-line);
  border-radius: 22px;
  width: min(610px, 94vw);
  max-height: 90dvh;
  box-shadow: 0 28px 90px #10234730;
  background: var(--lz-paper);
}
.plan-dialog[open] {
  display: flex;
  flex-direction: column;
}
.plan-dialog::backdrop {
  background: #13244852;
  backdrop-filter: blur(5px);
}
header,
footer,
nav,
.options,
.tools {
  display: flex;
  align-items: center;
  gap: 9px;
}
header,
footer {
  justify-content: space-between;
  padding: 17px 22px;
}
header h2 {
  margin: 0;
  font-size: 18px;
}
.icon {
  padding: 9px;
}
nav,
.options {
  gap: 3px;
  background: var(--lz-tint);
  padding: 4px;
  border-radius: 12px;
}
nav {
  margin: 0 20px;
}
nav button,
.options button {
  flex: 1;
  min-height: 38px;
  color: var(--lz-sub);
  font-size: 14px;
  border-radius: 9px;
}
nav button[aria-pressed='true'],
.options button[aria-pressed='true'] {
  background: var(--lz-paper);
  color: var(--lz-blue);
  font-weight: 650;
  box-shadow: var(--lz-elevation);
}
.coach-body {
  overflow: auto;
  overscroll-behavior: contain;
  min-height: 180px;
  padding: 0 22px 16px;
  overflow-wrap: anywhere;
}
.coach-body h3 {
  font-size: 16px;
  margin: 19px 0 5px;
}
.coach-body p,
.tip,
summary,
.answer {
  font-size: 14px;
  color: var(--lz-sub);
  line-height: 1.7;
  margin: 6px 0 12px;
}
summary {
  color: var(--lz-blue);
  cursor: pointer;
}
.coach-body strong {
  display: block;
  color: var(--lz-ink);
}
.tip,
form {
  padding: 14px;
  border-radius: 13px;
  background: var(--lz-tint);
}
article,
.coach-body > label.answer {
  padding: 12px 15px;
  border: 1px solid var(--lz-line);
  border-radius: 13px;
  margin-top: 10px;
}
article.active {
  border-color: var(--lz-blue);
  background: var(--base);
}
.plan-dialog label.answer {
  display: flex;
  align-items: baseline;
  gap: 12px;
  cursor: pointer;
}
.answer input {
  flex: none;
  width: 16px;
  height: 16px;
  accent-color: var(--lz-blue);
}
.tools {
  justify-content: flex-end;
  flex-wrap: wrap;
  gap: 6px;
}
.tools button {
  display: flex;
  align-items: center;
  gap: 4px;
  min-height: 36px;
  font-size: 13px;
  color: var(--lz-blue);
  padding: 4px 7px;
}
.lz-link,
summary {
  min-height: 28px;
}
footer small {
  color: var(--lz-sub);
  font-size: 13px;
}
form {
  margin-top: 12px;
}
form label {
  display: grid;
  gap: 5px;
  margin-bottom: 10px;
}
footer {
  border-top: 1px solid var(--lz-line);
}
@media (max-width: 500px) {
  nav {
    margin: 0 12px;
  }
  nav button {
    font-size: 12px;
  }
  .coach-body,
  header,
  footer {
    padding-inline: 15px;
  }
  .tools {
    gap: 1px;
  }
}
</style>
