<script setup lang="ts">
import { ref, computed, onBeforeUnmount, nextTick } from 'vue'
import { ArrowUpRight, Check, CheckCircle2, KeyRound, LoaderCircle, RotateCcw, Trash2 } from '@lucide/vue'
import { request } from './useWorkbench'
import { missingText } from './present'
import type { ModelChoice, ModelCatalog, Provider } from './types'
import ProviderMark from './ProviderMark.vue'
const props = defineProps<{
  provider: Provider
  startEditing: boolean
  setup: ModelCatalog
  choice?: ModelChoice
  locked: boolean
  online: boolean
  hasProject: boolean
}>()
const emit = defineEmits<{
  back: []
  busy: [value: boolean]
  catalog: [catalog: ModelCatalog]
  removed: [catalog: ModelCatalog]
  pick: [choice: ModelChoice]
}>()
const consoles: Record<string, string> = {
  deepseek: 'https://platform.deepseek.com/api_keys',
  openai: 'https://platform.openai.com/api-keys',
  anthropic: 'https://platform.claude.com/keys/api-keys',
  qwen: 'https://bailian.console.aliyun.com/cn-beijing/model/settings/api-key',
  zhipu: 'https://bigmodel.cn/usercenter/proj-mgmt/apikeys',
  kimi: 'https://platform.kimi.com/console/api-keys',
}
const editing = ref(props.startEditing && props.provider.configured)
const removing = ref(false)
const key = ref('')
const field = ref<HTMLInputElement>()
const remember = ref(props.provider.source === 'windows')
const error = ref('')
const busy = ref(false)
const selected = ref(
  props.provider.models.find((m) => m.id === props.choice?.model)?.id || props.provider.models[0].id,
)
const adding = computed(() => !props.provider.configured || editing.value)
const writable = computed(() => props.online && !props.setup.offline && !props.locked && !busy.value)
const enabled = computed(() =>
  adding.value ? writable.value && !!key.value.trim() : props.provider.configured && !busy.value,
)
const removable = computed(() => ['session', 'windows', 'unreadable'].includes(props.provider.source))
const origin = computed(
  () =>
    ({
      environment: '环境变量',
      windows: 'Windows 加密存储',
      session: '本次服务',
      none: '',
      unreadable: '',
      conflict: '',
    })[props.provider.source],
)
function edit() {
  editing.value = true
  error.value = ''
  nextTick(() => field.value?.focus())
}
function confirmRemoval() {
  removing.value = true
  error.value = ''
}
function cancel() {
  if (removing.value || editing.value) {
    removing.value = editing.value = false
    error.value = key.value = ''
    remember.value = props.provider.source === 'windows'
  } else emit('back')
}
async function apply(remove = false) {
  const p = props.provider
  if (busy.value || (remove ? !writable.value : !enabled.value)) return
  if (remove || adding.value) {
    busy.value = true
    emit('busy', true)
    error.value = ''
    try {
      const updated = await request<ModelCatalog>(
        'providers/' + p.id + '/credential',
        remove
          ? {}
          : {
              key: key.value.trim(),
              remember: remember.value && props.setup.can_remember,
              override_environment: p.source === 'environment',
            },
        remove ? 'DELETE' : 'POST',
      )
      key.value = ''
      if (remove) return emit('removed', updated)
      emit('catalog', updated)
    } catch (e) {
      error.value = missingText(e)
      return
    } finally {
      busy.value = false
      emit('busy', false)
    }
  }
  emit('pick', { provider: p.id, model: selected.value })
}
onBeforeUnmount(() => {
  key.value = ''
})
</script>
<template>
  <div class="service-detail">
    <div class="provider-address">
      <ProviderMark :provider="provider.id" /><code>{{ provider.host }}</code>
      <a :href="consoles[provider.id]" target="_blank" rel="noreferrer noopener"
        >{{ provider.configured ? '控制台' : '获取 API Key' }}<ArrowUpRight
      /></a>
    </div>
    <div v-if="setup.offline" class="prefs-notice">离线模式下无法配置模型。</div>
    <template v-else-if="removing">
      <h3>
        {{
          provider.has_environment ? '恢复环境变量 ' + provider.env : '移除 ' + provider.name + ' 的密钥'
        }}？
      </h3>
      <p class="fine-print">将清除此工作台保存的密钥，已有对话会保留。</p>
    </template>
    <template v-else>
      <div v-if="adding" class="credential-input">
        <label :for="'key-' + provider.id">API Key</label>
        <div>
          <KeyRound /><input
            ref="field"
            v-model="key"
            :id="'key-' + provider.id"
            type="password"
            maxlength="1024"
            autocomplete="new-password"
            autocapitalize="none"
            spellcheck="false"
            :placeholder="'粘贴 ' + provider.name + ' API Key'"
            :disabled="!writable"
            @keydown.enter.prevent="apply()"
          />
        </div>
        <label v-if="setup.can_remember" class="save-locally">
          <input type="checkbox" v-model="remember" :disabled="!writable" />在此电脑加密保存
          <small v-if="!remember">未勾选时重启服务后失效</small>
        </label>
        <small v-else>仅本次服务有效，也可配置环境变量 {{ provider.env }}</small>
        <small class="env-override" v-if="provider.has_environment"
          >仅替换 CodePilot 使用的密钥，不修改系统环境变量。</small
        >
        <small class="service-unavailable" v-if="provider.source === 'conflict'"
          >环境变量 {{ provider.env }} 与其他服务商使用了相同的密钥。请在此填写独立的
          {{ provider.name }} 密钥。</small
        >
        <small class="service-unavailable" v-if="provider.source === 'unreadable'"
          >无法解密已有密钥，请重新添加。</small
        >
      </div>
      <div class="credential-source" v-else>
        <CheckCircle2 />已配置<span>·</span>{{ origin }}
        <code v-if="provider.source === 'environment'">{{ provider.env }}</code>
        <button class="text-btn" @click="edit" :disabled="!writable">更换密钥</button>
      </div>
      <div role="radiogroup" aria-label="选择使用的模型" class="service-models">
        <label v-for="m in provider.models" :key="m.id">
          <input
            type="radio"
            v-model="selected"
            :value="m.id"
            :aria-label="m.name"
            name="model"
            :disabled="busy"
          />
          <span
            >{{ m.name }}<code>{{ m.id }}</code></span
          >
          <Check v-if="selected === m.id" />
        </label>
      </div>
    </template>
    <p v-if="!online || locked" class="fine-print">
      {{ online ? '任务结束后可修改密钥。' : '等待本地服务重新连接。' }}
    </p>
    <p v-if="error" class="error" role="alert">{{ error }}</p>
    <div class="pref-actions">
      <button
        v-if="removable && !editing && !removing"
        :class="['text-btn', { 'remove-key': !provider.has_environment }]"
        @click="confirmRemoval"
        :disabled="!writable"
      >
        <template v-if="provider.has_environment"><RotateCcw />恢复环境变量</template
        ><template v-else><Trash2 />移除密钥</template>
      </button>
      <button class="secondary" :disabled="busy" @click="cancel">
        {{ setup.offline ? '返回' : '取消' }}
      </button>
      <button class="danger" v-if="removing" @click="apply(true)" :disabled="!writable">
        {{ provider.has_environment ? '确认恢复' : '确认移除' }}
      </button>
      <button class="primary" v-else-if="!setup.offline" @click="apply()" :disabled="!enabled">
        <LoaderCircle v-if="busy" class="spin" />{{ adding ? '保存并' : ''
        }}{{ hasProject ? '使用模型' : '设为默认' }}
      </button>
    </div>
  </div>
</template>
