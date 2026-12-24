<template>
  <view class="page">
    <console-header current="runs" />

    <view class="shell">
      <view class="runs-head">
        <view class="runs-head__copy">
          <text class="eyebrow">LT-WO-14 · 回放 · 五态判定 · 证据账本</text>
          <text class="display-title">运行账本</text>
          <text class="title-en">Runs Ledger</text>
          <text class="lead">来自本地 API 的真实运行列表。数据只来自 <text class="mono">GET /api/runs</text>；列表同时包含离线 VALIDATED（回放未执行，明确标注“未执行”）与已进入 QUEUED / REPLAYING / VERDICT 的运行。Oracle 五态、target_reproduced 三态与 is_replay_result 按 API 返回展示，不使用旧 raw bug_reproduced。</text>
        </view>

        <view class="summary">
          <view class="summary__cell">
            <text class="summary__k">运行总数</text>
            <text class="summary__v">{{ list ? formatValue(list.count) : '—' }}</text>
          </view>
          <view class="summary__cell">
            <text class="summary__k">已校验</text>
            <text class="summary__v">{{ list ? validatedCount : '—' }}</text>
          </view>
          <view class="summary__cell">
            <text class="summary__k">回放已执行</text>
            <text class="summary__v">{{ list ? replayExecutedCount : '—' }}</text>
          </view>
          <view class="summary__cell">
            <text class="summary__k">已判定</text>
            <text class="summary__v">{{ list ? verdictCount : '—' }}</text>
          </view>
        </view>
      </view>

      <view class="notice">
        <text class="notice__tag">真实 API 数据</text>
        <text>API base：<text class="mono">{{ apiBase }}</text>。列表不填充占位运行；QUEUED / REPLAYING / VERDICT 由 VALIDATED 运行在详情页显式触发回放后进入；离线未回放运行保持 <text class="mono">replay.status=NOT_STARTED</text>，明确标为“未执行”。</text>
      </view>

      <view v-if="loading" class="state-wrap">
        <state-panel kind="loading" title="正在读取运行列表" message="GET /api/runs …" />
      </view>

      <view v-else-if="error" class="state-wrap">
        <state-panel
          kind="error"
          title="无法读取运行列表"
          :message="error.message"
          :detail="errorDetail"
          action-label="重试"
          @action="loadRuns"
        />
        <view class="state-actions">
          <button class="btn btn--ghost" @click="goUpload">检查 API 状态</button>
        </view>
      </view>

      <view v-else-if="!runs.length" class="state-wrap">
        <state-panel
          kind="empty"
          title="还没有运行记录"
          message="后端返回了空的 runs 列表。请先在上传页上传 .zip 包并创建一次运行，成功后这里会显示真实 run_id、状态、图和候选摘要。"
          action-label="去创建运行"
          action-variant="amber"
          @action="goUpload"
        />
      </view>

      <template v-else>
        <view class="list-head">
          <view class="list-head__text">
            <text class="card__label">GET /api/runs · {{ runs.length }} 条</text>
            <text class="list-head__title">运行条目</text>
          </view>
          <view class="list-head__actions">
            <button class="btn btn--small btn--ghost" @click="loadRuns">刷新</button>
            <button class="btn btn--small btn--dark" @click="goUpload">新建运行 →</button>
          </view>
        </view>

        <view class="state-line">
          <text class="state-line__k">进度状态</text>
          <view class="state-line__chips">
            <text v-for="state in progressStates" :key="state" class="stage-chip">{{ state }}</text>
          </view>
        </view>
        <view class="state-line state-line--reserved">
          <text class="state-line__k">回放 / 判定阶段</text>
          <view class="state-line__chips">
            <text v-for="state in reservedStates" :key="state" class="stage-chip stage-chip--reserved">{{ state }}</text>
            <text class="state-line__note">已接入：仅 VALIDATED 可触发回放；未回放运行保持未执行；已执行运行的状态历史包含相应阶段。</text>
          </view>
        </view>

        <view class="run-list">
          <button
            v-for="(run, index) in runs"
            :key="run.run_id"
            class="run-row"
            hover-class="run-row--hover"
            @click="openDetail(run)"
          >
            <text class="run-row__no">{{ pad(index + 1) }}</text>

            <view class="run-row__main">
              <view class="run-row__titleline">
                <text class="run-row__title">{{ run.run_id }}</text>
                <text class="pill" :class="stateTone(run.state)">{{ formatValue(run.state) }}</text>
                <text v-if="run.source === 'uploaded_package'" class="pill pill--outline">已上传包（UPLOADED PACKAGE）</text>
                <text v-if="run.mock" class="pill pill--warn">历史模拟（MOCK · 非实验）</text>
                <text v-if="rowModel(run).isNotExecuted" class="pill pill--pending">回放未执行</text>
                <text v-else-if="rowModel(run).isActive" class="pill pill--warn">{{ rowModel(run).verdictPill.label }}</text>
                <text v-else-if="run.verdict && run.verdict.kind" class="pill" :class="'pill--' + rowModel(run).verdictPill.tone">{{ rowModel(run).verdictPill.label }}</text>
                <text v-if="run.verdict && run.verdict.oracle_status" class="pill" :class="'pill--' + rowModel(run).oracle.tone">Oracle {{ rowModel(run).oracle.raw }}</text>
                <text v-if="run.verdict && run.verdict.target_reproduced !== undefined" class="pill" :class="'pill--' + rowModel(run).target.tone">目标复现（target） {{ rowModel(run).target.short }}</text>
                <text v-if="run.is_replay_result === true" class="pill pill--outline">is_replay_result=true</text>
                <text v-if="run.is_replay_result === false && (run.state === 'VERDICT' || run.replay_status !== 'NOT_STARTED')" class="pill pill--danger">is_replay_result=false</text>
                <text v-if="run.validation && run.validation.valid" class="pill pill--ok">校验通过</text>
                <text v-if="run.validation && run.validation.valid === false" class="pill pill--danger">校验失败</text>
              </view>
              <text class="run-row__id">{{ formatValue(run.trace_id) }} · {{ formatValue(run.source) }} · {{ formatDateTime(run.created_at) }} · status {{ formatValue(run.status) }} · replay.status {{ rowModel(run).replayStatus.raw }} · verdict.kind {{ rowModel(run).verdictKind.raw }}</text>
            </view>

            <view class="run-row__metrics">
              <view class="metric">
                <text class="metric__k">节点</text>
                <text class="metric__v">{{ formatValue(run.graph && run.graph.node_count) }}</text>
              </view>
              <view class="metric">
                <text class="metric__k">保留</text>
                <text class="metric__v">{{ formatValue(run.candidate && run.candidate.keep_count) }}</text>
              </view>
              <view class="metric">
                <text class="metric__k">回放</text>
                <text class="metric__v">{{ replayLabel(run) }}</text>
              </view>
              <view class="metric">
                <text class="metric__k">Oracle 判定</text>
                <text class="metric__v">{{ oracleMetric(run) }}</text>
              </view>
              <view class="metric">
                <text class="metric__k">判定</text>
                <text class="metric__v">{{ verdictMetric(run) }}</text>
              </view>
            </view>

            <text class="run-row__arrow">↗</text>
          </button>
        </view>

        <view class="list-foot">
          <text class="mini-label">数据来源</text>
          <text class="list-foot__text">每张卡片来自 <text class="mono">GET /api/runs</text> 的响应；图谱、候选、校验、五态与独立 Oracle 证据的真实细节，在运行详情中从 <text class="mono">/api/runs/{run_id}</text>、<text class="mono">/result</text>、<text class="mono">/replay-result</text> 与 <text class="mono">/artifacts</text> 读取。离线未回放运行明确标为“回放未执行”；失效结果（is_replay_result=false）标为无效结果，不伪造 VERDICT。</text>
        </view>
      </template>

      <view class="footnote">
        <text>LLM-TR · 轨迹验证台</text>
        <text>本地 API · 离线校验 + 设备回放 · 五态判定 / Oracle 证据</text>
      </view>
    </view>
  </view>
</template>

<script setup>
import { computed, ref } from 'vue'
import { onShow } from '@dcloudio/uni-app'
import ConsoleHeader from '@/components/ConsoleHeader.vue'
import StatePanel from '@/components/StatePanel.vue'
import { getApiBaseDisplay, listRuns, toErrorView } from '@/api/client'
import { formatDateTime, formatValue, prettyJson } from '@/utils/format'
import { buildReplayModel } from '@/utils/replay'

const apiBase = getApiBaseDisplay()
const loading = ref(false)
const error = ref(null)
const list = ref(null)

const runs = computed(() => (list.value && Array.isArray(list.value.runs) ? list.value.runs : []))
const validatedCount = computed(() => runs.value.filter((run) => run.state === 'VALIDATED').length)
const replayExecutedCount = computed(() => runs.value.filter((run) => {
  const status = run.replay && run.replay.status
  return Boolean(status && status !== 'NOT_STARTED')
}).length)
const verdictCount = computed(() => runs.value.filter((run) => run.state === 'VERDICT').length)

const progressStates = computed(() => {
  const states = list.value && list.value.states
  return states && Array.isArray(states.progress) ? states.progress : []
})
const reservedStates = computed(() => {
  const states = list.value && list.value.states
  return states && Array.isArray(states.reserved) ? states.reserved : []
})

const errorDetail = computed(() => {
  if (!error.value) return ''
  const lines = [`code: ${error.value.code}`]
  if (error.value.status !== null && error.value.status !== undefined) {
    lines.push(`http_status: ${error.value.status}`)
  }
  if (error.value.url) lines.push(`url: ${error.value.url}`)
  if (error.value.details) lines.push(prettyJson(error.value.details, 2500))
  return lines.join('\n')
})

async function loadRuns() {
  if (loading.value) return
  loading.value = true
  error.value = null
  try {
    list.value = await listRuns()
  } catch (caught) {
    list.value = null
    error.value = toErrorView(caught)
  } finally {
    loading.value = false
  }
}

function pad(value) {
  return String(value).padStart(2, '0')
}

function stateTone(state) {
  if (state === 'VALIDATED' || state === 'VERDICT') return 'pill--ok'
  if (state === 'REDUCED' || state === 'QUEUED' || state === 'REPLAYING') return 'pill--warn'
  if (state === 'UPLOADED' || state === 'NORMALIZED') return 'pill--outline'
  return 'pill--pending'
}

function rowModel(run) {
  return buildReplayModel({ run })
}

function replayLabel(run) {
  const model = rowModel(run)
  if (model.isNotExecuted) return '未执行'
  return model.replayStatus.raw
}

function oracleMetric(run) {
  const model = rowModel(run)
  if (model.isNotExecuted) return '未评估'
  return model.oracle.raw || '未评估'
}

function verdictMetric(run) {
  const model = rowModel(run)
  if (model.isNotExecuted) return '未产出'
  return model.verdictKind.raw || '—'
}

function openDetail(run) {
  if (!run || !run.run_id) return
  uni.navigateTo({
    url: `/pages/runs/detail?id=${encodeURIComponent(run.run_id)}`,
  })
}

function goUpload() {
  uni.reLaunch({ url: '/pages/index/index' })
}

onShow(() => {
  loadRuns()
})
</script>

<style scoped>
.runs-head {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 460px;
  align-items: end;
  gap: 36px;
  padding: 24px 0 32px;
  border-bottom: 1px solid var(--line);
}

.runs-head__copy {
  min-width: 0;
  max-width: 100%;
}

.runs-head .display-title {
  font-size: 40px;
  line-height: 1.22;
}

.summary {
  display: grid;
  width: 100%;
  min-width: 0;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  border: 1px solid var(--line);
  border-radius: 3px;
  background: rgba(251, 249, 243, 0.72);
}

.summary__cell {
  display: flex;
  flex-direction: column;
  gap: 5px;
  padding: 14px 12px;
  border-right: 1px solid var(--line);
}

.summary__cell:last-child {
  border-right: 0;
}

.summary__k {
  display: block;
  color: var(--muted);
  font-family: var(--mono);
  font-size: 14px;
  letter-spacing: 0.08em;
  line-height: 1.5;
}

.summary__v {
  display: block;
  color: var(--ink);
  font-size: 15px;
  font-weight: 600;
  line-height: 1.5;
}

.notice {
  margin-top: 22px;
}

.state-wrap {
  margin-top: 22px;
}

.state-actions {
  margin-top: 12px;
}

.list-head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 14px;
  margin: 28px 0 12px;
}

.list-head__text {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.list-head__title {
  display: block;
  color: var(--ink);
  font-family: var(--serif);
  font-size: 30px;
  font-weight: 600;
  letter-spacing: -0.02em;
  line-height: 1.3;
}

.list-head__actions {
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 8px;
}

.state-line {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  padding: 7px 0;
  border-top: 1px solid var(--line);
}

.state-line--reserved {
  border-bottom: 1px solid var(--line);
  padding-bottom: 12px;
  margin-bottom: 14px;
}

.state-line__k {
  flex: none;
  width: 102px;
  padding-top: 3px;
  color: var(--muted);
  font-family: var(--mono);
  font-size: 14px;
  letter-spacing: 0.05em;
  line-height: 1.5;
}

.state-line__chips {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 5px;
  min-width: 0;
}

.stage-chip {
  display: inline-flex;
  align-items: center;
  min-height: 22px;
  padding: 2px 8px;
  border: 1px solid var(--line);
  border-radius: 2px;
  background: var(--surface);
  color: var(--ink-2);
  font-family: var(--mono);
  font-size: 14px;
  line-height: 1.3;
}

.stage-chip--reserved {
  border-style: dashed;
  color: var(--muted);
  background: transparent;
}

.state-line__note {
  color: var(--muted);
  font-size: 14px;
  line-height: 1.5;
}

.run-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.run-row {
  display: flex;
  align-items: center;
  gap: 18px;
  width: 100%;
  margin: 0;
  padding: 17px 16px;
  border: 1px solid var(--line);
  border-radius: 3px;
  background: var(--surface);
  box-shadow: 3px 3px 0 rgba(24, 34, 44, 0.06);
  color: var(--ink);
  text-align: left;
  transition: border-color 0.16s ease, background-color 0.16s ease, box-shadow 0.16s ease, transform 0.16s ease;
}

.run-row--hover {
  border-color: var(--line-strong);
  background: var(--surface-strong);
  box-shadow: 5px 5px 0 rgba(24, 34, 44, 0.08);
  transform: translate(-1px, -1px);
}

.run-row__no {
  flex: none;
  width: 28px;
  color: var(--amber-strong);
  font-family: var(--mono);
  font-size: 14px;
  line-height: 1.5;
}

.run-row__main {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  min-width: 0;
  gap: 4px;
}

.run-row__titleline {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 7px;
}

.run-row__title {
  display: block;
  overflow: hidden;
  color: var(--ink);
  font-family: var(--mono);
  font-size: 17px;
  font-weight: 700;
  line-height: 1.5;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 100%;
}

.run-row__id {
  display: block;
  overflow: hidden;
  color: var(--muted);
  font-family: var(--mono);
  font-size: 14px;
  letter-spacing: 0.01em;
  line-height: 1.5;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.run-row__metrics {
  display: flex;
  flex: none;
  gap: 20px;
  padding: 0 8px;
}

.metric {
  display: flex;
  flex-direction: column;
  gap: 2px;
}

.metric__k {
  display: block;
  color: var(--muted);
  font-family: var(--mono);
  font-size: 14px;
  letter-spacing: 0.08em;
  line-height: 1.5;
}

.metric__v {
  display: block;
  color: var(--ink-2);
  font-family: var(--mono);
  font-size: 14px;
  line-height: 1.5;
}

.run-row__arrow {
  flex: none;
  width: 20px;
  color: var(--amber);
  font-family: var(--serif);
  font-size: 26px;
  line-height: 1;
  text-align: right;
}

.list-foot {
  margin-top: 20px;
  padding: 15px 17px;
  border-left: 3px solid var(--amber);
  background: rgba(251, 249, 243, 0.5);
}

.list-foot__text {
  display: block;
  margin-top: 6px;
  color: var(--ink-2);
  font-size: 15px;
  line-height: 1.75;
}

@media (max-width: 1020px) {
  .runs-head {
    grid-template-columns: minmax(0, 1fr);
    align-items: stretch;
    gap: 22px;
  }

  .summary {
    width: 100%;
  }

  .run-row__metrics {
    gap: 14px;
  }
}

@media (max-width: 760px) {
  .run-row {
    gap: 10px;
    padding: 15px 12px;
  }

  .run-row__no {
    width: 20px;
  }

  .run-row__metrics {
    display: none;
  }

  .list-head {
    align-items: flex-start;
    flex-direction: column;
  }

  .list-head__actions {
    justify-content: flex-start;
  }

  .state-line {
    flex-direction: column;
    gap: 6px;
  }

  .state-line__k {
    width: auto;
    padding-top: 0;
  }
}

@media (max-width: 520px) {
  .summary {
    grid-template-columns: 1fr;
  }

  .summary__cell {
    flex-direction: row;
    align-items: center;
    justify-content: space-between;
    padding: 11px 12px;
    border-right: 0;
    border-bottom: 1px solid var(--line);
  }

  .summary__cell:last-child {
    border-bottom: 0;
  }
}

/* LT-25: mobile list-head/summary wrap safely. */
@media (max-width: 760px) {
  .list-head {
    flex-direction: column;
    align-items: stretch;
    gap: 12px;
  }

  .list-head__actions {
    justify-content: flex-start;
  }

  .summary {
    flex: 1 1 auto;
    width: 100%;
    min-width: 0;
  }
}
</style>
