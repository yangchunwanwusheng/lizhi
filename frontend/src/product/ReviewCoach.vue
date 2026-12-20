<script setup lang="ts">
import { computed, ref } from 'vue';
import { ArrowUpRight, Bookmark, Check, Link2, Target, Unlink } from 'lucide-vue-next';
import type { ReviewOriginalTurn } from '../api';
import { lenses, saveCoach, type CoachData, type CoachItem, type Lens } from './coach';
import { uid } from './model';
import { reviewError } from './reviewError';

const props = defineProps<{
  mid: string;
  rows: ReviewOriginalTurn[];
  source: ReviewOriginalTurn;
  related: ReviewOriginalTurn[];
  located?: boolean;
  individual?: boolean;
  items: CoachItem[];
}>();
const emit = defineEmits<{ jump: [id: string]; saved: [item: CoachItem] }>();
const parts = computed(() => [props.source, ...props.related]);
const ids = computed(() => parts.value.map((t) => t.turn_id));
const mode = ref<'story' | 'goal' | 'split'>();
const title = ref(''), story = ref(''), note = ref('');
const lens = ref<Lens>('ownership');
const apart = ref('');
const busy = ref(false), failure = ref(''), saved = ref('');
const existing = computed(() => props.items.find((i) =>
  i.kind === 'story' && i.status === 'active' && i.source_refs.length === ids.value.length &&
  ids.value.every((id) => i.source_refs.includes(id)),
));
const sameGoal = computed(() => props.items.some((i) =>
  i.kind === 'goal' && i.status === 'active' && i.payload.lens === lens.value && i.source_refs.includes(props.source.turn_id),
));
function pos(id: string) {
  return props.rows.findIndex((t) => t.turn_id === id) + 1;
}
function show(next?: 'story' | 'goal' | 'split', id = '') {
  mode.value = next;
  apart.value = id;
  saved.value = failure.value = '';
}
let previous = '', key = '';
async function submit() {
  if (busy.value || !mode.value) return;
  let value: CoachData;
  let refs = [props.source.turn_id];
  const action = mode.value;
  if (action === 'story') {
    if (!title.value.trim() || !story.value.trim() || existing.value) return;
    value = { kind: 'story', payload: { title: title.value.trim(), note: story.value.trim() } };
    refs = ids.value;
  } else if (action === 'goal') {
    if (sameGoal.value) return;
    value = { kind: 'goal', payload: { lens: lens.value, note: note.value.trim() } };
  } else {
    if (!props.related.some((row) => row.turn_id === apart.value)) return;
    value = { kind: 'split', payload: {} };
    refs.push(apart.value);
  }
  const request = JSON.stringify({ value, refs });
  if (request !== previous) {
    key = uid();
    previous = request;
  }
  busy.value = true;
  failure.value = '';
  try {
    const item = await saveCoach(props.mid, value, refs, key);
    show();
    if (action === 'story') saved.value = '已保存你的说明和原话位置。';
    if (action === 'goal') saved.value = '已保存。下次准备面试时，选择这个专项即可。';
    emit('saved', item);
  } catch (e) {
    failure.value = reviewError(e);
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <section class="review-coach" :aria-label="individual ? '保留第' + pos(source.turn_id) + '问' : '保留练习重点'">
    <template v-if="related.length && located">
      <button v-for="part in related" :key="part.turn_id" class="lz-link split-link" :disabled="busy"
        :aria-label="'拆开第' + pos(source.turn_id) + '问和第' + pos(part.turn_id) + '问'"
        @click="show('split', part.turn_id)"><Unlink />拆开第{{ pos(source.turn_id) }}问和第{{ pos(part.turn_id) }}问</button>
    </template>
    <template v-else-if="related.length">
      <h3><Link2 />这些回答讲的是同一件事吗？</h3>
      <div class="story-lines">
        <div class="story-line" v-for="(part, index) in parts" :key="part.turn_id">
          <button class="source-line" @click="emit('jump', part.turn_id)">
            <span>第{{ pos(part.turn_id) }}问 <ArrowUpRight /></span>
            <span class="excerpt">{{ part.answer }}</span>
          </button>
          <button
            v-if="index"
            class="lz-link split-link"
            :disabled="busy"
            :aria-label="'拆开第' + pos(source.turn_id) + '问和第' + pos(part.turn_id) + '问'"
            @click="show('split', part.turn_id)"
          ><Unlink />不是同一次</button>
        </div>
      </div>
    </template>
    <div class="actions">
      <span v-if="existing" class="kept"><Check />已保存为经历</span>
      <button v-else class="lz-link" :disabled="busy" :aria-expanded="mode === 'story'" @click="show('story')">
        <Bookmark />{{ individual ? '保存第' + pos(source.turn_id) + '问的经历' : related.length ? '是同一次，整理成经历' : '保存为经历' }}
      </button>
      <button class="lz-link" :disabled="busy" :aria-expanded="mode === 'goal'" @click="show('goal')">
        <Target />{{ individual ? '下次练第' + pos(source.turn_id) + '问' : '下次练这个' }}
      </button>
    </div>
    <form v-if="mode" @submit.prevent="submit">
      <fieldset :disabled="busy">
        <template v-if="mode === 'story'">
          <p>保留第{{ ids.map(pos).join('、') }}问的原话位置和下面的说明。教练写的示例不会成为你的经历。</p>
          <label>经历标题<input v-model="title" maxlength="80" required placeholder="例如，订单去重方案的取舍" /></label>
          <label>我的说明<textarea v-model="story" rows="3" required maxlength="1400" placeholder="当时发生了什么？具体哪一步是你做的？" /></label>
        </template>
        <template v-else-if="mode === 'goal'">
          <label>围绕第{{ pos(source.turn_id) }}问，下次想练什么？
            <select v-model="lens">
              <option v-for="(label, key) in lenses" :key="key" :value="key">{{ label }}</option>
            </select>
          </label>
          <label>给自己的提醒（可选）<textarea v-model="note" maxlength="400" rows="2" placeholder="下次想换一种怎样的讲法？" /></label>
          <p>选用专项时，面试官只知道练习方向。原答和提醒仅供复盘。</p>
          <p v-if="sameGoal" class="kept">这道题已保留相同的练习目标。</p>
        </template>
        <p v-else>拆开第{{ pos(source.turn_id) }}问和第{{ pos(apart) }}问后，当前关联建议将移除。原答不变，也不会自动重新生成。</p>
        <div class="actions">
          <button class="lz-primary" type="submit"
            :disabled="mode === 'story' ? !title.trim() || !story.trim() : mode === 'goal' && sameGoal">
            {{ busy ? '正在保存…' : mode === 'story' ? '确认保存经历' : mode === 'goal' ? '保存练习目标' : '确认拆开' }}
          </button>
          <button class="lz-link" type="button" @click="show()">取消</button>
        </div>
      </fieldset>
    </form>
    <p class="kept" role="status" v-if="saved">{{ saved }}</p>
    <p class="lz-error" role="alert" v-if="failure">{{ failure }}</p>
  </section>
</template>

<style scoped>
.review-coach {
  margin-top: 14px;
  font-size: 14px;
}
.review-coach h3 {
  margin: 0 0 10px;
  color: var(--lz-cta);
}
.story-lines {
  background: var(--lz-tint);
  border-radius: 15px;
  padding: 0 16px;
}
.story-line,
.source-line,
.source-line span:first-child,
.kept,
.actions {
  display: flex;
  align-items: center;
  gap: 12px;
}
.story-line + .story-line {
  border-top: 1px solid var(--line);
}
.source-line {
  flex: 1;
  min-width: 0;
  padding: 11px 0;
  text-align: left;
}
.source-line span:first-child {
  flex: none;
  width: 85px;
  gap: 3px;
  color: var(--blue);
  font-weight: 600;
}
.source-line:hover .excerpt {
  text-decoration: underline;
}
.excerpt {
  display: -webkit-box;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 2;
  overflow: hidden;
}
.split-link {
  flex-shrink: 0;
  color: var(--sub);
}
.actions {
  flex-wrap: wrap;
  gap: 4px 22px;
  margin-top: 5px;
}
.review-coach .lz-link {
  min-height: 40px;
}
.review-coach fieldset {
  display: grid;
  gap: 12px;
  min-width: 0;
  padding: 16px;
  background: var(--lz-tint);
  border-radius: 14px;
  color: var(--sub);
}
.review-coach input,
.review-coach textarea {
  min-width: 0;
  width: 100%;
  padding: 10px 12px;
  resize: vertical;
  background: white;
  color: var(--ink);
  border: 1px solid var(--line);
  border-radius: 11px;
}
.kept {
  color: var(--lz-success);
  gap: 5px;
}
@media (max-width: 680px) {
  .story-line {
    position: relative;
  }
  .source-line {
    flex-direction: column;
    gap: 5px;
    align-items: flex-start;
    padding-top: 14px;
  }
  .story-line .split-link {
    position: absolute;
    right: 0;
    top: 5px;
  }
}
</style>
