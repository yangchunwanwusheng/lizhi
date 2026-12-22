<script setup lang="ts">
import { ref } from 'vue'
import type { BoundaryChoice, RuleOffer } from '../api'

const props = defineProps<{ offer: RuleOffer; turn: string; disabled: boolean }>()
const emit = defineEmits<{ choose: [choice: BoundaryChoice]; interact: [] }>()
const decision = ref<'confirm' | 'correct'>()
const value = ref('')
function choose(action: BoundaryChoice['action']) {
  if (props.disabled || action === 'verify' && (decision.value !== 'confirm' || !value.value)) return
  emit('choose', { source_turn: props.turn, action, consent: action === 'verify', prediction: value.value || undefined })
}
</script>
<template>
  <section class="verify-claim" aria-labelledby="verify-claim-title" @focusin="emit('interact')">
    <strong id="verify-claim-title">核对你说的条件</strong>
    <p>“{{ offer.quote }}”</p>
    <p>我理解成 <code>{{ offer.expression }}</code>，对吗？</p>
    <div class="lz-row">
      <button class="lz-secondary" :disabled="disabled" :aria-pressed="decision === 'confirm'" @click="decision = 'confirm'">是这个意思</button>
      <button class="lz-secondary" :disabled="disabled" :aria-pressed="decision === 'correct'" @click="decision = 'correct'">我要更正</button>
      <button class="lz-link" :disabled="disabled" @click="choose('discuss')">只讨论，不运行</button>
    </div>
    <template v-if="decision">
      <p><b>{{ offer.call }}</b> 会返回什么？</p>
      <div class="lz-row" role="group" aria-label="预测返回值">
        <button v-for="option in ['True','False']" :key="option" :aria-pressed="value === option"
          :disabled="disabled" class="lz-secondary" @click="value = option">{{ option }}</button>
      </div>
      <details class="reason"><summary>为什么选这个输入？</summary>
        <p>原样例对两种解释给出相同结果。把输入改成 {{ offer.input }}，它们的预测就不同了。</p>
      </details>
      <button v-if="decision === 'correct'" :disabled="disabled" class="lz-primary" @click="choose('correct')">保留更正，继续口述</button>
      <button v-else :disabled="disabled || !value" class="lz-primary" @click="choose('verify')">确认预测，同意只运行这一例</button>
    </template>
  </section>
</template>
<style scoped>
.verify-claim { padding:16px; background:var(--veil); border:1px solid var(--line); border-radius:16px; margin:12px 0; overflow-wrap:anywhere; }
.verify-claim p { margin:7px 0; }
.verify-claim .lz-row { flex-wrap:wrap; gap:10px; }
.verify-claim [aria-pressed=true] { border-color:var(--lz-accent); background:var(--sky); color:var(--lz-accent); }
.verify-claim .reason { margin:12px 0; }
.verify-claim code { color:var(--ink); font-weight:600; }
</style>
