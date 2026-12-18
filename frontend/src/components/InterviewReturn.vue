<script setup lang="ts">
import { FileCheck2, ChevronDown } from 'lucide-vue-next'
import type { returnedEvidence } from '../interviewEvidence'

defineProps<{ evidence: NonNullable<ReturnType<typeof returnedEvidence>> }>()
</script>

<template>
  <section class="return-card" :class="{ changed: evidence.decision === 'retract' }" aria-label="实战回场核对">
    <div class="return-title">
      <FileCheck2/><strong>{{ evidence.title }}</strong>
      <span>{{evidence.receipt.mode==='vibe'?'Vibe Coding':'代码实战'}} · {{evidence.receipt.hinted?'有辅助':'未记录提示'}}</span>
    </div>
    <dl v-if="evidence.comparison" class="comparison">
      <div><dt>这次检查</dt><dd>{{evidence.comparison.call}}</dd></div>
      <div><dt>{{evidence.focused?'你预测':'样例预期'}}</dt><dd>{{evidence.comparison.predicted}}</dd></div>
      <div><dt>{{evidence.observation?.actual_preview!=null?'实际返回':'检查结果'}}</dt><dd>{{evidence.observation?.actual_preview ?? (evidence.status || '未取得结果')}}</dd></div>
    </dl>
    <p v-else-if="evidence.status">{{evidence.receipt.focus_test?.name || '本次检查'}} · {{evidence.status}}</p>
    <p>{{evidence.reason || evidence.scope}}</p>
    <details>
      <summary>核对原话与运行回执<ChevronDown/></summary>
      <blockquote>{{evidence.owner.answer}}</blockquote>
      <p v-if="evidence.reason">{{evidence.rationale || evidence.scope}}</p>
      <p v-for="(test, i) in evidence.receipt.observations" :key="i">
        {{test.name}} · {{test.passed?'通过':'未通过'}}<template v-if="test.actual_preview!=null"> · 实际返回 <code>{{test.actual_preview}}</code></template>
      </p>
      <pre v-if="evidence.receipt.source_excerpt">{{evidence.receipt.source_excerpt}}</pre>
      <small>回执 {{evidence.receipt.attempt_id}}</small>
    </details>
  </section>
</template>

<style scoped>
.return-card{margin:12px 0 14px;background:#f1f8f5;border:1px solid #cfe4dc;border-radius:11px;padding:13px 16px;color:var(--color-body);font-size:13px;line-height:1.65;overflow-wrap:anywhere}
.return-title,summary{display:flex;align-items:center;gap:7px;color:var(--color-brand);flex-wrap:wrap}
.return-title strong{font-size:15px;font-weight:650}
.return-title span{margin-left:auto;font-size:12px;color:var(--color-subtle)}
svg{width:16px;height:16px;flex-shrink:0}
.comparison{display:grid;grid-template-columns:minmax(0,1.4fr) repeat(2,minmax(0,1fr));margin:10px 0;background:var(--color-paper);border-radius:7px;padding-block:7px}
.comparison div{padding:0 12px}.comparison div+div{border-left:1px solid var(--color-line)}
dt,small{font-size:12px;color:var(--color-subtle)}dd{font:600 15px/1.6 var(--font-mono);color:var(--color-ink)}
.comparison div:last-child dd{color:var(--color-brand)}
.changed{border-color:#9cccbf}
p,details{margin-top:6px}
summary{list-style:none;cursor:pointer;width:fit-content;font-weight:550}
summary::-webkit-details-marker{display:none}details[open] summary svg{transform:rotate(180deg)}
blockquote,pre{margin-block:9px;white-space:pre-wrap;overflow-wrap:anywhere;max-height:190px;overflow:auto}
blockquote{padding-left:10px;border-left:2px solid #9cccbf}
pre{font-size:12px;background:var(--color-paper);border-radius:6px;padding:11px}
@media(max-width:620px){.return-card{padding:11px 12px}.return-title span{margin-left:0}.comparison div{padding:0 8px}dd{font-size:14px}}
</style>
