<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue';
import { ArrowRight, Check, X } from 'lucide-vue-next';
import { api, type MiniAgentLab, type LabRunResult } from '../api';
import { uid } from './model';
import { reviewError } from './reviewError';
import CodeEditor from '../components/CodeEditor.vue';
import RichText from './RichText.vue';
const props = defineProps<{ mid: string; turn: string; taskId: string; elective?: boolean }>();
const emit = defineEmits<{ done: []; close: [] }>();
const lab = ref<MiniAgentLab>(),
  answer = ref(''),
  busy = ref(false),
  error = ref(''),
  result = ref<LabRunResult>();
const dialog = ref<HTMLDialogElement>();
const outcome = ref<HTMLElement>();
const submitButton = ref<HTMLButtonElement>();
const closeButton = ref<HTMLButtonElement>();
function leaveEditor(event: KeyboardEvent) {
  if (event.isComposing || busy.value || result.value) return;
  // Tab和Shift+Tab在代码区调整缩进，按Esc先移出代码区，避免关闭复测或直接交卷。
  event.preventDefault();
  const submit = submitButton.value;
  (submit && !submit.disabled ? submit : closeButton.value)?.focus();
}
const storageKey = computed(() => 'lz.independent.' + props.mid + '.' + props.turn + '.' + props.taskId);
watch([dialog, () => props.taskId], ([panel, id]) => {
  if (!panel || !id) return;
  panel.showModal();
  void loadTask();
});
async function loadTask() {
  error.value = '';
  try {
    const tasks = (await api.listLabs()).labs;
    const task = tasks.find((t) => t.id === props.taskId && t.independent_retest);
    if (!task) throw new Error('原来那道复测题用不了了。');
    lab.value = task;
    answer.value = sessionStorage.getItem(storageKey.value) ?? task.starter;
  } catch (e) {
    error.value = reviewError(e);
  }
}
watch(
  answer,
  (s) => {
    if (!lab.value || result.value) return;
    if (s !== sessionStorage.getItem(storageKey.value)) sessionStorage.removeItem(storageKey.value + '.request');
    sessionStorage.setItem(storageKey.value, s);
  },
  { flush: 'sync' },
);
async function submit() {
  if (busy.value || result.value || !lab.value) return;
  busy.value = true;
  error.value = '';
  try {
    const key = storageKey.value + '.request';
    const requestId = sessionStorage.getItem(key) || uid();
    sessionStorage.setItem(key, requestId);
    result.value = await api.runLab(
      lab.value.id,
      answer.value,
      props.mid,
      false,
      undefined,
      true,
      props.turn,
      requestId,
      props.elective,
    );
    sessionStorage.removeItem(key);
    sessionStorage.removeItem(storageKey.value);
    await nextTick();
    outcome.value?.focus({ preventScroll: true });
    outcome.value?.scrollIntoView({ block: 'nearest', behavior: 'instant' });
  } catch (e) {
    error.value = reviewError(e);
  } finally {
    busy.value = false;
  }
}
function close() {
  if (busy.value) return;
  dialog.value?.close();
  if (result.value) emit('done');
  else emit('close');
}
</script>
<template>
  <dialog ref="dialog" class="retest" aria-label="独立复测" @cancel.prevent="close">
    <div class="lz-split">
      <h2>独立复测</h2>
      <button ref="closeButton" aria-label="关闭复测" :disabled="busy" @click="close"><X /></button>
    </div>
    <p class="lz-note">
      独立复测没有提示，也不能让AI帮忙，只算第一次提交。
    </p>
    <template v-if="!lab">
      <div v-if="error" role="alert" class="lz-error">
        {{ error }}
        <button class="lz-link" @click="loadTask">重新读取题目</button>
      </div>
      <p class="lz-note" role="status" v-else>正在读取复测题…</p>
    </template>
    <template v-if="lab">
      <h3>{{ lab.title.replace(/^独立复测\s*·\s*/, '') }}</h3>
      <div class="task-text"><RichText :text="lab.prompt" /></div>
      <div class="retest-editor" @keydown.esc="leaveEditor">
        <CodeEditor v-model="answer" :readonly="!!result || busy" :min-rows="9" />
      </div>
      <p v-if="!result" class="lz-note keyboard-hint">Tab调整缩进，Esc移出代码区。</p>
      <p class="lz-error" v-if="error" role="alert">{{ error }}</p>
      <section v-if="result" role="status" ref="outcome" tabindex="-1">
        <h3>
          {{ result.passed ? '本题通过' : result.execution === 'completed' ? '还有未通过的用例' : '执行未完成' }}
        </h3>
        <p>{{ result.feedback }}</p>
        <p v-for="t in result.tests.filter((t) => !t.passed)">
          {{ t.name
          }}<span v-if="t.actual_preview"> · 实际 {{ t.actual_preview }}，期望 {{ t.expected_preview }}</span>
        </p>
        <button class="lz-primary" @click="close"><Check />回到原题看对比</button>
      </section>
      <button v-else ref="submitButton" class="lz-primary" @click="submit" :disabled="busy || !answer.trim()">
        {{ busy ? '正在判题…' : '提交本次复测' }}<ArrowRight />
      </button>
    </template>
  </dialog>
</template>
<style scoped>
.retest {
  margin: auto;
  max-height: 90dvh;
  width: min(920px, 94vw);
  border: 0;
  border-radius: 22px;
  color: var(--ink);
  padding: 22px;
}
.retest::backdrop {
  background: #141f395c;
  backdrop-filter: blur(4px);
}
.retest h3 {
  margin: 14px 0 8px;
}
.retest .lz-split button {
  width: 42px;
  height: 42px;
  display: grid;
  place-items: center;
  border-radius: var(--lz-control);
}
.retest .lz-split button:hover {
  background: var(--lz-tint);
}
.retest section {
  border-radius: var(--lz-control);
  background: var(--lz-tint);
  padding: 14px;
  font-size: 14px;
  overflow-wrap: anywhere;
  scroll-margin-block: 8px;
}
.retest section h3 {
  margin-top: 0;
}
.retest section button {
  margin-top: 12px;
}
.retest section:focus-visible {
  outline: 2px solid var(--lz-focus);
}
.task-text {
  white-space: pre-line;
  font-size: 14px;
}
.retest-editor {
  height: 38dvh;
  margin: 18px 0;
  border: 1px solid var(--line);
  border-radius: 12px;
  overflow: hidden;
}
.retest-editor :deep(.code-editor),
.retest-editor :deep([aria-hidden='true']) {
  font-family: Consolas, 'Cascadia Code', monospace;
  font-size: 14px;
  line-height: 23px;
  padding-block: 12px;
  border: 0;
  border-radius: 0;
}
.retest-editor :deep(.text-body) {
  color: #e6edfc;
  font-size: 12px;
}
.retest .retest-editor :deep(textarea.code-editor) {
  /* 弹窗里输入框的外边距会让代码比行号低一截。 */
  margin: 0;
  border-radius: 0;
  height: 100%;
  min-width: 0;
  resize: none;
  background: #131b2c;
  color: #eff5ff;
  box-shadow: none;
  white-space: pre;
}
.retest-editor :deep([aria-hidden='true']) {
  background: #182235;
  color: #adbbcf;
}
.retest-editor :deep(.code-editor:focus) {
  outline: 2px solid #688df8;
  outline-offset: -2px;
}
.retest > button {
  margin-top: 12px;
}
.keyboard-hint {
  margin-top: -6px;
}
@media (max-width: 600px) {
  .retest {
    padding: 14px 16px 18px;
  }
  .retest-editor {
    height: clamp(170px, 28dvh, 240px);
    margin: 14px 0;
  }
  .retest .lz-primary {
    width: 100%;
  }
}
</style>
