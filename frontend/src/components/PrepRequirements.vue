<script setup lang="ts">
import type { PrepRequirement } from '../api'

defineProps<{
  requirements: PrepRequirement[]
  omitted: { requirements: number }
  vocabularySource: 'role_package' | 'legacy' | 'unavailable'
}>()

// 把要求原文切成几段，命中的岗位技能词单独成段以便高亮。
function partsOf(requirement: PrepRequirement) {
  const parts: { text: string; name: string }[] = []
  let cursor = 0
  for (const skill of [...requirement.skills].sort((left, right) => left.start - right.start)) {
    if (skill.start < cursor) continue
    if (skill.start > cursor) parts.push({ text: requirement.quote.slice(cursor, skill.start), name: '' })
    parts.push({ text: requirement.quote.slice(skill.start, skill.end), name: skill.name })
    cursor = skill.end
  }
  if (cursor < requirement.quote.length) parts.push({ text: requirement.quote.slice(cursor), name: '' })
  return parts
}
</script>

<template>
  <section class="space-y-3">
    <div>
      <h2 class="text-[14.5px] font-semibold text-[#1e2433]">岗位对照</h2>
      <p class="text-[12px] text-[#6b7484] mt-0.5">
        招聘说明里除标题外的每一行都会成为一条岗位要求，提到的岗位技能词单独标出，方便对着准备。
      </p>
    </div>

    <div v-if="!requirements.length" class="rounded-md border border-dashed border-[#e0e3ea] px-4 py-8 text-center">
      <p class="text-[13px] text-[#556074]">还没有提供招聘说明。</p>
      <p class="text-[12px] text-[#98a0ae] mt-1">在上方“材料”里切到“招聘说明”上传或粘贴后，这里会逐条列出岗位要求。不提供也能完成确认。</p>
    </div>

    <template v-else>
      <p v-if="vocabularySource !== 'role_package'" class="text-[11.5px] text-[#a16207]">
        {{
          vocabularySource === 'unavailable'
            ? '这场任务的岗位版本取不到技能词表，要求里的技能词不做标注。'
            : '这场任务没有指定岗位，这里按通用技术词表标注技能词。'
        }}
      </p>
      <!-- 超过条数上限时明确说出省略了多少条，不让用户误以为只有这些。 -->
      <p v-if="omitted.requirements" class="text-[11.5px] text-[#556074]">
        招聘说明的条目太多，这里只列出前 {{ requirements.length }} 条，后面还有 {{ omitted.requirements }} 条没有列出。
      </p>

      <article
        v-for="requirement in requirements"
        :key="requirement.id"
        class="rounded-md border border-[#e8eaf0] bg-[#ffffff] px-4 py-3"
      >
        <div class="flex flex-wrap items-start justify-between gap-2">
          <p class="min-w-0 flex-1 text-[12.5px] leading-relaxed text-[#1e2433]">
            <span
              v-for="(part, index) in partsOf(requirement)"
              :key="index"
              :title="part.name"
              :class="part.name ? 'rounded bg-[#6c5ce7]/[0.16] text-[#6c5ce7]' : ''"
            >{{ part.text }}</span>
          </p>
          <span class="shrink-0 text-[11px] text-[#98a0ae]">来自《{{ requirement.material_name }}》</span>
        </div>
      </article>
    </template>
  </section>
</template>
