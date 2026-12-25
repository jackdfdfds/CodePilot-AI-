<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { Pause, Play } from '@lucide/vue'

const props = defineProps<{ suspended: boolean }>()
const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)')
const paused = ref(reducedMotion.matches || localStorage.getItem('cp.wave') === 'paused')
const label = computed(() => (paused.value ? '播放波形动画' : '暂停波形动画'))
const svg = ref<SVGSVGElement>()
const highlight = ref<SVGStopElement>()
const cycleSeconds = 5.6
const minFrameMs = 1000 / 60 - 0.8
const count = 17

// Adjacent strands follow the same travelling wave with a small phase lag.
function strand(t: number, phase: number, strength: number) {
  const p = phase - 0.9 * t
  const a = Math.sin(p) * strength
  const b = Math.sin(p - 1.65) * strength
  const c = Math.sin(p - 3.3) * strength
  const d = Math.sin(p - 4.95) * strength
  // Keep both ends anchored and let the crest travel from left to right.
  const px = (v: number) => Math.round(v * 100) / 100
  return [
    `M0 ${54 + 5 * t}`,
    `C58 ${px(70 - 25 * t + 8 * a)} ${px(78 + 12 * a)} ${px(46 - 28 * t + 17 * a)} ${px(125 + 12 * b)} ${px(64 - 19 * t + 9 * b)}`,
    `S${px(179 + 11 * b)} ${px(109 - 60 * t + 13 * b)} ${px(222 + 14 * c)} ${px(49 + 17 * t + 8 * c)}`,
    `S${px(281 + 14 * c)} ${px(38 + 54 * t + 14 * c)} ${px(313 + 6 * d)} ${px(55 + 8 * t + 6 * d)}`,
    `Q334 ${px(60 + 3 * t + 4 * d)} 360 55`,
  ].join(' ')
}
const initial = Array.from({ length: count }, (_, i) => strand(i / (count - 1), 0, 1))
let lines: SVGPathElement[] = []
let observer: IntersectionObserver | undefined
let visible = false
let request: number | undefined
let last = 0
let phase = 0
let impulse = 0
let energy = 0

function pulse() {
  if (request !== undefined) impulse = 1
}
defineExpose({ pulse })

function frame(now: number) {
  request = requestAnimationFrame(frame)
  // Skip redundant refreshes on high-rate displays without changing wave speed.
  if (now - last < minFrameMs) return
  const elapsed = Math.min((now - last) / 1000, 0.08)
  last = now
  energy += (impulse - energy) * (1 - Math.exp(-elapsed * 10))
  impulse *= Math.exp(-elapsed * 2.4)
  phase = (phase + (elapsed * (1 + energy) * 2 * Math.PI) / cycleSeconds) % (Math.PI * 2)
  // Update only the small SVG, keeping animation frames out of Vue's render cycle.
  lines.forEach((line, i) => line.setAttribute('d', strand(i / (count - 1), phase, 1 + energy * 0.23)))
  highlight.value?.setAttribute('offset', String(0.48 + 0.17 * Math.sin(phase)))
}
function sync() {
  if (!svg.value || paused.value || props.suspended || !visible || document.hidden) {
    if (request !== undefined) cancelAnimationFrame(request)
    request = undefined
  } else if (request === undefined) {
    last = performance.now()
    request = requestAnimationFrame(frame)
  }
}
function toggle() {
  paused.value = !paused.value
  if (paused.value) localStorage.setItem('cp.wave', 'paused')
  else localStorage.removeItem('cp.wave')
}
function systemPreference() {
  paused.value = reducedMotion.matches || localStorage.getItem('cp.wave') === 'paused'
}
watch([paused, () => props.suspended], sync)
onMounted(() => {
  const node = svg.value!
  lines = Array.from(node.querySelectorAll('path'))
  observer = new IntersectionObserver(([entry]) => {
    visible = entry.isIntersecting
    sync()
  })
  observer.observe(node)
  reducedMotion.addEventListener('change', systemPreference)
  document.addEventListener('visibilitychange', sync)
})
onBeforeUnmount(() => {
  observer?.disconnect()
  reducedMotion.removeEventListener('change', systemPreference)
  document.removeEventListener('visibilitychange', sync)
  if (request !== undefined) cancelAnimationFrame(request)
})
</script>
<template>
  <button type="button" class="signal-toggle" :title="label" :aria-label="label" @click="toggle">
    <svg ref="svg" viewBox="0 0 360 108" class="signal" aria-hidden="true" fill="none">
      <defs>
        <linearGradient id="signal-paint" x1="0%" x2="100%">
          <stop stop-color="currentColor" stop-opacity="0" />
          <stop offset=".23" stop-color="currentColor" stop-opacity=".82" />
          <stop ref="highlight" offset=".48" stop-color="var(--crest)" />
          <stop offset=".74" stop-color="currentColor" />
          <stop offset="1" stop-color="currentColor" stop-opacity="0" />
        </linearGradient>
      </defs>
      <g stroke="url(#signal-paint)" stroke-width="1.18">
        <path v-for="(d, i) in initial" :key="i" :d="d" :opacity="1 - 0.02 * i" />
      </g>
    </svg>
    <Play v-if="paused" aria-hidden="true" /><Pause v-else aria-hidden="true" />
  </button>
</template>
