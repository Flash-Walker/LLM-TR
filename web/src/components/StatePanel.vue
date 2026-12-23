<template>
  <view class="state-panel" :class="'state-panel--' + kind">
    <view class="state-panel__head">
      <view class="state-panel__mark">
        <text>{{ mark }}</text>
      </view>
      <view class="state-panel__copy">
        <text class="state-panel__title">{{ title }}</text>
        <text v-if="message" class="state-panel__message">{{ message }}</text>
      </view>
    </view>
    <text v-if="detail" class="state-panel__detail">{{ detail }}</text>
    <view v-if="actionLabel" class="state-panel__actions">
      <button
        class="btn btn--small"
        :class="actionVariant === 'amber' ? 'btn--amber' : 'btn--ghost'"
        @click="$emit('action')"
      >
        {{ actionLabel }}
      </button>
    </view>
  </view>
</template>

<script setup>
import { computed } from 'vue'

const props = defineProps({
  kind: {
    type: String,
    default: 'info',
  },
  title: {
    type: String,
    required: true,
  },
  message: {
    type: String,
    default: '',
  },
  detail: {
    type: String,
    default: '',
  },
  actionLabel: {
    type: String,
    default: '',
  },
  actionVariant: {
    type: String,
    default: 'ghost',
  },
})

defineEmits(['action'])

const mark = computed(() => {
  if (props.kind === 'loading') return '…'
  if (props.kind === 'error') return '!'
  if (props.kind === 'empty') return '∅'
  if (props.kind === 'success') return '✓'
  return 'i'
})
</script>

<style scoped>
.state-panel {
  padding: 16px 18px;
  border: 1px solid var(--line);
  border-left: 3px solid var(--line-strong);
  border-radius: 2px;
  background: rgba(251, 249, 243, 0.72);
}

.state-panel--loading {
  border-left-color: var(--amber);
}

.state-panel--error {
  border-left-color: var(--red);
  background: rgba(243, 224, 219, 0.38);
}

.state-panel--empty {
  border-left-color: var(--line-strong);
  border-style: dashed;
  border-left-style: solid;
}

.state-panel--success {
  border-left-color: var(--moss);
  background: rgba(226, 236, 228, 0.48);
}

.state-panel--info {
  border-left-color: var(--amber);
}

.state-panel__head {
  display: flex;
  align-items: flex-start;
  gap: 11px;
}

.state-panel__mark {
  display: flex;
  flex: none;
  align-items: center;
  justify-content: center;
  width: 25px;
  height: 25px;
  margin-top: 1px;
  border: 1px solid var(--line-strong);
  border-radius: 50%;
  color: var(--ink-2);
  font-family: var(--mono);
  font-size: 15px;
  font-weight: 700;
  line-height: 1;
}

.state-panel--error .state-panel__mark {
  border-color: #d5a99f;
  color: var(--red);
}

.state-panel--success .state-panel__mark {
  border-color: #b8cfbf;
  color: var(--moss);
}

.state-panel--loading .state-panel__mark {
  border-color: #dec19d;
  color: var(--amber-strong);
}

.state-panel__copy {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}

.state-panel__title {
  display: block;
  color: var(--ink);
  font-size: 17px;
  font-weight: 600;
  line-height: 1.55;
}

.state-panel__message {
  display: block;
  color: var(--ink-2);
  font-size: 15px;
  line-height: 1.75;
  word-break: break-word;
}

.state-panel__detail {
  display: block;
  overflow: auto;
  max-height: 190px;
  margin: 11px 0 0 36px;
  padding: 10px 11px;
  border: 1px solid var(--line);
  border-radius: 2px;
  background: rgba(255, 253, 248, 0.75);
  color: var(--muted);
  font-family: var(--mono);
  font-size: 14px;
  line-height: 1.7;
  white-space: pre-wrap;
  word-break: break-word;
}

.state-panel__actions {
  margin: 12px 0 0 36px;
}

@media (max-width: 620px) {
  .state-panel {
    padding: 14px;
  }

  .state-panel__detail,
  .state-panel__actions {
    margin-left: 0;
  }
}
</style>
