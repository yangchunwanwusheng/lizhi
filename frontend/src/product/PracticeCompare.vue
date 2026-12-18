<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { ArrowRight } from 'lucide-vue-next';
import type { ReviewOriginalTurn } from '../api';
import { errText, post } from './model';

const props = defineProps<{
  mid: string;
  goal: string;
  version: number;
  before: ReviewOriginalTurn[];
  after: ReviewOriginalTurn[];
  online: boolean;
}>();
type Comparison = { comparable: boolean; observation: string; next_question: string };
const previousIndex = ref(props.before.length - 1);
const currentIndex = ref(0);
const previous = computed(() => props.before[previousIndex.value]);
const current = computed(() => props.after[currentIndex.value]);
const pending = ref(false);
const message = ref('');
const result = ref<Comparison>();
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
    if (key === identity.value) message.value = errText(e);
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
        <strong>{{ previous.question }}</strong>
        <p>{{ previous.answer }}</p>
      </section>
      <section>
        <small>这次的回答</small>
        <select v-if="after.length > 1" v-model="currentIndex" aria-label="选择本场回答" :disabled="pending">
          <option v-for="(row, i) in after" :key="row.turn_id" :value="i">回答{{ i + 1 }} · {{ row.question.slice(0, 30) }}</option>
        </select>
        <strong>{{ current.question }}</strong>
        <p>{{ current.answer }}</p>
      </section>
    </div>
    <div v-if="result" class="insight" role="status">
      <strong>{{ result.comparable ? '两次表达的变化' : '这两题不宜直接比较' }}</strong>
      <p>{{result.observation}}</p>
      <small>接着可以练这一问</small>
      <p>{{result.next_question}}</p>
    </div>
    <template v-else-if="online">
      <p class="privacy">按本次练习方向，仅把选中的两段问答交给在线教练。私人备注不参与对照。</p>
      <button class="lz-link" :disabled="pending" @click="compare">{{pending ? '正在对照…' : '请教练对照这两段回答'}} <ArrowRight /></button>
      <p v-if="message" class="lz-error" role="alert">{{ message }}</p>
    </template>
  </details>
</template>

<style scoped>
.past-target { background:var(--lz-tint); padding:12px 16px; border-radius:14px; margin:10px 0; overflow-wrap:anywhere; }
.past-target summary { color:var(--lz-blue); cursor:pointer; font-size:14px; }
.answers {display:grid;grid-template-columns:repeat(2,minmax(0,1fr));gap:12px}
section,.insight { margin-top:12px; font-size:14px;line-height:1.75;min-width:0;background:white;border-radius:12px;padding:12px 15px;}
small,strong { display:block; margin:5px 0; }
small,.privacy { color:var(--lz-sub);font-size:13px; }
select { width:100%; max-width:100%; }
.insight { background:var(--lz-sky); }
.privacy { margin:12px 0 3px; }
@media (max-width:720px) { .answers{grid-template-columns:1fr;gap:0} }
</style>
