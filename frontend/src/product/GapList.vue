<script setup lang="ts">
/** 错位清单。三个页面共用一份，按发现它的地方分组，本页的排在前面。 */
import { computed, ref } from 'vue';
import { X } from 'lucide-vue-next';
import { dueText, mind, type Gap, type Session } from './mind';
import RichText from './RichText.vue';
import { errText } from './model';
import { removeLater, removing } from './undo';

const props = defineProps<{ gaps: Gap[]; here: Gap['kind'] }>();
const emit = defineEmits<{ (e: 'start', value: Session): void; (e: 'retell', gap: Gap): void; (e: 'claim', gap: Gap): void; (e: 'changed'): void }>();
const busy = ref('');
const issue = ref('');
const kinds = { code: '脑内代码', claim: '当场对质', retell: '你走之后' };
// 转述类记的不是本人记错了什么，而是想传的话没传到。
const labels = (gap: Gap) => (gap.kind === 'retell' ? ['你想让他们记住', '实际上'] : ['你以为', '实际上']);
const groups = computed(() => {
  const left = props.gaps.filter((gap) => !removing.has('gap:' + gap.id));
  return [props.here, ...(Object.keys(kinds) as Gap['kind'][]).filter((kind) => kind !== props.here)]
    .map((kind) => ({ kind, items: left.filter((gap) => gap.kind === kind) }))
    .filter((group) => group.items.length);
});
async function retest(gap: Gap) {
  if (busy.value) return;
  busy.value = gap.id;
  issue.value = '';
  try {
    emit('start', await mind.retest(gap.id));
  } catch (e) {
    issue.value = errText(e);
  } finally {
    busy.value = '';
  }
}
const drop = (gap: Gap) => removeLater('gap:' + gap.id, '一条错位记录', async (init) => {
  await mind.dropGap(gap.id, init);
  emit('changed');
});
</script>

<template>
  <section class="lz-card gap-list" aria-labelledby="gap-title">
    <h2 id="gap-title">错位清单</h2>
    <p v-if="!groups.length" class="lz-note">还没有记录。猜错的地方由你确认之后才会记在这里，隔天换个函数再验。</p>
    <p v-if="issue" class="lz-error" role="alert">{{ issue }}</p>
    <template v-for="group in groups" :key="group.kind">
      <h3 class="gap-from">{{ kinds[group.kind] }}{{ group.kind === here ? '' : '里发现的' }}<small>{{ group.items.length }}条</small></h3>
      <ul>
        <li v-for="gap in group.items" :key="gap.id" :data-state="gap.state" :class="{ due: gap.due }">
          <p class="gap-thought"><em>{{ labels(gap)[0] }}</em><RichText :text="gap.thought" /></p>
          <p class="gap-actual"><em>{{ labels(gap)[1] }}</em><RichText :text="gap.actual" /></p>
          <p v-if="gap.source.title || gap.seen > 1" class="lz-note">
            {{ gap.source.title }}<template v-if="gap.history?.some(h => h.event === 'interview_right')"> · 面试里说对过一次</template><template v-if="gap.source.line">第{{ gap.source.line }}行</template><template v-if="gap.seen > 1"> · 第{{ gap.seen }}次出现</template>
          </p>
          <div class="gap-foot">
            <span class="gap-steps" role="img" :aria-label="'已隔天验过' + gap.step + '次，共需' + gap.steps + '次'"><i v-for="n in gap.steps" :key="n" :class="{ on: n <= gap.step }" /></span>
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
            <button class="gap-drop" :aria-label="'删除：' + gap.thought" @click="drop(gap)"><X /></button>
          </div>
        </li>
      </ul>
    </template>
  </section>
</template>
