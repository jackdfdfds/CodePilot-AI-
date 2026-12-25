<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import {
  ArrowRight,
  Check,
  CheckCircle2,
  CircleAlert,
  CircleSlash,
  CircleX,
  FileText,
  LoaderCircle,
  ShieldCheck,
  TriangleAlert,
  X,
} from '@lucide/vue'
import { isReplay, tests } from './present'
import type { Action, Run, Round } from './types'
import OutputText from './OutputText.vue'

const props = defineProps<{ op: Action; step: Round; task: Run; busy: boolean }>()
const emit = defineEmits<{ decide: [id: string, allow: boolean, feedback: string] }>()
const feedback = ref('')
const rejecting = ref(false)
const raw = ref(false)
// The next approval can replace the previous button under a double-click.
const ready = ref(false)
let readyTimer: number | undefined
watch(
  () => props.op.status,
  (status) => {
    window.clearTimeout(readyTimer)
    ready.value = false
    if (status === 'waiting') readyTimer = window.setTimeout(() => (ready.value = true), 380)
  },
  { immediate: true },
)
onBeforeUnmount(() => window.clearTimeout(readyTimer))
const cases = computed(() => tests(props.op))
const passed = computed(() => cases.value.filter((t) => t.passed).length)
const initial = computed(() =>
  props.task.rounds
    .filter((s) => s.number < props.step.number)
    .flatMap((s) => s.actions)
    .find((op) => op.tool === 'test'),
)
const before = computed(() => tests(initial.value))
const previous = (name: string) => before.value.find((t) => t.name === name)
const labels: Record<string, string> = {
  test_inclusive_range: '包含右端点',
  test_invalid_reverse_range: '拒绝倒序区间',
  test_single_element_range: '单元素区间',
  test_single_numbers: '独立整数',
}
</script>
<template>
  <OutputText :text="op.command" :label="isReplay(task) ? '执行命令' : '只读工具'" kind="command" />
  <div v-if="op.status === 'waiting'" class="review" aria-live="polite">
    <div class="review-title"><ShieldCheck />等待你的审批</div>
    <details v-if="task.selected_files.length" class="review-scope">
      <summary>仅限已选的 {{ task.selected_files.length }} 个文件</summary>
      <code v-for="file in task.selected_files" :key="file">{{ file }}</code>
    </details>
    <p v-if="task.workspace_id !== 'practice'">
      {{
        op.tool === 'read_file'
          ? '读取上述文件第 ' + op.start_line + '–' + op.end_line + ' 行，最多 8,000 字符。'
          : op.tool === 'search_code'
            ? '在任务范围内搜索，只返回匹配的相对路径和行号。'
            : '列出任务范围内的相对文件名。'
      }}
      {{
        task.mode === 'demo'
          ? '仅在本机展示，练习不会调用模型。'
          : '同意后结果可能随分析或摘要请求发送给 DeepSeek。拒绝后只反馈拒绝状态和你的说明。'
      }}
    </p>
    <p v-else-if="task.mode === 'demo'">
      {{
        op.file ? '读取这个练习文件并在本地显示内容。' : '列出两个练习文件的名称。'
      }}本次练习不访问外部模型。
    </p>
    <p v-else>
      同意后，{{ op.file ? '该文件的完整内容' : '目录中的两个文件名' }}将随下一次请求发给
      DeepSeek。拒绝后只反馈拒绝状态和你的说明。
    </p>
    <template v-if="rejecting">
      <label for="feedback" class="field-label">给 Agent 的反馈（选填）</label>
      <textarea
        id="feedback"
        v-model="feedback"
        maxlength="300"
        rows="2"
        placeholder="例如：跳过这个文件，继续下一步"
      ></textarea>
    </template>
    <div class="review-controls">
      <template v-if="rejecting">
        <button type="button" class="secondary" @click="rejecting = false">返回</button>
        <button
          type="button"
          class="danger"
          :disabled="busy"
          @click="emit('decide', op.id, false, feedback.trim())"
        >
          确认拒绝
        </button>
      </template>
      <template v-else>
        <button type="button" class="secondary" :disabled="busy" @click="rejecting = true">
          <X />拒绝
        </button>
        <button
          type="button"
          class="primary"
          :disabled="busy || !ready"
          @click="emit('decide', op.id, true, '')"
        >
          <Check />同意执行
        </button>
      </template>
    </div>
  </div>
  <div v-else-if="op.status === 'queued'" class="notice">
    <CircleAlert />等待上一项动作处理完毕，尚未执行。
  </div>
  <div v-else-if="op.status === 'approved'" class="notice">
    <LoaderCircle class="spin" />已批准，正在读取。
  </div>
  <div v-else-if="op.status === 'rejected'" class="notice">
    <CircleSlash /><span
      >用户已拒绝，本动作未执行。{{ op.feedback ? '反馈为“' + op.feedback + '”' : '' }}</span
    >
  </div>
  <div v-else-if="op.status === 'cancelled' || op.status === 'skipped'" class="notice">
    <CircleSlash />此动作已停止，没有返回内容。
  </div>
  <div v-else-if="op.tool === 'submit'" class="submit-box">
    <CheckCircle2 />
    <div>
      <strong>任务已提交</strong>
      <p>框架接收了结束信号，退出状态为 {{ task.exit_status }}。</p>
      <p v-if="initial">测试结果记录在复测轮次。提交动作本身不包含测试。</p>
    </div>
  </div>
  <template v-else>
    <div v-if="op.warning" class="notice warning"><TriangleAlert />{{ op.warning }}</div>
    <div class="result-bar">
      <h4>执行结果</h4>
      <span v-if="op.returncode !== null" class="rc" :class="{ bad: op.returncode !== 0 }"
        >返回码 {{ op.returncode }}</span
      >
      <div v-if="cases.length" class="segments" role="group" aria-label="结果呈现方式">
        <button type="button" :aria-pressed="!raw" @click="raw = false">测试概览</button>
        <button type="button" :aria-pressed="raw" @click="raw = true">原始输出</button>
      </div>
    </div>
    <div v-if="cases.length && !raw" class="test-view">
      <div class="test-lead" :class="{ hasFailure: passed < cases.length }">
        <div>
          <CheckCircle2 v-if="passed === cases.length" /><TriangleAlert v-else />
          <strong>{{
            passed === cases.length ? '全部测试通过' : cases.length - passed + ' 项测试失败'
          }}</strong>
        </div>
        <div class="test-amount">
          <span v-if="before.length" class="before-count"
            >{{ before.filter((t) => t.passed).length }} / {{ before.length }}<ArrowRight
          /></span>
          <b>{{ passed }} / {{ cases.length }}</b>
        </div>
      </div>
      <table>
        <thead>
          <tr>
            <th>测试用例</th>
            <th v-if="before.length">修复前</th>
            <th>{{ before.length ? '修复后' : '本轮结果' }}</th>
          </tr>
        </thead>
        <tbody>
          <tr v-for="t in cases" :key="t.name">
            <td>
              <code>{{ t.name }}</code><span class="case-caption">{{ labels[t.name] }}</span>
            </td>
            <td v-if="before.length">
              <span class="case-result prev" :class="{ bad: !previous(t.name)?.passed }">
                <Check v-if="previous(t.name)?.passed" /><X v-else />{{
                  previous(t.name)?.passed ? '通过' : '失败'
                }}
              </span>
            </td>
            <td>
              <span class="case-result" :class="{ bad: !t.passed }">
                <Check v-if="t.passed" /><X v-else />{{ t.passed ? '通过' : '失败' }}
              </span>
            </td>
          </tr>
        </tbody>
      </table>
    </div>
    <OutputText
      v-else-if="op.result"
      :text="op.result"
      :start="op.start_line || 1"
      :label="op.tool === 'read_file' && op.file ? op.file : '原始输出'"
      :kind="op.tool === 'read_file' ? 'file' : 'output'"
    />
    <div class="empty-step" v-else>
      <FileText v-if="op.status === 'done'" /><CircleX v-else />未返回文本内容
    </div>
  </template>
</template>
