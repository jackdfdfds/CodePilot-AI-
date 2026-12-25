<script setup lang="ts">
import { ref, computed, watch } from 'vue'
import { ElDialog } from 'element-plus/es/components/dialog/index'
import { ArrowRight, Check, Folder, Laptop, LockKeyhole, Orbit, SlidersHorizontal } from '@lucide/vue'
import type { NewTask, Setup, Policy, Workspace, Strategy } from './types'
import { fmt, strategies } from './present'

const props = defineProps<{
  setup: Setup
  busy: boolean
  error: string
  online: boolean
  workspace: Workspace
  selectedFiles: string[]
  preset?: Policy
}>()
const emit = defineEmits<{ close: []; start: [data: NewTask] }>()
const selected = ref<'demo' | 'deepseek'>('demo')
const live = computed(() => selected.value === 'deepseek')
const builtin = computed(() => props.workspace.kind === 'practice')
const consent = ref(false)
const question = ref(
  builtin.value
    ? '请用中文解释两个文件的职责，指出区间边界问题，给出相关行号。不要修改文件。'
    : '请用中文说明项目结构、核心模块与调用流程，给出能核对的文件路径和行号。不要修改文件。',
)
const defaults = (mode: 'demo' | 'deepseek'): Policy =>
  mode === 'demo'
    ? { strategy: 'compact', window: 1024, threshold: 70, keep_ratio: 40 }
    : { strategy: 'compact', window: 65536, threshold: 90, keep_ratio: 50 }
const policy = ref<Policy>({ ...(props.preset || defaults('demo')) })
const maxCalls = ref(props.setup.max_calls)
const toolsOpen = ref(false)
const choices: Strategy[] = ['compact', 'truncate', 'full']
const explanations = {
  compact: '达到阈值后用摘要替换旧消息。摘要占用一次请求，始终为最终回答保留一次。',
  truncate: '达到阈值后移除较早的完整轮次，保留系统指令、原始任务和最近一次工具结果。',
  full: '发送本次任务的全部历史消息。输入接近模型容量时会停止，避免请求过长。',
}
const files = computed(() => (builtin.value ? props.setup.files : props.selectedFiles))
const invalidRatio = computed(
  () => policy.value.strategy === 'truncate' && policy.value.keep_ratio >= policy.value.threshold,
)
const ready = computed(
  () =>
    props.online &&
    !props.busy &&
    !invalidRatio.value &&
    (!live.value || (consent.value && props.setup.deepseek_enabled && question.value.trim())),
)
let requestId = ''
let lastGoal = ''
function selectMode(mode: 'demo' | 'deepseek') {
  if (selected.value === mode) return
  selected.value = mode
  policy.value = { ...defaults(mode), strategy: policy.value.strategy }
  maxCalls.value = props.setup.max_calls
}
watch(
  [selected, question, maxCalls, policy, () => props.selectedFiles, () => props.workspace.id],
  () => {
    consent.value = false
  },
  { deep: true },
)
function submit() {
  if (!ready.value) return
  const goal = live.value ? question.value.trim() : '只读审批练习'
  const data = {
    mode: selected.value,
    goal,
    workspace_id: props.workspace.id,
    selected_files: props.selectedFiles,
    context: { ...policy.value },
    max_calls: maxCalls.value,
    consent: live.value && consent.value,
  }
  const fingerprint = JSON.stringify(data)
  if (lastGoal !== fingerprint || !requestId) requestId = crypto.randomUUID()
  lastGoal = fingerprint
  emit('start', { ...data, request_id: requestId })
}
</script>
<template>
  <ElDialog
    :model-value="true"
    title="新建任务"
    width="604px"
    align-center
    :close-on-click-modal="false"
    :close-on-press-escape="!busy"
    :show-close="!busy"
    @close="emit('close')"
  >
    <form id="new-task" @submit.prevent="submit">
      <div class="project-info">
        <Folder /><strong :title="workspace.path">{{ builtin ? setup.project : workspace.name }}</strong>
        <span
          ><LockKeyhole />{{ !builtin && files.length ? '限 ' + files.length + ' 个文件' : '只读' }}</span
        >
      </div>
      <div class="choices">
        <button type="button" :aria-pressed="!live" @click="selectMode('demo')">
          <Laptop /><strong>离线审批练习</strong><span>预设动作 · 免费</span><Check v-if="!live" />
        </button>
        <button type="button" :aria-pressed="live" @click="selectMode('deepseek')">
          <Orbit /><strong>DeepSeek 分析</strong><span>真实模型 · 按量计费</span><Check v-if="live" />
        </button>
      </div>
      <template v-if="live">
        <label class="field-label" for="question"
          >任务目标<span>{{ question.length }} / 800</span></label
        >
        <textarea
          id="question"
          v-model="question"
          rows="2"
          maxlength="800"
          placeholder="描述你希望了解的问题"
          @keydown.ctrl.enter.prevent="submit"
        ></textarea>
      </template>
      <section class="policy-select">
        <div class="field-label">
          上下文策略
          <button
            type="button"
            class="scope-link"
            :aria-expanded="toolsOpen"
            @click="toolsOpen = !toolsOpen"
          >
            <SlidersHorizontal />{{ toolsOpen ? '收起设置' : '预算设置' }}
          </button>
        </div>
        <div class="strategy-tabs">
          <button
            v-for="c in choices"
            type="button"
            :key="c"
            :aria-pressed="policy.strategy === c"
            @click="policy.strategy = c"
          >
            {{ strategies[c] }}<Check v-if="policy.strategy === c" />
          </button>
        </div>
        <p>{{ explanations[policy.strategy] }}</p>
        <div class="policy-settings" v-if="toolsOpen">
          <label
            >目标窗口
            <select v-model.number="policy.window" aria-label="目标窗口">
              <option
                v-for="size in [1024, 2048, 4096, 8192, 16384, 32768, 65536]"
                :key="size"
                :value="size"
              >
                {{ fmt(size) }} Token
              </option>
            </select>
          </label>
          <label
            >请求上限
            <select v-model.number="maxCalls" aria-label="请求上限">
              <option
                v-for="n in [3, 4, 6, 8, 12].filter((v) => v <= setup.request_limit)"
                :key="n"
                :value="n"
              >
                {{ n }} 次（含摘要）
              </option>
            </select>
          </label>
          <label v-if="policy.strategy !== 'full'"
            >触发阈值 {{ policy.threshold }}%
            <input
              type="range"
              v-model.number="policy.threshold"
              min="20"
              max="95"
              step="5"
              aria-label="触发阈值"
            />
          </label>
          <label v-if="policy.strategy === 'truncate'"
            >截断保留目标 {{ policy.keep_ratio }}%
            <input
              type="range"
              v-model.number="policy.keep_ratio"
              min="5"
              max="90"
              step="5"
              aria-label="截断保留目标"
            />
          </label>
        </div>
        <p class="policy-facts" v-else>
          {{ fmt(policy.window) }} Token{{
            policy.strategy === 'full' ? '' : ' · 阈值 ' + policy.threshold + '%'
          }}
          · 最多 {{ maxCalls }} 次{{ live ? '请求' : '预设回复' }}
        </p>
        <p v-if="invalidRatio" class="error-text">截断保留目标需低于触发阈值。</p>
      </section>
      <template v-if="live">
        <div class="send-info">
          <strong>将发送至 DeepSeek</strong>
          <p>
            问题、工具说明、审批反馈和获准的结果可能用于分析及摘要。{{
              builtin
                ? '工具说明含以下两个练习文件名。'
                : '仅在批准后发送相对路径、搜索行号或源码片段。请检查范围，勿发送机密。'
            }}
          </p>
          <div v-if="files.length">
            <code v-for="file in files" :key="file">{{ file }}</code>
          </div>
          <p v-else><b>当前范围为工作区全部可用文件。</b> 可返回项目文件页勾选指定文件。</p>
        </div>
        <label v-if="setup.deepseek_enabled" class="consent">
          <input v-model="consent" type="checkbox" />我同意以上发送范围和按量计费，本次最多
          {{ maxCalls }} 次模型请求（含摘要）。
        </label>
        <p v-else class="error-text">后端尚未配置 DEEPSEEK_API_KEY。设置环境变量后请重启服务。</p>
      </template>
      <div v-else class="demo-info">
        <b>体验文件读取审批</b>
        <p>
          先浏览{{ builtin ? '练习目录' : '任务中的文件列表' }}，再逐项审批{{
            builtin ? '两个 Python 文件' : '前两个可用文件的预览'
          }}，最后查看预设摘要。全程在本机完成，不调用外部模型。
        </p>
        <div v-if="!builtin && files.length" class="file-tags">
          <code v-for="f in files" :key="f">{{ f }}</code>
        </div>
      </div>
      <p class="error-text" role="alert" v-if="error">{{ error }}</p>
    </form>
    <template #footer>
      <button class="secondary" :disabled="busy" @click="emit('close')">取消</button>
      <button class="primary" form="new-task" type="submit" :disabled="!ready">
        {{ busy ? '正在创建' : live ? '开始分析' : '开始练习' }}<ArrowRight />
      </button>
    </template>
  </ElDialog>
</template>
