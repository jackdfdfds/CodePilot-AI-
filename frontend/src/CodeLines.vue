<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { ChevronLeft, ChevronRight } from '@lucide/vue'
import { highlightedLines } from './reader'

const props = defineProps<{ text: string; filename: string; start: number; line?: number; wrap: boolean }>()
const code = ref<HTMLElement>()
const hit = ref(0)
const offset = ref(0)
const pageSize = 800
const lines = computed(() => {
  // Match the backend's splitlines() for source links, including CRLF and final newlines.
  const parts = props.text.split(/\r\n|[\n\r\v\f\x1c-\x1e\x85\u2028\u2029]/)
  if (parts.at(-1) === '') parts.pop()
  return parts
})
const paged = computed(() => lines.value.length > 1600)
const end = computed(() =>
  paged.value ? Math.min(lines.value.length, offset.value + pageSize) : lines.value.length,
)
const rows = computed(() => {
  const ext = props.filename.split('/').at(-1)?.split('.').at(-1)?.toLowerCase() || ''
  return highlightedLines(lines.value.slice(offset.value, end.value), ext).map((html, i) => ({
    number: props.start + offset.value + i,
    html,
  }))
})

async function go(line = 0) {
  const i = line - props.start
  hit.value = i >= 0 && i < lines.value.length ? line : 0
  offset.value = paged.value && hit.value ? Math.floor(i / pageSize) * pageSize : 0
  await nextTick()
  const el = code.value
  if (!el) return
  const selected = el.querySelector<HTMLElement>('.hit')
  el.scrollTop = selected ? selected.offsetTop - el.clientHeight / 3 : 0
  el.scrollLeft = 0
}
function topLine() {
  const el = code.value
  if (!el) return props.start
  for (const row of el.children as HTMLCollectionOf<HTMLElement>) {
    if (row.offsetTop + row.offsetHeight > el.scrollTop + 12) return Number(row.dataset.line)
  }
  return offset.value + props.start
}
function page(delta: number) {
  offset.value += delta * pageSize
  hit.value = 0
  code.value?.scrollTo(0, 0)
}
watch(
  () => [props.text, props.start, props.line],
  () => go(props.line),
  { immediate: true },
)
defineExpose({ go, topLine })
</script>
<template>
  <div v-if="paged" class="source-pager">
    <button class="icon" aria-label="上一段" :disabled="!offset" @click="page(-1)"><ChevronLeft /></button>
    <span>{{ offset + 1 }}–{{ end }} / {{ lines.length }} 行</span>
    <button class="icon" aria-label="下一段" :disabled="end >= lines.length" @click="page(1)">
      <ChevronRight />
    </button>
  </div>
  <div ref="code" class="source-code" :class="{ wrapped: wrap }" tabindex="0" aria-label="源文件内容">
    <div v-for="r in rows" :key="r.number" :data-line="r.number" :class="{ hit: r.number === hit }">
      <i aria-hidden="true">{{ r.number }}</i><code v-html="r.html" />
    </div>
  </div>
</template>
