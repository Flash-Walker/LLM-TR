<template>
  <view class="page">
    <console-header current="upload" />

    <view class="shell">
      <view class="hero">
        <view class="hero__copy">
          <text class="eyebrow">LT-WO-14 · 上传 → 离线校验 → 回放与判定</text>
          <text class="display-title"><text class="title-line">上传 Trace 包，</text><text class="title-line">创建离线运行。</text></text>
          <text class="title-en">Upload Trace Package · Create Offline Run</text>
          <text class="lead">主流程：拖入或选择 .zip → <text class="mono">POST /api/packages</text> 校验包 → 显式选择 reducer 方法 → <text class="mono">POST /api/runs</text> 用 package_id 创建运行。创建运行执行构图（无图消融除外）、所选 reducer（real-model / real-model-raw / k2r）与确定性校验，不启动设备、不自动回放；mock 已从平台方法移除。进入详情页后，可按状态显式触发回放与 Oracle 判定。</text>
        </view>

        <view class="api-card">
          <view class="api-card__head">
            <text class="card__label">本地 API（Local API）</text>
            <text class="pill" :class="healthTone">{{ healthLabel }}</text>
          </view>
          <text class="api-card__base">{{ apiBase }}</text>
          <view v-if="health" class="api-card__grid">
            <view class="api-card__row">
              <text class="api-card__k">服务（service）</text>
              <text class="api-card__v">{{ formatValue(health.service) }} · v{{ formatValue(health.service_version) }}</text>
            </view>
            <view class="api-card__row">
              <text class="api-card__k">适配器（adapter）</text>
              <text class="api-card__v">{{ formatValue(health.adapter) }} · mock_only={{ formatValue(health.mock_only) }}</text>
            </view>
            <view class="api-card__row">
              <text class="api-card__k">Reducer（reducer）</text>
              <text class="api-card__v">{{ healthReducer.label }} · 默认 {{ healthReducer.defaultMode }} · 可选 {{ listText(healthReducer.options) }}</text>
            </view>
            <view class="api-card__row">
              <text class="api-card__k">回放与 Oracle（replay / oracle）</text>
              <text class="api-card__v">adapter={{ formatValue(health.replay_adapter_configured) }} · 真实设备={{ formatValue(health.replay_real_device_enabled) }} · Oracle={{ formatValue(health.oracle_verdict_capability) }}</text>
            </view>
            <view class="api-card__row">
              <text class="api-card__k">启动选项（launch_options）</text>
              <text class="api-card__v">回放={{ formatValue(health.launch_options && health.launch_options.replay_adapter) }} · 设备={{ formatValue(health.launch_options && health.launch_options.allow_real_device) }} · Oracle={{ formatValue(health.launch_options && health.launch_options.allow_oracle_verdict) }} · Reducer={{ formatValue(health.launch_options && health.launch_options.reduction_adapter) }}</text>
            </view>
            <text class="api-card__foot">模型调用（real_model_called） {{ formatValue(health.real_model_called) }} · 上传上限 {{ uploadLimitText }} · 支持 {{ (health.supported_traces || []).length }} 条轨迹</text>
          </view>
          <text v-if="healthError" class="api-card__error">{{ healthError.code }} · {{ healthError.message }}</text>
          <button class="btn btn--small btn--ghost" :disabled="healthLoading" @click="checkHealth">
            {{ healthLoading ? '探测中…' : '重新探测 API' }}
          </button>
        </view>
      </view>

      <view v-if="!healthLoading && !healthOnline" class="notice">
        <text class="notice__tag">API 离线</text>
        <text>本地 API 当前不可达。表单仍可填写，但上传或创建时会显示真实网络错误；请先启动 <text class="mono">py -3.9 platform\backend\api.py</text>（默认 127.0.0.1:8000），然后重试。</text>
      </view>

      <view class="intake-layout">
        <view class="main-col">
          <view class="card intake-card">
            <view class="card__head">
              <view class="card__heading">
                <text class="card__label">01 / 上传与创建</text>
                <text class="card__title">平台规范 Trace 包</text>
              </view>
              <text class="pill pill--outline">POST /api/packages → POST /api/runs</text>
            </view>

            <text class="lead-sm">主流程使用真实文件上传：multipart 字段 <text class="mono">file</text>，成功返回 <text class="mono">package_id</text>；随后自动携带 <text class="mono">package_id</text> 创建运行。</text>

            <view class="flow-hint">
              <text class="flow-hint__item">01 选择或拖入 .zip</text>
              <text class="flow-hint__arrow">→</text>
              <text class="flow-hint__item">02 上传校验</text>
              <text class="flow-hint__arrow">→</text>
              <text class="flow-hint__item">03 创建运行</text>
              <text class="flow-hint__arrow">→</text>
              <text class="flow-hint__item">04 查看详情</text>
            </view>

            <view class="field-block field-block--file">
              <text class="field-label">Trace 包（.zip）</text>
              <view
                class="dropzone"
                :class="{ 'dropzone--active': dragActive, 'dropzone--filled': selectedFile }"
                @click="choosePackageFile"
              >
                <template v-if="!selectedFile">
                  <view class="dropzone__icon">
                    <view class="dropzone__arrow"></view>
                    <view class="dropzone__tray"></view>
                  </view>
                  <text class="dropzone__title">拖入 .zip，或点击选择</text>
                  <text class="dropzone__hint">本地 File / tempFilePath 会被保留并作为真实文件上传，不是只记录文件名和大小。</text>
                  <button class="btn btn--ghost btn--small" @click.stop="choosePackageFile">选择 .zip 文件</button>
                </template>
                <template v-else>
                  <view class="picked">
                    <view class="picked__badge">ZIP</view>
                    <view class="picked__body">
                      <text class="picked__name">{{ selectedFile.name }}</text>
                      <text class="picked__meta">{{ formatBytes(selectedFile.size) }} · {{ selectedFile.type || 'application/zip' }} · 本地 File 已保留</text>
                      <text v-if="selectedFile.tempFilePath" class="picked__path">tempFilePath: {{ shortHash(selectedFile.tempFilePath, 58) }}</text>
                      <text v-else class="picked__path">tempFilePath: 直接来自拖放 File（无需 blob 路径 / directly from dropped File）</text>
                    </view>
                  </view>
                  <view class="picked__actions">
                    <button class="btn btn--ghost btn--small" @click.stop="choosePackageFile">更换 .zip</button>
                    <button class="btn btn--ghost btn--small" @click.stop="clearSelectedFile">清除</button>
                  </view>
                  <text class="dropzone__hint dropzone__hint--center">也可以继续拖入新的 .zip 覆盖当前选择。</text>
                </template>
              </view>
              <text class="field-help">服务端要求：<text class="mono">steps.log</text>、<text class="mono">xml/*.xml</text>、<text class="mono">app/*.apk</text>、<text class="mono">device_profile.json</text>、<text class="mono">canonical.json</text>、<text class="mono">vc/violation_checks.py</text>。缺项、超限、zip 不安全路径、schema/哈希不一致都会 fail-closed 并返回真实错误码。</text>
            </view>

            <view class="field-row">
              <view class="field-block field-block--half">
                <text class="field-label">运行 ID（Run ID，可选）</text>
                <input
                  v-model="runIdInput"
                  class="field-input"
                  type="text"
                  :maxlength="128"
                  placeholder="留空由后端生成；如 m3_upload_ui_v1"
                  confirm-type="done"
                />
              </view>
              <view class="field-block field-block--half">
                <text class="field-label">备注（可选）</text>
                <input
                  v-model="noteInput"
                  class="field-input"
                  type="text"
                  :maxlength="2000"
                  placeholder="写入 request.json；如 M3 upload UI"
                  confirm-type="done"
                />
              </view>
            </view>

            <view class="field-block reducer-block">
              <text class="field-label">Reducer 方法（必须显式选择）</text>
              <view class="reducer-options">
                <button
                  class="btn btn--small"
                  :class="reductionMode === 'real-model' ? 'btn--dark' : 'btn--ghost'"
                  :disabled="!healthReducer.realAvailable"
                  @click="reductionMode = 'real-model'"
                >real-model{{ healthReducer.model ? ' · ' + healthReducer.model : '' }}（真实模型）</button>
                <button
                  class="btn btn--small"
                  :class="reductionMode === 'real-model-raw' ? 'btn--dark' : 'btn--ghost'"
                  :disabled="!healthReducer.rawAvailable"
                  @click="reductionMode = 'real-model-raw'"
                >消融：无图直喂（raw-trace / 不生成 graph.json）</button>
                <button
                  class="btn btn--small"
                  :class="reductionMode === 'k2r' ? 'btn--dark' : 'btn--ghost'"
                  :disabled="!healthReducer.k2rAvailable"
                  @click="reductionMode = 'k2r'"
                >k2r · Kea2Reducer（无 LLM）</button>
              </view>
              <text class="field-help">{{ reducerModeHelp }}</text>
            </view>

            <view class="intake-actions">
              <button
                class="btn btn--amber"
                :class="{ 'is-disabled': busy || !reductionMode }"
                :disabled="busy || !reductionMode"
                @click="submitPackageFlow"
              >
                {{ primaryLabel }}
              </button>
              <button class="btn btn--ghost" :disabled="busy" @click="goRuns">查看运行列表 →</button>
            </view>
            <text class="field-help intake-help">{{ primaryHelp }}</text>

            <view v-if="submitError" class="inline-error">
              <text class="inline-error__code">{{ submitError.code }}<text v-if="submitError.status"> · HTTP {{ submitError.status }}</text></text>
              <text class="inline-error__message">{{ submitError.message }}</text>
              <view v-if="submitError.packageId || submitError.runId" class="inline-error__ids">
                <text v-if="submitError.packageId">package_id: {{ submitError.packageId }}</text>
                <text v-if="submitError.runId">run_id: {{ submitError.runId }}</text>
              </view>
              <text v-if="submitError.details" class="inline-error__details">{{ prettyJson(submitError.details, 3000) }}</text>
            </view>
          </view>

          <view v-if="uploadedPackage" class="card package-card">
            <view class="card__head">
              <view class="card__heading">
                <text class="card__label">02 / 包校验通过</text>
                <text class="card__title">包校验通过</text>
              </view>
              <view class="pill-row">
                <text class="pill pill--ok">{{ formatValue(packageValidation && packageValidation.status) }}</text>
                <text class="pill pill--outline">POST /api/packages · 201</text>
              </view>
            </view>

            <view class="package-id-row">
              <text class="mini-label">包 ID（PACKAGE_ID）</text>
              <text class="package-id">{{ uploadedPackage.package_id }}</text>
            </view>

            <view class="fact-grid fact-grid--four">
              <view class="fact">
                <text class="fact__k">追踪 ID（trace_id）</text>
                <text class="fact__v">{{ formatValue(uploadedPackage.trace_id) }}</text>
              </view>
              <view class="fact">
                <text class="fact__k">字节数（bytes）</text>
                <text class="fact__v">{{ formatBytes(uploadedPackage.bytes) }}</text>
              </view>
              <view class="fact">
                <text class="fact__k">包校验（package checks）</text>
                <text class="fact__v">{{ packageChecksPassed }} / {{ packageChecks.length }} PASS</text>
              </view>
              <view class="fact">
                <text class="fact__k">上传时间（uploaded at）</text>
                <text class="fact__v fact__v--small">{{ formatDateTime(uploadedPackage.created_at) }}</text>
              </view>
            </view>

            <view class="kv-list package-kv">
              <view class="kv-row">
                <text class="kv-row__k">SHA-256（sha256）</text>
                <text class="kv-row__v kv-row__v--wrap">{{ formatValue(uploadedPackage.sha256) }}</text>
              </view>
              <view class="kv-row">
                <text class="kv-row__k">字节数（bytes）</text>
                <text class="kv-row__v">{{ formatValue(uploadedPackage.bytes) }} bytes · {{ formatBytes(uploadedPackage.bytes) }}</text>
              </view>
              <view class="kv-row">
                <text class="kv-row__k">源文件名（source_filename）</text>
                <text class="kv-row__v">{{ formatValue(uploadedPackage.source_filename) }}</text>
              </view>
              <view class="kv-row">
                <text class="kv-row__k">事件数（events）</text>
                <text class="kv-row__v">{{ packageEventSummary }}</text>
              </view>
              <view class="kv-row">
                <text class="kv-row__k">XML 映射（xml mapping）</text>
                <text class="kv-row__v kv-row__v--wrap">{{ packageXmlSummary }}</text>
              </view>
              <view class="kv-row">
                <text class="kv-row__k">设备画像哈希（device_profile_hash）</text>
                <text class="kv-row__v kv-row__v--wrap">{{ formatValue(packageValidation && packageValidation.device_profile_hash) }}</text>
              </view>
              <view class="kv-row">
                <text class="kv-row__k">规范哈希（canonical_sha256）</text>
                <text class="kv-row__v kv-row__v--wrap">{{ formatValue(packageValidation && packageValidation.canonical_sha256) }}</text>
              </view>
              <view class="kv-row">
                <text class="kv-row__k">VC 脚本（vc/violation_checks.py）</text>
                <text class="kv-row__v kv-row__v--wrap">{{ formatValue(packageValidation && packageValidation.vc_violation_checks_sha256) }} · executed={{ formatValue(packageValidation && packageValidation.vc_violation_checks_executed) }}</text>
              </view>
            </view>

            <view class="checks-block">
              <view class="checks-block__head">
                <text class="mini-label">包校验项</text>
                <text class="pill pill--ok">{{ packageChecksPassed }} / {{ packageChecks.length }} PASS</text>
              </view>
              <view v-if="packageChecks.length" class="package-checks">
                <view v-for="check in packageChecks" :key="check.id" class="package-check">
                  <text class="pill" :class="checkTone(check.status)">{{ formatValue(check.status) }}</text>
                  <text class="package-check__id">{{ check.id }}</text>
                  <text class="package-check__detail">{{ formatValue(check.detail) }}</text>
                </view>
              </view>
              <text v-else class="mini-note">API 没有返回 package validation checks。</text>
            </view>

            <text v-if="packageP0Note" class="package-p0">{{ packageP0Note }}</text>
            <text class="mini-note">包校验是离线文件、契约与轨迹组织校验，不代表回放或 Oracle 结论；VC 脚本仅计算 SHA-256，未被执行。</text>
          </view>

          <view v-if="createdRun" class="card created-card">
            <view class="card__head">
              <view class="card__heading">
                <text class="card__label">03 / 运行已创建</text>
                <text class="card__title">运行已创建</text>
              </view>
              <view class="pill-row">
                <text class="pill" :class="stateTone(createdRun.state)">{{ formatValue(createdRun.state) }}</text>
                <text v-if="createdRun.mock" class="pill pill--warn">历史 MOCK（非实验方法）</text>
                <text v-else class="pill pill--ok">{{ createdReductionBadge }}</text>
                <text class="pill" :class="statusTone(createdRun.status)">状态（status） {{ formatValue(createdRun.status) }}</text>
              </view>
            </view>

            <text class="created-id">{{ createdRun.run_id }}</text>
            <text class="created-meta">trace {{ formatValue(createdRun.trace_id) }} · source {{ formatValue(createdRun.source) }} · package {{ formatValue(createdRun.package_id) }}</text>
            <text v-if="createdRun.package_sha256" class="created-meta created-meta--hash">package_sha256 {{ createdRun.package_sha256 }}</text>

            <view class="fact-grid fact-grid--four created-facts">
              <view class="fact">
                <text class="fact__k">节点（nodes）</text>
                <text class="fact__v">{{ formatValue(createdSummary && createdSummary.node_count) }}</text>
              </view>
              <view class="fact">
                <text class="fact__k">边（edges）</text>
                <text class="fact__v">{{ formatValue(createdSummary && createdSummary.edge_count) }}</text>
              </view>
              <view class="fact">
                <text class="fact__k">自环（self-loops）</text>
                <text class="fact__v">{{ formatValue(createdSummary && createdSummary.self_loop_count) }}</text>
              </view>
              <view class="fact">
                <text class="fact__k">全事件覆盖（coverage all）</text>
                <text class="fact__v">{{ formatCoverageTriple(createdCoverage && createdCoverage.all_events) }}</text>
              </view>
              <view class="fact">
                <text class="fact__k">动作覆盖（coverage actions）</text>
                <text class="fact__v">{{ formatCoverageTriple(createdCoverage && createdCoverage.action_events) }}</text>
              </view>
              <view class="fact">
                <text class="fact__k">Reducer 模式（reducer）</text>
                <text class="fact__v fact__v--wrap">{{ createdReducerLabel }}</text>
              </view>
              <view class="fact">
                <text class="fact__k">候选（candidate）</text>
                <text class="fact__v">{{ createdCandidateLabel }}</text>
              </view>
              <view class="fact">
                <text class="fact__k">校验（validation）</text>
                <text class="fact__v">{{ createdValidationLabel }}</text>
              </view>
              <view class="fact">
                <text class="fact__k">回放（replay）</text>
                <text class="fact__v">{{ createdReplayLabel }}</text>
              </view>
            </view>

            <view class="created-actions">
              <button class="btn btn--dark btn--small" @click="openCreated">查看本次运行 →</button>
              <button class="btn btn--ghost btn--small" @click="goRuns">打开运行列表 →</button>
            </view>
            <text class="mini-note">创建运行只进入离线阶段（本次 reducer 模式：{{ createdReducerLabel }}）；创建本身不自动回放，replay.status=NOT_STARTED（未执行）。可在详情页点击“开始回放”：默认只读后端返回 503，需显式配置 replay adapter；202 后自动轮询 QUEUED → REPLAYING → VERDICT。</text>
          </view>
        </view>

        <view class="side">
          <view class="card side-card">
            <view class="card__head">
              <view class="card__heading">
                <text class="card__label">04 / 流水线</text>
                <text class="card__title">本次范围</text>
              </view>
            </view>

            <view class="pipeline-step">
              <text class="pipeline-step__no">01</text>
              <view class="pipeline-step__body">
                <text class="pipeline-step__name">POST /api/packages</text>
                <text class="pipeline-step__desc">真实上传 .zip；执行 zip 安全、必需项、device_profile、canonical、VC 校验与轨迹组织。</text>
              </view>
              <text class="pill pill--ok">真实上传</text>
            </view>
            <view class="pipeline-step">
              <text class="pipeline-step__no">02</text>
              <view class="pipeline-step__body">
                <text class="pipeline-step__name">POST /api/runs</text>
                <text class="pipeline-step__desc">package_id + 显式 reducer 方法 → 构图（消融除外）+ 所选 reducer + 确定性校验，运行落盘。</text>
              </view>
              <text class="pill pill--ok">自动</text>
            </view>
            <view class="pipeline-step">
              <text class="pipeline-step__no">03</text>
              <view class="pipeline-step__body">
                <text class="pipeline-step__name">读取与刷新</text>
                <text class="pipeline-step__desc">列表、详情、result、artifacts 均从磁盘重读，刷新后仍然保留。</text>
              </view>
              <text class="pill pill--outline">API 接口</text>
            </view>
            <view class="pipeline-step">
              <text class="pipeline-step__no">04</text>
              <view class="pipeline-step__body">
                <text class="pipeline-step__name">队列 / 回放 / 判定</text>
                <text class="pipeline-step__desc">创建后处于 VALIDATED；在详情页显式触发 POST /replay（默认 503；仅 VALIDATED；202 后轮询至 VERDICT）。</text>
              </view>
              <text class="pill pill--outline">详情页触发</text>
            </view>
            <text class="side-card__note">创建运行阶段不会自动启动设备或回放；回放/判定仅在详情页由后端按启动授权执行。必须显式选择 reducer 方法：real-model、real-model-raw（无图消融）或 k2r；mock 已从平台方法移除，调用失败不会静默回退。</text>
          </view>

          <view class="card principle">
            <text class="card__label">05 / 边界</text>
            <text class="principle__line">上传的是包，不是判定。</text>
            <text class="principle__line">候选只来自显式选择的 reducer 方法；mock 仅作历史只读标记。</text>
            <text class="principle__line">VC 仅哈希，不执行。</text>
            <text class="principle__note">包校验与运行校验都不是回放或 Oracle；回放/判定已在详情页接入，但创建运行本身不自动执行。页面只展示 API 实际返回内容；失败时列出真实错误码、HTTP 状态与消息，未回放运行明确标为未执行。</text>
          </view>

          <view class="card debug-card">
            <view class="debug-card__head">
              <view class="card__heading">
                <text class="card__label">调试 / 次要入口</text>
                <text class="debug-card__title">服务端登记样本</text>
                <text class="debug-en">DEBUG / SECONDARY</text>
              </view>
              <button class="btn btn--small btn--ghost" @click="debugOpen = !debugOpen">{{ debugOpen ? '收起' : '展开' }}</button>
            </view>
            <text class="mini-note debug-card__note">非主流程，默认折叠：仅用于旧的固定服务端样本路径，不接收本地文件，也不上传 package。</text>
            <template v-if="debugOpen">
              <view class="field-block">
                <text class="field-label">服务端样本包路径</text>
                <input
                  v-model="packagePath"
                  class="field-input"
                  type="text"
                  placeholder="D:\KEA\v1.0.3\Kea2\LLM_TR\wiki_rename102_v2"
                  confirm-type="done"
                />
                <text class="field-help">路径仅用于推导 trace_id；服务端使用自己登记的样本，不会读取该本地路径。</text>
                <view class="derived-row">
                  <text class="derived-row__k">将提交 trace_id</text>
                  <text class="derived-row__v mono">{{ debugTraceId || '—' }}</text>
                </view>
              </view>
              <button class="btn btn--ghost btn--small debug-submit" :disabled="busy || !reductionMode" @click="submitServerSample">
                {{ creating ? '创建中…' : '用服务端样本创建运行' }}
              </button>
            </template>
          </view>
        </view>
      </view>

      <view class="footnote">
        <text>LLM-TR · 轨迹验证台</text>
        <text>本地 API · 离线校验 + 设备回放 · 五态判定 / Oracle 证据</text>
      </view>
    </view>
  </view>
</template>

<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import ConsoleHeader from '@/components/ConsoleHeader.vue'
import {
  createRun,
  getApiBaseDisplay,
  getHealth,
  toErrorView,
  uploadPackage,
} from '@/api/client'
import { buildRunReductionPayload, healthReducerView } from '@/utils/reducer'
import {
  formatBytes,
  formatCoverageTriple,
  formatDateTime,
  formatValue,
  listText,
  prettyJson,
  shortHash,
} from '@/utils/format'

const apiBase = getApiBaseDisplay()
const health = ref(null)
const healthLoading = ref(false)
const healthOnline = ref(false)
const healthError = ref(null)

const selectedFile = ref(null)
const uploadedPackage = ref(null)
const createdRun = ref(null)
const uploading = ref(false)
const creating = ref(false)
const submitError = ref(null)
const dragActive = ref(false)
const runIdInput = ref('')
const noteInput = ref('')
const reductionMode = ref('')

const healthReducer = computed(() => healthReducerView(health.value))
const reducerModeHelp = computed(() => {
  const view = healthReducer.value
  if (!view.available) {
    return 'API 健康信息尚未就绪：必须等后端明确 opt-in 后才能选择 reducer 方法；不会默认使用 mock，也不会静默回退。'
  }
  const extras = []
  if (view.k2rAvailable) extras.push('k2r 为现有 Kea2Reducer 脚本（不调用 LLM，需后端 --allow-k2r-reduction）')
  if (view.rawAvailable) extras.push('消融“无图直喂”跳过 graph.json，将原始 steps.log/XML 直接喂给真实模型')
  if (!view.realAvailable && !view.k2rAvailable && !view.rawAvailable) {
    return '当前后端没有可用 reducer 方法（mock 已移除）：请以 --reduction-adapter real-model --allow-real-reduction 或 --reduction-adapter k2r --allow-k2r-reduction 启动后端。'
  }
  const available = [view.realAvailable ? 'real-model' : '', view.rawAvailable ? 'real-model-raw' : '', view.k2rAvailable ? 'k2r' : ''].filter(Boolean)
  return `必须显式选择下列可用方法之一：${available.join(' / ')}；未选择时提交按钮禁用；${extras.length ? extras.join('；') + '；' : ''}调用失败不会静默回退；凭据与 provider 条目名不会进入前端与 runs。`
})
watch(healthReducer, (view) => {
  if (reductionMode.value === 'real-model' && !view.realAvailable) reductionMode.value = ''
  if (reductionMode.value === 'real-model-raw' && !view.rawAvailable) reductionMode.value = ''
  if (reductionMode.value === 'k2r' && !view.k2rAvailable) reductionMode.value = ''
})

const debugOpen = ref(false)
const packagePath = ref('D:\\KEA\\v1.0.3\\Kea2\\LLM_TR\\wiki_rename102_v2')

const busy = computed(() => uploading.value || creating.value)

const healthLabel = computed(() => {
  if (healthLoading.value) return '探测中（Checking）'
  return healthOnline.value ? '在线（ONLINE）' : '离线（OFFLINE）'
})

const healthTone = computed(() => {
  if (healthLoading.value) return 'pill--pending'
  return healthOnline.value ? 'pill--ok' : 'pill--danger'
})

const uploadLimitText = computed(() => {
  if (health.value && health.value.max_upload_bytes) {
    return formatBytes(health.value.max_upload_bytes)
  }
  return '—'
})

const debugTraceId = computed(() => {
  const raw = (packagePath.value || '').trim().replace(/[\\/]+$/, '')
  if (!raw) return ''
  const parts = raw.split(/[\\/]+/)
  return parts[parts.length - 1] || ''
})

const packageValidation = computed(() => (
  uploadedPackage.value && uploadedPackage.value.validation
    ? uploadedPackage.value.validation
    : null
))

const packageChecks = computed(() => {
  const validation = packageValidation.value
  return validation && Array.isArray(validation.checks) ? validation.checks : []
})

const packageChecksPassed = computed(() => (
  packageChecks.value.filter((check) => check && check.status === 'PASS').length
))

const packageEventSummary = computed(() => {
  const validation = packageValidation.value
  if (!validation) return '—'
  const types = validation.event_types || {}
  return `${formatValue(validation.events)} 事件（events） · Monkey ${formatValue(types.Monkey)} / Script ${formatValue(types.Script)} / ScriptInfo ${formatValue(types.ScriptInfo)}`
})

const packageXmlSummary = computed(() => {
  const validation = packageValidation.value
  const xml = validation && validation.xml_captures ? validation.xml_captures : null
  if (!xml) return '—'
  return `Monkey 事件级（event-level） ${formatValue(xml.monkey_event_level_mappings)} · PBT 轮次（rounds） ${formatValue(xml.pbt_rounds)} · Script 边界（boundary） ${formatValue(xml.script_boundary_contexts)} · Script 事件级（event-level） ${formatValue(xml.script_event_level_xml)} · 未解决（unresolved） ${formatValue(xml.unresolved_count)}`
})

const packageP0Note = computed(() => {
  const p0 = packageValidation.value && packageValidation.value.p0_compile
  if (!p0 || p0.executable) return ''
  return `P0 编译提示（仅信息）：${formatValue(p0.error_code)} — ${formatValue(p0.message)}。不影响离线构图；回放/判定需显式配置 adapter 并在详情页触发。（P0 compile note, informational only: does not affect offline graph; replay/Oracle needs an explicit adapter and is triggered on the detail page.）`
})

const createdSummary = computed(() => (
  createdRun.value && createdRun.value.graph
    ? createdRun.value.graph.summary || null
    : null
))

const createdCoverage = computed(() => (
  createdSummary.value && createdSummary.value.coverage
    ? createdSummary.value.coverage
    : null
))

const createdCandidateLabel = computed(() => {
  const candidate = createdRun.value && createdRun.value.candidate
  if (!candidate) return '—'
  return `${formatValue(candidate.keep_count)} keep · ${candidate.mock ? 'MOCK' : 'non-mock'}`
})

const createdReducerLabel = computed(() => {
  const run = createdRun.value
  if (!run) return '—'
  if (run.reduction && run.reduction.label) return run.reduction.label
  return createdCandidateLabel.value
})

const createdReductionBadge = computed(() => {
  const reduction = createdRun.value && createdRun.value.reduction
  if (!reduction) return '所选 reducer'
  if (reduction.effective === 'k2r') return 'K2R（无 LLM）'
  if (reduction.effective === 'real-model-raw') return '真实模型 · 无图消融'
  return '真实模型'
})

const createdValidationLabel = computed(() => {
  const validation = createdRun.value && createdRun.value.validation
  if (!validation) return '—'
  let statuses = []
  if (Array.isArray(validation.checks)) {
    statuses = validation.checks.map((check) => check && check.status)
  } else if (validation.checks && typeof validation.checks === 'object') {
    statuses = Object.values(validation.checks)
  }
  if (statuses.length) {
    const passed = statuses.filter((status) => status === 'PASS').length
    return `${passed} / ${statuses.length} ${passed === statuses.length ? 'PASS' : 'CHECK'}`
  }
  return `${formatValue(validation.status)} · ${formatValue(validation.valid)}`
})

const createdReplayLabel = computed(() => {
  const replay = createdRun.value && createdRun.value.replay
  if (!replay || !replay.status || replay.status === 'NOT_STARTED') return '未执行（Not Executed）'
  return replay.status
})

const primaryLabel = computed(() => {
  if (uploading.value) return '上传并校验中…'
  if (creating.value) return '创建运行中…'
  if (uploadedPackage.value) return '用已上传包创建运行'
  return '上传 .zip 并创建运行'
})

const primaryHelp = computed(() => {
  if (uploadedPackage.value) {
    return `已上传 ${uploadedPackage.value.package_id}；再次点击会直接调用 POST /api/runs（不重复上传）。修改 run_id 可创建另一条运行；相同 run_id 会返回真实的 RUN_ID_EXISTS。`
  }
  return '上传成功后先展示 package_id、trace_id、sha256 与包校验摘要，再自动调用 POST /api/runs（携带 package_id）。'
})

function localError(code, message, extra = {}) {
  return {
    code,
    message,
    status: null,
    details: null,
    url: '',
    kind: 'client',
    packageId: '',
    runId: '',
    ...extra,
  }
}

function pad(value) {
  return String(value).padStart(2, '0')
}

function checkTone(status) {
  if (status === 'PASS') return 'pill--ok'
  if (status === 'FAIL') return 'pill--danger'
  return 'pill--pending'
}

function stateTone(state) {
  if (state === 'VALIDATED') return 'pill--ok'
  if (state === 'REDUCED') return 'pill--warn'
  return 'pill--pending'
}

function statusTone(status) {
  if (status === 'ok') return 'pill--outline'
  if (status === 'validation_failed' || status === 'error') return 'pill--danger'
  return 'pill--pending'
}

async function checkHealth() {
  if (healthLoading.value) return
  healthLoading.value = true
  healthError.value = null
  try {
    const data = await getHealth()
    health.value = data
    healthOnline.value = Boolean(data && data.status === 'ok')
    if (!healthOnline.value) {
      healthError.value = {
        code: 'API_NOT_READY',
        message: '本地 API 返回了非 ok 状态',
        details: data || null,
      }
    }
  } catch (error) {
    health.value = null
    healthOnline.value = false
    healthError.value = toErrorView(error)
  } finally {
    healthLoading.value = false
  }
}

function acceptFile(file, tempFilePath) {
  if (!file) {
    submitError.value = localError('PACKAGE_FILE_MISSING', '没有收到可上传的文件，请重新选择 .zip 或拖入文件。')
    return
  }
  let resolvedTempPath = tempFilePath || ''
  if (!resolvedTempPath) {
    try {
      resolvedTempPath = file.path || ''
    } catch (error) {
      resolvedTempPath = ''
    }
  }
  selectedFile.value = {
    file,
    name: file.name || 'trace-package.zip',
    size: typeof file.size === 'number' ? file.size : null,
    type: file.type || '',
    tempFilePath: resolvedTempPath,
  }
  uploadedPackage.value = null
  createdRun.value = null
  submitError.value = null
  dragActive.value = false
}

function choosePackageFile() {
  if (typeof uni === 'undefined' || typeof uni.chooseFile !== 'function') {
    submitError.value = localError('FILE_PICKER_UNAVAILABLE', '当前构建不支持本地文件选择；请改用拖放，或升级浏览器。')
    return
  }
  uni.chooseFile({
    count: 1,
    type: 'all',
    extension: ['.zip'],
    success: (result) => {
      const files = result && Array.isArray(result.tempFiles) ? result.tempFiles : []
      if (!files.length) {
        submitError.value = localError('PACKAGE_FILE_MISSING', '未选择文件，请重新选择 .zip。')
        return
      }
      const paths = result && result.tempFilePaths ? result.tempFilePaths : []
      acceptFile(files[0], paths[0] || '')
    },
    fail: (error) => {
      const message = typeof error === 'string'
        ? error
        : (error && error.errMsg ? error.errMsg : '文件选择失败')
      if (!/cancel/i.test(message)) {
        submitError.value = localError('PACKAGE_FILE_SELECTION_FAILED', message)
      }
    },
  })
}

function clearSelectedFile() {
  selectedFile.value = null
  uploadedPackage.value = null
  createdRun.value = null
  submitError.value = null
  dragActive.value = false
}

// uni-app's H5 event bridge normalizes drag events and does not expose
// dataTransfer to template handlers, so bind the native DOM drag/drop listeners
// directly on the rendered dropzone.  File objects are passed straight to
// acceptFile (real upload; never a filename-only record).
let dropzoneElement = null

function stopNativeDrag(event) {
  if (!event) return
  if (typeof event.preventDefault === 'function') event.preventDefault()
  if (typeof event.stopPropagation === 'function') event.stopPropagation()
}

function nativeDragEnter(event) {
  stopNativeDrag(event)
  dragActive.value = true
}

function nativeDragOver(event) {
  stopNativeDrag(event)
  if (event && event.dataTransfer) {
    try { event.dataTransfer.dropEffect = 'copy' } catch (error) { /* read-only in some browsers */ }
  }
  dragActive.value = true
}

function nativeDragLeave(event) {
  stopNativeDrag(event)
  if (dropzoneElement && event && event.relatedTarget && dropzoneElement.contains(event.relatedTarget)) return
  dragActive.value = false
}

function nativeDrop(event) {
  stopNativeDrag(event)
  dragActive.value = false
  const transfer = event && event.dataTransfer ? event.dataTransfer : null
  const files = transfer && transfer.files ? transfer.files : []
  if (!files.length) {
    submitError.value = localError('PACKAGE_FILE_MISSING', '拖放中没有可读取的文件；请重新拖入一个 .zip。')
    return
  }
  acceptFile(files[0], '')
}

function bindDropzoneEvents() {
  if (typeof document === 'undefined' || dropzoneElement) return
  const element = document.querySelector('.dropzone')
  if (!element) return
  dropzoneElement = element
  element.addEventListener('dragenter', nativeDragEnter)
  element.addEventListener('dragover', nativeDragOver)
  element.addEventListener('dragleave', nativeDragLeave)
  element.addEventListener('drop', nativeDrop)
}

function unbindDropzoneEvents() {
  if (!dropzoneElement) return
  dropzoneElement.removeEventListener('dragenter', nativeDragEnter)
  dropzoneElement.removeEventListener('dragover', nativeDragOver)
  dropzoneElement.removeEventListener('dragleave', nativeDragLeave)
  dropzoneElement.removeEventListener('drop', nativeDrop)
  dropzoneElement = null
}

function buildRunPayload(extra) {
  const reductionPayload = buildRunReductionPayload(reductionMode.value)
  if (!reductionPayload) {
    return null
  }
  const payload = { ...extra, ...reductionPayload }
  const runId = runIdInput.value.trim()
  const note = noteInput.value.trim()
  if (runId) payload.run_id = runId
  if (note) payload.note = note
  return payload
}

async function submitPackageFlow() {
  if (busy.value) return
  submitError.value = null
  if (!buildRunReductionPayload(reductionMode.value)) {
    submitError.value = localError('REDUCTION_METHOD_REQUIRED', '请先显式选择 reducer 方法：real-model、real-model-raw 或 k2r（mock 已从平台移除）。')
    return
  }
  if (!uploadedPackage.value && !selectedFile.value) {
    submitError.value = localError('PACKAGE_FILE_MISSING', '请先选择或拖入一个 .zip 格式的 Trace 包。')
    return
  }
  createdRun.value = null
  try {
    let pkg = uploadedPackage.value
    if (!pkg) {
      uploading.value = true
      const picked = selectedFile.value
      pkg = await uploadPackage(picked.file, picked.name)
      uploadedPackage.value = pkg
      uploading.value = false
      await nextTick()
    }
    creating.value = true
    const created = await createRun(buildRunPayload({ package_id: pkg.package_id }))
    createdRun.value = created
    healthOnline.value = true
    uni.showToast({ title: `已创建运行 ${created.run_id}`, icon: 'none' })
  } catch (error) {
    submitError.value = toErrorView(error)
  } finally {
    uploading.value = false
    creating.value = false
  }
}

async function submitServerSample() {
  if (busy.value) return
  submitError.value = null
  if (!buildRunReductionPayload(reductionMode.value)) {
    submitError.value = localError('REDUCTION_METHOD_REQUIRED', '请先显式选择 reducer 方法：real-model、real-model-raw 或 k2r（mock 已从平台移除）。')
    return
  }
  if (!debugTraceId.value) {
    submitError.value = localError('MISSING_TRACE_ID', '请输入服务端登记样本路径（路径末段会作为 trace_id 提交）。')
    return
  }
  createdRun.value = null
  try {
    creating.value = true
    const payload = buildRunPayload({ trace_id: debugTraceId.value })
    if (!payload) return
    const created = await createRun(payload)
    createdRun.value = created
    healthOnline.value = true
    uni.showToast({ title: `已创建运行 ${created.run_id}`, icon: 'none' })
  } catch (error) {
    submitError.value = toErrorView(error)
  } finally {
    creating.value = false
  }
}

function openCreated() {
  if (!createdRun.value || !createdRun.value.run_id) return
  uni.navigateTo({
    url: `/pages/runs/detail?id=${encodeURIComponent(createdRun.value.run_id)}`,
  })
}

function goRuns() {
  uni.reLaunch({ url: '/pages/runs/index' })
}

onMounted(() => {
  checkHealth()
  nextTick(() => bindDropzoneEvents())
})

onBeforeUnmount(() => {
  unbindDropzoneEvents()
})
</script>

<style scoped>
.hero {
  display: grid;
  grid-template-columns: minmax(0, 1fr) 380px;
  align-items: start;
  gap: 44px;
  padding: 24px 0 34px;
  border-bottom: 1px solid var(--line);
}

.hero__copy {
  min-width: 0;
  max-width: 100%;
}

.api-card {
  width: 100%;
  min-width: 0;
  padding: 18px 20px 16px;
  border: 1px solid var(--line);
  border-radius: 3px;
  background: rgba(251, 249, 243, 0.76);
  box-shadow: var(--shadow);
}

.api-card__head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px 10px;
  margin-bottom: 8px;
}

.api-card__head .card__label {
  margin: 0;
  font-size: 14px;
  letter-spacing: 0.02em;
  white-space: nowrap;
  overflow-wrap: normal;
}

.api-card__head .pill {
  flex: 0 0 auto;
  white-space: nowrap;
}

.api-card__base {
  display: block;
  overflow: hidden;
  color: var(--ink);
  font-family: var(--mono);
  font-size: 15px;
  line-height: 1.6;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.api-card__grid {
  display: flex;
  flex-direction: column;
  gap: 8px;
  min-width: 0;
  max-width: 100%;
  margin: 12px 0 14px;
  padding-top: 12px;
  border-top: 1px solid var(--line);
  font-size: 14px;
  line-height: 1.55;
}

.api-card__row {
  display: grid;
  grid-template-columns: minmax(0, 122px) minmax(0, 1fr);
  gap: 8px;
  align-items: baseline;
  min-width: 0;
}

.api-card__k,
.api-card__v {
  display: block;
  min-width: 0;
  max-width: 100%;
  white-space: normal;
  overflow-wrap: anywhere;
  word-break: break-word;
}

.api-card__k {
  color: var(--muted);
  font-family: var(--sans);
  font-size: 13px;
  line-height: 1.55;
}

.api-card__v {
  color: var(--ink-2);
  font-family: var(--mono);
  font-size: 13px;
  line-height: 1.55;
}

.api-card__foot {
  display: block;
  margin-top: 2px;
  padding-top: 8px;
  border-top: 1px dashed var(--line);
  color: var(--muted);
  font-family: var(--sans);
  font-size: 13px;
  line-height: 1.55;
}

.api-card__error {
  display: block;
  margin: 10px 0 11px;
  color: var(--red);
  font-size: 15px;
  line-height: 1.65;
  word-break: break-word;
}

.notice {
  margin-bottom: 22px;
}

.intake-layout {
  display: grid;
  grid-template-columns: minmax(0, 1.55fr) minmax(320px, 0.82fr);
  gap: 24px;
  align-items: start;
}

.main-col {
  display: flex;
  flex-direction: column;
  gap: 18px;
  min-width: 0;
}

.side {
  display: flex;
  flex-direction: column;
  gap: 18px;
  min-width: 0;
}

.intake-card {
  padding-bottom: 16px;
}

.lead-sm {
  display: block;
  color: var(--ink-2);
  font-size: 15px;
  line-height: 1.75;
}

.flow-hint {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px 8px;
  margin: 11px 0 16px;
  padding: 8px 10px;
  border: 1px solid var(--line);
  border-radius: 2px;
  background: rgba(242, 237, 227, 0.55);
}

.flow-hint__item {
  color: var(--ink-2);
  font-family: var(--mono);
  font-size: 14px;
  font-weight: 700;
  letter-spacing: 0.03em;
  line-height: 1.5;
}

.flow-hint__arrow {
  color: var(--amber-strong);
  font-size: 15px;
  line-height: 1;
}

.field-block {
  display: flex;
  flex-direction: column;
  gap: 6px;
  min-width: 0;
  margin-bottom: 16px;
}

.field-block--file {
  margin-bottom: 14px;
}

.field-row {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 14px;
}

.field-block--half {
  margin-bottom: 10px;
}

.field-label {
  display: block;
  color: var(--ink-2);
  font-family: var(--mono);
  font-size: 14px;
  font-weight: 700;
  letter-spacing: 0.08em;
  line-height: 1.5;
}

.field-input {
  box-sizing: border-box;
  width: 100%;
  max-width: 100%;
  height: 42px;
  padding: 0 12px;
  border: 1px solid var(--line-strong);
  border-radius: 2px;
  background: var(--surface-strong);
  color: var(--ink);
  font-family: var(--mono);
  font-size: 15px;
  line-height: 42px;
}

.field-help {
  display: block;
  color: var(--muted);
  font-size: 15px;
  line-height: 1.7;
}

.intake-help {
  margin-top: 9px;
}

.dropzone {
  display: flex;
  flex-direction: column;
  align-items: center;
  margin-top: 4px;
  padding: 22px 16px 18px;
  border: 1px dashed var(--line-strong);
  border-radius: 2px;
  background-color: rgba(242, 237, 227, 0.55);
  background-image: repeating-linear-gradient(
    -45deg,
    rgba(183, 173, 155, 0.1) 0,
    rgba(183, 173, 155, 0.1) 1px,
    transparent 1px,
    transparent 9px
  );
  text-align: center;
  cursor: pointer;
  transition: border-color 0.16s ease, background-color 0.16s ease, box-shadow 0.16s ease;
}

.dropzone--active {
  border-color: var(--amber);
  background-color: var(--amber-soft);
  box-shadow: inset 0 0 0 1px var(--amber);
}

.dropzone--filled {
  align-items: stretch;
  padding: 16px;
  text-align: left;
  border-style: solid;
  border-color: var(--line-strong);
  background-image: none;
  background-color: var(--surface);
}

.dropzone__icon {
  position: relative;
  width: 42px;
  height: 42px;
  margin-bottom: 10px;
  border: 1px solid var(--line-strong);
  border-radius: 50%;
  background: var(--surface-strong);
}

.dropzone__arrow {
  position: absolute;
  top: 11px;
  left: 50%;
  width: 1px;
  height: 14px;
  background: var(--ink);
  transform: translateX(-50%);
}

.dropzone__arrow::before {
  position: absolute;
  top: -1px;
  left: -4px;
  width: 7px;
  height: 7px;
  border-top: 1px solid var(--ink);
  border-left: 1px solid var(--ink);
  content: '';
  transform: rotate(45deg);
}

.dropzone__tray {
  position: absolute;
  bottom: 11px;
  left: 50%;
  width: 18px;
  height: 6px;
  border: 1px solid var(--ink);
  border-top: 0;
  transform: translateX(-50%);
}

.dropzone__title {
  display: block;
  color: var(--ink);
  font-family: var(--serif);
  font-size: 24px;
  font-weight: 600;
  line-height: 1.35;
}

.dropzone__hint {
  display: block;
  margin-top: 4px;
  color: var(--muted);
  font-size: 15px;
  line-height: 1.7;
}

.dropzone__hint--center {
  text-align: center;
}

.dropzone .btn {
  margin-top: 11px;
}

.picked {
  display: flex;
  align-items: center;
  gap: 12px;
  min-width: 0;
}

.picked__badge {
  display: flex;
  flex: none;
  align-items: center;
  justify-content: center;
  width: 48px;
  height: 48px;
  border: 1px solid var(--ink);
  border-radius: 2px;
  background: var(--ink);
  color: #f7f1e5;
  font-family: var(--mono);
  font-size: 14px;
  font-weight: 700;
  letter-spacing: 0.08em;
}

.picked__body {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.picked__name {
  display: block;
  overflow: hidden;
  color: var(--ink);
  font-family: var(--mono);
  font-size: 15px;
  font-weight: 700;
  line-height: 1.6;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.picked__meta {
  display: block;
  color: var(--ink-2);
  font-size: 15px;
  line-height: 1.6;
}

.picked__path {
  display: block;
  overflow: hidden;
  color: var(--muted);
  font-family: var(--mono);
  font-size: 14px;
  line-height: 1.6;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.picked__actions {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  justify-content: center;
  margin-top: 12px;
}

.inline-error {
  display: flex;
  flex-direction: column;
  gap: 4px;
  margin-top: 14px;
  padding: 12px 13px;
  border: 1px solid #e3bdb3;
  border-left: 3px solid var(--red);
  border-radius: 2px;
  background: rgba(243, 224, 219, 0.45);
}

.inline-error__code {
  display: block;
  color: var(--red);
  font-family: var(--mono);
  font-size: 14px;
  font-weight: 700;
  letter-spacing: 0.06em;
  line-height: 1.5;
}

.inline-error__message {
  display: block;
  color: var(--ink-2);
  font-size: 15px;
  line-height: 1.7;
  word-break: break-word;
}

.inline-error__ids {
  display: flex;
  flex-wrap: wrap;
  gap: 4px 14px;
  color: var(--ink-2);
  font-family: var(--mono);
  font-size: 14px;
  line-height: 1.6;
  word-break: break-all;
}

.inline-error__details {
  display: block;
  overflow: auto;
  max-height: 170px;
  margin-top: 4px;
  color: var(--muted);
  font-family: var(--mono);
  font-size: 14px;
  line-height: 1.65;
  white-space: pre-wrap;
  word-break: break-word;
}

.intake-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 10px;
  justify-content: flex-end;
  margin-top: 14px;
}

.package-card,
.created-card {
  padding: 18px;
}

.package-card {
  border-left: 3px solid var(--moss);
}

.created-card {
  border-left: 3px solid var(--moss);
  background: linear-gradient(180deg, rgba(226, 236, 228, 0.32), rgba(251, 249, 243, 0.72));
}

.pill-row {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  justify-content: flex-end;
}

.package-id-row {
  display: flex;
  flex-direction: column;
  gap: 4px;
  margin: 4px 0 12px;
  padding: 11px 12px;
  border: 1px solid var(--line);
  border-radius: 2px;
  background: rgba(242, 237, 227, 0.55);
}

.package-id {
  color: var(--ink);
  font-family: var(--mono);
  font-size: 21px;
  font-weight: 700;
  line-height: 1.4;
  word-break: break-all;
}

.fact-grid {
  display: grid;
  gap: 1px;
  overflow: hidden;
  margin-top: 12px;
  border: 1px solid var(--line);
  border-radius: 2px;
  background: var(--line);
}

.fact-grid--four {
  grid-template-columns: repeat(4, minmax(0, 1fr));
}

.fact {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
  padding: 10px 12px;
  background: var(--surface);
}

.fact__k {
  display: block;
  color: var(--muted);
  font-family: var(--mono);
  font-size: 14px;
  letter-spacing: 0.07em;
  line-height: 1.5;
}

.fact__v {
  display: block;
  overflow: hidden;
  color: var(--ink-2);
  font-family: var(--mono);
  font-size: 14px;
  line-height: 1.55;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.fact__v--small {
  font-size: 14px;
}

.kv-list {
  margin-top: 12px;
  border-top: 1px solid var(--line);
}

.kv-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 18px;
  min-height: 30px;
  padding: 6px 0;
  border-bottom: 1px solid var(--line);
}

.kv-row:last-child {
  border-bottom: 0;
}

.kv-row__k {
  flex: 0 0 166px;
  color: var(--muted);
  font-family: var(--mono);
  font-size: 14px;
  line-height: 1.6;
  word-break: break-word;
}

.kv-row__v {
  overflow: hidden;
  color: var(--ink-2);
  font-family: var(--mono);
  font-size: 14px;
  line-height: 1.65;
  text-align: right;
  text-overflow: ellipsis;
  word-break: break-word;
}

.kv-row__v--wrap {
  white-space: normal;
  overflow-wrap: anywhere;
  word-break: break-all;
}

.checks-block {
  margin-top: 14px;
}

.checks-block__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 8px;
}

.package-checks {
  display: flex;
  flex-direction: column;
  border-top: 1px solid var(--line);
}

.package-check {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 8px 0;
  border-bottom: 1px solid var(--line);
}

.package-check .pill {
  flex: none;
  margin-top: 1px;
}

.package-check__id {
  flex: none;
  width: 142px;
  color: var(--ink);
  font-family: var(--mono);
  font-size: 14px;
  font-weight: 700;
  line-height: 1.7;
  word-break: break-word;
}

.package-check__detail {
  flex: 1 1 auto;
  color: var(--muted);
  font-size: 15px;
  line-height: 1.65;
  word-break: break-word;
}

.package-p0 {
  display: block;
  margin-top: 12px;
  padding: 10px 11px;
  border: 1px dashed #dcc39c;
  border-radius: 2px;
  background: rgba(241, 223, 197, 0.32);
  color: var(--ink-2);
  font-size: 15px;
  line-height: 1.7;
  word-break: break-word;
}

.created-id {
  display: block;
  margin: 4px 0 5px;
  color: var(--ink);
  font-family: var(--mono);
  font-size: 24px;
  font-weight: 700;
  line-height: 1.35;
  word-break: break-all;
}

.created-meta {
  display: block;
  color: var(--ink-2);
  font-family: var(--mono);
  font-size: 14px;
  line-height: 1.7;
  word-break: break-word;
}

.created-meta--hash {
  color: var(--muted);
  overflow-wrap: anywhere;
  word-break: break-all;
}

.created-facts {
  margin-top: 13px;
}

.created-actions {
  display: flex;
  flex-wrap: wrap;
  gap: 9px;
  margin-top: 14px;
}

.pipeline-step {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 12px 0;
  border-top: 1px solid var(--line);
}

.pipeline-step--muted {
  opacity: 0.74;
}

.pipeline-step__no {
  flex: none;
  width: 20px;
  color: var(--line-strong);
  font-family: var(--mono);
  font-size: 14px;
  line-height: 1.9;
}

.pipeline-step__body {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.pipeline-step__name {
  display: block;
  color: var(--ink);
  font-family: var(--mono);
  font-size: 14px;
  font-weight: 700;
  line-height: 1.5;
  word-break: break-word;
}

.pipeline-step__desc {
  display: block;
  color: var(--muted);
  font-size: 15px;
  line-height: 1.65;
}

.pipeline-step .pill {
  flex: none;
}

.side-card__note {
  display: block;
  margin-top: 12px;
  padding-top: 11px;
  border-top: 1px solid var(--line);
  color: var(--muted);
  font-size: 15px;
  line-height: 1.7;
}

.principle {
  border-color: var(--navy);
  background: var(--navy);
  color: #ede6d9;
  box-shadow: 4px 4px 0 rgba(24, 34, 44, 0.12);
}

.principle .card__label {
  color: #e3ae65;
}

.principle__line {
  display: block;
  margin-top: 7px;
  color: #f9f4e9;
  font-family: var(--serif);
  font-size: 23px;
  font-weight: 600;
  letter-spacing: -0.01em;
  line-height: 1.5;
}

.principle__line:first-of-type {
  margin-top: 15px;
}

.principle__note {
  display: block;
  margin-top: 14px;
  color: #aebac3;
  font-size: 15px;
  line-height: 1.8;
}

.debug-en {
  display: block;
  margin-top: 4px;
  color: var(--muted);
  font-family: var(--mono);
  font-size: 13px;
  letter-spacing: 0.06em;
  line-height: 1.5;
}

.debug-card__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 10px;
}

.debug-card__title {
  display: block;
  color: var(--ink);
  font-family: var(--serif);
  font-size: 24px;
  font-weight: 600;
  line-height: 1.35;
}

.debug-card__note {
  margin-top: 8px;
}

.debug-card .field-block {
  margin-top: 13px;
  margin-bottom: 10px;
}

.derived-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 8px 10px;
  border: 1px solid var(--line);
  border-radius: 2px;
  background: rgba(242, 237, 227, 0.55);
}

.derived-row__k {
  color: var(--muted);
  font-family: var(--mono);
  font-size: 14px;
  letter-spacing: 0.06em;
  line-height: 1.5;
}

.derived-row__v {
  overflow: hidden;
  color: var(--amber-strong);
  font-size: 15px;
  font-weight: 700;
  line-height: 1.5;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.debug-submit {
  margin-top: 4px;
}

@media (max-width: 1020px) {
  .hero {
    grid-template-columns: minmax(0, 1fr);
    gap: 24px;
  }

  .api-card {
    width: 100%;
  }

  .intake-layout {
    grid-template-columns: minmax(0, 1fr);
  }
}

@media (max-width: 760px) {
  .fact-grid--four {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .package-check {
    flex-wrap: wrap;
  }

  .package-check__id {
    width: auto;
    flex: 1 1 auto;
  }

  .package-check__detail {
    flex-basis: 100%;
  }

  .kv-row {
    flex-direction: column;
    gap: 2px;
  }

  .kv-row__k {
    flex: none;
    width: auto;
  }

  .kv-row__v {
    text-align: left;
  }
}

@media (max-width: 620px) {
  .api-card__row {
    grid-template-columns: minmax(0, 1fr);
    gap: 2px;
  }

  .hero {
    padding-top: 8px;
    padding-bottom: 22px;
  }

  .field-row {
    grid-template-columns: minmax(0, 1fr);
    gap: 0;
  }

  .intake-actions {
    justify-content: stretch;
  }

  .intake-actions .btn {
    flex: 1 1 100%;
  }

  .dropzone {
    padding: 17px 12px 15px;
  }

  .picked__actions .btn {
    margin-top: 0;
  }

  .intake-card .card__head,
  .package-card .card__head,
  .created-card .card__head {
    flex-direction: column;
    align-items: flex-start;
    gap: 8px;
  }

  .intake-card .card__head > .pill,
  .package-card .card__head .pill-row,
  .created-card .card__head .pill-row {
    align-self: flex-start;
    justify-content: flex-start;
  }

  .package-card,
  .created-card {
    padding: 14px;
  }

  .picked {
    align-items: flex-start;
  }

  .picked__badge {
    width: 40px;
    height: 40px;
  }

  .created-actions .btn {
    flex: 1 1 100%;
  }

  .package-checks .pill {
    min-width: 44px;
    justify-content: center;
  }
}

@media (max-width: 430px) {
  .fact-grid--four {
    grid-template-columns: minmax(0, 1fr);
  }

  .pill-row {
    justify-content: flex-start;
  }
}

/* LT-WO-17B / LT17A-UI-01: keep long capability strings (launch_options JSON, etc.)
   inside the mobile card by allowing safe wrapping instead of overflowing the page.
   The full text remains readable (no clipping / no hidden information). */
@media (max-width: 620px) {
  .api-card {
    min-width: 0;
    max-width: 100%;
  }

  .api-card__meta {
    min-width: 0;
    max-width: 100%;
    overflow-wrap: anywhere;
    word-break: break-word;
  }

  .api-card__meta > * {
    min-width: 0;
    max-width: 100%;
  }

  .api-card__meta span {
    white-space: pre-line;
    overflow-wrap: anywhere;
    word-break: break-word;
  }
}

.reducer-block {
  margin-top: 14px;
}
.reducer-options {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  margin: 8px 0 6px;
}

/* LT-25: mobile pipeline step wraps pill below the body. */
@media (max-width: 620px) {
  .pipeline-step {
    flex-wrap: wrap;
    gap: 6px 8px;
  }

  .pipeline-step__body {
    flex: 1 1 calc(100% - 28px);
  }

  .pipeline-step .pill {
    flex: none;
    margin-left: 28px;
    max-width: calc(100% - 28px);
  }
}

/* LT-25B: natural Chinese hero title, compact secondary English line. */
.display-title .title-line {
  display: inline;
  white-space: nowrap;
}

.display-title {
  font-size: 38px;
  letter-spacing: -0.01em;
  line-height: 1.25;
}

@media (max-width: 620px) {
  .display-title {
    font-size: 28px;
    line-height: 1.32;
  }
}
</style>
