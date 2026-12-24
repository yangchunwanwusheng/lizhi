<script setup lang="ts">
/** 面试官说到一次当场核对时，题面下面摆出跑的是什么、结果怎样。记录在新页打开，面试不断。 */
import { SquareTerminal } from 'lucide-vue-next';
import type { LiveCheck } from '../api';
import { caseOf, KINDS, resultOf } from './livecheck';
import LongText from './LongText.vue';
defineProps<{ check: LiveCheck }>();
</script>

<template>
  <section class="check-card" :class="check.kind" aria-label="当场核对">
    <p class="check-head"><SquareTerminal aria-hidden="true" /><b>真跑了一遍</b><span>{{ KINDS[check.kind] }}</span><a v-if="check.board_id" class="lz-link" :href="'#/duel/' + check.board_id" target="_blank" rel="noopener" aria-label="看完整记录，在新页打开">看完整记录</a></p>
    <dl>
      <dt>你说的</dt><dd>{{ check.quote || check.text }}</dd>
      <template v-if="caseOf(check)"><dt>跑的情形</dt><dd><LongText :text="caseOf(check)" name="跑的情形" /></dd></template>
      <template v-if="resultOf(check)"><dt>结果</dt><dd><LongText :text="resultOf(check)" name="结果" /></dd></template>
    </dl>
    <p v-if="check.altered" class="check-foot">跑的是题目里改过的那一版。</p>
  </section>
</template>

<style scoped>
.check-card { width: min(640px, 100%); padding: 12px 16px; border-radius: 16px; background: var(--lz-surface); border: 1px solid var(--lz-line); text-align: left; font-size: 14px; line-height: 1.65; }
.check-card p { margin: 0; }
.check-head { display: flex; flex-wrap: wrap; align-items: center; gap: 0 8px; }
.check-head svg { flex: none; width: 16px; height: 16px; }
.check-head b { font-weight: 600; }
.check-head span { color: var(--lz-warning); }
.holds .check-head span { color: var(--lz-success); }
.check-card dl { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: 2px 12px; margin: 6px 0 0; }
.check-card dt { color: var(--sub); }
.check-card dd { margin: 0; overflow-wrap: anywhere; max-height: 8.3em; overflow-y: auto; }
.check-foot { color: var(--sub); }
.lz .check-head a { min-height: 0; margin-left: auto; font-size: 13px; }
@media (max-width: 480px) { .check-card dl { grid-template-columns: minmax(0, 1fr); gap: 0; } .check-card dd { margin-bottom: 4px; } }
</style>
