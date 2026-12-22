<script setup lang="ts">
import { computed, ref } from 'vue';
import type { WorkbenchRun } from '../workbench';
import LiquidSwitch from './LiquidSwitch.vue';

const props = defineProps<{
  result: WorkbenchRun | null;
  invalid: string;
  terminal: boolean;
  scope: 'input' | 'samples' | 'full' | 'submitted';
  busy: boolean;
  stale: boolean;
  exampleCount: number;
  example?: { input: unknown[]; expected?: unknown };
}>();
const emit = defineEmits<{ 'dismiss-invalid': []; run: [scope: 'samples' | 'full'] }>();
const input = defineModel<string>('input', { required: true });
const expected = defineModel<string>('expected', { required: true });
const tab = defineModel<'cases' | 'result'>('tab', { required: true });
const previous = ref<{ input: string; expected: string }>();
function useExample() {
  if (!props.example) return;
  previous.value = { input: input.value, expected: expected.value };
  input.value = JSON.stringify(props.example.input);
  expected.value = JSON.stringify(props.example.expected) ?? '';
  emit('dismiss-invalid');
  tab.value = 'cases';
}
function restoreInput() {
  if (!previous.value) return;
  input.value = previous.value.input;
  expected.value = previous.value.expected;
  previous.value = undefined;
  emit('dismiss-invalid');
}
const labels: Record<string, string> = {
  AC: '通过',
  WA: '解答错误',
  CE: '语法错误',
  RE: '执行出错',
  TLE: '超出时间限制',
  OLE: '输出超限',
  OK: '已运行，未判分',
};
const scopeName = computed(() =>
  props.scope === 'submitted'
    ? '正式提交'
    : props.scope === 'samples'
      ? '公开样例'
      : props.scope === 'full'
        ? '完整试判 · 尚未提交'
        : '当前输入',
);
const verdict = computed(() => (props.invalid ? 'INPUT' : (props.result?.verdict ?? '')));
const successful = computed(() => verdict.value === 'AC');
const tested = computed(() => !props.invalid && props.result?.execution === 'completed');
</script>

<template>
  <div id="runnerPane" class="runner-pane">
    <div class="runner-tabs">
      <LiquidSwitch v-model="tab" tabs :options="{ cases: '测试用例', result: '运行结果' }" aria-label="评测面板" />
      <div class="test-tools" v-if="!terminal">
        <button v-if="previous" class="btn btn-sm" :disabled="busy" @click="restoreInput">恢复输入</button>
        <button class="btn btn-sm" :disabled="busy || !exampleCount" @click="emit('run', 'samples')">
          运行全部样例 ({{ exampleCount }})
        </button>
        <button class="btn btn-sm" :disabled="busy" @click="emit('run', 'full')">完整试判</button>
      </div>
    </div>
    <div id="runnerBody" class="runner-body" :class="{ 'is-fixed': tab === 'cases' }" aria-live="polite">
      <div v-if="tab === 'cases'" class="case-grid">
        <label class="case-col"
          ><span class="field-label">当前输入 · JSON参数数组</span>
          <textarea v-model="input" class="case-json" spellcheck="false" :readonly="terminal" />
        </label>
        <label class="case-col"
          ><span class="field-label">期望输出 · 留空仅运行</span>
          <textarea
            v-model="expected"
            class="case-json"
            spellcheck="false"
            :readonly="terminal"
            placeholder="可选，输入合法的JSON"
          />
        </label>
      </div>
      <template v-else-if="invalid || result">
        <div v-if="stale && !invalid" role="status" class="stale-note">代码或输入已修改，以下是修改前的结果。请重新运行。</div>
        <div class="verdict-card" :class="stale || verdict === 'OK' ? 'warn' : successful ? 'ac' : 'err'">
          <div class="verdict-main">
            <span class="verdict-code">{{ invalid ? '输入有误' : labels[verdict] }}</span>
            <span class="verdict-label">{{ invalid ? '自定义样例' : scopeName }}</span>
          </div>
          <span v-if="tested && result?.total_count" class="verdict-count"
            >通过 {{ result.passed_count }} / {{ result.total_count }}</span
          >
        </div>
        <div class="judge-note" v-if="invalid || !tested">{{ invalid || result?.feedback }}</div>
        <template v-else-if="result?.custom">
          <div class="judge-note" v-if="verdict === 'OK'">未填写期望输出，仅展示运行结果，不判断对错。</div>
          <div class="judge-note" v-else-if="scope !== 'full'">只核对了{{ scopeName }}，完整试判还会运行隐藏用例。</div>
          <details
            v-for="(item, i) in result.custom_results"
            :key="scope + i + item.name"
            :open="scope === 'input' || item.passed === false"
            class="judge-row"
          >
            <summary>
              {{ item.name || '输入' }} · {{ !item.has_expected ? '仅运行' : item.passed ? '通过' : '结果不符' }}
            </summary>
            <div class="judge-values">
              <div>
                <div class="field-label">实际输出{{ item.actual_truncated ? '（已截断）' : '' }}</div>
                <pre class="result-box mono">{{
                  item.actual_truncated ? item.actual : JSON.stringify(item.actual)
                }}</pre>
              </div>
              <div v-if="item.has_expected">
                <div class="field-label">期望输出</div>
                <pre class="result-box mono">{{ JSON.stringify(item.expected) }}</pre>
              </div>
            </div>
          </details>
        </template>
        <template v-else-if="result">
          <div class="judge-note" v-if="result.hidden_summary?.total">
            隐藏用例通过 {{ result.hidden_summary.passed }} / {{ result.hidden_summary.total }}。{{
              !result.passed ? '检查边界条件，修改后再试。' : ''
            }}
          </div>
          <details class="judge-row" v-for="t in result.tests" :key="t.name" :open="!t.not_run && !t.passed">
            <summary>{{ t.name }} · {{ t.not_run ? '未运行' : t.passed ? '通过' : '结果不符' }}</summary>
            <div v-if="!t.not_run && t.expected_preview != null && t.actual_preview != null" class="check-values">
              <div>预期输出<pre class="result-box mono">{{ t.expected_preview }}</pre></div>
              <div>实际输出<pre class="result-box mono">{{ t.actual_preview }}</pre></div>
            </div>
            <small v-else>{{ t.not_run ? '执行未完成，没有可供比较的输出。' : '旧记录未保存输出，不会自动重新执行。' }}</small>
          </details>
        </template>
        <div v-if="invalid && !terminal">
          <button v-if="example" class="btn btn-sm" :disabled="busy" @click="useExample">填入公开样例</button>
          <button v-if="result" class="btn btn-sm" @click="emit('dismiss-invalid')">查看上次结果</button>
        </div>
      </template>
      <p v-else-if="terminal" class="vibe-empty">本次实战已结束，没有可展示的运行结果。</p>
      <p v-else class="vibe-empty">调试当前输入、运行全部公开样例，或完整试判。只有提交会写入正式成绩。</p>
    </div>
  </div>
</template>

<style scoped>
.runner-tabs {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  min-height: 38px;
  height: auto;
}
.test-tools {
  display: flex;
  gap: 7px;
  flex-wrap: wrap;
  margin-left: auto;
}
@media (max-width: 370px) {
  .runner-pane .runner-tabs {
    height: auto;
    flex: 0 0 auto;
    padding-block: 6px;
  }
  .test-tools {
    width: 100%;
    justify-content: flex-end;
  }
}
.judge-note,
.stale-note {
  padding: 8px 2px;
  font-size: 13px;
  color: var(--text-2);
}
.stale-note {
  color: var(--warn);
}
.check-values { display: grid; gap: 8px; grid-template-columns: repeat(auto-fit,minmax(min(100%,180px),1fr)); }
.check-values pre { white-space: pre-wrap; overflow-wrap: anywhere; }
.judge-row {
  padding: 8px 4px;
  border-bottom: 1px solid var(--border);
  font-size: 13px;
}
.judge-values {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(min(100%, 210px), 1fr));
  gap: 9px;
  margin-top: 8px;
}
.judge-values pre.result-box {
  height: auto;
  min-height: 44px;
  max-height: 160px;
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  overflow: auto;
}
</style>
