<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue';
import { api } from '../api';
import { ArrowRight, ChevronRight, Code2, History, Clock3, BookOpen, RotateCcw } from 'lucide-vue-next';
import {
  type PracticeEntry,
  type InterviewCallBridge,
  type WorkbenchChallenge,
  type WorkbenchHandback,
  type WorkbenchLaunch,
  type WorkbenchMode,
  type WorkbenchTask,
} from '../workbench';
import ChallengeWorkspace from './ChallengeWorkspace.vue';
import { readDraft, writeDraft } from '../product/draft';

const props = defineProps<{
  missionId: string;
  challengeId?: string;
  reportInspection?: string;
  call?: { sessionId: string; bridge: InterviewCallBridge } | null;
}>();
const emit = defineEmits<{
  open: [challengeId?: string, mission?: string];
  handback: [result: WorkbenchHandback];
  returnReport: [anchor?: string];
  returnInterview: [];
}>();
const catalog = ref<WorkbenchTask[]>([]);
// 做完一题回到目录时，下拉框停在刚才那题。
const selectedTask = ref(readDraft('lz.task'));
watch(selectedTask, (id) => writeDraft('lz.task', id));
/** 题库里的实验编号对做题的人没有用。 */
const plain = (title: string) => title.replace(/^Mini-Agent\s*实验\s*\d+\s*·\s*/, '');
const challenge = ref<WorkbenchChallenge>();
const history = ref<PracticeEntry[]>([]);
const unfinished = ref<PracticeEntry[]>([]);
const task = computed(() => catalog.value.find((t) => t.id === selectedTask.value));
function when(value: string) {
  return new Intl.DateTimeFormat('zh-CN', {
    month: 'short',
    day: 'numeric',
    hour: '2-digit',
    minute: '2-digit',
  }).format(new Date(value));
}
const mode = ref<WorkbenchMode>('code');
const loading = ref(true);
const busy = ref('');
const error = ref('');
let pendingLaunch: WorkbenchLaunch | undefined;
let read = 0;

async function restore() {
  const current = ++read;
  busy.value = '';
  const id = props.challengeId;
  const mission = props.missionId;
  loading.value = true;
  challenge.value = undefined;
  error.value = '';
  try {
    if (!id) {
      const [tasks, results] = await Promise.all([api.workbenchTasks(), api.practiceLibrary()]);
      if (current !== read) return;
      catalog.value = tasks.tasks;
      unfinished.value = results.items.filter((item) => item.status === 'open');
      history.value = results.items.filter((item) => item.status !== 'open');
      if (!catalog.value.some((task) => task.id === selectedTask.value))
        selectedTask.value = catalog.value[0]?.id || '';
      return;
    }
    const registered = await api.workbenchChallenge(mission, id);
    if (current !== read) return;
    challenge.value = registered;
  } catch (cause) {
    if (current === read) showError(cause);
  } finally {
    if (current === read) loading.value = false;
  }
}

watch(() => [props.missionId, props.challengeId], restore, { immediate: true });
onBeforeUnmount(() => {
  read += 1;
});

function showError(cause: unknown) {
  error.value = cause instanceof Error ? cause.message : '操作暂时失败';
}

async function start() {
  if (busy.value || !selectedTask.value) return;
  const current = read;
  const values = {
    mission_id: props.missionId,
    task_id: selectedTask.value,
    entry_source: 'home' as const,
    mode: mode.value,
  };
  if (
    !pendingLaunch ||
    pendingLaunch.mission_id !== values.mission_id ||
    pendingLaunch.task_id !== values.task_id ||
    pendingLaunch.mode !== values.mode
  ) {
    pendingLaunch = { ...values, challenge_id: crypto.randomUUID() };
  }
  busy.value = 'start';
  error.value = '';
  try {
    const registered = await api.registerWorkbench(pendingLaunch);
    if (current !== read) return;
    pendingLaunch = undefined;
    emit('open', registered.challenge_id);
  } catch (cause) {
    if (current === read) showError(cause);
  } finally {
    if (current === read) busy.value = '';
  }
}

function leave() {
  if (props.reportInspection || challenge.value?.entry_source === 'report')
    emit('returnReport', props.reportInspection || challenge.value?.return_to.anchor);
  else if (challenge.value?.entry_source === 'interview') emit('returnInterview');
  else emit('open');
}
</script>

<template>
  <main class="lz-board practice-library">
    <p v-if="loading" class="lz-note" role="status">正在读取练习记录…</p>
    <p v-if="error" class="lz-error" role="alert">{{ error }}</p>
    <div v-if="!loading && error && !challenge" class="lz-row">
      <button class="lz-secondary" @click="restore">重试</button>
      <button v-if="challengeId" class="lz-link" @click="leave">返回</button>
    </div>
    <template v-if="!loading && !error && !challengeId">
      <header class="lz-split">
        <h1>实战工作台</h1>
        <p class="lz-note">自主练习单独保存，不计入面试记录。</p>
      </header>
      <div class="lz-cols">
        <section class="lz-card pick-task">
          <h2><Code2 />选一道题</h2>
          <div class="config">
            <label for="wb-task"
              >练习题目
              <select id="wb-task" v-model="selectedTask">
                <option v-for="t in catalog" :key="t.id" :value="t.id">{{ plain(t.title) }}</option>
              </select>
            </label>
            <label for="wb-mode"
              >实战模式
              <select id="wb-mode" v-model="mode">
                <option value="code">独立编程</option>
                <option value="vibe">Vibe Coding</option>
              </select>
            </label>
          </div>
          <div v-if="task" class="task-preview">
            <div class="lz-split">
              <h3><BookOpen />题目预览</h3>
              <span class="lz-row"><Clock3 />建议{{ task.expected_minutes }}分钟</span>
            </div>
            <p>{{ task.prompt.replaceAll('`', '') }}</p>
          </div>
          <div class="lz-split start-practice">
            <p class="lz-note">
              {{
                mode === 'code'
                  ? '先试公开样例，再用完整试判检查边界。'
                  : '可以查看助手建议、逐处对比改动，再决定是否应用。'
              }}
            </p>
            <button class="lz-primary" :disabled="!selectedTask || !!busy" @click="start">
              {{ busy ? '正在打开…' : '开始练习' }} <ArrowRight />
            </button>
          </div>
        </section>
        <aside class="lz-stack">
          <section v-if="unfinished.length" class="lz-card">
            <h2><RotateCcw />未完成练习</h2>
            <article v-for="item in unfinished" :key="item.challenge_id" class="practice-record">
              <div>
                <strong>{{ plain(item.title) }}</strong>
                <small>{{ item.mode === 'vibe' ? 'Vibe Coding' : '独立编程' }} · {{ when(item.updated) }}</small>
              </div>
              <button class="lz-link" @click="emit('open', item.challenge_id, item.mission_id)">
                继续练习 <ArrowRight />
              </button>
            </article>
          </section>
          <section class="lz-card">
            <h2><History />自主练习记录</h2>
            <p v-if="!history.length" class="lz-note empty-practice">
              提交第一道题后，可以在这里回看代码、判题结果和助手改动。
            </p>
            <button
              v-for="item in history"
              :key="item.challenge_id"
              class="practice-record"
              @click="emit('open', item.challenge_id, item.mission_id)"
            >
              <span>
                <strong>{{ plain(item.title) }}</strong>
                <small
                  ><span :class="{ passed: item.passed }">{{
                    item.status === 'skipped' ? '已跳过' : item.passed ? '通过' : '未通过'
                  }}</span>
                  · {{ item.assisted ? '使用过助手' : item.mode === 'vibe' ? 'Vibe Coding' : '独立编程' }} ·
                  {{ when(item.updated) }}</small
                > </span
              ><ChevronRight />
            </button>
          </section>
        </aside>
      </div>
    </template>

    <ChallengeWorkspace
      v-else-if="challenge"
      :key="challenge.challenge_id"
      :challenge="challenge"
      :call="call && call.sessionId === challenge.interview_session_id ? call.bridge : null"
      @handback="emit('handback', $event)"
      @leave="leave"
    />
  </main>
</template>

<style scoped>
.config {
  display: grid;
  grid-template-columns: minmax(0, 2fr) minmax(130px, 1fr);
  gap: 14px;
  margin: 20px 0;
}
.config label {
  min-width: 0;
}
.config select {
  max-width: 100%;
}
.task-preview {
  padding: 18px 20px;
  border-radius: 16px;
  background: var(--lz-tint);
  border: 1px solid var(--line);
}
.task-preview .lz-row,
.practice-record small {
  font-size: 13px;
  color: var(--sub);
}
.task-preview p {
  margin-top: 12px;
  font-size: 15px;
  line-height: 1.9;
  white-space: pre-line;
  color: var(--ink);
}
.start-practice {
  margin-top: 20px;
}
.start-practice p {
  flex: 1 1 200px;
}
.empty-practice {
  margin-top: 16px;
}
.practice-record {
  padding: 16px 0;
  text-align: left;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  width: 100%;
  border-bottom: 1px solid var(--line);
}
.practice-record:last-child {
  border-bottom: 0;
  padding-bottom: 0;
}
.practice-record > span {
  flex: 1;
  min-width: 0;
}
.practice-record small {
  margin-top: 5px;
  display: block;
}
.practice-record .passed {
  color: var(--lz-success);
}
button.practice-record:hover {
  color: var(--blue);
}
.practice-record > svg {
  color: var(--sub);
}
@media (max-width: 600px) {
  .config {
    grid-template-columns: minmax(0, 1fr);
  }
  .lz .practice-library > header {
    flex-direction: column;
    align-items: flex-start;
    gap: 0;
  }
  .practice-library > header h1 {
    margin: 10px 0 16px;
  }
  .pick-task {
    display: flex;
    flex-direction: column;
  }
  .start-practice {
    order: 1;
    margin: 0 0 20px;
  }
  .task-preview {
    padding: 15px;
    order: 2;
  }
  .start-practice button {
    width: 100%;
  }
  .practice-library > header p {
    margin: -10px 0 18px;
  }
}
</style>
