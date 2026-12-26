<script setup lang="ts">
/** 核对过的一句，现在再真跑一遍：换得了情形，看得到走过的行。只要执行，不要模型。 */
import { computed, ref, shallowRef } from 'vue';
import { LoaderCircle, Play, RotateCcw } from 'lucide-vue-next';
import LineRun from './LineRun.vue';
import RichText from './RichText.vue';
import { errText } from './model';
import type { Ran } from './rerun';
import './mind.css';

const props = defineProps<{ ask: string; run: (id: string) => Promise<Ran>; cases?: { id: string; name: string }[] }>();
const picked = ref(props.cases?.[0].id || ''), busy = ref(false), issue = ref('');
const got = shallowRef<Ran>();
/** 每种情形跑出来调了几次，留在按钮上，几种放在一起好比。 */
const counts = ref<Record<string, number>>({});
const lines = computed(() => got.value!.lines.map((n) => n - got.value!.code.line + 1));
const local = ['localhost', '127.0.0.1', '[::1]'].includes(location.hostname);

async function go(id = picked.value) {
  if (busy.value) return;
  busy.value = true;
  issue.value = '';
  picked.value = id;
  try {
    got.value = await props.run(id);
    if (got.value.calls !== undefined) counts.value[id] = got.value.calls;
  } catch (e) {
    got.value = undefined;
    issue.value = errText(e);
  } finally {
    busy.value = false;
  }
}
/** 从对话里那句点过来时，直接开跑，不用再点一次。 */
defineExpose({ start: () => go(props.cases?.[0].id) });
</script>

<template>
  <div class="rerun">
    <button class="lz-secondary" :aria-disabled="busy" @click="go()">
      <component :is="busy ? LoaderCircle : got ? RotateCcw : Play" :class="{ spin: busy }" aria-hidden="true" />{{ busy ? '正在真跑…' : got || issue ? '再跑一遍' : ask }}
    </button>
    <p v-if="issue" class="lz-error" role="alert">{{ issue }}</p>
    <template v-if="got || (cases && issue)">
      <slot />
      <div v-if="cases" class="cases" role="group" aria-label="换一种情形再跑">
        <button v-for="item in cases" :key="item.id" :aria-pressed="picked === item.id" :aria-disabled="busy" @click="go(item.id)">
          {{ item.name }}<small v-if="counts[item.id] !== undefined">调了{{ counts[item.id] }}次</small>
        </button>
      </div>
    </template>
    <div aria-live="polite" :aria-busy="busy">
      <template v-if="got">
        <p class="ran-text"><RichText :text="(got.scene ? got.scene + '：' : '') + got.text" /></p>
        <p class="lz-note">刚才在{{ local ? '这台电脑' : '服务器' }}上真跑出来的{{ got.ms ? '，用了' + (got.ms / 1000).toFixed(1) + '秒' : '' }}。外部调用换成了替身，不会真的连网，该等的时间只记下来，不真等。</p>
      </template>
    </div>
    <LineRun v-if="got" :code="got.code.text" :start="got.code.line" :lines="lines" tone="real" label="亮着的是刚才走过的行" />
  </div>
</template>

<style scoped>
.rerun { display: grid; justify-items: start; gap: 10px; margin-top: 10px; }
.rerun > * { max-width: 100%; }
.rerun p { margin: 0; line-height: 1.7; }
.rerun [aria-live]:empty { display: none; }
.rerun [aria-disabled='true'] { opacity: .6; cursor: progress; }
.ran-text { font-size: 16px; font-weight: 600; overflow-wrap: anywhere; }
.cases { display: flex; flex-wrap: wrap; gap: 8px; }
.cases button { display: flex; align-items: center; gap: 8px; min-height: 40px; padding: 6px 14px; border: 1px solid var(--lz-line); border-radius: 12px; background: var(--lz-paper); color: var(--lz-ink-2); font-size: 14px; text-align: left; }
.cases [aria-pressed='true'] { border-color: var(--lz-choice-border); background: var(--lz-sky); color: var(--lz-accent); }
.cases small { padding: 0 7px; border-radius: 8px; background: var(--lz-tint); color: var(--lz-ink-2); font-size: 12px; line-height: 20px; white-space: nowrap; }
.line-run { width: min(720px, 100%); }
@media (max-width: 600px) {
  .cases { display: grid; width: 100%; }
  .cases button { justify-content: space-between; min-height: 44px; }
}
</style>
