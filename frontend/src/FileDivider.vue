<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'

const emit = defineEmits<{ width: [pixels: number] }>()
const handle = ref<HTMLElement>()
const key = 'cp.filePaneWidth'
const preferred = ref(Number(localStorage.getItem(key)) || 0)
const total = ref(0)
const min = 356
const max = computed(() => Math.max(min, Math.min(total.value - 360, Math.round(total.value * 0.72))))
const clamp = (n: number) => Math.round(Math.min(max.value, Math.max(min, n)))
const width = computed(() => clamp(preferred.value || Math.min(660, total.value * 0.44)))
const dragging = ref(false)
let start = 0
let observer: ResizeObserver | undefined
onMounted(() => {
  const parent = handle.value?.parentElement
  if (!parent) return
  total.value = parent.clientWidth
  observer = new ResizeObserver(() => (total.value = parent.clientWidth))
  observer.observe(parent)
})
onBeforeUnmount(() => observer?.disconnect())
watch(width, (n) => emit('width', n), { immediate: true })
function save() {
  if (preferred.value) localStorage.setItem(key, String(preferred.value))
  else localStorage.removeItem(key)
}
function begin(e: PointerEvent) {
  if (!e.isPrimary || e.button !== 0 || !handle.value) return
  start = e.clientX + width.value
  handle.value.setPointerCapture(e.pointerId)
  dragging.value = true
}
function move(e: PointerEvent) {
  if (dragging.value && e.isPrimary) preferred.value = clamp(start - e.clientX)
}
function end() {
  if (!dragging.value) return
  dragging.value = false
  save()
}
function set(n: number) {
  preferred.value = n ? clamp(n) : 0
  save()
}
</script>
<template>
  <div
    ref="handle"
    class="pane-divider"
    :class="{ dragging }"
    role="separator"
    tabindex="0"
    aria-orientation="vertical"
    aria-label="调整文件面板宽度"
    :aria-valuemin="min"
    :aria-valuemax="max"
    :aria-valuenow="width"
    :aria-valuetext="width + ' 像素'"
    title="拖动调整宽度，双击恢复默认"
    @pointerdown="begin"
    @pointermove="move"
    @lostpointercapture="end"
    @dblclick="set(0)"
    @keydown.enter.prevent="set(0)"
    @keydown.left.prevent="set(width + 32)"
    @keydown.right.prevent="set(width - 32)"
    @keydown.home.prevent="set(min)"
    @keydown.end.prevent="set(max)"
  />
</template>
