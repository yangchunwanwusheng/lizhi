<script setup lang="ts">
/** 面完之后十秒钟：节奏、难度、提示各点一下。不点也行，不预先替人选。 */
import { computed, reactive, ref } from 'vue';
import { Check } from 'lucide-vue-next';
import { approaches, type Pulse } from './approach';
import { readDraft, writeDraft } from './draft';
import { errText } from './model';

const props = defineProps<{ sid: string; turns: { id: string; label: string; question: string }[] }>();
const emit = defineEmits<{ sent: [] }>();
const ROWS = [
  { key: 'pace', name: '节奏', choices: [['slow', '有点慢'], ['ok', '正好'], ['fast', '有点赶']] },
  { key: 'depth', name: '难度', choices: [['easy', '偏简单'], ['ok', '正好'], ['hard', '偏难']] },
  { key: 'help', name: '提示', choices: [['less', '少给点'], ['ok', '正好'], ['more', '多给点']] },
] as const;
const value = reactive<Record<string, string>>({});
const note = ref(''), best = ref(''), worst = ref(''), busy = ref(false), problem = ref('');
const key = 'lz.pulse.' + props.sid;
const sent = ref(!!readDraft(key));
const ready = computed(() => Object.values(value).some(Boolean) || !!(note.value.trim() || best.value || worst.value));
async function send() {
  if (!ready.value || busy.value) return;
  busy.value = true;
  problem.value = '';
  try {
    await approaches.pulse(props.sid, {
      ...Object.fromEntries(Object.entries(value).filter(([, v]) => v)), ...(best.value && { best_turn: best.value }), ...(worst.value && { worst_turn: worst.value }), ...(note.value.trim() && { note: note.value.trim() }),
    } as Pulse);
    sent.value = true;
    writeDraft(key, '1');
    emit('sent');
  } catch (e) {
    problem.value = errText(e);
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <section class="lz-card pulse" aria-labelledby="pulse-title">
    <p v-if="sent" class="pulse-done" role="status"><Check aria-hidden="true" />感受记下了，想下一场怎么面你时会用上。<button class="lz-link" @click="sent = false">改一下</button></p>
    <form v-else @submit.prevent="send">
      <h2 id="pulse-title">这场面得怎么样？</h2>
      <p class="lz-note">点三下就行，不点也没关系。下一场怎么面你，会参考这里。</p>
      <div class="pulse-rows">
        <div v-for="row in ROWS" :key="row.key" role="group" :aria-label="row.name">
          <span aria-hidden="true">{{ row.name }}</span>
          <div class="lz-segment">
            <button v-for="[id, name] in row.choices" :key="id" type="button" :aria-pressed="value[row.key] === id" @click="value[row.key] = value[row.key] === id ? '' : id">{{ name }}</button>
          </div>
        </div>
      </div>
      <details>
        <summary>还想说两句</summary>
        <label>哪一问最有收获<select v-model="best"><option value="">不选</option><option v-for="t in turns" :key="t.id" :value="t.id">{{ t.label }} · {{ t.question }}</option></select></label>
        <label>哪一问最别扭<select v-model="worst"><option value="">不选</option><option v-for="t in turns" :key="t.id" :value="t.id">{{ t.label }} · {{ t.question }}</option></select></label>
        <label>想让面试官知道的<textarea v-model="note" rows="2" maxlength="300" placeholder="例如：先问思路，再问细节" /></label>
      </details>
      <p v-if="problem" class="lz-error" role="alert">没存上。{{ problem }}</p>
      <button class="lz-secondary" :disabled="!ready || busy">{{ busy ? '正在记…' : '告诉面试官' }}</button>
    </form>
  </section>
</template>

<style scoped>
.pulse form { display: grid; gap: 14px; justify-items: start; }
.lz .pulse h2 { margin: 0; }
.pulse form > .lz-note { margin: -8px 0 0; }
.pulse-rows { display: grid; gap: 10px; width: min(480px, 100%); }
.pulse-rows > div { display: grid; grid-template-columns: 3em minmax(0, 1fr); align-items: center; gap: 12px; font-size: 14px; }
.pulse-rows > div > span { color: var(--sub); }
.pulse details { width: min(480px, 100%); font-size: 14px; }
.pulse summary { cursor: pointer; color: var(--sub); }
.pulse details label { display: grid; gap: 5px; margin-top: 12px; color: var(--sub); }
.pulse :is(select, textarea) { width: 100%; }
.pulse-done { display: flex; flex-wrap: wrap; align-items: center; gap: 8px; margin: 0; }
.pulse-done svg { width: 18px; height: 18px; color: var(--lz-success); }
</style>
