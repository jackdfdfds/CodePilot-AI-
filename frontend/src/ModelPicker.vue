<script setup lang="ts">
import { computed, nextTick, ref, useId, onBeforeUnmount, watch } from 'vue'
import { Check, ChevronDown, Settings2, SlidersHorizontal, Boxes } from '@lucide/vue'
import type { ModelChoice, Provider } from './types'
import { modelLabel } from './present'
import ProviderMark from './ProviderMark.vue'

const props = defineProps<{ providers: Provider[]; choice?: ModelChoice; busy: boolean }>()
const emit = defineEmits<{
  pick: [choice: ModelChoice]
  settings: [page: 'models' | 'advanced']
  open: []
}>()
const trigger = ref<HTMLButtonElement>()
const menu = ref<HTMLElement>()
const shown = ref(false)
const id = useId()
const list = computed(() => props.providers.filter((p) => p.configured))
const label = computed(() => (props.choice ? modelLabel(props.choice, props.providers) : '选择模型'))
const position = ref<Record<string, string>>({})
function place() {
  const button = trigger.value
  if (!button || !shown.value) return
  const box = button.getBoundingClientRect()
  const view = window.visualViewport
  const edge = view?.offsetTop || 0
  const bottom = edge + (view?.height || window.innerHeight)
  const width = Math.min(284, window.innerWidth - 24)
  const above = box.top - edge - 18
  const below = bottom - box.bottom - 18
  // Keep the draft visible on the home screen. The composer in a thread sits at the bottom.
  const row = 39
  const footer = 60 // fixed shortcuts, outer padding and borders
  const count = list.value.reduce((n, p) => n + p.models.length, 0)
  const up = below < footer + Math.min(4, count) * row && above > below
  const visible = Math.max(1, Math.min(9, Math.floor(((up ? above : below) - footer) / row)))
  const max = visible * row + footer
  position.value = {
    left: Math.max(12, Math.min(box.left - 4, window.innerWidth - width - 12)) + 'px',
    width: width + 'px',
    maxHeight: max + 'px',
    '--option-height': row + 'px',
    ...(up ? { bottom: window.innerHeight - box.top + 7 + 'px' } : { top: box.bottom + 7 + 'px' }),
    transformOrigin: up ? 'bottom left' : 'top left',
  }
}
function close(focus = false) {
  shown.value = false
  if (focus) trigger.value?.focus({ preventScroll: true })
}
function buttons() {
  return Array.from(menu.value?.querySelectorAll<HTMLButtonElement>('button') || [])
}
async function show(last = false) {
  emit('open')
  if (!list.value.length) return emit('settings', 'models')
  shown.value = true
  place()
  await nextTick()
  const options = buttons()
  const checked = options.find((el) => el.getAttribute('aria-checked') === 'true')
  const option = last ? options.at(-1) : checked || options[0]
  option?.focus({ preventScroll: true })
  option?.scrollIntoView({ block: 'nearest' })
}
function pick(provider: string, model: string) {
  close()
  emit('pick', { provider, model })
}
function configure(page: 'models' | 'advanced') {
  close()
  emit('settings', page)
}
function key(e: KeyboardEvent) {
  if (e.key === 'Escape') {
    e.stopPropagation()
    e.preventDefault()
    close(true)
    return
  }
  if (e.key === 'Tab') {
    close(true)
    return
  }
  if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(e.key)) return
  e.preventDefault()
  const options = buttons()
  const i = options.indexOf(document.activeElement as HTMLButtonElement)
  const n =
    e.key === 'Home' ? 0 : e.key === 'End' ? options.length - 1 : i + (e.key === 'ArrowDown' ? 1 : -1)
  options[(n + options.length) % options.length]?.focus()
}
function outside(e: Event) {
  const el = e.target as Node
  if (!trigger.value?.contains(el) && !menu.value?.contains(el)) close()
}
function listen(enable: boolean) {
  const method = enable ? 'addEventListener' : 'removeEventListener'
  document[method]('pointerdown', outside, true)
  document[method]('focusin', outside, true)
  window[method]('resize', place)
  window[method]('scroll', place, true)
  window.visualViewport?.[method]('resize', place)
  window.visualViewport?.[method]('scroll', place)
}
watch(shown, listen)
watch(list, () => {
  if (shown.value && !list.value.length) close(true)
  else if (shown.value) place()
})
onBeforeUnmount(() => listen(false))
</script>
<template>
  <button
    ref="trigger"
    class="tool model"
    aria-haspopup="menu"
    :aria-expanded="shown"
    :aria-controls="shown ? id : undefined"
    aria-label="选择模型"
    :title="label"
    :disabled="busy"
    @click="shown ? close() : show()"
    @keydown.down.prevent="show()"
    @keydown.up.prevent="show(true)"
  >
    <span class="model-emblem"
      ><ProviderMark v-if="choice" :provider="choice.provider" /><Boxes v-else
    /></span>
    <span>{{ label }}</span><ChevronDown />
  </button>
  <Teleport to="body">
    <div
      v-if="shown"
      :id="id"
      ref="menu"
      :style="position"
      class="model-menu"
      role="menu"
      aria-label="可用模型"
      @keydown="key"
    >
      <div class="model-options">
        <div v-for="p in list" :key="p.id" role="group" :aria-label="p.name">
          <button
            v-for="m in p.models"
            :key="m.id"
            role="menuitemradio"
            tabindex="-1"
            :title="m.id"
            :aria-checked="choice?.provider === p.id && choice.model === m.id"
            @click="pick(p.id, m.id)"
          >
            <ProviderMark :provider="p.id" />{{ m.name
            }}<Check v-if="choice?.provider === p.id && choice.model === m.id" />
          </button>
        </div>
      </div>
      <div class="model-shortcuts">
        <button role="menuitem" tabindex="-1" @click="configure('models')"><Settings2 />管理模型</button>
        <button
          role="menuitem"
          tabindex="-1"
          title="高级设置"
          aria-label="高级设置"
          @click="configure('advanced')"
        >
          <SlidersHorizontal />
        </button>
      </div>
    </div>
  </Teleport>
</template>
