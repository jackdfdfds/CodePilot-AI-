<script setup lang="ts">
import { computed, ref, nextTick, watch } from 'vue'
import {
  ArrowUp,
  Paperclip,
  X,
  Settings2,
  SlidersHorizontal,
  ChevronDown,
  CircleAlert,
  LoaderCircle,
} from '@lucide/vue'
import { shortName } from './present'
import FileIcon from './FileIcon.vue'
const props = defineProps<{
  modelValue: string
  selected: string[]
  online: boolean
  configured: boolean
  busy: boolean
  missing: string[]
  follow: boolean
  model: string
  canSend: boolean
}>()
const emit = defineEmits<{
  'update:modelValue': [value: string]
  scope: [files: string[]]
  files: []
  send: []
  settings: []
}>()
const editor = ref<HTMLTextAreaElement>()
const ready = computed(
  () => props.modelValue.trim() && props.online && props.canSend && !props.busy && !props.missing.length,
)
function focus() {
  nextTick(() => editor.value?.focus())
}
function resize() {
  const el = editor.value
  if (!el) return
  el.style.height = 'auto'
  el.style.height = Math.min(el.scrollHeight, 200) + 'px'
}
watch(
  () => props.modelValue,
  () => nextTick(resize),
  { immediate: true },
)
function submit() {
  if (!ready.value) return
  if (props.configured) emit('send')
  else emit('settings')
}
function key(e: KeyboardEvent) {
  if (e.key === 'Enter' && !e.isComposing && !e.shiftKey && !e.altKey) {
    e.preventDefault()
    submit()
  }
}
defineExpose({ focus })
</script>
<template>
  <div class="ask-group">
    <div class="ask-box">
      <div class="attachments" v-if="selected.length">
        <button
          v-for="path in selected"
          :key="path"
          :class="{ missing: missing.includes(path) }"
          :title="path"
          :aria-label="'移除 ' + path"
          @click="
            emit(
              'scope',
              selected.filter((f) => f !== path),
            )
          "
        >
          <FileIcon :path="path" /><span>{{ shortName(path) }}</span
          ><X />
        </button>
      </div>
      <textarea
        ref="editor"
        :value="modelValue"
        rows="2"
        :placeholder="follow ? '继续提问…' : '描述你的问题，或粘贴报错信息…'"
        maxlength="4000"
        aria-label="输入问题"
        @input="emit('update:modelValue', ($event.target as HTMLTextAreaElement).value)"
        @keydown="key"
      ></textarea>
      <div class="ask-tools">
        <button class="tool" aria-label="选择文件" title="选择本次可以访问的文件" @click="emit('files')">
          <Paperclip /><span>{{
            selected.length ? '已选 ' + selected.length + ' 个文件' : '选择文件'
          }}</span>
        </button>
        <span class="grow"></span>
        <span class="counter" v-if="modelValue.length >= 3500">{{ modelValue.length }} / 4000</span>
        <button
          class="tool model"
          title="模型与上下文设置"
          aria-label="模型与上下文设置"
          @click="emit('settings')"
        >
          <SlidersHorizontal class="model-small" /><span>{{
            model === 'deepseek-chat' ? 'DeepSeek Chat' : model
          }}</span
          ><ChevronDown />
        </button>
        <button
          class="send"
          aria-label="发送问题"
          title="发送问题 · Enter"
          :disabled="!ready"
          @click="submit"
        >
          <LoaderCircle v-if="busy" class="spin" /><ArrowUp v-else />
        </button>
      </div>
    </div>
    <div class="ask-note danger-note" v-if="missing.length">
      <CircleAlert />已选文件不可用，请移除或重新选择。
    </div>
    <div class="ask-note" v-else-if="!configured">
      <CircleAlert />尚未配置模型密钥。<button class="text-btn" @click="emit('settings')">
        <Settings2 />查看设置
      </button>
    </div>
    <div class="ask-note" v-else-if="selected.length">
      仅在本次选择的 {{ selected.length }} 个文件内查询<span class="grow"></span
      ><button class="text-btn" @click="emit('scope', [])">清空选择</button>
    </div>
    <div v-else class="ask-note default-scope">
      按需查找项目文件，读取前会请你确认<span class="grow"></span
      ><span class="key-hint">Shift + Enter 换行</span>
    </div>
  </div>
</template>
