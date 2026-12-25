<script setup lang="ts">
import { computed } from 'vue'
import { ElDialog } from 'element-plus/es/components/dialog/index'
import { ArrowRight, Gauge, Settings2 } from '@lucide/vue'
import type { Run, Provider } from './types'
import { strategies, fmt, usage, effectText, providerLabel } from './present'
const props = defineProps<{ task: Run; providers: Provider[] }>()
const emit = defineEmits<{ close: []; settings: [] }>()
const policy = computed(() => props.task.context)
const steps = computed(() => props.task.rounds)
const last = computed(() => steps.value.filter((s) => s.context).at(-1))
const used = computed(() => last.value?.usage?.prompt ?? last.value?.context?.after ?? 0)
const ratio = computed(() =>
  policy.value ? Math.round((1000 * used.value) / policy.value.window) / 10 : 0,
)
const token = computed(() => usage(props.task))
</script>
<template>
  <ElDialog title="上下文与用量" width="540px" align-center :model-value="true" @close="emit('close')">
    <p class="usage-model">
      {{ providerLabel(task.provider, providers) }} <code>{{ task.model }}</code>
    </p>
    <div class="meter" v-if="policy">
      <div class="line-spread">
        <span><Gauge />{{ strategies[policy.strategy] }}</span
        ><small>{{
          policy.strategy === 'full' ? '保留全部历史' : '触发阈值 ' + policy.threshold + '%'
        }}</small>
      </div>
      <div v-if="last" class="readout">
        <b>{{ last.usage ? '' : '约 ' }}{{ fmt(used) }}</b> / {{ fmt(policy.window) }} Token
        <strong>{{ ratio }}%</strong>
      </div>
      <p v-else>等待模型返回</p>
      <div class="meter-track">
        <i :style="{ width: Math.min(100, ratio) + '%' }"></i
        ><em v-if="policy.strategy !== 'full'" :style="{ left: policy.threshold + '%' }"></em>
      </div>
      <small>最近一次输入 · {{ last?.usage ? '模型用量报告' : '本机估算' }}</small>
    </div>
    <div class="metrics">
      <div>
        <small>请求</small><b>{{ steps.length }} / {{ task.max_calls }}</b>
      </div>
      <div>
        <small>压缩</small><b>{{ steps.filter((s) => s.context?.effect === 'compact').length }} 次</b>
      </div>
      <div>
        <small>截断</small><b>{{ steps.filter((s) => s.context?.effect === 'truncate').length }} 次</b>
      </div>
      <div :title="'输入 ' + fmt(token.prompt) + ' · 输出 ' + fmt(token.completion)">
        <small>累计 Token</small><b>{{ token.label }}</b>
      </div>
    </div>
    <div class="line-spread">
      <h3>请求记录</h3>
      <small>处理前后为估算值</small>
    </div>
    <div class="log-list">
      <div v-for="s in steps" :key="s.number">
        <div class="log-head">
          <small>{{ String(s.number).padStart(2, '0') }}</small><span>{{
            s.kind === 'summary' ? '生成摘要' : s.context ? effectText[s.context.effect] : s.title
          }}</span>
          <code v-if="s.context"
            >{{ fmt(s.context.before) }} <ArrowRight /> {{ fmt(s.context.after) }}</code
          >
          <small v-else-if="s.usage">{{ fmt(s.usage.prompt + s.usage.completion) }} Token</small>
        </div>
        <small v-if="s.context?.detail">{{ s.context.detail }}</small>
        <details v-if="s.summary">
          <summary>查看摘要</summary>
          <p>{{ s.summary }}</p>
        </details>
      </div>
    </div>
    <template #footer
      ><button class="secondary" @click="emit('settings')"><Settings2 />调整后续提问设置</button
      ><button class="primary" @click="emit('close')">完成</button></template
    >
  </ElDialog>
</template>
