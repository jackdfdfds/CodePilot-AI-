<script setup lang="ts">
import { ref, computed } from 'vue'
import { RotateCcw } from '@lucide/vue'
import type { Setup, Policy, Provider, Strategy } from './types'
import { defaultPolicy, strategies, fmt } from './present'

const props = defineProps<{ setup: Setup; provider?: Provider; policy: Policy; limit: number }>()
const emit = defineEmits<{ close: []; save: [policy: Policy, limit: number] }>()
const policy = ref({ ...props.policy })
const limit = ref(props.limit)
const options: Strategy[] = ['compact', 'truncate', 'full']
const invalid = computed(
  () => policy.value.strategy === 'truncate' && policy.value.keep_ratio >= policy.value.threshold,
)
function reset() {
  policy.value = { ...defaultPolicy }
  limit.value = props.setup.max_calls
}
</script>
<template>
  <div class="advanced-preferences">
    <p v-if="provider" class="budget-note">
      {{ provider.name }} 按量计费，单次输出上限 {{ fmt(provider.output_limit) }} Token{{
        provider.id === 'kimi' ? '（含推理）' : ''
      }}。
    </p>
    <div class="setting-fields">
      <label
        >每次提问的请求上限<select v-model.number="limit" aria-label="请求上限">
          <option v-for="n in [3, 4, 6, 8, 12].filter((n) => n <= setup.request_limit)" :key="n" :value="n">
            {{ n }} 次（含摘要）
          </option>
        </select></label
      >
      <label
        >上下文策略<select v-model="policy.strategy" aria-label="上下文策略">
          <option v-for="strategy in options" :key="strategy" :value="strategy">
            {{ strategies[strategy] }}
          </option>
        </select></label
      >
      <label
        >{{ policy.strategy === 'full' ? '参考窗口' : '目标窗口'
        }}<select v-model.number="policy.window" aria-label="目标窗口">
          <option v-for="size in [1024, 2048, 4096, 8192, 16384, 32768, 65536]" :key="size" :value="size">
            {{ fmt(size) }} Token
          </option>
        </select></label
      >
      <label v-if="policy.strategy !== 'full'"
        >触发阈值<span
          ><input
            v-model.number="policy.threshold"
            type="range"
            min="20"
            max="95"
            step="5"
            aria-label="触发阈值"
          /><output>{{ policy.threshold }}%</output></span
        ></label
      >
      <label v-if="policy.strategy === 'truncate'"
        >保留比例<span
          ><input
            v-model.number="policy.keep_ratio"
            type="range"
            min="5"
            max="90"
            step="5"
            aria-label="保留比例"
          /><output>{{ policy.keep_ratio }}%</output></span
        ></label
      >
    </div>
    <p v-if="invalid" class="error" role="alert">保留比例需低于触发阈值。</p>
    <div class="pref-actions">
      <button class="text-btn" @click="reset"><RotateCcw />恢复默认</button>
      <button class="secondary" @click="emit('close')">取消</button>
      <button class="primary" :disabled="invalid" @click="emit('save', { ...policy }, limit)">
        保存设置
      </button>
    </div>
  </div>
</template>
