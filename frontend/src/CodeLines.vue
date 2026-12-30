<script setup lang="ts">
import { computed, nextTick, onMounted, onUnmounted, ref, watch } from 'vue'
import { ChevronLeft, ChevronRight } from '@lucide/vue'
import { highlightedLines } from './reader'
import { sourceLines } from './present'
import type { ReaderPosition } from './types'

const props = defineProps<{
  text: string
  filename: string
  start: number
  position?: ReaderPosition
  wrap: boolean
  excerpt?: boolean
}>()
const code = ref<HTMLElement>()
const hit = ref(0)
const lastHit = ref(0)
const offset = ref(0)
const pageSize = 800
const lines = computed(() => sourceLines(props.text, props.excerpt))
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

async function go({ line = 0, endLine = line, scrollLine }: ReaderPosition = {}) {
  const i = line - props.start
  hit.value = i >= 0 && i < lines.value.length ? line : 0
  lastHit.value = hit.value ? Math.max(line, endLine) : 0
  const anchor = (scrollLine || hit.value) - props.start
  offset.value = paged.value && anchor >= 0 ? Math.floor(anchor / pageSize) * pageSize : 0
  await nextTick()
  const el = code.value
  if (!el) return
  const selected = el.querySelector<HTMLElement>('.hit')
  const context = lastHit.value > hit.value ? Math.min(48, el.clientHeight / 6) : el.clientHeight / 3
  const row = scrollLine && el.querySelector<HTMLElement>('[data-line="' + scrollLine + '"]')
  el.scrollTop = row ? row.offsetTop - 12 : selected ? selected.offsetTop - context : 0
  el.scrollLeft = 0
  remember()
}

// Wrapped lines change height when the split moves. Keep a visible citation anchored,
// or follow the first visible row once the reader has scrolled elsewhere.
let anchor: { row: HTMLElement; top: number; width: number } | undefined
let observer: ResizeObserver | undefined
function firstVisible(el: HTMLElement) {
  const rows = el.children as HTMLCollectionOf<HTMLElement>
  const top = el.scrollTop + 12
  let low = 0,
    high = rows.length
  while (low < high) {
    const mid = (low + high) >>> 1
    if (rows[mid].offsetTop + rows[mid].offsetHeight > top) high = mid
    else low = mid + 1
  }
  return rows[low]
}
function topLine() {
  return (code.value && Number(firstVisible(code.value)?.dataset.line)) || offset.value + props.start
}
function scrollAnchor() {
  const el = code.value
  if (!el) return props.position?.scrollLine
  const target = el.querySelector<HTMLElement>('.hit')
  if (
    target &&
    Number(target.dataset.line) === hit.value &&
    target.offsetTop + target.offsetHeight > el.scrollTop &&
    target.offsetTop < el.scrollTop + el.clientHeight
  )
    return undefined
  return topLine()
}
function remember() {
  const el = code.value
  if (!el) return
  const selected = hit.value ? el.querySelector<HTMLElement>('.hit') : null
  const row =
    selected && selected.offsetTop >= el.scrollTop && selected.offsetTop < el.scrollTop + el.clientHeight
      ? selected
      : firstVisible(el)
  anchor = row ? { row, top: row.offsetTop - el.scrollTop, width: el.clientWidth } : undefined
}
function track() {
  if (!anchor || code.value?.clientWidth === anchor.width) remember()
}
function restore() {
  const el = code.value
  if (el && anchor && el.contains(anchor.row)) {
    const top = Math.max(1 - anchor.row.offsetHeight, Math.min(anchor.top, el.clientHeight - 24))
    el.scrollTop = anchor.row.offsetTop - top
  }
  remember()
}
function page(delta: number) {
  offset.value += delta * pageSize
  code.value?.scrollTo(0, 0)
  nextTick(remember)
}
onMounted(() => {
  observer = new ResizeObserver(restore)
  if (code.value) observer.observe(code.value)
})
onUnmounted(() => observer?.disconnect())
watch(() => props.wrap, restore, { flush: 'post' })
watch(
  () => [props.text, props.start, props.position, props.excerpt],
  () => go(props.position),
  { immediate: true },
)
defineExpose({ scrollAnchor })
</script>
<template>
  <div v-if="paged" class="source-pager">
    <button class="icon" aria-label="上一段" :disabled="!offset" @click="page(-1)"><ChevronLeft /></button>
    <span>{{ offset + 1 }}–{{ end }} / {{ lines.length }} 行</span>
    <button class="icon" aria-label="下一段" :disabled="end >= lines.length" @click="page(1)">
      <ChevronRight />
    </button>
  </div>
  <div
    ref="code"
    class="source-code"
    :class="{ wrapped: wrap }"
    tabindex="0"
    aria-label="源文件内容"
    @scroll.passive="track"
  >
    <div
      v-for="r in rows"
      :key="r.number"
      :data-line="r.number"
      :class="{ hit: r.number >= hit && r.number <= lastHit }"
    >
      <i aria-hidden="true">{{ r.number }}</i><code v-html="r.html" />
    </div>
  </div>
</template>
