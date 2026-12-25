<script setup lang="ts">
/** 错位清单。各页旁边只列最该看的几条，按发现它的地方分组；单独那一页全部列出，按轻重分组。 */
import { computed, ref } from 'vue';
import { X } from 'lucide-vue-next';
import { dueText, mind, type Gap, type Session } from './mind';
import RichText from './RichText.vue';
import { errText } from './model';
import { removeLater, removing } from './undo';
import { ways } from './ways';

const props = withDefaults(defineProps<{ gaps: Gap[]; here?: Gap['kind']; limit?: number; title?: string }>(), { title: '错位清单' });
const emit = defineEmits<{ (e: 'start', value: Session): void; (e: 'retell', gap: Gap): void; (e: 'claim', gap: Gap): void; (e: 'changed'): void }>();
const busy = ref('');
const issue = ref('');
const named = (kind: Gap['kind']) => ways.find((way) => way.kind === kind)!.name;
// 转述类记的不是本人记错了什么，而是想传的话没传到。
const labels = (gap: Gap) => (gap.kind === 'retell' ? ['你想让他们记住', '实际上'] : ['你以为', '实际上']);
const left = computed(() => props.gaps.filter((gap) => !removing.has('gap:' + gap.id)));
const groups = computed(() => {
  const open = left.value.filter((gap) => gap.state !== 'held');
  const parts = props.here
    ? [...ways].sort((a, b) => Number(b.kind === props.here) - Number(a.kind === props.here))
        .map((way) => ({ title: way.name + (way.kind === props.here ? '' : '里发现的'), items: open.filter((gap) => gap.kind === way.kind) }))
    : [
        { title: '今天该再验', items: open.filter((gap) => gap.due) },
        { title: '还没解决', items: open.filter((gap) => !gap.due) },
        { title: '已经解决', items: left.value.filter((gap) => gap.state === 'held') },
      ];
  let room = props.limit ?? (props.here ? 4 : Infinity);
  return parts.map((part) => {
    const items = part.items.slice(0, room);
    room -= items.length;
    return { title: part.title, total: part.items.length, items };
  }).filter((part) => part.items.length);
});
const shown = computed(() => groups.value.reduce((n, group) => n + group.items.length, 0));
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
  <section class="lz-card gap-list" :aria-label="title || '错位清单'">
    <h2 v-if="title">{{ title }}</h2>
    <p v-if="!shown" class="lz-note">{{ left.length ? '清单里的都解决了。' : '还没有记录。猜错的地方由你确认之后才会记在这里，隔天换个函数再验。' }}</p>
    <p v-if="issue" class="lz-error" role="alert">{{ issue }}</p>
    <template v-for="group in groups" :key="group.title">
      <!-- 错位清单页的大标题在外面，这里接着用二级，朗读时才不跳级。 -->
      <component :is="title ? 'h3' : 'h2'" class="gap-from">{{ group.title }}<small>{{ group.total }}条</small></component>
      <ul>
        <li v-for="gap in group.items" :key="gap.id" :data-state="gap.state" :class="{ due: gap.due }">
          <div class="gap-text">
            <p class="gap-thought"><em>{{ labels(gap)[0] }}</em><RichText :text="gap.thought" /></p>
            <p class="gap-actual"><em>{{ labels(gap)[1] }}</em><RichText :text="gap.actual" /></p>
            <p v-if="!here || gap.source.title || gap.seen > 1 || gap.learned" class="lz-note">
              <template v-if="!here">{{ named(gap.kind) }}<template v-if="gap.source.title"> · </template></template>{{ gap.source.title }}<template v-if="gap.history?.some(h => h.event === 'interview_right')"> · 面试里说对过一次</template><template v-if="gap.source.line">第{{ gap.source.line }}行</template><template v-if="gap.seen > 1"> · 第{{ gap.seen }}次出现</template><template v-if="gap.learned"> · 误解目录里原来没有，是从你的话里学来的</template>
            </p>
            <p v-if="gap.basis_note" class="lz-note">{{ gap.basis_note }}</p>
          </div>
          <div class="gap-foot">
            <span class="gap-steps" role="img" :aria-label="'已隔天验过' + gap.step + '次，共需' + gap.steps + '次'"><i v-for="n in gap.steps" :key="n" :class="{ on: n <= gap.step }" /></span>
            <span class="gap-due">{{ gap.due && !here ? '第' + (gap.step + 1) + '次再验，共' + gap.steps + '次' : dueText(gap) }}</span>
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
    <a v-if="left.length > shown && (here || limit)" class="lz-link gap-all" href="#/gaps">看完整清单</a>
  </section>
</template>
