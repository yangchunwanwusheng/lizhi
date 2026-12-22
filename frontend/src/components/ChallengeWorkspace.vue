<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { api, HttpError } from '../api';
import {
  customInput,
  taskDescriptions,
  type InterviewCallBridge,
  type WorkbenchChallenge,
  type WorkbenchFinish,
  type WorkbenchHandback,
  type WorkbenchMode,
  type WorkbenchRun,
} from '../workbench';
import { ArrowLeft, Moon, Sun, Play, Save, RotateCcw } from 'lucide-vue-next';
import { createBackdropDismiss } from '../backdropDismiss';
import InterviewBrand from './InterviewBrand.vue';
import CodeEditor from './CodeEditor.vue';
import { dark, setTheme } from '../theme';
import CopyButton from './CopyButton.vue';
import InterviewCallBar from './InterviewCallBar.vue';
import LiquidSwitch from './LiquidSwitch.vue';
import VibeCodingPanel from './VibeCodingPanel.vue';
import WorkbenchRunner from './WorkbenchRunner.vue';
import '../workbench.css';

const props = defineProps<{ challenge: WorkbenchChallenge; call: InterviewCallBridge | null }>();
const emit = defineEmits<{ leave: []; handback: [result: WorkbenchHandback] }>();
const { challenge_id, mission_id, task: registeredTask, entry_source, mode_locked } = props.challenge;
const task = {
  ...registeredTask,
  examples: [...(registeredTask.practice_examples || []), ...registeredTask.examples],
};
const interview = entry_source === 'interview';
const specs = taskDescriptions[task.id];
const signature = task.starter.match(/def\s+([^(]+\([^)]*\))/)?.[1] || task.function;
const key = `pp_wb_draft:${mission_id}:${challenge_id}`;
const practice = entry_source === 'home';
const vibeQuota = ref(props.challenge.vibe_quota);
const savedResult = props.challenge.result;
const latest = ref(practice && savedResult?.status === 'submitted' ? savedResult : null);
const terminal = ref(latest.value ? null : savedResult);
if (terminal.value) sessionStorage.removeItem(key);
type ProposalEdit = { before: string; after: string; accepted: string[] };
type Draft = {
  baseRecordId?: string;
  source: string;
  mode: WorkbenchMode;
  input?: string;
  expected?: string;
  accepted?: string[];
  accepted_proposal_ids?: string[];
  deadline?: number;
  pendingFinish?: WorkbenchFinish;
  beforeProposal?: ProposalEdit;
};
function loadDraft(): Draft | null {
  try {
    const d = JSON.parse(sessionStorage.getItem(key) || 'null');
    if (d?.baseRecordId !== latest.value?.record_id) return null;
    return d && typeof d.source === 'string' && ['code', 'vibe'].includes(d.mode) ? d : null;
  } catch {
    return null;
  }
}
const draft = loadDraft();
const mode = ref<WorkbenchMode>(
  mode_locked ? props.challenge.mode : draft?.mode || savedResult?.mode || props.challenge.mode,
);
const source = ref(draft?.source ?? savedResult?.source ?? task.starter);
const accepted = ref(draft?.accepted_proposal_ids ?? draft?.accepted ?? latest.value?.vibe_trace?.map(p => p.proposal_id) ?? []);
const beforeProposal = ref<ProposalEdit | undefined>(draft?.beforeProposal);
const checkpoint = ref(localStorage.getItem(key + ':saved'));
const operation = computed(() => ({ mission_id, challenge_id, mode: mode.value }));
const pane = ref<'code' | 'vibe'>(mode.value === 'vibe' && !savedResult ? 'vibe' : 'code');
const tab = ref<'cases' | 'result'>(savedResult ? 'result' : 'cases');
const input = ref(typeof draft?.input === 'string' ? draft.input : JSON.stringify(task.examples[0]?.input ?? []));
const expected = ref(typeof draft?.expected === 'string' ? draft.expected : (JSON.stringify(task.examples[0]?.expected) ?? ''));
const result = ref<WorkbenchRun | null>(savedResult?.run_result || null);
const invalid = ref('');
const error = ref('');
const running = ref(false);
const submitting = ref(false);
const modal = ref<'submit' | 'skip' | null>(null);
const confirmation = ref<HTMLDialogElement>();
let modalTrigger: HTMLElement | null = null;
const modalBackdrop = createBackdropDismiss(
  () => {
    modal.value = null;
  },
  () => !submitting.value,
);
watch(modal, (action) => {
  if (action) {
    modalTrigger = document.activeElement instanceof HTMLElement ? document.activeElement : null;
    if (interview && props.call?.active) props.call.prepareVoice?.();
    void nextTick(() => confirmation.value?.showModal());
  } else {
    modalBackdrop.reset();
    confirmation.value?.close();
    const target = modalTrigger;
    modalTrigger = null;
    if (target?.isConnected) void nextTick(() => target.focus());
  }
});
const closed = ref(false);
type RunScope = 'input' | 'samples' | 'full';
const scope = ref<RunScope | 'submitted'>(savedResult ? 'submitted' : 'input');
const lastRun = ref<{ source: string; input?: string; expected?: string } | undefined>(
  latest.value?.source != null ? { source: latest.value.source } : undefined,
);
const stale = computed(
  () =>
    !terminal.value &&
    !!lastRun.value &&
    (source.value !== lastRun.value.source ||
      (scope.value === 'input' &&
        (input.value !== lastRun.value.input || expected.value !== lastRun.value.expected))),
);
const locked = computed(() => !!terminal.value || submitting.value || closed.value);
const tooLong = computed(() => Array.from(source.value).length > 12000);
const { available_seconds, opened_at, server_time } = props.challenge;
const seconds = ref(available_seconds ?? (task.expected_minutes || 8) * 60);
const spent = server_time && opened_at ? Math.max(0, Date.parse(server_time) - Date.parse(opened_at)) : 0;
const deadline = interview
  ? available_seconds != null
    ? Date.now() + available_seconds * 1000 - spent
    : (draft?.deadline ?? Date.now() + seconds.value * 1000)
  : undefined;
let pendingFinish = draft?.pendingFinish;
let clock: number;
let disposed = false;
const toast = ref('');
const toastTop = ref(56);
let toastTimer: number;

const tone = ref<'good' | 'warn' | 'bad' | ''>('');
function notify(text: string, status: typeof tone.value = '') {
  // 应用方案后工具栏可能换行。等面板完成排版再定位，避免遮住操作。
  void nextTick(() => {
    toastTop.value = Math.max(8, (stage.value?.getBoundingClientRect().top ?? 48) + 8);
  });
  tone.value = status;
  toast.value = text;
  clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => (toast.value = ''), status ? 3000 : 1800);
}
function copyFailed() {
  notify('复制失败，请手动复制');
}

function persist() {
  if (terminal.value) return;
  try {
    sessionStorage.setItem(
      key,
      JSON.stringify({
        baseRecordId: latest.value?.record_id,
        source: source.value,
        input: input.value,
        expected: expected.value,
        accepted_proposal_ids: accepted.value,
        mode: mode.value,
        deadline,
        pendingFinish,
        beforeProposal: beforeProposal.value,
      }),
    );
  } catch {
    error.value = '无法保存本页草稿，请在离开前复制代码。';
  }
}
watch([source, input, expected, mode, accepted, beforeProposal], persist, { immediate: true });
watch(mode, (value) => (pane.value = value));

function save() {
  try {
    localStorage.setItem(key + ':saved', source.value);
  } catch {
    notify('本地保存失败，请复制代码备份');
    return;
  }
  checkpoint.value = source.value;
  notify('已在本机浏览器保存当前代码');
}
function restore() {
  if (checkpoint.value === null || locked.value) return;
  source.value = checkpoint.value;
  notify('已恢复上次保存');
}
function accept(id: string, before: string, after: string) {
  if (locked.value || running.value || mode.value !== 'vibe' || before !== source.value || before === after) return;
  beforeProposal.value = { before, after, accepted: accepted.value.slice() };
  source.value = after;
  accepted.value = [...accepted.value.filter((value) => value !== id), id].slice(-32);
  pane.value = 'code';
  notify('已更新草稿，请试判后再提交');
}
function undoProposal() {
  const prev = beforeProposal.value;
  if (!prev || source.value !== prev.after || locked.value || running.value) return;
  source.value = prev.before;
  accepted.value = prev.accepted;
  beforeProposal.value = undefined;
  notify('已恢复应用前的草稿');
}
function fill(index: number) {
  const sample = task.examples[index];
  input.value = JSON.stringify(sample.input);
  expected.value = JSON.stringify(sample.expected) ?? '';
  tab.value = 'cases';
  notify(`已将样例 ${index + 1} 填入测试用例`);
}

async function handleConflict(cause: unknown) {
  if (!(cause instanceof Error && 'status' in cause && cause.status === 409)) return false;
  if (practice) {
    const reason = cause.message.trim() || '练习状态发生变化';
    if (cause instanceof HttpError && cause.workbenchClosed) {
      closed.value = true;
      pendingFinish = undefined;
      persist();
      error.value = `${reason}。本次练习无法继续提交，当前代码已保留。`;
    } else {
      error.value = `${reason}。当前代码已保留。`;
    }
    return true;
  }
  const latest = await api.workbenchChallenge(mission_id, challenge_id).catch(() => null);
  if (!latest || disposed) return false;
  clearInterval(clock);
  modal.value = null;
  if (latest.result) {
    complete(latest.result);
  } else {
    closed.value = true;
    error.value = '场次或挑战已结束，未收到提交结果。当前代码仍保留在草稿中。';
  }
  return true;
}

async function run(which: RunScope = 'input') {
  if (running.value || locked.value || tooLong.value || modal.value) return;
  error.value = invalid.value = '';
  const sent = { source: source.value, input: input.value, expected: expected.value };
  let cases;
  try {
    if (which === 'input') cases = [customInput(sent.input, sent.expected)];
    if (which === 'samples') cases = task.examples;
  } catch (cause) {
    invalid.value = (cause as Error).message;
    tab.value = 'result';
    return;
  }
  running.value = true;
  try {
    const response = await api.runWorkbench({ ...operation.value, source: sent.source, custom_cases: cases });
    if (disposed || locked.value) return;
    lastRun.value = sent;
    scope.value = which;
    result.value = response;
    tab.value = 'result';
  } catch (cause) {
    if (!disposed && !locked.value && !(await handleConflict(cause))) {
      if (cases && cause instanceof Error && 'status' in cause && cause.status === 400) {
        invalid.value = cause.message;
        tab.value = 'result';
        return;
      }
      error.value =
        cause instanceof Error && 'status' in cause && cause.status === 503
          ? cause.message
          : '调试请求失败，请检查样例大小（最多8192字节）和网络后重试。';
    }
  } finally {
    running.value = false;
  }
}

function complete(receipt: WorkbenchHandback) {
  clearInterval(clock);
  pendingFinish = undefined;
  result.value = receipt.run_result || null;
  scope.value = 'submitted';
  invalid.value = error.value = '';
  tab.value = 'result';
  pane.value = 'code';
  if (practice && receipt.status === 'submitted') {
    latest.value = receipt;
    lastRun.value = { source: receipt.source ?? source.value };
    persist();
    const run = receipt.run_result;
    const count = run?.total_count ? ` · 通过 ${run.passed_count ?? 0}/${run.total_count}` : '';
    if (run?.passed) notify(`提交成功 · 全部通过${run.total_count ? `（${run.total_count}/${run.total_count}）` : ''}`, 'good');
    else notify(`已提交${count}，可修改后再次提交`, 'warn');
    return;
  }
  sessionStorage.removeItem(key);
  terminal.value = receipt;
  if (receipt.source !== undefined) source.value = receipt.source;
  if (interview || receipt.entry_source === 'report') emit('handback', receipt);
}

async function finish() {
  if (locked.value || !modal.value) return;
  if (interview && props.call?.active) props.call.prepareVoice?.();
  const skip = modal.value === 'skip';
  if (!skip && tooLong.value) {
    error.value = '代码超过 12,000 字符，请缩短后提交。';
    return;
  }
  const payload = {
    ...operation.value,
    ...(skip ? {} : { source: source.value, accepted_proposal_ids: accepted.value }),
  };
  if (
    !pendingFinish ||
    JSON.stringify({ ...payload, request_id: pendingFinish.request_id }) !== JSON.stringify(pendingFinish)
  ) {
    pendingFinish = { ...payload, request_id: crypto.randomUUID() };
  }
  submitting.value = true;
  error.value = '';
  persist();
  try {
    const receipt = skip ? await api.skipWorkbench(pendingFinish) : await api.submitWorkbench(pendingFinish);
    if (!disposed) complete(receipt);
  } catch (cause) {
    if (!disposed) {
      const conflicted = await handleConflict(cause);
      if (!conflicted)
        error.value =
          cause instanceof Error && 'status' in cause && cause.status === 503
            ? cause.message
            : '未能确认提交结果，请重试。相同内容将复用原请求。';
      if (practice) notify(conflicted ? error.value : '未能确认提交结果，请查看提示', 'bad');
    }
  } finally {
    submitting.value = false;
    modal.value = null;
  }
}

function tick() {
  if (!deadline || locked.value) return;
  seconds.value = Math.max(0, Math.ceil((deadline - Date.now()) / 1000));
  if (!seconds.value) {
    clearInterval(clock);
    notify('建议用时已到，可以继续修改，完成后请自行提交。');
  }
}
onMounted(() => {
  if (interview && !terminal.value) {
    clock = window.setInterval(tick, 250);
    tick();
  }
});
onBeforeUnmount(() => {
  disposed = true;
  clearInterval(clock);
  clearTimeout(toastTimer);
});

const reduced = matchMedia('(prefers-reduced-motion: reduce)');
function toggleTheme(event: MouseEvent) {
  const { left, top, width, height } = (event.currentTarget as HTMLElement).getBoundingClientRect();
  const x = left + width / 2,
    y = top + height / 2;
  const radius = Math.hypot(Math.max(x, innerWidth - x), Math.max(y, innerHeight - y));
  const apply = async () => {
    setTheme(dark.value ? 'light' : 'dark');
    await nextTick();
  };
  if (reduced.matches || !document.startViewTransition) return apply();
  document
    .startViewTransition(apply)
    .ready.then(() => {
      document.documentElement.animate(
        {
          clipPath: [`circle(0px at ${x}px ${y}px)`, `circle(${radius}px at ${x}px ${y}px)`],
        },
        { duration: 380, easing: 'cubic-bezier(.22,1,.36,1)', pseudoElement: '::view-transition-new(root)' },
      );
    })
    .catch(() => {});
}

const stage = ref<HTMLElement>();
watch(
  pane,
  (value) => {
    if (!reduced.matches)
      stage.value?.animate(
        [
          { transform: `translateX(${value === 'vibe' ? 14 : -14}px)`, opacity: 0 },
          { transform: 'translateX(0)', opacity: 1 },
        ],
        { duration: 180, easing: 'cubic-bezier(.22,1,.36,1)' },
      );
  },
  { flush: 'post' },
);
const ratio = ref(44);
const runnerHeight = ref(260);
function adjustPane(box: DOMRect, vertical: boolean, size: number) {
  if (vertical) ratio.value = (Math.max(260, Math.min(size, box.width - 355)) / box.width) * 100;
  else runnerHeight.value = Math.max(168, Math.min(size, box.height - 185));
}
function stepPane(event: KeyboardEvent, vertical: boolean) {
  const keys = vertical ? ['ArrowLeft', 'ArrowRight'] : ['ArrowDown', 'ArrowUp'];
  if (!keys.includes(event.key)) return;
  event.preventDefault();
  const el = event.currentTarget as HTMLElement;
  const box = el.parentElement!.getBoundingClientRect();
  const size = vertical ? el.previousElementSibling!.clientWidth : el.nextElementSibling!.clientHeight;
  adjustPane(box, vertical, size + (event.key === keys[0] ? -24 : 24));
}
function resize(event: PointerEvent, vertical: boolean) {
  const el = event.currentTarget as HTMLElement;
  const box = el.parentElement!.getBoundingClientRect();
  el.setPointerCapture(event.pointerId);
  el.classList.add('dragging');
  el.onpointermove = (e) => {
    adjustPane(box, vertical, vertical ? e.clientX - box.left : box.bottom - e.clientY);
  };
  el.onlostpointercapture = () => {
    el.onpointermove = null;
    el.classList.remove('dragging');
  };
}
</script>

<template>
  <Teleport to="body">
    <div class="wb-root" :class="{ dark }">
      <div class="wb-toast" :style="{ top: toastTop + 'px' }" role="status" :class="[tone, { visible: toast }]">
        {{ toast }}
      </div>
      <InterviewCallBar v-if="interview" :call="call" :seconds="seconds" :terminal="!!terminal || closed" />
      <header v-else class="wb-header">
        <div class="wb-header-left">
          <InterviewBrand :section="entry_source === 'report' ? '复盘练习' : '实战练习'" />
          <button class="btn btn-sm return-btn" :disabled="submitting" aria-label="← 返回" @click="emit('leave')">
            <ArrowLeft />返回
          </button>
        </div>
        <LiquidSwitch
          v-if="!mode_locked"
          v-model="mode"
          :disabled="locked || running"
          :options="{ code: '代码实战', vibe: 'Vibe Coding' }"
          aria-label="练习模式切换"
        />
      </header>
      <p v-if="error || tooLong" role="alert" class="wb-error">
        {{ error || '代码超过 12,000 字符，请缩短后再运行或提交。' }}
      </p>
      <main id="wbMain" class="wb-main">
        <aside id="leftPane" class="pane-left" :style="{ width: ratio + '%' }">
          <div class="problem-title-bar">
            <span v-if="interview" class="card-tag">{{ mode === 'vibe' ? 'Vibe Coding' : '独立编程' }}</span>
            <h1 class="problem-title-text">{{ task.title.replace(/^Python\s*·\s*/i, '') }}</h1>
          </div>
          <div class="problem-meta">
            <span class="meta-chip">Python 3</span>
            <code class="meta-chip">{{ signature }}</code>
            <span class="meta-chip">单次运行限时8秒</span>
          </div>
          <div class="problem-body">
            <p
              v-if="!call?.active && challenge.challenge_brief && !task.prompt.startsWith(challenge.challenge_brief)"
              class="wb-ask"
            >
              面试官 · {{ challenge.challenge_brief }}
            </p>
            <p v-for="line in task.prompt.split('\n')" :key="line">
              <template v-for="(token, index) in line.split(/(\*\*[^*]+\*\*|`[^`]+`)/g)" :key="index">
                <strong v-if="token.startsWith('**')">{{ token.slice(2, -2) }}</strong>
                <code v-else-if="token.startsWith('`')">{{ token.slice(1, -1) }}</code>
                <template v-else>{{ token }}</template>
              </template>
            </p>
          </div>
          <template v-if="task.input_description || specs?.[0]"
            ><h2 class="spec-heading">输入描述</h2>
            <div class="spec-box">{{ task.input_description || specs?.[0] }}</div></template
          >
          <template v-if="task.output_description || specs?.[1]"
            ><h2 class="spec-heading">输出描述</h2>
            <div class="spec-box">{{ task.output_description || specs?.[1] }}</div></template
          >
          <section v-for="(sample, index) in task.examples" :key="index" class="sample-group">
            <div class="sample-heading-row">
              <h2 class="sample-heading">样例 {{ index + 1 }}</h2>
              <button class="btn btn-sm" :disabled="locked || running" @click="fill(index)">填入测试</button>
            </div>
            <div class="sample-box">
              <div
                v-for="(value, label) in { 输入: sample.input, 输出: sample.expected }"
                :key="label"
                class="sample-part"
              >
                <div class="sample-part-label">
                  {{ label }}<CopyButton :text="JSON.stringify(value)" @failed="copyFailed" />
                </div>
                <pre class="sample-pre">{{ JSON.stringify(value) }}</pre>
              </div>
            </div>
          </section>
        </aside>
        <div
          class="splitter-v"
          role="separator"
          tabindex="0"
          aria-label="左右调整题面宽度"
          aria-orientation="vertical"
          :aria-valuenow="Math.round(ratio)"
          @keydown="stepPane($event, true)"
          @pointerdown.prevent="resize($event, true)"
        />
        <section id="rightPane" class="pane-right">
          <div id="rightToolbar" class="right-toolbar">
            <div class="toolbar-group">
              <LiquidSwitch
                v-if="mode === 'vibe'"
                v-model="pane"
                :options="{ code: '写码', vibe: 'Vibe' }"
                aria-label="写码与 Vibe 切换"
              />
              <button
                v-if="!locked && beforeProposal?.after === source"
                class="btn btn-sm"
                :disabled="running"
                @click="undoProposal"
              >
                撤销应用
              </button>
              <button
                class="btn btn-sm tool-icon"
                :title="dark ? '日间模式' : '夜间模式'"
                :aria-label="dark ? '日间模式' : '夜间模式'"
                @click="toggleTheme"
              >
                <component :is="dark ? Sun : Moon" />
              </button>
              <button
                class="btn btn-sm tool-icon"
                aria-label="保存当前代码"
                title="保存当前代码 (Ctrl+S)"
                @click="save"
              >
                <Save />
              </button>
              <button
                class="btn btn-sm tool-icon"
                aria-label="恢复上次保存代码"
                title="恢复上次保存代码"
                :disabled="locked || checkpoint === null"
                @click="restore"
              >
                <RotateCcw />
              </button>
            </div>
            <div class="toolbar-group">
              <template v-if="!terminal && !closed">
                <button
                  class="btn btn-sm"
                  title="只运行当前输入 (Ctrl + Enter)"
                  :disabled="running || submitting || tooLong"
                  @click="run()"
                >
                  <Play />{{ running ? '运行中…' : '调试运行' }}
                </button>
                <button
                  class="btn btn-sm btn-primary"
                  :disabled="running || submitting || tooLong"
                  @click="modal = 'submit'"
                >
                  {{ submitting ? '提交中…' : interview ? '提交面试官' : '提交' }}
                </button>
                <button v-if="interview" class="btn btn-sm" :disabled="submitting" @click="modal = 'skip'">
                  回到面试
                </button>
              </template>
              <template v-else>
                <span class="field-label">{{
                  closed ? '已结束' : terminal?.status === 'skipped' ? '已跳过' : '已提交'
                }}</span>
                <button v-if="interview" class="btn btn-sm" @click="emit('leave')">回到面试</button>
              </template>
            </div>
          </div>
          <div id="rightTop" ref="stage" class="right-top-stage">
            <CodeEditor
              v-show="pane === 'code'"
              v-model="source"
              workbench
              :readonly="locked"
              @save="save"
              @run="run()"
            />
            <VibeCodingPanel
              v-if="mode === 'vibe'"
              v-show="pane === 'vibe'"
              v-model:quota="vibeQuota"
              :operation="operation"
              :source="source"
              :last-run="stale ? null : result"
              :demo-available="task.offline_demo_available"
              :disabled="running || submitting || closed || tooLong"
              :terminal="!!terminal || closed"
              @conflict="handleConflict"
              :practice="practice"
              @accept="accept"
              @failed="copyFailed"
            />
          </div>
          <div
            class="splitter-h"
            role="separator"
            tabindex="0"
            aria-label="上下调整评测面板高度"
            aria-orientation="horizontal"
            :aria-valuenow="runnerHeight"
            aria-valuemin="168"
            :aria-valuemax="Math.max(runnerHeight, (stage?.parentElement?.clientHeight || 0) - 185)"
            @keydown="stepPane($event, false)"
            @pointerdown.prevent="resize($event, false)"
          />
          <WorkbenchRunner
            v-model:tab="tab"
            v-model:input="input"
            v-model:expected="expected"
            :terminal="!!terminal || closed"
            :style="{ height: runnerHeight + 'px' }"
            :result="result"
            :scope="scope"
            :stale="stale"
            :busy="running || locked || tooLong"
            :example-count="task.examples.length"
            :example="task.examples[0]"
            @dismiss-invalid="invalid = ''"
            @run="run"
            :invalid="invalid"
          />
        </section>
      </main>
      <Transition name="modal">
        <dialog
          v-if="modal"
          ref="confirmation"
          class="modal-backdrop"
          aria-labelledby="wb-confirm"
          @cancel.prevent="!submitting && (modal = null)"
          v-on="modalBackdrop.listeners"
        >
          <div class="modal-card">
            <h3 id="wb-confirm" class="modal-title">
              {{ modal === 'skip' ? '确认直接回到面试？' : interview ? '确认提交给面试官？' : '确认提交本题？' }}
            </h3>
            <p class="modal-desc">
              {{
                modal === 'skip'
                  ? '会结束本题并返回面试。当前代码不会交给面试官，本页自动草稿将清除。'
                  : interview
                    ? '提交后将运行完整评测并把本次结果发回面试场，当前挑战将结束。'
                    : practice
                      ? '将运行全部用例并单独保存本次成绩。提交后仍可修改代码、切换模式并再次提交。'
                      : '提交后将运行全部用例并保存正式成绩，确认当前代码已准备就绪？'
              }}
            </p>
            <p v-if="modal === 'submit' && stale" class="modal-desc">代码或输入已经修改，当前显示的结果来自修改前。</p>
            <div class="modal-actions">
              <button class="btn btn-sm" autofocus :disabled="submitting" @click="modal = null">取消</button>
              <button
                class="btn btn-sm"
                :class="modal === 'skip' ? 'btn-danger' : 'btn-primary'"
                :disabled="submitting"
                @click="finish()"
              >
                {{ submitting ? '提交中…' : modal === 'skip' ? '确认回到面试' : '确认提交' }}
              </button>
            </div>
          </div>
        </dialog>
      </Transition>
    </div>
  </Teleport>
</template>

<style scoped>
.wb-root dialog.modal-backdrop {
  width: 100%;
  max-width: none;
  height: 100%;
  max-height: none;
  margin: 0;
  border: 0;
  color: var(--text);
}
.wb-root dialog.modal-backdrop::backdrop {
  background: transparent;
}
.wb-root dialog .modal-card {
  max-height: 100%;
  overflow: auto;
}
.wb-root dialog button:focus-visible {
  outline: 2px solid var(--lz-focus);
  outline-offset: 3px;
}
@media (max-width: 660px) {
  /* 手机上题面按全文展开，整页往下滚到编辑器，不在一个小窗里看题。 */
  .wb-root .wb-main .pane-left {
    height: auto;
    flex: none;
  }
  .wb-root .wb-main .pane-right {
    min-height: 520px;
  }
  .wb-root .wb-main .pane-right:has(.vibe-panel) {
    min-height: 600px;
  }
  .wb-root .wb-main .pane-right:has(.vibe-panel) :deep(.runner-pane) {
    max-height: calc(100% - 378px);
  }
}
</style>
