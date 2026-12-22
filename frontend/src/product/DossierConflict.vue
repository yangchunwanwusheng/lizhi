<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';
import type { Dossier, Target } from './model';
const props = defineProps<{ draft: Dossier; original: Dossier; remote: Target }>();
const emit = defineEmits<{ close: []; apply: [draft: Dossier] }>();
const dialog = ref<HTMLDialogElement>();
const choices = ref<Record<string, 'local' | 'remote'>>({});
const sections: { title: string; fields: (keyof Dossier)[] }[] = [
  { title: '目标岗位', fields: ['role'] },
  { title: '目标公司', fields: ['company'] },
  { title: '招聘要求', fields: ['jd'] },
  { title: '公司背景', fields: ['company_context'] },
  { title: '面试重点', fields: ['priority'] },
  { title: '教育经历', fields: ['education'] },
  { title: '技能', fields: ['skills'] },

];
type Difference = {
  title: string; draft: string; saved: string; prefer?: 'local' | 'remote';
  keep: (value: Dossier) => void;
};
function describe(value: Dossier, fields: (keyof Dossier)[]) {
  if (fields.length === 1) return String(value[fields[0]] || '未填写');
  return [
    ...value.projects.map((p,i) => [i+1 + '. ' + p.name, p.contribution, p.stack, p.result, p.exclusions, p.shared, p.unstated, p.quote,
      p.repository_url, p.repository_scan?.slice(0,8)].filter(Boolean).join(' · ')),
    value.exclusions, ...value.sources, ...value.links, ...(value.search_references || []).map(r => r.text),
    value.scan_id && '源码记录 ' + value.scan_id.slice(0,8),
  ].filter(Boolean).join('\n') || '未添加';
}
function compare<T>(
  target: Difference[], title: string, local: T, remote: T, original: T,
  display: (v: T) => string, keep: Difference['keep'],
) {
  const a = JSON.stringify(local), b = JSON.stringify(remote), base = JSON.stringify(original);
  if (a === b) return;
  target.push({ title, draft: display(local), saved: display(remote), keep,
    prefer: b === base ? 'local' : a === base ? 'remote' : undefined });
}
const changed = computed(() => {
  const out: Difference[] = [];
  const local = props.draft, remote = props.remote.profile, base = props.original;
  const compareFields = (title: string, fields: (keyof Dossier)[]) => {
    const pick = (v: Dossier) => Object.fromEntries(fields.map(k => [k, v[k] ?? null])) as Dossier;
    compare(out, title, pick(local), pick(remote), pick(base), v => describe(v, fields),
      v => Object.assign(v, Object.fromEntries(fields.map(k => [k, local[k]]))));
  };
  for (const row of sections) compareFields(row.title, row.fields);
  // 按持久编号对齐。版本来自不同材料时不拆开仓库和项目归属。
  const manifest = (v: Dossier) => JSON.stringify([
    !!v.example, v.links, v.sources, v.search_references ?? [], v.scan_id ?? null, [...(v.material_ids || [])].sort(),
    v.projects.map(p => [p.id, p.repository_scan ?? null]).sort(([a], [b]) => String(a).localeCompare(String(b))),
  ]);
  const stable = base.projects.every(p => p.id) && manifest(local) === manifest(base) && manifest(remote) === manifest(base);
  if (!stable) {
    compareFields('项目与材料', ['example', 'exclusions', 'projects', 'links', 'sources', 'search_references', 'scan_id', 'material_ids']);
    return out;
  }
  compareFields('共同排除范围', ['exclusions']);
  const keys = { name: '项目名称', contribution: '本人分工', exclusions: '别人负责的部分', shared: '团队共同', unstated: '归属待确认', stack: '技术栈', result: '结果', quote: '原始摘录' };
  base.projects.forEach((original, index) => {
    const match = (v: Dossier) => v.projects.find(p => p.id === original.id)!;
    for (const key of Object.keys(keys) as Array<keyof typeof keys>) {
      const title = (index + 1) + ' · ' + original.name + ' · ' + keys[key];
      compare(out, title, match(local)[key] ?? '', match(remote)[key] ?? '', original[key] ?? '',
        value => value || '未填写', result => { match(result)[key] = match(local)[key] ?? ''; });
    }
  });
  const order = (v: Dossier) => v.projects.map(p => p.id);
  compare(out, '项目顺序', order(local), order(remote), order(base),
    ids => ids.map(id => {
      const index = base.projects.findIndex(p => p.id === id);
      return '原第' + (index + 1) + '项 ' + base.projects[index].name;
    }).join(' → '),
    result => { result.projects = order(local).map(id => result.projects.find(p => p.id === id)!); });
  return out;
});
const ready = computed(() => changed.value.every(row => choices.value[row.title] || row.prefer));
function apply() {
  if (!ready.value) return;
  const value: Dossier = JSON.parse(JSON.stringify(props.remote.profile));
  for (const row of changed.value) {
    if ((choices.value[row.title] || row.prefer) === 'local') row.keep(value);
  }
  emit('apply', value);
}
onMounted(() => dialog.value?.showModal());
</script>
<template>
  <dialog ref="dialog" class="compare" aria-labelledby="compare-title" @cancel.prevent="emit('close')">
    <h2 id="compare-title">另一页已保存新版本</h2>
    <p class="lz-note">两边都修改过的内容请手动选择。默认保留单边改动。项目增删或来源变化时，项目与材料需整体核对。合并后可以继续编辑，再由你保存。</p>
    <p v-if="!changed.length">两页内容相同，可以继续使用已保存的版本。</p>
    <fieldset v-for="row in changed" :key="row.title">
      <legend>{{ row.title }}{{ row.prefer ? '' : ' · 需要选择' }}</legend>
      <label v-for="side in (['local','remote'] as const)" :key="side">
        <input type="radio" :name="row.title" :checked="(choices[row.title] || row.prefer) === side"
          @change="choices[row.title] = side" />
        <strong>{{ side === 'local' ? '本页草稿' : '已保存' }}</strong>
        <span>{{ side === 'local' ? row.draft : row.saved }}</span>
      </label>
    </fieldset>
    <footer class="lz-row">
      <button class="lz-secondary" @click="emit('close')">返回草稿</button>
      <button class="lz-primary" :disabled="!ready" @click="apply">合并到草稿</button>
    </footer>
  </dialog>
</template>
<style scoped>
.compare { margin:auto; width:min(680px,94vw); max-height:88dvh; overflow:auto; padding:24px 24px 0; border:1px solid var(--line); border-radius:24px; color:var(--ink); background:#fff; }
.compare::backdrop { background:rgb(27 31 47 / .35); }
.compare p { margin:9px 0; }
fieldset { border:0; padding:0; margin:20px 0 0; min-width:0; }
legend { font-weight:600; padding-bottom:6px; }
label { display:grid; grid-template-columns:auto 1fr; align-items:center; gap:6px 10px; padding:12px; cursor:pointer; border-radius:14px; background:#f6f6f8; margin-bottom:6px; }
label:has(:checked) { background:var(--sky); box-shadow:inset 0 0 0 1px var(--lz-accent); }
label span { grid-column:2; white-space:pre-wrap; overflow-wrap:anywhere; line-height:1.6; font-size:14px; }
footer { position:sticky; bottom:0; background:#fff; justify-content:flex-end; padding:16px 0; }
@media (max-width:480px) { .compare { padding:16px 14px 0; } footer button { flex:1; padding-inline:8px; } }
</style>
