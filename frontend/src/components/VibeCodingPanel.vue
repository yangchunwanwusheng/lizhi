<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from 'vue';
import { api, HttpError } from '../api';
import {
  workbenchProposalDraftKey,
  type ProposalIntent,
  type ProposalRequest,
  type VibeQuota,
  type WorkbenchOperation,
  type WorkbenchRun,
} from '../workbench';
import CopyButton from './CopyButton.vue';

const props = defineProps<{
  operation: WorkbenchOperation;
  source: string;
  lastRun: WorkbenchRun | null;
  demoAvailable: boolean;
  disabled: boolean;
  terminal: boolean;
  practice?: boolean;
}>();
const emit = defineEmits<{ accept: [id: string, before: string, after: string]; failed: []; conflict: [cause: HttpError] }>();
type Turn = {
  instruction: string;
  attached: boolean;
  intent?: ProposalIntent;
  advice?: boolean;
  summary?: string;
  source?: string;
  base?: string;
  diff?: string;
  id?: string;
  error?: string;
  demo?: boolean;
};
const key = workbenchProposalDraftKey(props.operation.mission_id, props.operation.challenge_id);
function restore<T>(suffix: string, empty: T): T {
  try {
    const data = JSON.parse(sessionStorage.getItem(key + suffix) || 'null');
    if (suffix)
      return Array.isArray(data) ? (data.filter((t) => t && typeof t.instruction === 'string') as T) : empty;
    return data?.mission_id === props.operation.mission_id &&
      data?.challenge_id === props.operation.challenge_id &&
      typeof data?.instruction === 'string' &&
      typeof data?.source === 'string'
      ? data
      : empty;
  } catch {
    return empty;
  }
}
function restoreQuick(): { quick: true; draft: string } | null {
  try {
    const data = JSON.parse(sessionStorage.getItem(key + ':quick') || 'null');
    return data?.quick === true && typeof data?.draft === 'string' ? data : null;
  } catch {
    return null;
  }
}
const pending = ref(restore<ProposalRequest | null>('', null));
const pendingQuick = ref<{ quick: true; draft: string } | null>(pending.value ? restoreQuick() : null);
const turns = ref(restore<Turn[]>(':turns', []));
const instruction = ref(
  pending.value ? (pendingQuick.value ? pendingQuick.value.draft : pending.value.instruction) : '',
);
const offline = ref(pending.value?.allow_offline_demo || false);
const busy = ref(false);
const quota = defineModel<VibeQuota>('quota');
const exhausted = computed(() => !pending.value && !offline.value && quota.value?.remaining === 0);
const canSend = computed(() => !busy.value && !props.disabled && !exhausted.value &&
  (!!pending.value || (!props.terminal && !!instruction.value.trim())));
const canQuickAsk = computed(() => !busy.value && !props.disabled && !exhausted.value && !pending.value && !props.terminal);
const quickPrompts = [
  { label: '解释代码', instruction: '请解释当前代码的核心逻辑与潜在风险，不要修改代码。' },
  { label: '看看边界', instruction: '请只列出当前代码容易忽略的边界条件和易错点，不要修改代码。' },
  { label: '建议测试', instruction: '请基于当前代码和公开样例，建议 2-3 组有区分度的测试输入，不要修改代码。' },
] as const;
const stream = ref<HTMLElement>();
const inputHeight = ref(66);
function adjustInput(handle: HTMLElement, height: number) {
  const panel = handle.parentElement!;
  const style = getComputedStyle(panel);
  const available = panel.clientHeight - parseFloat(style.paddingTop) - parseFloat(style.paddingBottom);
  inputHeight.value = Math.max(60, Math.min(height, available * 0.6));
}

function dragInput(event: PointerEvent) {
  const handle = event.currentTarget as HTMLElement;
  const initial = handle.nextElementSibling!.getBoundingClientRect().height;
  handle.setPointerCapture(event.pointerId);
  handle.classList.add('dragging');
  handle.onpointermove = (move) => adjustInput(handle, initial + event.clientY - move.clientY);
  handle.onlostpointercapture = () => {
    handle.onpointermove = null;
    handle.classList.remove('dragging');
  };
}

function stepInput(event: KeyboardEvent) {
  if (event.key !== 'ArrowUp' && event.key !== 'ArrowDown') return;
  event.preventDefault();
  const handle = event.currentTarget as HTMLElement;
  adjustInput(
    handle,
    handle.nextElementSibling!.getBoundingClientRect().height + (event.key === 'ArrowUp' ? 16 : -16),
  );
}

let disposed = false;
onBeforeUnmount(() => (disposed = true));

async function scrollEnd() {
  await nextTick();
  if (stream.value) stream.value.scrollTop = stream.value.scrollHeight;
}

onMounted(scrollEnd);

function request(override?: { instruction: string; intent: ProposalIntent }): ProposalRequest {
  const run = props.lastRun;
  const text = (override?.instruction ?? instruction.value).trim();
  const intent: ProposalIntent = override?.intent ?? 'code';
  return {
    ...props.operation,
    source: props.source,
    request_id: crypto.randomUUID(),
    instruction: text,
    intent,
    allow_offline_demo: offline.value,
    history: turns.value
      .filter((t) => t.id)
      .slice(-12)
      .map((t) => ({
        instruction: t.instruction,
        summary: (t.summary || '').slice(0, 1000),
      })),
    last_run_result:
      run && !run.passed && run.verdict !== 'OK'
        ? {
            feedback: run.feedback.slice(0, 300),
            failed_public_tests: run.tests
              .filter((t) => !t.passed)
              .slice(0, 12)
              .map((t) => t.name.slice(0, 120)),
          }
        : undefined,
  };
}

const storageError = ref(false);
function storeDraft(name: string, value: unknown) {
  try {
    sessionStorage.setItem(name, JSON.stringify(value));
  } catch {
    storageError.value = true;
  }
}

async function askQuick(prompt: string, intent: ProposalIntent = 'advice') {
  if (!canQuickAsk.value) return;
  await propose({ instruction: prompt, intent });
}

async function propose(override?: { instruction: string; intent: ProposalIntent }) {
  const isNewQuick = !!override;
  const isQuick = isNewQuick || Boolean(pending.value && pendingQuick.value);
  if (isNewQuick ? !canQuickAsk.value : !canSend.value) return;
  const savedInput = pending.value && pendingQuick.value ? pendingQuick.value.draft : instruction.value;
  const payload = pending.value || request(override);
  pending.value = payload;
  storeDraft(key, payload);
  if (isQuick) {
    pendingQuick.value = { quick: true, draft: savedInput };
    storeDraft(key + ':quick', pendingQuick.value);
  } else {
    pendingQuick.value = null;
    sessionStorage.removeItem(key + ':quick');
    instruction.value = '';
  }
  busy.value = true;
  const turn: Turn = {
    instruction: payload.instruction,
    intent: payload.intent ?? 'code',
    attached: !!payload.last_run_result,
  };
  turns.value.push(turn);
  void scrollEnd();
  try {
    let result = await api.proposeWorkbench(payload);
    if (result.vibe_quota) quota.value = result.vibe_quota;
    for (let poll = 0; result.status === 'in_progress' && poll < 30; poll++) {
      await new Promise((resolve) => setTimeout(resolve, 2000));
      if (disposed) return;
      result = await api.proposeWorkbench(payload);
      if (result.vibe_quota) quota.value = result.vibe_quota;
    }
    if (disposed) return;
    if (result.status === 'in_progress') {
      turn.error = '提案仍在生成，请稍后回查。';
      return;
    }
    pending.value = null;
    if (result.status === 'proposed' && result.ast_valid && result.source && result.proposal_id) {
      Object.assign(turn, {
        id: result.proposal_id,
        source: result.source,
        base: result.base_source ?? payload.source,
        diff: result.unified_diff,
        summary: result.summary,
        demo: result.provider_status === 'offline_demo',
      });
    } else if (result.status === 'advised' && result.summary) {
      Object.assign(turn, {
        id: result.advice_id || 'advice',
        advice: true,
        summary: result.summary,
        demo: result.provider_status === 'offline_demo',
      });
    } else if (payload.intent === 'advice' && ['no_change', 'invalid_proposal'].includes(result.status)) {
      if (!isQuick && !instruction.value) instruction.value = payload.instruction;
      turn.error = '模型未返回可用的文字建议。';
    } else if (result.status === 'interrupted_unknown') {
      if (!isQuick && !instruction.value) instruction.value = payload.instruction;
      turn.error = '模型服务中断，本次用量待确认。代码没有改变，可稍后重新生成。';
    } else {
      if (!isQuick && !instruction.value) instruction.value = payload.instruction;
      turn.error =
        result.status === 'unconfigured'
          ? '模型服务尚未配置。' + (props.demoAvailable ? '可勾选离线演示后重试。' : '')
          : result.status === 'ast_rejected'
            ? '提案未通过沙盒语法校验，请调整需求。'
            : result.status === 'no_change'
              ? result.message || '提案没有改动当前代码，也没有补充说明。'
              : result.status.includes('budget')
                ? '模型调用额度不足，请稍后再试。'
                : '暂时无法生成有效代码，请调整需求后重试。';
    }
  } catch (cause) {
    const status = cause instanceof Error && 'status' in cause ? Number(cause.status) : 0;
    if (status && status < 500) {
      pending.value = null;
      if (!isQuick && !instruction.value) instruction.value = payload.instruction;
    }
    if (props.practice && cause instanceof HttpError && status === 409) {
      turn.error = cause.message;
      if (cause.workbenchClosed) emit('conflict', cause);
      return;
    }
    if (cause instanceof HttpError && cause.vibeQuota) {
      quota.value = cause.vibeQuota;
      if (!isQuick) instruction.value ||= payload.instruction;
      turn.error = cause.message;
      return;
    }
    turn.error =
      status === 429 || status === 402
        ? '模型调用额度不足，请稍后再试。'
        : pending.value
          ? '暂时无法连接服务，可回查本次提案。'
          : '提案请求未通过，请检查挑战状态与可用额度。';
  } finally {
    if (!disposed) {
      if (!pending.value) {
        pendingQuick.value = null;
        sessionStorage.removeItem(key);
        sessionStorage.removeItem(key + ':quick');
        if (isQuick) instruction.value = savedInput;
      } else {
        instruction.value = isQuick ? savedInput : payload.instruction;
      }
      turns.value[turns.value.length - 1] = { ...turn };
      busy.value = false;
      if (turn.source || turn.advice) {
        // 先看本次方案的摘要和差异入口，避免长代码直接把用户带到应用按钮。
        void nextTick(() => {
          const list = stream.value;
          const card = list?.lastElementChild;
          if (list && card) list.scrollTop += card.getBoundingClientRect().top - list.getBoundingClientRect().top;
        });
      } else void scrollEnd();
      storeDraft(key + ':turns', turns.value.slice(-32));
    }
  }
}
</script>

<template>
  <section class="vibe-panel" aria-label="编码助手">
    <p v-if="storageError" role="alert">浏览器存储空间不足，请在离开前复制提案。</p>
    <div ref="stream" class="vibe-stream" aria-live="polite">
      <p v-if="!turns.length" class="vibe-empty">
        描述要改的逻辑或想验证的边界。生成代码会把当前草稿和可见的失败现象交给助手。提供方案后会记录使用过帮助。
      </p>
      <template v-for="(turn, index) in turns" :key="index">
        <div class="vibe-user">{{ turn.instruction }}<small v-if="turn.attached">已附带最近一次运行结果</small></div>
        <div v-if="turn.error" class="vibe-box failure">{{ turn.error }}</div>
        <div v-else-if="turn.advice && turn.summary" class="vibe-box vibe-advice">
          <div class="field-label">
            {{ turn.demo ? '离线演示' : 'AI' }} · 文字建议
            <CopyButton :text="turn.summary" :disabled="disabled && !terminal" @failed="emit('failed')" />
          </div>
          <p class="vibe-summary">{{ turn.summary }}</p>
          <small class="vibe-advice-note">仅文字建议，当前代码草稿未改动。</small>
        </div>
        <div v-else-if="turn.source && turn.id" class="vibe-box">
          <div class="field-label">
            {{ turn.demo ? '离线演示' : 'AI' }} · 代码建议
            <CopyButton :text="turn.source" :disabled="disabled && !terminal" @failed="emit('failed')" />
          </div>
          <p class="vibe-summary">{{ turn.summary }}</p>
          <details v-if="turn.diff" class="vibe-review">
            <summary>查看改动</summary>
            <pre class="proposal-diff mono"><span v-for="(line,i) in turn.diff.split('\n')" :key="i"
              :class="{added:line.startsWith('+'),removed:line.startsWith('-')}">{{line}}<br/></span></pre>
          </details>
          <pre class="vibe-code-box mono">{{ turn.source }}</pre>
          <div v-if="!terminal" class="vibe-apply">
            <small v-if="turn.source === source">已与编辑器一致</small>
            <small v-else-if="turn.base !== source">编辑器内容已变，请核对差异或重新生成。</small>
            <small v-else>只替换当前草稿，可撤销。应用后仍需试判。</small>
            <button
              type="button"
              class="btn btn-sm btn-primary"
              :disabled="disabled || busy || turn.base !== source || turn.source === source"
              @click="turn.base !== undefined && emit('accept', turn.id, turn.base, turn.source)"
            >
              应用到编辑器
            </button>
          </div>
        </div>
        <div v-else class="thinking">正在思考…</div>
      </template>
    </div>
    <div v-if="quota && (!terminal || pending)" class="vibe-quota" :class="{ exhausted }" role="status">
      <span>{{ practice ? '本次练习' : '本题' }}剩余 <b>{{ quota.remaining }}/{{ quota.limit }}</b> 次 AI 提示</span>
      <span v-if="exhausted">{{ practice ? '本次练习' : '本题' }} AI 提示次数已用完，可继续写码和提交</span>
      <span v-else-if="offline">离线演示不扣次数</span>
    </div>
    <div v-if="!terminal && !pending" class="vibe-quick-actions" role="group" aria-label="快捷文字咨询">
      <button
        v-for="item in quickPrompts"
        :key="item.label"
        type="button"
        class="btn btn-sm vibe-quick-btn"
        :disabled="!canQuickAsk"
        @click="askQuick(item.instruction, 'advice')"
      >
        {{ item.label }}
      </button>
    </div>
    <div
      v-if="!terminal || pending"
      class="splitter-h vibe-resize"
      role="separator"
      aria-label="上下调整输入框高度"
      tabindex="0"
      @pointerdown.prevent="dragInput"
      @keydown="stepInput"
    />
    <div v-if="!terminal || pending" class="vibe-compose" :style="{ '--input-height': inputHeight + 'px' }">
      <textarea
        v-model="instruction"
        class="vibe-textarea"
        aria-label="改动需求"
        maxlength="1500"
        :disabled="!!pending || disabled"
        placeholder="描述改动需求，Ctrl / ⌘ + Enter 发送"
        @keydown.ctrl.enter.prevent="propose()"
        @keydown.meta.enter.prevent="propose()"
      />
      <div class="vibe-controls">
        <label v-if="demoAvailable"
          ><input v-model="offline" type="checkbox" :disabled="busy || !!pending" /> 离线演示</label
        >
        <button
          class="btn btn-sm btn-primary"
          :disabled="!canSend"
          @click="propose()"
        >
          {{ busy ? '生成中…' : pending ? '回查提案' : '生成代码提案' }}
        </button>
      </div>
    </div>
  </section>
</template>

<style scoped>
.vibe-quota {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 2px 12px;
  color: var(--text-2);
  font-size: 12px;
  line-height: 1.4;
  font-variant-numeric: tabular-nums;
}
.vibe-quota.exhausted { color: var(--warn); }
.vibe-quick-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}
.vibe-quick-btn {
  font-size: 12px;
  padding: 4px 10px;
}
.vibe-advice .vibe-summary {
  white-space: pre-wrap;
}
.vibe-advice-note {
  display: block;
  margin-top: 6px;
  color: var(--text-2);
  font-size: 12px;
}
.vibe-apply {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 10px;
  margin-top: 10px;
}
.vibe-apply small {
  color: var(--text-2);
}
.vibe-review {
  margin: 10px 0;
}
.vibe-review summary {
  cursor: pointer;
  font-size: 13px;
  padding: 5px 0;
}
.vibe-review summary:focus-visible {
  outline-offset: 1px;
}
.vibe-stream .vibe-user,
.vibe-stream .vibe-box {
  overflow-wrap: anywhere;
}
.proposal-diff {
  font-size: 12px;
  line-height: 1.6;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
}
.proposal-diff .added {
  color: #197651;
}
.proposal-diff .removed {
  color: #b53533;
}
:global(.wb-root.dark) .proposal-diff .added {
  color: #84eeac;
}
:global(.wb-root.dark) .proposal-diff .removed {
  color: #ffaca6;
}
</style>
