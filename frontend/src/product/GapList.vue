<script setup lang="ts">
/** 错位清单。每条都写清你以为的、实际的，以及什么时候再验。 */
import { ref } from 'vue';
import { X } from 'lucide-vue-next';
import { dueText, mind, type Gap, type Session } from './mind';
import RichText from './RichText.vue';
import { errText } from './model';

defineProps<{ gaps: Gap[] }>();
const emit = defineEmits<{ (e: 'start', value: Session): void; (e: 'retell', gap: Gap): void; (e: 'claim', gap: Gap): void; (e: 'changed'): void }>();
const busy = ref('');
const issue = ref('');
const kinds = { code: '脑内代码', claim: '当场对质', retell: '你走之后' };
async function act(id: string, job: () => Promise<void>) {
  if (busy.value) return;
  busy.value = id;
  issue.value = '';
  try {
    await job();
  } catch (e) {
    issue.value = errText(e);
  } finally {
    busy.value = '';
  }
}
const retest = (gap: Gap) => act(gap.id, async () => emit('start', await mind.retest(gap.id)));
const drop = (gap: Gap) => act(gap.id, async () => { await mind.dropGap(gap.id); emit('changed'); });
</script>

<template>
  <section class="lz-card gap-list" aria-labelledby="gap-title">
    <h2 id="gap-title">错位清单</h2>
    <p v-if="!gaps.length" class="lz-note">还没有记录。猜错的地方由你确认之后才会记在这里，隔天换个函数再验。</p>
    <p v-if="issue" class="lz-error" role="alert">{{ issue }}</p>
    <ul>
      <li v-for="gap in gaps" :key="gap.id" :data-state="gap.state" :class="{ due: gap.due }">
        <p class="gap-thought"><em>你以为</em><RichText :text="gap.thought" /></p>
        <p class="gap-actual"><em>实际上</em><RichText :text="gap.actual" /></p>
        <p class="lz-note">
          {{ kinds[gap.kind] }}<template v-if="gap.source.title"> · {{ gap.source.title }}</template><template v-if="gap.source.line">第{{ gap.source.line }}行</template><template v-if="gap.seen > 1"> · 第{{ gap.seen }}次出现</template>
        </p>
        <div class="gap-foot">
          <span class="gap-steps" :aria-label="'已隔天验过' + gap.step + '次，共需' + gap.steps + '次'"><i v-for="n in gap.steps" :key="n" :class="{ on: n <= gap.step }" /></span>
          <span class="gap-due">{{ dueText(gap) }}</span>
          <button v-if="gap.kind === 'code' && gap.state !== 'held'" :class="gap.due ? 'lz-primary' : 'lz-link'" :disabled="!!busy" @click="retest(gap)">
            {{ busy === gap.id ? '正在出题…' : gap.due ? '现在再验' : '先练一次' }}
          </button>
          <button v-else-if="gap.kind === 'retell' && gap.state !== 'held'" :class="gap.due ? 'lz-primary' : 'lz-link'" :disabled="!!busy" @click="emit('retell', gap)">
            {{ gap.due ? '再讲一遍' : '先练一次' }}
          </button>
          <button v-else-if="gap.kind === 'claim' && gap.source.board && gap.state !== 'held'" :class="gap.due ? 'lz-primary' : 'lz-link'" :disabled="!!busy" @click="emit('claim', gap)">
            {{ gap.due ? '再听一次' : '先练一次' }}
          </button>
          <button class="gap-drop" :disabled="!!busy" :aria-label="'删除：' + gap.thought" @click="drop(gap)"><X /></button>
        </div>
      </li>
    </ul>
  </section>
</template>
