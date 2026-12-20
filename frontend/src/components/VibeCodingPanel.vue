<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref } from 'vue';
import { api } from '../api';
import {
  workbenchProposalDraftKey,
  type ProposalRequest,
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
}>();
const emit = defineEmits<{ accept: [id: string, before: string, after: string]; failed: [] }>();
type Turn = {
  instruction: string;
  attached: boolean;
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
const pending = ref(restore<ProposalRequest | null>('', null));
const turns = ref(restore<Turn[]>(':turns', []));
const instruction = ref(pending.value?.instruction || '');
const offline = ref(pending.value?.allow_offline_demo || false);
const busy = ref(false);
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

function request(): ProposalRequest {
  const run = props.lastRun;
  return {
    ...props.operation,
    source: props.source,
    request_id: crypto.randomUUID(),
    instruction: instruction.value.trim(),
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

async function propose() {
  if (busy.value || props.disabled || (!pending.value && (props.terminal || !instruction.value.trim()))) return;
  const payload = pending.value || request();
  pending.value = payload;
  storeDraft(key, payload);
  busy.value = true;
  instruction.value = '';
  const turn: Turn = { instruction: payload.instruction, attached: !!payload.last_run_result };
  turns.value.push(turn);
  void scrollEnd();
  try {
    let result = await api.proposeWorkbench(payload);
    for (let poll = 0; result.status === 'in_progress' && poll < 30; poll++) {
      await new Promise((resolve) => setTimeout(resolve, 2000));
      if (disposed) return;
      result = await api.proposeWorkbench(payload);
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
    } else if (result.status === 'interrupted_unknown') {
      if (!instruction.value) instruction.value = payload.instruction;
      turn.error = '模型服务中断，本次用量待确认。代码没有改变，可稍后重新生成。';
    } else {
      turn.error =
        result.status === 'unconfigured'
          ? '模型服务尚未配置。' + (props.demoAvailable ? '可勾选离线演示后重试。' : '')
          : result.status === 'ast_rejected'
            ? '提案未通过沙盒语法校验，请调整需求。'
            : result.status === 'no_change'
              ? '提案没有改动当前代码。'
              : result.status.includes('budget')
                ? '模型调用额度不足，请稍后再试。'
                : '暂时无法生成有效代码，请调整需求后重试。';
    }
  } catch (cause) {
    const status = cause instanceof Error && 'status' in cause ? Number(cause.status) : 0;
    if (status && status < 500) pending.value = null;
    turn.error =
      status === 429 || status === 402
        ? '模型调用额度不足，请稍后再试。'
        : pending.value
          ? '暂时无法连接服务，可回查本次提案。'
          : '提案请求未通过，请检查挑战状态与可用额度。';
  } finally {
    if (!disposed) {
      if (!pending.value) sessionStorage.removeItem(key);
      else instruction.value = payload.instruction;
      turns.value[turns.value.length - 1] = { ...turn };
      busy.value = false;
      if (turn.source) {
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
        @keydown.ctrl.enter.prevent="propose"
        @keydown.meta.enter.prevent="propose"
      />
      <div class="vibe-controls">
        <label v-if="demoAvailable"
          ><input v-model="offline" type="checkbox" :disabled="busy || !!pending" /> 离线演示</label
        >
        <button
          class="btn btn-sm btn-primary"
          :disabled="busy || disabled || (!pending && !instruction.trim())"
          @click="propose"
        >
          {{ busy ? '生成中…' : pending ? '回查提案' : '生成代码提案' }}
        </button>
      </div>
    </div>
  </section>
</template>

<style scoped>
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
