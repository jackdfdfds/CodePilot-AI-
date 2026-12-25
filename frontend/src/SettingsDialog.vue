<script setup lang="ts">
import { ref, computed } from 'vue'
import { ElDialog } from 'element-plus/es/components/dialog/index'
import { Check, Cpu, RotateCcw } from '@lucide/vue'
import type { Setup, Policy, Strategy } from './types'
import { defaultPolicy, strategies, fmt } from './present'
const props = defineProps<{ setup: Setup; policy: Policy; limit: number; online: boolean }>()
const emit = defineEmits<{ close: []; save: [policy: Policy, limit: number] }>()
const policy = ref({ ...props.policy })
const limit = ref(props.limit)
const options: Strategy[] = ['compact', 'truncate', 'full']
const invalid = computed(
  () => policy.value.strategy === 'truncate' && policy.value.keep_ratio >= policy.value.threshold,
)
const notes = {
  compact: '达到阈值时生成摘要，会占用一次请求。只剩一次请求时优先作答。',
  truncate: '移除更早的历史，保留原始问题和最近一次完整工具调用。',
  full: '保留当前问题的完整历史，超过输入容量时会停止发送。',
}
function reset() {
  policy.value = { ...defaultPolicy }
  limit.value = props.setup.max_calls
}
</script>
<template>
  <ElDialog title="设置" width="546px" align-center :model-value="true" @close="emit('close')">
    <div class="model-box">
      <span class="model-glass"><Cpu /></span>
      <div>
        <strong>DeepSeek Chat</strong><small>{{ setup.model }}</small>
      </div>
      <span class="grow" /><span
        class="state-dot"
        :class="{ amber: !setup.deepseek_enabled || !online }"
      />{{ online ? (setup.deepseek_enabled ? '已配置' : '未配置') : '连接中' }}
    </div>
    <p class="fine-print" v-if="!setup.deepseek_enabled">
      在启动服务的终端设置 <code>DEEPSEEK_API_KEY</code> 并重启服务。密钥只在后端使用。
    </p>
    <div class="line-spread">
      <h3>上下文策略</h3>
      <button class="text-btn" @click="reset"><RotateCcw />恢复默认</button>
    </div>
    <div class="segments">
      <button
        v-for="choice in options"
        :key="choice"
        :aria-pressed="policy.strategy === choice"
        @click="policy.strategy = choice"
      >
        {{ strategies[choice] }}<Check v-if="policy.strategy === choice" />
      </button>
    </div>
    <p class="subtle">{{ notes[policy.strategy] }}</p>
    <div class="settings-grid">
      <label
        >{{ policy.strategy === 'full' ? '参考窗口' : '目标窗口'
        }}<select v-model.number="policy.window" aria-label="目标窗口">
          <option v-for="size in [1024, 2048, 4096, 8192, 16384, 32768, 65536]" :key="size" :value="size">
            {{ fmt(size) }} Token
          </option>
        </select></label
      >
      <label
        >每次提问的请求上限<select v-model.number="limit" aria-label="请求上限">
          <option v-for="n in [3, 4, 6, 8, 12].filter((n) => n <= setup.request_limit)" :key="n" :value="n">
            {{ n }} 次（含摘要）
          </option>
        </select></label
      >
      <label v-if="policy.strategy !== 'full'"
        >触发阈值 · {{ policy.threshold }}%<input
          v-model.number="policy.threshold"
          type="range"
          min="20"
          max="95"
          step="5"
          aria-label="触发阈值"
      /></label>
      <label v-if="policy.strategy === 'truncate'"
        >保留比例 · {{ policy.keep_ratio }}%<input
          v-model.number="policy.keep_ratio"
          type="range"
          min="5"
          max="90"
          step="5"
          aria-label="保留比例"
      /></label>
    </div>
    <p v-if="invalid" class="error" role="alert">保留比例需低于触发阈值。</p>
    <p class="fine-print">仅影响后续提问。历史对话与已读取的内容保存在本机。</p>
    <template #footer>
      <small class="version">CodePilot v{{ setup.version }}</small>
      <button class="secondary" @click="emit('close')">取消</button>
      <button class="primary" :disabled="invalid" @click="emit('save', { ...policy }, limit)">
        保存设置
      </button>
    </template>
  </ElDialog>
</template>
