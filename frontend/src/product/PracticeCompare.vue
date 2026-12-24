<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { ArrowRight } from 'lucide-vue-next';
import type { ReviewOriginalTurn } from '../api';
import { post } from './model';
import { reviewError } from './reviewError';

const props = defineProps<{
  mid: string;
  goal: string;
  version: number;
  before: ReviewOriginalTurn[];
  after: ReviewOriginalTurn[];
  online: boolean;
}>();
type Comparison = {
  opportunity: 'parallel' | 'guided' | 'different';
  before_offset?: number;
  after_offset?: number;
  before_quote: string;
  after_quote: string;
  observation: string;
  next_question: string;
};
const labels = {
  parallel: '同一角度，表达有什么变化',
  guided: '这次的问题给了更多提示',
  different: '两道题关注的事不同',
};
function highlight(answer: string, quote?: string, offset?: number) {
  if (!quote) return { left: answer };
  // 服务端以去掉首尾空白后的Unicode码点计数。JS切片用UTF-16，不能直接拿码点数截断。
  const trimmed = answer.trimStart();
  const start = offset == null
    ? answer.indexOf(quote)
    : answer.length - trimmed.length + Array.from(trimmed).slice(0, offset).join('').length;
  if (start < 0 || !answer.startsWith(quote, start) ||
      (offset == null && answer.indexOf(quote, start + 1) >= 0)) return { left: answer };
  return { left: answer.slice(0, start), middle: quote, right: answer.slice(start + quote.length) };
}
const previousIndex = ref(props.before.length - 1);
const currentIndex = ref(0);
const previous = computed(() => props.before[previousIndex.value]);
const current = computed(() => props.after[currentIndex.value]);
const pending = ref(false);
const message = ref('');
const result = ref<Comparison>();
const oldText = computed(() => highlight(previous.value?.answer || '', result.value?.before_quote, result.value?.before_offset));
const newText = computed(() => highlight(current.value?.answer || '', result.value?.after_quote, result.value?.after_offset));
const identity = computed(() => [props.mid, props.goal, props.version, previous.value?.turn_id, current.value?.turn_id].join('/'));
watch(identity, () => {
  result.value = undefined;
  message.value = '';
});
async function compare() {
  if (!current.value || !previous.value || !props.online || pending.value || result.value) return;
  pending.value = true;
  const key = identity.value;
  message.value = '';
  try {
    const data = await post<Comparison>('/api/studio/coach/' + props.mid + '/items/' + props.goal + '/compare', {
      version: props.version,
      before: previous.value.turn_id,
      after: current.value.turn_id,
    });
    if (key === identity.value) result.value = data;
  } catch (e) {
    if (key === identity.value) message.value = reviewError(e);
  } finally {
    pending.value = false;
  }
}
</script>

<template>
  <details v-if="previous && current" class="past-target">
    <summary>对照此前练过的回答 · {{ before.length }}场</summary>
    <div class="answers">
      <section>
        <small>此前的回答</small>
        <select v-if="before.length > 1" v-model="previousIndex" aria-label="选择此前的回答" :disabled="pending">
          <option v-for="(row, i) in before" :key="row.turn_id" :value="i">第{{ i + 1 }}次 · {{ row.question.slice(0, 30) }}</option>
        </select>
        <strong>{{ previous.question.replaceAll('`', '') }}</strong>
        <p>{{ oldText.left }}<mark v-if="oldText.middle">{{ oldText.middle }}</mark>{{ oldText.right }}</p>
      </section>
      <section>
        <small>这次的回答</small>
        <select v-if="after.length > 1" v-model="currentIndex" aria-label="选择本场回答" :disabled="pending">
          <option v-for="(row, i) in after" :key="row.turn_id" :value="i">回答{{ i + 1 }} · {{ row.question.slice(0, 30) }}</option>
        </select>
        <strong>{{ current.question.replaceAll('`', '') }}</strong>
        <p>{{ newText.left }}<mark v-if="newText.middle">{{ newText.middle }}</mark>{{ newText.right }}</p>
      </section>
    </div>
    <div v-if="result" class="insight" role="status">
      <strong>{{ labels[result.opportunity] }}</strong>
      <p>{{result.observation}}</p>
      <small>接着可以练这一问</small>
      <p>{{result.next_question}}</p>
    </div>
    <template v-else-if="online">
      <p class="privacy">只把选中的两段问答发给模型对照，你的私人备注不发。</p>
      <button class="lz-link" :disabled="pending" @click="compare">{{pending ? '正在对照…' : '请教练对照这两段回答'}} <ArrowRight /></button>
      <p v-if="message" class="lz-error" role="alert">{{ message }}</p>
    </template>
  </details>
</template>

<style scoped>
.past-target { background:var(--lz-tint); padding:12px 16px; border-radius:14px; margin:10px 0; overflow-wrap:anywhere; }
.past-target summary { color:var(--lz-blue); cursor:pointer; font-size:14px; padding:7px 0; }
.past-target summary:focus-visible { outline:3px solid var(--lz-focus); outline-offset:2px; }
.past-target button { min-height:40px; }
.answers {display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}
section,.insight { margin-top:12px; font-size:14px;line-height:1.75;min-width:0;background:var(--lz-paper);border-radius:12px;padding:12px 15px;}
small,strong { display:block; margin:5px 0; }
small,.privacy { color:var(--lz-sub);font-size:13px; }
select { width:100%; max-width:100%; }
.insight { background:var(--lz-sky); }
.answers p {white-space: pre-wrap;}
mark {background: var(--sky); color:var(--lz-accent); border-radius:4px; padding:2px 0; box-decoration-break:clone;}
section + section mark {background:#d8f4e9;color:#12563f;}
.privacy { margin:12px 0 3px; }
@media (max-width:720px) { .answers{grid-template-columns:1fr;gap:0} }
</style>
