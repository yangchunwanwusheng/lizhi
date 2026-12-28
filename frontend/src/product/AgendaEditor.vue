<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { ArrowDown, ArrowUp, Check, ChevronRight, Minus, Plus, RefreshCcw, X } from 'lucide-vue-next';
import {
  api,
  type ConfirmedPlan,
  type InterviewStage,
  type StageChoice,
  type LiveFormat,
  type InterviewContext,
  type PlanPreview,
  type PlanRequest,
  type TryoutNotice,
} from '../api';
import { type Dossier, errText, profileFor } from './model';
import { focusTradeoff } from './focus';
import { splitMinutes } from './agendaMinutes';

const props = defineProps<{
  workflow?: string;
  reviewFrom?: string;
  allowEvidence?: boolean;
  context?: InterviewContext;
  dossier: Dossier;
  mission: string;
  duration: number;
  format: LiveFormat;
  /** 案卷里停用或撤回了的项目，不拿来安排。 */
  hushed?: Record<string, 'muted' | 'withdrawn'>;
}>();
const usable = computed(() => props.dossier.projects.filter((p) => !props.hushed?.[p.name]));
const emit = defineEmits<{ plan: [plan: ConfirmedPlan | undefined]; tryout: [tryout: TryoutNotice | undefined]; claim: [] }>();
const result = ref<PlanPreview>();
watch(() => result.value?.tryout, (tryout) => emit('tryout', tryout || undefined));
const stages = ref<StageChoice[]>([]);
const chosenProject = ref<Dossier['projects'][number]>();
const selectedIndex = computed(() => chosenProject.value ? props.dossier.projects.indexOf(chosenProject.value) : -1);
const hasChoice = computed(() => !props.reviewFrom && usable.value.length > 1 &&
  stages.value.some(s => ['intro', 'resume', 'design'].includes(s.id)));
// 分工没确认时项目追问排不进来，要当场说清楚，不能悄悄少一个环节。
const unclaimed = computed(() => {
  if (!result.value || props.reviewFrom || (props.format.kind === 'sprint' && props.format.round === 'hr')) return '';
  if (stages.value.some(s => s.id === 'resume' || s.id === 'project')) return '';
  if (props.dossier.projects.some(p => p.contribution.trim())) return '';
  const name = props.dossier.projects[0]?.name;
  return name
    ? '本场没有项目追问：还没确认「' + name + '」里哪些是你做的。'
    : '本场没有项目追问：档案里还没有项目。';
});
const error = ref(''),
  modified = ref(false),
  loading = ref(false);
const retry = ref(0);
const canRetry = ref(false);
const dialog = ref<HTMLDialogElement>();
const editing = ref<StageChoice[]>([]);
const options = computed(() => new Map((result.value?.options || []).map((o) => [o.id, o])));
const available = computed(() =>
  (result.value?.options || []).filter((o) => !editing.value.some((s) => s.id === o.id)),
);
const verifyCode = ref(false);
const canVerify = computed(() => props.allowEvidence && !props.reviewFrom && !props.dossier.example &&
  (props.dossier.scan_id || props.dossier.projects.some(p => p.repository_scan)));
watch(() => [props.mission, props.dossier.scan_id, selectedIndex.value, canVerify.value], () => { verifyCode.value = false; });
const request = computed<PlanRequest>(() => {
  const d = props.dossier;
  // 没点名时先看有仓库的那个，源码推演才排得进来。
  const project = chosenProject.value && selectedIndex.value >= 0 ? chosenProject.value :
    usable.value.find(p => p.contribution?.trim() && p.repository_scan) ||
    usable.value.find(p => p.contribution?.trim()) || usable.value[0] || d.projects[0];
  const multiSource = d.projects.some(p => p.repository_scan);
  const scan = multiSource ? project?.repository_scan : d.scan_id;
  const profile = profileFor(d, props.format);
  if (project) profile.contribution = project.contribution;
  return {
    profile, priority_preview: d.priority || undefined,
    evidence_mode: canVerify.value && verifyCode.value ? 'bounded' : 'direct',
    review_from: props.reviewFrom, context: props.context, scan_id: scan || undefined,
    minutes: props.duration, live: { ...props.format },
  };
});
const identity = computed(() =>
  [props.mission, JSON.stringify(props.context), props.format.kind, props.format.round, props.format.practice, props.format.focus].join('/'),
);
const total = computed(() => editing.value.reduce((t, s) => t + Number(s.minutes), 0));
const ready = computed(
  () =>
    !loading.value &&
    !error.value &&
    stages.value.length > 0 &&
    stages.value.reduce((t, s) => t + s.minutes, 0) === props.duration,
);
// 有几个项目时，写明这一环节聊哪一个。
function about(id: string) {
  const option = options.value.get(id);
  if (props.dossier.projects.length < 2 || !option?.project_name) return '';
  return chosenProject.value && selectedIndex.value >= 0 ? chosenProject.value.name : option.project_name;
}
const summary = computed(() =>
  stages.value
    .map((s) => (options.value.get(s.id)?.title || '') + (about(s.id) ? '（' + about(s.id) + '）' : ''))
    .filter(Boolean)
    .join('  →  '),
);
const objectives = computed(() => {
  const picked = stages.value.map(s => options.value.get(s.id)?.objective_ref).filter(item => !!item);
  return [...new Map(picked.map(item => [item.label, item])).values()];
});
const practicalTitles = computed(() =>
  stages.value.map((s) => options.value.get(s.id)?.lab_title).filter(Boolean),
);
const tradeoff = computed(() => focusTradeoff(props.dossier.priority, objectives.value.map(item => item.quote)));
watch(usable, (rows) => { if (chosenProject.value && !rows.includes(chosenProject.value)) chosenProject.value = undefined; });
const clone = (list: StageChoice[]) => list.map(({ id, minutes }) => ({ id, minutes }));
// 上次记错的地方和故意说错一次：在这里告诉本人，他保留了才带进本场。
const dropped = ref(new Set<string>());
const slipOn = ref(true), checkOn = ref(true);
watch(() => props.mission, () => { dropped.value = new Set(); slipOn.value = checkOn.value = true; });
const probes = computed(() => (props.reviewFrom ? undefined : result.value?.probes));
const revisits = computed(() => {
  const planned = stages.value.map((s) => s.id);
  return (probes.value?.revisits || []).filter((r) => r.stages.some((id) => planned.includes(id)));
});
const slipFits = computed(() => {
  const slip = probes.value?.slip;
  return !!slip && stages.value.slice(0, -1).some((s) => slip.stages.includes(s.id) && s.minutes >= slip.min_minutes);
});
const slipAbsent = computed(() =>
  probes.value?.slip.reason || (slipFits.value ? '' : '没有排得下它的技术问答环节。'));
const check = computed(() => probes.value?.check);
// 两项都不做、原因又一样时，并成一句说。
const absences = computed(() => {
  const slip = slipAbsent.value, idle = check.value?.available === false ? check.value.reason : '';
  if (slip && slip === idle) return ['这场不会出现面试官故意说错，也不会当场跑你的代码：' + slip];
  return [slip && '这场不会出现面试官故意说错：' + slip, idle && '这场不会当场跑你的代码：' + idle].filter(Boolean);
});
function keep(id: string, on: boolean) {
  const next = new Set(dropped.value);
  if (on) next.delete(id);
  else next.add(id);
  dropped.value = next;
}
let version = 0;
// 启动时预览可能早于工作流就绪。重取可用项，保留本人调过的环节和时长。
watch(
  [request, identity, retry, () => props.workflow === 'ready'],
  ([input, id], [, prior], onCleanup) => {
    const n = ++version;
    error.value = '';
    canRetry.value = false;
    loading.value = true;
    emit('plan', undefined);
    if (prior !== id) modified.value = false;
    if (!input.profile.role.trim() || !props.mission) {
      result.value = undefined;
      error.value = '请填写目标岗位。';
      loading.value = false;
      return;
    }
    const timer = window.setTimeout(async () => {
      try {
        const preview = await api.planInterview(props.mission, input);
        if (n !== version) return;
        result.value = preview;
        if (!modified.value) stages.value = clone(preview.stages);
        else {
          const kept = stages.value.filter((s) => options.value.has(s.id));
          if (kept.length !== stages.value.length) error.value = '材料变了，有的环节用不上了，请再看一遍。';
          stages.value = kept;
          if (stages.value.length && stages.value.reduce((v, s) => v + s.minutes, 0) !== props.duration)
            rebalance(stages.value);
        }
      } catch (e) {
        if (n !== version) return;
        result.value = undefined;
        canRetry.value = true;
        error.value = errText(e);
      } finally {
        if (n === version) loading.value = false;
      }
    }, 160);
    onCleanup(() => clearTimeout(timer));
  },
  { immediate: true, deep: true },
);
watch(
  [ready, stages, request, selectedIndex, dropped, slipOn, checkOn],
  () => emit('plan', ready.value ? { ...request.value,
    revisit: revisits.value.filter((r) => !dropped.value.has(r.gap_id)).map((r) => r.gap_id),
    slip: !!probes.value && !slipAbsent.value && slipOn.value,
    check: !!check.value?.available && checkOn.value,
    stages: clone(stages.value).map(stage =>
      hasChoice.value && selectedIndex.value >= 0 && ['intro', 'resume', 'design'].includes(stage.id)
        ? { ...stage, project_index: selectedIndex.value } : stage) } : undefined),
  { deep: true },
);
function adjust() {
  editing.value = clone(stages.value);
  dialog.value?.showModal();
}
function reset() {
  if (result.value) editing.value = clone(result.value.stages);
}
function rebalance(list: StageChoice[]) {
  if (!list.length || props.duration < list.length) return;
  const parts = splitMinutes(list.map((s) => options.value.get(s.id) || {}), props.duration);
  list.forEach((s, i) => (s.minutes = parts[i]));
}
function add(item: InterviewStage) {
  const order = (o?: InterviewStage) => ['技术一面', '技术二面', '综合面'].indexOf(o?.round || '');
  const pos = editing.value.findIndex((s) => s.id === 'questions' || order(options.value.get(s.id)) > order(item));
  editing.value.splice(pos === -1 ? editing.value.length : pos, 0, { id: item.id, minutes: 1 });
  rebalance(editing.value);
}
function remove(i: number) {
  editing.value.splice(i, 1);
  rebalance(editing.value);
}
function move(i: number, d: number) {
  const arr = editing.value;
  if (i + d >= 0 && i + d < arr.length) arr.splice(i + d, 0, ...arr.splice(i, 1));
}
const valid = computed(
  () =>
    editing.value.length > 0 &&
    total.value === props.duration &&
    editing.value.every((s) => Number.isInteger(s.minutes) && s.minutes >= 1),
);
const timingHint = computed(() => {
  if (!editing.value.length || valid.value) return '';
  if (editing.value.some((s) => !Number.isInteger(s.minutes) || s.minutes < 1 || s.minutes > props.duration))
    return '每个环节请填1至' + props.duration + '之间的整数。';
  const difference = props.duration - total.value;
  return difference > 0 ? '还需分配' + difference + '分钟。' : '超出' + -difference + '分钟，请调短环节。';
});
function accept() {
  if (!valid.value) return;
  stages.value = clone(editing.value);
  modified.value = JSON.stringify(stages.value) !== JSON.stringify(result.value?.stages);
  error.value = '';
  dialog.value?.close();
}
</script>

<template>
  <div v-show="!reviewFrom || error" class="agenda-preview">
    <button v-if="!reviewFrom" :disabled="loading || !result" class="agenda-open" @click="adjust">
      <span>{{
        loading ? '正在安排…' : !result ? '暂无安排' : (modified ? '我的安排' : '推荐安排') + ' · ' + stages.length + '个环节'
      }}</span>
      <b>调整环节 <ChevronRight /></b>
    </button>
    <p v-if="error" role="alert">
      {{ error }}
      <button v-if="canRetry" class="lz-link" @click="retry++">重新安排</button>
    </p>
    <p v-else-if="!loading && !reviewFrom">{{ summary }}</p>
    <p v-if="tradeoff.deferred.length && result && !loading && !reviewFrom" class="lz-note tradeoff" role="status">
      本场{{ duration }}分钟，{{ tradeoff.covered.length ? '只单独安排了：' + tradeoff.covered.join('、') + '。' : '没有单独排进你选的重点。' }}
      这次没有单独安排：{{ tradeoff.deferred.join('、') }}。可以拉长时长，或留到下一场。
    </p>
    <details v-if="objectives.length && !loading && !reviewFrom">
      <summary>本场会关注 · {{ objectives.map(item => item.label).join('、') }}</summary>
      <div v-for="item in objectives" :key="item.label">
        <strong>{{ item.label }}</strong>
        <p class="lz-note">{{ item.source === 'jd' ? '岗位材料' : item.source === 'role' ? '岗位名称' : '你选的重点' }} · {{ item.quote }}</p>
        <p>{{ item.signal }}。</p>
      </div>
    </details>
    <div v-if="canVerify" class="verify-code">
      <label><input type="checkbox" v-model="verifyCode" /> 让面试官自己去翻代码找依据</label>
      <p class="lz-note">同一个项目读到了几段代码时才用得上。一场最多翻两次，每次最多看两处，没翻到也算一次。会多等几秒，也多用一点模型。开了它，你说话时不会提前发给模型。</p>
    </div>
    <label v-if="hasChoice" class="project-choice">优先讨论的项目
      <select v-model="chosenProject">
        <option :value="undefined">自动安排，最对口的先聊</option>
        <option v-for="(item, index) in usable" :key="index" :value="item">
          {{ index + 1 }} · {{ item.name }}{{ item.contribution ? ' / ' + item.contribution.slice(0, 22) : '（分工待确认）' }}
        </option>
      </select>
    </label>
    <p v-if="unclaimed && !loading && !error" class="lz-note unclaimed" role="status">
      {{ unclaimed }}
      <button type="button" class="lz-link" @click="emit('claim')">{{ dossier.projects.length ? '补上我的分工' : '添加项目' }}</button>
    </p>
    <p v-if="!loading && !error && practicalTitles.length">本场实战题 · {{ practicalTitles.map(title => '《' + title + '》').join('、') }}</p>
    <template v-if="probes && !loading && !error">
      <fieldset v-if="revisits.length" class="probe-box">
        <legend>这场会再问你上次记错的地方</legend>
        <div v-for="item in revisits" :key="item.gap_id" class="probe-item">
          <label><input type="checkbox" :checked="!dropped.has(item.gap_id)" @change="keep(item.gap_id, ($event.target as HTMLInputElement).checked)" />
            「{{ item.title }}」里的一处</label>
          <details v-if="item.thought">
            <summary>看当时记的</summary>
            <p>当时你以为：{{ item.thought }}</p>
          </details>
        </div>
      </fieldset>
      <p v-for="line in absences" :key="line" class="lz-note probe-none">{{ line }}</p>
      <label v-if="!slipAbsent" class="probe-box probe-switch">
        <span>跑得动你的代码时，面试官会故意说错一次，看你会不会指出来。</span>
        <input type="checkbox" role="switch" v-model="slipOn" />
      </label>
      <label v-if="check?.available" class="probe-box probe-switch">
        <span>说到代码会怎样时，面试官在后台真跑一遍，跑完告诉你。面试不停，一场最多说{{ check.most }}次。</span>
        <input type="checkbox" role="switch" v-model="checkOn" />
      </label>
    </template>
    <dialog ref="dialog" class="module-editor" aria-labelledby="edit-plan-title">
      <header class="lz-split">
        <div>
          <h2 id="edit-plan-title">调整面试环节</h2>
          <p>照你排的顺序来。加减环节时自动分时间，也可以一项一项改。</p>
        </div>
        <button aria-label="取消调整" @click="dialog?.close()"><X /></button>
      </header>
      <div class="editor-grid">
        <div>
          <div class="lz-split">
            <h3>本场安排</h3>
            <button class="lz-link" @click="reset"><RefreshCcw />恢复推荐</button>
          </div>
          <ol>
            <li v-for="(s, i) in editing" :key="s.id" :data-stage="s.id">
              <span class="order">{{ i + 1 }}</span>
              <span
                ><strong>{{ options.get(s.id)?.title }}</strong
                ><small>{{ options.get(s.id)?.host }}{{ about(s.id) ? ' · ' + about(s.id) : '' }}</small>
                <small v-if="options.get(s.id)?.lab_title">实战题 · {{ options.get(s.id)?.lab_title }}</small></span
              >
              <label
                ><input
                  type="number"
                  v-model.number="s.minutes"
                  min="1"
                  :max="duration"
                  :aria-invalid="!Number.isInteger(s.minutes) || s.minutes < 1 || s.minutes > duration"
                  :aria-label="options.get(s.id)?.title + '时长'"
                />分</label
              >
              <div class="order-tools">
                <button :aria-label="'上移' + options.get(s.id)?.title" :disabled="i === 0" @click="move(i, -1)">
                  <ArrowUp />
                </button>
                <button
                  :aria-label="'下移' + options.get(s.id)?.title"
                  :disabled="i === editing.length - 1"
                  @click="move(i, 1)"
                >
                  <ArrowDown />
                </button>
                <button :aria-label="'移除' + options.get(s.id)?.title" @click="remove(i)"><Minus /></button>
              </div>
            </li>
          </ol>
          <p v-if="!editing.length" class="empty">至少选一个环节，可以从可选列表中添加。</p>
        </div>
        <div>
          <h3>可选环节</h3>
          <button
            class="candidate"
            v-for="item in available"
            :key="item.id"
            :aria-label="'添加' + item.title"
            @click="add(item)"
            :disabled="editing.length >= duration"
          >
            <span
              ><strong>{{ item.title }}</strong
              ><small>{{ item.reason }}</small></span
            ><Plus />
          </button>
          <p v-if="!available.length" class="empty">所有可用环节已加入。</p>
          <p class="empty" v-if="!options.has('project')">{{ dossier.scan_id || dossier.projects.some(p => p.repository_scan) ? '你关联的代码里没找到适合推演的一段，这场不加源码推演。说到代码时照样会问。' : '读到能用的项目代码以后，才能加源码推演。' }}</p>
        </div>
      </div>
      <footer class="lz-split">
        <div class="lz-row">
          <b role="status" :class="{ wrong: !valid }">已安排 {{ total || 0 }} / {{ duration }} 分钟</b>
          <span class="wrong" v-if="timingHint" role="alert">{{ timingHint }}</span>
          <button class="lz-link" v-if="!valid && editing.length" @click="rebalance(editing)">自动分配</button>
        </div>
        <button class="lz-primary" :disabled="!valid" @click="accept"><Check />保存安排</button>
      </footer>
    </dialog>
  </div>
</template>

<style scoped>
.agenda-preview {
  border-radius: 15px;
  border: 1px solid var(--line);
  padding: 12px 14px;
  background: var(--base);
}
.agenda-open {
  display: flex;
  min-height: 28px;
  width: 100%;
  align-items: center;
  justify-content: space-between;
  gap: 5px;
  font-size: 13px;
}
.agenda-open b {
  display: flex;
  align-items: center;
  color: var(--blue);
}
.agenda-preview p {
  color: var(--sub);
  font-size: 13px;
  margin-top: 6px;
  line-height: 1.65;
}
.module-editor {
  width: min(950px, 95vw);
  max-height: 91dvh;
  padding: 0;
  border: 1px solid var(--lz-paper);
  border-radius: 25px;
  margin: auto;
  box-shadow: 0 30px 100px #1b305838;
  color: var(--ink);
  background: var(--base);
}
.module-editor[open] {
  display: flex;
  flex-direction: column;
}
.module-editor::backdrop {
  background: #0d193966;
  backdrop-filter: blur(6px);
}
.module-editor header,
.module-editor footer {
  padding: 19px 25px;
  background: var(--lz-paper);
}
.module-editor header {
  border-bottom: 1px solid var(--line);
}
.module-editor footer {
  border-top: 1px solid var(--line);
}
.editor-grid {
  display: grid;
  grid-template-columns: 1.2fr 1fr;
  gap: 25px;
  overflow: auto;
  padding: 23px;
}
.editor-grid h3 {
  font-size: 16px;
}
.editor-grid ol {
  display: grid;
  gap: 7px;
  margin-top: 13px;
}
.editor-grid li {
  display: grid;
  grid-template-columns: 26px minmax(92px, 1fr) 78px auto;
  align-items: center;
  gap: 8px;
  background: var(--lz-paper);
  border: 1px solid var(--line);
  border-radius: 14px;
  padding: 10px;
}
.editor-grid .order {
  width: 24px;
  height: 24px;
  background: var(--sky);
  color: var(--blue);
  font-size: 12px;
  border-radius: 8px;
  text-align: center;
  line-height: 24px;
}
.editor-grid small {
  display: block;
  line-height: 1.5;
  font-size: 12px;
  color: var(--sub);
  margin-top: 3px;
}
.editor-grid label {
  display: flex;
  align-items: center;
  gap: 4px;
  font-size: 13px;
}
.lz .lz-card .editor-grid input[type='number'] {
  width: 56px;
  padding: 5px 2px 5px 6px;
  font-variant-numeric: tabular-nums;
}
.order-tools {
  display: flex;
  gap: 2px;
}
.order-tools button,
.module-editor header button {
  padding: 6px;
  border-radius: 8px;
}
.order-tools button:hover,
.module-editor header button:hover {
  background: var(--sky);
  color: var(--blue);
}
.module-editor .candidate {
  display: flex;
  width: 100%;
  align-items: center;
  justify-content: space-between;
  background: var(--lz-paper);
  border: 1px solid var(--line);
  padding: 11px 15px;
  border-radius: 13px;
  margin-top: 10px;
  text-align: left;
  gap: 10px;
}
.module-editor .candidate:hover {
  border-color: var(--lz-choice-border);
}
.wrong {
  color: #ad3e21;
  font-size: 14px;
}
.module-editor .lz-link {
  min-height: 30px;
}
.lz .lz-card .editor-grid input[aria-invalid='true'] {
  border-color: #ad3e21;
}
@media (max-width: 780px) {
  .editor-grid {
    grid-template-columns: 1fr;
    gap: 18px;
    padding: 12px;
  }
  .module-editor header,
  .module-editor footer {
    padding: 12px 14px;
  }
  .module-editor header > div {
    flex: 1;
  }
  .editor-grid li {
    grid-template-columns: 24px minmax(0, 1fr) 64px auto;
    gap: 4px;
    padding: 6px;
    font-size: 13px;
  }
  .order-tools button {
    padding: 6px;
    min-width: 30px;
    min-height: 34px;
  }
  .module-editor .lz-primary {
    font-size: 13px;
    min-height: 36px;
    padding: 6px 12px;
  }
  .module-editor .order-tools svg.lucide {
    width: 15px;
    height: 15px;
  }
}
@media (max-width: 355px) {
  .editor-grid li {
    grid-template-columns: minmax(0, 1fr) 64px auto;
  }
  .editor-grid .order {
    display: none;
  }
}
</style>

<style scoped>
.project-choice { display:flex; align-items:center; flex-wrap:wrap; gap:8px; font-size:14px; margin:12px 0; }
.probe-box { border:1px solid var(--lz-line); border-radius:12px; padding:8px 12px; margin:10px 0 0; font-size:13px; min-width:0; }
.probe-box legend { padding:0 4px; color:var(--lz-ink); }
.probe-item { display:flex; flex-wrap:wrap; align-items:baseline; gap:4px 12px; padding:3px 0; }
.probe-item label { display:flex; align-items:center; gap:6px; }
.probe-item details p { overflow-wrap:anywhere; }
.probe-switch { display:flex; align-items:center; justify-content:space-between; gap:12px; line-height:1.6; }
.probe-switch input { flex:none; width:18px; height:18px; }
.project-choice select { flex:1; min-width:150px; max-width:100%; border:1px solid var(--lz-line); background:var(--lz-paper);
  padding:8px; border-radius:10px; color:var(--lz-ink); }
</style>
