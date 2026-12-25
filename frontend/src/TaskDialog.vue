<script setup lang="ts">
import { ref, computed } from 'vue'
import { ElDialog } from 'element-plus/es/components/dialog/index'
import { ArrowUp, ShieldCheck, Folder, Settings2, LoaderCircle } from '@lucide/vue'
import type { NewTask, Workspace, Provider } from './types'
import { strategies, modelLabel, providerLabel } from './present'
import FileIcon from './FileIcon.vue'
import ProviderMark from './ProviderMark.vue'
const props = defineProps<{
  task: NewTask
  space: Workspace
  online: boolean
  busy: boolean
  error: string
  providers: Provider[]
  previousProvider?: string
}>()
const emit = defineEmits<{ close: []; submit: [task: NewTask]; settings: [] }>()
const allow = ref(false)
const service = computed(() => props.providers.find((p) => p.id === props.task.provider))
const cross = computed(
  () =>
    !!props.task.parent_id && !!props.previousProvider && props.previousProvider !== props.task.provider,
)
const share = ref(false)
const allowed = computed(
  () => props.online && !props.busy && !!service.value?.configured && (!cross.value || share.value),
)
const selected = computed(() => props.task.selected_files)
function send() {
  if (!allowed.value) return
  emit('submit', {
    ...props.task,
    consent: true,
    share_history: cross.value && share.value,
    allow_selected: allow.value && !!selected.value.length,
  })
}
</script>
<template>
  <ElDialog
    :title="'发送到 ' + (service?.name || task.provider)"
    :model-value="true"
    width="492px"
    align-center
    :close-on-click-modal="!busy"
    :close-on-press-escape="!busy"
    :show-close="!busy"
    @close="emit('close')"
  >
    <template #header="{ titleId, titleClass }">
      <h2 :id="titleId" :class="[titleClass, 'send-to']">
        <ProviderMark :provider="task.provider" />{{ modelLabel(task, providers) }}
        <small
          v-if="service && !modelLabel(task, providers).startsWith(service.name)"
          :title="service.host"
          >{{ service.name }}</small
        >
      </h2>
    </template>
    <div class="send-project">
      <Folder />{{ space.name }}
      <span>{{ selected.length ? '已限定 ' + selected.length + ' 个文件' : '整个项目 · 只读' }}</span>
    </div>
    <div class="send-question">{{ task.goal }}</div>
    <div class="scope-list" v-if="selected.length">
      <div v-for="f in selected" :key="f"><FileIcon :path="f" />{{ f }}</div>
    </div>
    <label class="share-history" v-if="cross">
      <input type="checkbox" v-model="share" :disabled="busy" />
      <span
        >同意将上一轮问答发送给 {{ service?.name }}
        <small
          >上一轮使用 {{ providerLabel(previousProvider!, providers) }}，附上问题和回答（最多保留回答末尾
          8,000 字）。</small
        >
      </span>
    </label>
    <label class="permission" v-if="selected.length">
      <input type="checkbox" v-model="allow" :disabled="busy" />
      <span>本次允许直接读取所选文件<small>仅限本次问题。后续追问需要重新授权。</small></span>
    </label>
    <p v-if="!allow" class="fine-print"><ShieldCheck />查看目录、搜索和读取文件前逐次确认。</p>
    <button class="budget-link" :disabled="busy" @click="emit('settings')">
      <Settings2 />{{ strategies[task.context.strategy] }} · 最多 {{ task.max_calls }} 次请求（含摘要）
    </button>
    <p class="fine-print">
      {{ service?.name }} 按量计费。将发送问题、工具说明{{
        task.parent_id && !cross ? '、上一轮问题和回答（最多保留回答末尾 8,000 字）' : ''
      }}{{ allow ? '、所选文件名及范围内的工具结果' : '、确认后的结果和拒绝反馈' }}。单次输出上限
      {{ service?.output_limit.toLocaleString('en-US') }} Token{{
        task.provider === 'kimi' ? '（含推理）' : ''
      }}。
    </p>
    <p v-if="!service?.configured" class="error" role="alert">当前服务未配置，请返回重新选择模型。</p>
    <p v-else-if="error" class="error" role="alert">{{ error }}</p>
    <template #footer
      ><button class="secondary" :disabled="busy" @click="emit('close')">取消</button
      ><button class="primary" :disabled="!allowed" @click="send">
        <LoaderCircle v-if="busy" class="spin" /><ArrowUp v-else />{{ busy ? '发送中' : '确认发送' }}
      </button></template
    >
  </ElDialog>
</template>
