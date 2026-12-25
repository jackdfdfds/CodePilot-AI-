<script setup lang="ts">
import { computed, nextTick, ref, watch } from 'vue'
import { Check, Copy, WrapText } from '@lucide/vue'
import { highlight } from './markdown'
const props = defineProps<{ text: string; filename: string; start: number; line?: number }>()
const copied = ref('')
const wrap = ref(localStorage.getItem('cp.wrap') !== 'off')
function toggleWrap() {
  wrap.value = !wrap.value
  localStorage.setItem('cp.wrap', wrap.value ? 'on' : 'off')
}
const code = ref<HTMLElement>()
const rows = computed(() => {
  const lang = props.filename.split('.').pop()?.toLowerCase() || ''
  return props.text.split('\n').map((text, i) => ({ number: i + props.start, html: highlight(text, lang) }))
})
async function copy() {
  try {
    await navigator.clipboard.writeText(props.text)
    copied.value = '已复制'
  } catch {
    copied.value = '复制失败'
  }
  window.setTimeout(() => (copied.value = ''), 1800)
}
watch(
  () => [props.line, props.text, props.start],
  async () => {
    await nextTick()
    const el = code.value
    if (!el) return
    const hit = el.querySelector<HTMLElement>('.hit')
    el.scrollTop = hit ? hit.offsetTop - el.clientHeight / 3 : 0
    el.scrollLeft = 0
  },
  { immediate: true },
)
</script>
<template>
  <div class="source-heading">
    <span :title="filename">{{ filename }}</span>
    <button class="icon" :aria-pressed="wrap" title="自动换行" aria-label="自动换行" @click="toggleWrap">
      <WrapText />
    </button>
    <button class="icon" title="复制代码" aria-label="复制代码" @click="copy">
      <Check v-if="copied === '已复制'" /><Copy v-else /></button
    ><small v-if="copied">{{ copied }}</small>
  </div>
  <div ref="code" class="source-code" :class="{ wrapped: wrap }">
    <div v-for="r in rows" :key="r.number" :class="{ hit: r.number === line }">
      <i>{{ r.number }}</i><code v-html="r.html" />
    </div>
  </div>
</template>
