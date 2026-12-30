<script setup lang="ts">
import { ref, useId, onMounted, onBeforeUnmount, watch } from 'vue'
import { ShieldCheck, Check, ChevronDown, Zap } from '@lucide/vue'

const props = defineProps<{ automatic: boolean; provider: string; project: string; busy: boolean }>()
const emit = defineEmits<{ change: [automatic: boolean] }>()
const trigger = ref<HTMLButtonElement>()
const menu = ref<HTMLElement>()
const menuId = useId()
const visible = ref(false)
function place() {
  if (!trigger.value || !menu.value) return
  const rect = trigger.value.getBoundingClientRect()
  const width = Math.min(300, window.innerWidth - 24)
  const above = rect.top > window.innerHeight - rect.bottom
  const height = Math.max(120, (above ? rect.top : window.innerHeight - rect.bottom) - 20)
  Object.assign(menu.value.style, {
    width: width + 'px',
    left: Math.max(12, Math.min(rect.left, window.innerWidth - width - 12)) + 'px',
    top: above ? 'auto' : rect.bottom + 6 + 'px',
    bottom: above ? window.innerHeight - rect.top + 6 + 'px' : 'auto',
    maxHeight: height + 'px',
  })
}
function select(on: boolean) {
  menu.value?.hidePopover()
  emit('change', on)
  trigger.value?.focus()
}
function close() {
  if (visible.value) menu.value?.hidePopover()
}
watch(() => [props.project, props.provider], close)
onMounted(() => window.addEventListener('resize', place))
onBeforeUnmount(() => window.removeEventListener('resize', place))
</script>
<template>
  <button
    ref="trigger"
    class="access-button tool"
    :class="{ automatic }"
    :disabled="busy"
    :popovertarget="menuId"
    aria-label="读取权限"
    :aria-expanded="visible"
    :title="automatic ? '本项目自动读取' : '读取前询问'"
    @keydown.esc="visible && $event.stopPropagation()"
    @click="place"
  >
    <Zap v-if="automatic" /><ShieldCheck v-else /><span>{{ automatic ? '自动读取' : '读取前询问' }}</span
    ><ChevronDown />
  </button>
  <div
    :id="menuId"
    popover="auto"
    ref="menu"
    class="access-menu"
    @toggle="visible = !!menu?.matches(':popover-open')"
    @keydown.esc.stop
  >
    <header :title="project">{{ project }} · {{ provider }}</header>
    <button
      v-for="on in [false, true]"
      :key="String(on)"
      :aria-pressed="automatic === on"
      :disabled="busy"
      @click="select(on)"
    >
      <Zap v-if="on" /><ShieldCheck v-else />
      <span
        ><strong>{{ on ? '自动读取' : '读取前询问' }}</strong>
        <small>{{
          on
            ? '允许 ' +
              provider +
              ' 按需查看本项目的目录、搜索结果和代码片段。选了文件或目录时仅限所选范围。'
            : '每次提问时，由你决定允许哪些读取。'
        }}</small>
      </span>
      <Check v-if="automatic === on" class="access-check" />
    </button>
    <footer>仅控制文件读取，对此浏览器中的当前项目和服务商生效</footer>
  </div>
</template>
