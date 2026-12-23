<script setup lang="ts">
import { ref, watch } from 'vue';
import { Mic, MicOff, RotateCcw, Save } from 'lucide-vue-next';
import { useCall } from './useCall';
import { post, uid } from './model';
import { reviewError } from './reviewError';
import { readDraft, writeDraft } from './draft';
const props = defineProps<{
  mid: string;
  sid: string;
  turn: string;
  /** 换过问法时才给。和上面的题目一样就不重复。 */
  prompt?: string;
  voice: boolean;
  sampleAfter?: string | null;
  hasRetry?: boolean;
}>();
const emit = defineEmits<{ saved: [id: string] }>();
const input = ref<HTMLTextAreaElement>();
defineExpose({
  begin() {
    input.value?.focus({ preventScroll: true });
    input.value?.scrollIntoView({ behavior: 'instant', block: 'center' });
  },
});
const key = 'lz.retry.' + props.mid + '.' + props.sid + '.' + props.turn;
// 早先的键里没有场次，删除或撤回这一场时清不掉。还留着的草稿搬到新键上。
const former = 'lz.retry.' + props.mid + '.' + props.turn;
for (const tail of ['', '.attempt']) {
  const kept = readDraft(former + tail);
  if (!kept) continue;
  writeDraft(key + tail, kept);
  writeDraft(former + tail);
}
const answer = ref(readDraft(key)),
  busy = ref(false),
  error = ref(''),
  sent = ref(false),
  consent = ref(false);
const usingVoice = ref(false);
const call = useCall(
  '/api/studio/live/' + props.mid + '/' + props.sid,
  (phrase) => {
    answer.value += phrase;
  },
  () => {},
  () => {},
);
const { mic, partial, notice } = call;
call.auto.value = false;
const attempt = ref(readDraft(key + '.attempt'));
watch(
  answer,
  (v) => {
    sent.value = false;
    attempt.value = '';
    writeDraft(key + '.attempt');
    writeDraft(key, v);
  },
  { flush: 'sync' },
);
async function toggle() {
  if (mic.value) {
    call.takePartial();
    call.stop();
    return;
  }
  if (!consent.value) return;
  busy.value = true;
  try {
    usingVoice.value = await call.start(false, props.turn);
  } finally {
    busy.value = false;
  }
}
async function save() {
  if (busy.value) return;
  if (mic.value) {
    call.takePartial();
    call.stop();
  }
  if (answer.value.trim().length < 2 || answer.value.length > 8000) {
    error.value = '请将回答控制在2到8000字。';
    return;
  }
  busy.value = true;
  error.value = '';
  if (!attempt.value) {
    attempt.value = uid();
    writeDraft(key + '.attempt', attempt.value);
  }
  try {
    const saved = await post<{ id: string }>(
      '/api/studio/report/' + props.mid + '/turns/' + props.turn + '/practice',
      {
        answer: answer.value,
        request_id: attempt.value,
        interaction_mode: usingVoice.value ? 'voice' : 'text',
      },
    );
    answer.value = '';
    sent.value = true;
    usingVoice.value = false;
    emit('saved', saved.id);
  } catch (e) {
    error.value = reviewError(e);
  } finally {
    busy.value = false;
  }
}
</script>
<template>
  <div>
    <h3><RotateCcw />重新回答</h3>
    <p v-if="prompt" class="hint">{{ prompt.replaceAll('`', '') }}</p>
    <textarea
      ref="input"
      rows="3"
      v-model="answer"
      placeholder="再讲一次，试着给出具体做法和验证结果。"
      :disabled="busy"
      maxlength="8000"
      aria-label="重答内容"
    />
    <p v-if="partial" class="lz-note">{{ partial }}</p>
    <div class="lz-split">
      <button v-if="voice && !consent" class="lz-link" @click="consent = true"><Mic />口述重答</button>
      <div v-else-if="voice" class="voice-retry">
        <p class="lz-note">麦克风声音发送给百炼转写。检查后手动保存，不会自动交卷。</p>
        <button class="lz-secondary" :disabled="busy" @click="toggle">
          <component :is="mic ? MicOff : Mic" />{{ mic ? '停止收音' : '同意并开麦' }}
        </button>
      </div>
      <button class="lz-primary" :disabled="busy || (!partial && answer.trim().length < 2)" @click="save">
        <Save />保存重答
      </button>
    </div>
    <p v-if="sent" class="saved" role="status">本次重答已保留，原回答不变。</p>
    <details v-if="sampleAfter" class="retry-sample" :open="sent || hasRetry">
      <summary>{{ sent || hasRetry ? '对照表达示例' : '先自己答一次，也可以提前看示例' }}</summary>
      <p>{{ sampleAfter }}</p>
    </details>
    <p v-if="error || notice" class="lz-error" role="alert">{{ error || notice }}</p>
  </div>
</template>
<style scoped>
h3 {
  margin: 22px 0 9px;
}
textarea {
  margin: 10px 0;
}
.saved {
  font-size: 14px;
  color: var(--lz-success);
  margin-top: 9px;
}
.hint {
  color: var(--sub);
  white-space: pre-line;
}
.voice-retry {
  flex: 1 1 220px;
}
.voice-retry button {
  margin-top: 6px;
}
.retry-sample {
  background: var(--sky);
  padding: 12px 16px;
  border-radius: 12px;
}
.retry-sample p {
  margin-top: 8px;
  color: var(--ink);
}
</style>
