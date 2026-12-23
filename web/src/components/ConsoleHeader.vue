<template>
  <view class="topbar">
    <view class="topbar__rail"></view>
    <view class="topbar__inner">
      <button class="brand" @click="go('upload')">
        <view class="brand__mark">
          <text class="brand__mark-text">LT</text>
        </view>
        <view class="brand__words">
          <text class="brand__name">LLM-TR</text>
          <text class="brand__caption">轨迹验证台</text>
        </view>
      </button>

      <view class="nav">
        <button
          class="nav__item"
          :class="{ 'nav__item--active': activePage === 'upload' }"
          @click="go('upload')"
        >
          <text class="nav__num">01</text>
          <text class="nav__label">上传</text>
        </button>
        <button
          class="nav__item"
          :class="{ 'nav__item--active': activePage === 'runs' }"
          @click="go('runs')"
        >
          <text class="nav__num">02</text>
          <text class="nav__label">运行列表</text>
        </button>
      </view>

      <view class="topbar__tag">
        <view class="topbar__dot"></view>
        <text class="topbar__tag-cn">本地 API · 回放与 Oracle</text>
        <text class="topbar__tag-en">REPLAY &amp; ORACLE</text>
      </view>
    </view>
  </view>
</template>

<script setup>
import { computed } from 'vue'

const props = defineProps({
  current: {
    type: String,
    default: 'upload',
  },
})

const activePage = computed(() => (props.current === 'detail' ? 'runs' : props.current))

function go(target) {
  const targetPage = target === 'upload' ? 'upload' : 'runs'
  // On the detail page the "运行" tab is active, but clicking it must still
  // navigate back to the run list.
  if (targetPage === 'upload' && props.current === 'upload') return
  if (targetPage === 'runs' && props.current === 'runs') return

  uni.reLaunch({
    url: targetPage === 'upload' ? '/pages/index/index' : '/pages/runs/index',
  })
}
</script>

<style scoped>
.topbar {
  position: relative;
  background: var(--navy);
  color: #f2ecdf;
}

.topbar__rail {
  height: 3px;
  background: var(--amber);
}

.topbar__inner {
  display: flex;
  align-items: center;
  gap: 24px;
  width: 100%;
  max-width: 1280px;
  min-height: 72px;
  margin: 0 auto;
  padding: 0 32px;
}

.brand {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 12px;
  min-height: 46px;
  margin-right: 8px;
  margin: 0;
  padding: 0;
  border: 0;
  border-radius: 0;
  background: transparent;
  color: #f6f0e4;
  font-family: var(--sans);
  font-size: 16px;
  line-height: 1.3;
  text-align: left;
}

.brand__mark {
  display: flex;
  align-items: center;
  justify-content: center;
  width: 34px;
  height: 34px;
  border: 1px solid var(--amber);
  background: rgba(185, 108, 24, 0.12);
}

.brand__mark-text {
  color: #f4c88e;
  font-family: var(--mono);
  font-size: 15px;
  font-weight: 700;
  letter-spacing: 0.04em;
  line-height: 1;
}

.brand__words {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.brand__name {
  display: block;
  color: #fbf7ee;
  font-family: var(--serif);
  font-size: 23px;
  font-weight: 600;
  letter-spacing: -0.01em;
  line-height: 1.1;
}

.brand__caption {
  display: block;
  color: #92a0ab;
  font-family: var(--sans);
  font-size: 14px;
  letter-spacing: 0.12em;
  line-height: 1.4;
  white-space: nowrap;
}

.nav {
  display: flex;
  flex: none;
  align-items: stretch;
  align-self: stretch;
  gap: 6px;
  margin-left: auto;
  margin-right: 8px;
}

.nav__item {
  position: relative;
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 7px;
  margin: 0;
  padding: 0 14px;
  border: 0;
  border-radius: 0;
  background: transparent;
  color: #aeb8c0;
  font-family: var(--sans);
  font-size: 16px;
  line-height: 1.3;
  text-align: left;
  white-space: nowrap;
  transition: color 0.16s ease;
}

.nav__item::before {
  position: absolute;
  right: 14px;
  bottom: 0;
  left: 14px;
  height: 2px;
  background: transparent;
  content: '';
}

.nav__num {
  color: #7f8d98;
  font-family: var(--mono);
  font-size: 14px;
  letter-spacing: 0.06em;
}

.nav__label {
  color: inherit;
  font-size: 16px;
  white-space: nowrap;
}

.nav__item--active {
  color: #fff9ef;
}

.nav__item--active .nav__num {
  color: #edb76f;
}

.nav__item--active::before {
  background: var(--amber);
}

.topbar__tag {
  display: flex;
  flex: 0 0 auto;
  align-items: center;
  gap: 8px;
  padding-left: 18px;
  border-left: 1px solid #2b3946;
  color: #a9b5be;
  font-family: var(--sans);
  font-size: 14px;
  letter-spacing: 0.02em;
  line-height: 1.5;
  white-space: nowrap;
}

.topbar__tag-cn {
  white-space: nowrap;
}

.topbar__tag-en {
  color: #768591;
  font-family: var(--mono);
  font-size: 11px;
  letter-spacing: 0.1em;
  white-space: nowrap;
}

.topbar__dot {
  width: 5px;
  height: 5px;
  border-radius: 50%;
  background: var(--amber);
  box-shadow: 0 0 0 3px rgba(185, 108, 24, 0.15);
}

@media (max-width: 1080px) {
  .topbar__tag {
    display: none;
  }
}

@media (max-width: 720px) {
  .brand__caption {
    display: none;
  }
}

@media (max-width: 620px) {
  .topbar__inner {
    min-height: 60px;
    padding: 0 16px;
    gap: 10px;
  }

  .brand {
    gap: 9px;
  }

  .brand__mark {
    width: 30px;
    height: 30px;
  }

  .brand__name {
    font-size: 21px;
  }

  .brand__caption {
    display: none;
  }

  .nav {
    margin-left: auto;
    gap: 0;
  }

  .nav__item {
    gap: 4px;
    padding: 0 7px;
    font-size: 16px;
    white-space: nowrap;
  }

  .nav__label {
    white-space: nowrap;
  }

  .nav__num {
    display: none;
  }

  .nav__item::before {
    right: 9px;
    left: 9px;
  }
}

@media (max-width: 430px) {
  .topbar__inner {
    min-height: 56px;
    padding: 0 10px;
    gap: 8px;
  }

  .brand__mark {
    display: none;
  }

  .brand__name {
    font-size: 19px;
  }

  .nav__item {
    padding: 0 4px;
    font-size: 15px;
    white-space: nowrap;
  }
}
</style>
