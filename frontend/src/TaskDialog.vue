<script setup lang="ts">
import { ref, computed } from 'vue'
import { ElDialog } from 'element-plus/es/components/dialog/index'
import { ArrowRight, Check, Folder, Laptop, LockKeyhole, Orbit } from 'lucide-vue-next'
import type { NewTask, Setup } from './types'

const props = defineProps<{ setup: Setup; busy: boolean; error: string; online: boolean }>()
const emit = defineEmits<{ close: []; start: [data: NewTask] }>()
const selected = ref<'demo' | 'deepseek'>('demo')
const live = computed(() => selected.value === 'deepseek')
const consent = ref(false)
const question = ref('请用中文解释两个文件的职责，指出区间边界问题，给出相关行号。不要修改文件。')
const ready = computed(
  () =>
    props.online &&
    !props.busy &&
    (!live.value || (consent.value && props.setup.deepseek_enabled && question.value.trim())),
)
let requestId = ''
let lastGoal = ''
function selectDemo() {
  selected.value = 'demo'
  consent.value = false
}
function submit() {
  if (!ready.value) return
  const goal = live.value ? question.value.trim() : '只读审批练习'
  const fingerprint = selected.value + '|' + goal
  if (lastGoal !== fingerprint || !requestId) requestId = crypto.randomUUID()
  lastGoal = fingerprint
  emit('start', { mode: selected.value, goal, consent: live.value && consent.value, request_id: requestId })
}
</script>
<template>
  <ElDialog
    :model-value="true"
    title="新建任务"
    width="554px"
    align-center
    :close-on-click-modal="false"
    :close-on-press-escape="!busy"
    :show-close="!busy"
    @close="emit('close')"
  >
    <form id="new-task" @submit.prevent="submit">
      <div class="project-info">
        <Folder />{{ setup.project }}<span><LockKeyhole />只读</span>
      </div>
      <div class="choices">
        <button type="button" :aria-pressed="!live" @click="selectDemo">
          <Laptop /><strong>离线审批练习</strong><span>预设动作 · 免费</span><Check v-if="!live" />
        </button>
        <button type="button" :aria-pressed="live" @click="selected = 'deepseek'">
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
          rows="3"
          maxlength="800"
          placeholder="描述你希望了解的问题"
          @keydown.ctrl.enter.prevent="submit"
        ></textarea>
        <div class="send-info">
          <strong>将发送至 DeepSeek</strong>
          <p>
            你的问题、只读指令、工具说明（含以下文件名）和审批反馈。只有获准读取的内容才会随下一轮请求发送。
          </p>
          <div>
            <code v-for="file in setup.files" :key="file">{{ file }}</code>
          </div>
        </div>
        <label v-if="setup.deepseek_enabled" class="consent">
          <input v-model="consent" type="checkbox" />我同意以上发送范围和按量计费，本次最多
          {{ setup.max_calls }} 次模型请求。
        </label>
        <p v-else class="error-text">后端尚未配置 DEEPSEEK_API_KEY。设置环境变量后请重启服务。</p>
      </template>
      <div v-else class="demo-info">
        <b>体验文件读取审批</b>
        <p>先浏览练习目录，再逐项审批两个 Python 文件，最后查看基于审批结果生成的预设摘要。</p>
        <p>所有操作都在本机完成，不会修改文件或调用付费模型。</p>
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
