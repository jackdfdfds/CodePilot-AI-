<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { ElDialog } from 'element-plus/es/components/dialog/index'
import { ArrowRight, Check, CircleHelp, FlaskConical, Gauge, Layers3, X } from '@lucide/vue'
import { strategies, fmt, usage, effectText } from './present'
import { request } from './useWorkbench'
import type { Comparison, Policy, Run, Strategy } from './types'

const props = defineProps<{ task?: Run; canPractice: boolean }>()
const emit = defineEmits<{ close: []; practice: [settings: Policy] }>()
const tab = ref<'task' | 'compare'>(props.task?.context ? 'task' : 'compare')
const rows = ref<Comparison[]>([])
const error = ref('')
const policy = computed(() => props.task?.context)
const steps = computed(() => props.task?.rounds || [])
const last = computed(() => steps.value.filter((s) => s.context).at(-1))
const used = computed(() => last.value?.usage?.prompt ?? last.value?.context?.after ?? 0)
const ratio = computed(() =>
  policy.value ? Math.round((1000 * used.value) / policy.value.window) / 10 : 0,
)
const compacted = computed(() => steps.value.filter((s) => s.context?.effect === 'compact').length)
const truncated = computed(() => steps.value.filter((s) => s.context?.effect === 'truncate').length)
const selected = ref<Strategy>('compact')
const chosen = computed(() => rows.value.find((r) => r.policy.strategy === selected.value))
const notes: Record<Strategy, string> = {
  full: '将任务开始以来的消息都交给模型，保留原始工具结果。',
  truncate: '保留系统指令、任务和最近的完整轮次。更早的目录清单会从本轮输入中移除。',
  compact: '用一次额外的摘要请求替换较早的消息。此处使用本机预设摘要，不产生费用。',
}
async function load() {
  error.value = ''
  try {
    rows.value = await request<Comparison[]>('context/comparison')
  } catch {
    error.value = '暂时无法获取对比结果，请确认本地服务已连接。'
  }
}
onMounted(load)
</script>
<template>
  <ElDialog title="上下文管理" :model-value="true" align-center width="634px" @close="emit('close')">
    <div class="context-tabs">
      <button :aria-pressed="tab === 'task'" :disabled="!task" @click="tab = 'task'">
        <Gauge />当前任务
      </button>
      <button :aria-pressed="tab === 'compare'" @click="tab = 'compare'">
        <FlaskConical />离线策略对比
      </button>
    </div>
    <div v-if="tab === 'task' && task" class="context-task">
      <template v-if="policy">
        <section class="meter-panel">
          <div class="meter-label">
            <span><Layers3 />{{ strategies[policy.strategy] }}</span>
            <small>{{
              policy.strategy === 'full' ? '不自动裁剪' : '触发阈值 ' + policy.threshold + '%'
            }}</small>
          </div>
          <div class="meter-readout" v-if="last">
            <strong>{{ !last.usage ? '约 ' : '' }}{{ fmt(used) }}</strong>
            <span> / {{ fmt(policy.window) }} Token</span>
            <b>{{ ratio }}%</b>
          </div>
          <p v-else>正在准备首轮输入…</p>
          <div class="usage-meter">
            <i :style="{ width: Math.min(100, ratio) + '%' }"></i>
            <em v-if="policy.strategy !== 'full'" :style="{ left: policy.threshold + '%' }"></em>
          </div>
          <p>
            最近一次分析的输入{{ last?.usage ? '来自模型用量报告' : '由本机估算' }}。{{
              ratio > 100 ? '已超过目标窗口，保留了必要的完整消息。' : ''
            }}
          </p>
        </section>
        <div class="context-facts">
          <div>
            <span>{{ task.mode === 'demo' ? '预设轮数' : '请求次数' }}</span><b
              >{{ steps.length }} / {{ task.max_calls }}</b
            >
          </div>
          <div>
            <span>压缩次数</span><b>{{ compacted }}</b>
          </div>
          <div>
            <span>截断次数</span><b>{{ truncated }}</b>
          </div>
          <div>
            <span>累计 Token</span><b>{{ task.mode === 'demo' ? '无计费' : usage(task).label }}</b>
          </div>
        </div>
        <div class="log-head"><b>逐轮记录</b><small>处理前后为输入估算值</small></div>
        <div class="context-log">
          <div v-for="s in steps" :key="s.number">
            <div class="log-line">
              <span>第 {{ s.number }} 轮</span
              ><b>{{
                s.kind === 'summary' ? '生成摘要' : s.context ? effectText[s.context.effect] : s.title
              }}</b>
              <code v-if="s.context"
                >{{ fmt(s.context.before) }} <ArrowRight /> {{ fmt(s.context.after) }}</code
              >
              <code v-else-if="s.usage">{{ fmt(s.usage.prompt + s.usage.completion) }} Token</code>
              <span v-else>{{ task.mode === 'demo' ? '本机预设' : '用量未知' }}</span>
            </div>
            <p v-if="s.context?.detail">{{ s.context.detail }}</p>
            <details v-if="s.summary">
              <summary>查看保留的摘要</summary>
              <p>{{ s.summary }}</p>
            </details>
          </div>
        </div>
        <p class="safety">
          <CircleHelp />策略只影响发送给模型的消息。原始执行结果和审批记录保留在本机。摘要也占用一次请求。
        </p>
      </template>
      <template v-else>
        <p class="legacy-info">这条历史记录未保存上下文策略和窗口。以下仅展示已记录的 Token 用量。</p>
        <div class="log-head">
          <b>累计 Token</b><strong>{{ usage(task).label }}</strong>
        </div>
        <div class="context-log">
          <div v-for="s in steps" :key="s.number">
            <div class="log-line">
              <span>第 {{ s.number }} 轮</span>
              <code v-if="s.usage"
                >输入 {{ fmt(s.usage.prompt) }} · 输出 {{ fmt(s.usage.completion) }}</code
              >
              <span v-else>未知</span>
            </div>
          </div>
        </div>
      </template>
    </div>
    <div v-else class="compare-panel">
      <template v-if="chosen">
        <div class="log-head"><b>最后一轮需要多少上下文？</b><small>估算输入 Token</small></div>
        <p class="compare-caption">
          同一份脱敏练习 · 窗口 {{ fmt(chosen.policy.window) }} · 阈值 {{ chosen.policy.threshold }}%
        </p>
        <div class="bar-chart">
          <button
            v-for="r in rows"
            :key="r.policy.strategy"
            :aria-pressed="selected === r.policy.strategy"
            @click="selected = r.policy.strategy"
          >
            <span>{{ strategies[r.policy.strategy] }}</span>
            <span class="bar-track"
              ><i
                :class="r.policy.strategy"
                :style="{ width: Math.min(100, (100 * r.context.after) / r.policy.window) + '%' }"
              ></i
            ></span>
            <b>{{ fmt(r.context.after) }}</b><Check v-if="selected === r.policy.strategy" /><i v-else></i>
          </button>
        </div>
        <div class="comparison-info">
          <div>
            <b>{{ strategies[selected] }}</b><code
              >{{ fmt(chosen.context.before) }} → {{ fmt(chosen.context.after) }}</code
            >
            <small>{{ chosen.requests }} 轮 · {{ chosen.context.removed_turns }} 轮历史被替换或移除</small>
          </div>
          <p>{{ notes[selected] }}</p>
          <details v-if="chosen.summary">
            <summary>查看本机预设摘要</summary>
            <p>{{ chosen.summary }}</p>
          </details>
        </div>
        <p class="safety">
          <CircleHelp />只比较最后一轮输入。摘要也有成本，输入变短不代表整个任务的费用一定降低。
        </p>
      </template>
      <div v-else-if="error" class="notice error-box">
        {{ error }}<button class="secondary" @click="load">重试</button>
      </div>
      <div v-else class="loading"><span class="spinner" />计算中…</div>
    </div>
    <template #footer>
      <button type="button" class="secondary" @click="emit('close')"><X />关闭</button>
      <button
        v-if="tab === 'compare' && chosen"
        type="button"
        class="primary"
        :disabled="!canPractice"
        @click="emit('practice', chosen.policy)"
      >
        用此策略练习<ArrowRight />
      </button>
    </template>
  </ElDialog>
</template>
