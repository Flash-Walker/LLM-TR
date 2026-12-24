<template>
  <view class="page">
    <console-header current="detail" />

    <view class="shell">
      <view class="crumb">
        <button class="text-btn" @click="goRuns">← 运行列表</button>
        <text class="crumb__id">RUN / {{ runId || '—' }}</text>
      </view>

      <view class="detail-head">
        <view class="detail-head__copy">
          <text class="eyebrow">LT-WO-14 · 回放 · 五态判定 · Oracle 证据</text>
          <text class="display-title display-title--compact">运行详情</text>
          <text class="title-en">Run Details</text>
          <text v-if="run" class="lead detail-head__lead">
            trace {{ formatValue(run.trace_id) }} · 创建于 {{ formatDateTime(run.created_at) }} · 更新于 {{ formatDateTime(run.updated_at) }}
          </text>
          <view v-if="run && run.package_id" class="detail-head__package">
            <text class="detail-meta">package_id {{ run.package_id }}</text>
            <text class="detail-meta">sha256 {{ shortHash(run.package_sha256, 16) }}</text>
            <text class="detail-meta">source {{ formatValue(run.source) }}</text>
          </view>
          <text v-else-if="!loading" class="lead detail-head__lead">
            读取本地 API 的真实运行；缺少 run_id 或 API 不可达时只显示错误状态，不填充占位数据。
          </text>
        </view>

        <view v-if="run" class="head-pills">
          <text class="pill" :class="stateTone(run.state)">{{ formatValue(run.state) }}</text>
          <text class="pill" :class="statusTone(run.status)">状态（status） {{ formatValue(run.status) }}</text>
          <text v-if="run.offline_only" class="pill pill--ok">离线（OFFLINE）</text>
          <text v-if="run.source === 'uploaded_package'" class="pill pill--outline">已上传包（UPLOADED PACKAGE）</text>
          <text v-if="run.mock" class="pill pill--warn">历史模拟运行（MOCK · 不计入实验）</text>
          <text class="pill" :class="runReducer.mock ? 'pill--warn' : 'pill--ok'">Reducer · {{ runReducer.label }}</text>
          <text v-if="run.state === 'VERDICT'" class="pill" :class="replayModel.verdictPill.tone ? 'pill--' + replayModel.verdictPill.tone : 'pill--pending'">{{ replayModel.verdictPill.label }}</text>
        </view>
      </view>

      <view v-if="loading" class="state-wrap">
        <state-panel kind="loading" title="正在读取运行详情" :message="runId ? 'GET /api/runs/' + runId + ' → result → artifacts …' : ''" />
      </view>

      <view v-else-if="error" class="state-wrap">
        <state-panel
          kind="error"
          :title="error.code === 'MISSING_RUN_ID' ? '缺少 run_id' : '读取运行详情失败'"
          :message="error.message"
          :detail="errorDetail"
          :action-label="canRetry ? '重试' : ''"
          @action="loadRun"
        />
        <view class="detail-actions">
          <button class="btn btn--ghost" @click="goRuns">← 返回运行列表</button>
          <button v-if="canRetry" class="btn btn--amber" @click="loadRun">重试GET /api/runs/{{ runId }}</button>
        </view>
      </view>

      <template v-else-if="run">
        <view class="meta-strip">
          <view class="meta-strip__cell">
            <text class="meta-strip__k">运行 ID（Run ID）</text>
            <text class="meta-strip__v meta-strip__v--id">{{ run.run_id }}</text>
          </view>
          <view class="meta-strip__cell">
            <text class="meta-strip__k">追踪 ID（Trace ID）</text>
            <text class="meta-strip__v meta-strip__v--id">{{ formatValue(run.trace_id) }}</text>
          </view>
          <view class="meta-strip__cell">
            <text class="meta-strip__k">当前状态（Current State）</text>
            <text class="meta-strip__v">{{ formatValue(run.state) }}</text>
          </view>
          <view class="meta-strip__cell">
            <text class="meta-strip__k">运行状态（Run Status）</text>
            <text class="meta-strip__v">{{ formatValue(run.status) }}</text>
          </view>
        </view>

        <view class="section-nav">
          <button
            v-for="section in sections"
            :key="section.id"
            :data-section-id="section.id"
            :aria-current="activeSection === section.id ? 'location' : null"
            class="section-tab"
            :class="{ 'section-tab--active': activeSection === section.id }"
            @click="scrollToSection(section.id)"
          >
            <text class="section-tab__num">{{ section.no }}</text>
            <text>{{ section.label }}</text>
          </button>
        </view>

        <view v-if="run.errors && run.errors.length" class="issue-list">
          <view class="issue">
            <text class="issue__code">运行错误 · {{ run.errors.length }}</text>
            <text class="issue__message">{{ prettyJson(run.errors, 3500) }}</text>
          </view>
        </view>
        <view v-if="partialErrors.length" class="issue-list">
          <view v-for="issue in partialErrors" :key="issue.label" class="issue">
            <text class="issue__code">{{ issue.label }} · {{ issue.error.code }}<text v-if="issue.error.status"> · HTTP {{ issue.error.status }}</text></text>
            <text class="issue__message">{{ issue.error.message }}</text>
            <text v-if="issue.error.details" class="issue__details">{{ prettyJson(issue.error.details, 1800) }}</text>
          </view>
        </view>

        <!-- 01 概览 -->
        <view id="overview" class="section">
          <view class="section-head">
            <view class="section-head__left">
              <text class="section-head__no">01 / 概览</text>
              <text class="section-head__title">概览</text>
            </view>
            <text class="section-head__meta">状态历史 / 声明标志</text>
          </view>

          <view class="overview-grid">
            <view class="card overview-card">
              <text class="mini-label">状态历史</text>
              <view v-if="stateHistory.length" class="history-list">
                <view v-for="(entry, index) in stateHistory" :key="entry.state + '-' + index" class="history-item">
                  <view class="history-item__rail">
                    <view class="history-item__dot"></view>
                    <view v-if="index < stateHistory.length - 1" class="history-item__line"></view>
                  </view>
                  <view class="history-item__body">
                    <view class="history-item__top">
                      <text class="history-item__state">{{ formatValue(entry.state) }}</text>
                      <text class="history-item__time">{{ formatDateTime(entry.at) }}</text>
                    </view>
                    <text class="history-item__detail">{{ formatValue(entry.detail) }}</text>
                  </view>
                </view>
              </view>
              <text v-else class="mini-note">API 没有返回 state_history。</text>
            </view>

            <view class="card overview-card">
              <text class="mini-label">回放 / 判定阶段</text>
              <view class="reserved-grid">
                <view v-for="state in reservedStates" :key="state" class="reserved-card">
                  <text class="reserved-card__state">{{ state }}</text>
                  <text class="reserved-card__label">{{ reservedLabel(state) }}</text>
                  <text class="pill" :class="isReservedReached(state) ? 'pill--ok' : 'pill--pending'">{{ reservedStateLabel(state) }}</text>
                </view>
              </view>
              <text class="mini-note">
                回放/判定阶段是否进入：{{ formatValue(run.reserved_states_entered) }}。QUEUED → REPLAYING → VERDICT 由 <text class="mono">POST /api/runs/{id}/replay</text> 显式触发；离线创建本身不自动回放，未触发时 replay.status 保持 NOT_STARTED（未执行）。
              </text>
              <view class="flag-grid">
                <view class="flag"><text class="flag__k">仅离线（offline_only）</text><text class="flag__v">{{ formatValue(run.offline_only) }}</text></view>
                <view class="flag"><text class="flag__k">Reducer 模式（reducer.mode）</text><text class="flag__v">{{ runReducer.label }}</text></view>
                <view class="flag"><text class="flag__k">请求模式（reducer.requested）</text><text class="flag__v">{{ formatValue(runReducer.requested) }}</text></view>
                <view class="flag"><text class="flag__k">选择策略（reducer.selection）</text><text class="flag__v">{{ formatValue(runReducer.selection) }}</text></view>
                <view class="flag"><text class="flag__k">模型（reducer.model）</text><text class="flag__v">{{ formatValue(runReducer.model) }}</text></view>
                <view class="flag"><text class="flag__k">模拟（历史 mock）</text><text class="flag__v">{{ formatValue(run.mock) }}</text></view>
                <view class="flag"><text class="flag__k">真实模型调用（real_model_called）</text><text class="flag__v">{{ formatValue(run.real_model_called) }}</text></view>
                <view class="flag"><text class="flag__k">设备已启动（device_started）</text><text class="flag__v">{{ formatValue(run.device_started) }}</text></view>
                <view class="flag"><text class="flag__k">回放已启动（replay_started）</text><text class="flag__v">{{ formatValue(run.replay_started) }}</text></view>
                <view class="flag"><text class="flag__k">回放状态（replay_status）</text><text class="flag__v">{{ replayModel.replayStatus.raw }}</text></view>
                <view class="flag"><text class="flag__k">回放结果有效（is_replay_result）</text><text class="flag__v">{{ formatRawBool(replayModel.isReplayResult) }}</text></view>
                <view class="flag"><text class="flag__k">判定类型（verdict.kind）</text><text class="flag__v">{{ replayModel.verdictKind.raw }}</text></view>
              </view>
            </view>
          </view>
        </view>

        <!-- 02 图与覆盖率 -->
        <view id="graph" class="section">
          <view class="section-head">
            <view class="section-head__left">
              <text class="section-head__no">02 / 图</text>
              <text class="section-head__title">状态图与覆盖率</text>
            </view>
            <text class="section-head__meta">获取 graph.json 产物</text>
          </view>

          <template v-if="rawAblationRun">
            <view class="mock-banner mock-banner--real">
              <text class="pill pill--ok">消融：无图直喂（RAW-TRACE）</text>
              <text>本次运行启用 raw_trace_no_graph 消融：未生成 graph.json / graph_build_report.json（graph_generated=false）；真实模型直接读取原始 steps.log/XML/包元数据与锚点，未注入任何 graph 摘要。</text>
            </view>
            <view class="graph-facts">
              <view class="kv-row"><text class="kv-row__k">图是否生成（graph_generated）</text><text class="kv-row__v">false · 未生成</text></view>
              <view class="kv-row"><text class="kv-row__k">图产物（graph.json）</text><text class="kv-row__v">未生成（not generated）</text></view>
              <view class="kv-row"><text class="kv-row__k">原始 Trace 哈希（raw_trace_sha256）</text><text class="kv-row__v">{{ formatValue((run && (run.raw_trace_sha256 || (run.reduction && run.reduction.raw_trace_sha256))) || null) }}</text></view>
              <view class="kv-row"><text class="kv-row__k">消融模式（ablation）</text><text class="kv-row__v">raw_trace_no_graph · raw-trace</text></view>
            </view>
            <state-panel kind="empty" title="未生成 graph.json（消融：无图直喂）" message="raw_trace_no_graph 消融模式跳过构图：没有状态节点、边、覆盖率或 graph_sha256；校验使用 trace_id + raw_trace_sha256 + 边界/顺序/锚点/动作护栏完成。" />
          </template>
          <template v-else-if="summary">
            <view class="fact-grid fact-grid--four">
              <view class="fact"><text class="fact__k">节点（Nodes）</text><text class="fact__v">{{ formatValue(summary.node_count) }}</text></view>
              <view class="fact"><text class="fact__k">边（Edges）</text><text class="fact__v">{{ formatValue(summary.edge_count) }}</text></view>
              <view class="fact"><text class="fact__k">自环（Self-loops）</text><text class="fact__v">{{ formatValue(summary.self_loop_count) }}</text></view>
              <view class="fact"><text class="fact__k">事件（Events）</text><text class="fact__v">{{ formatValue(summary.event_count) }}</text></view>
            </view>
            <view class="fact-grid fact-grid--four">
              <view class="fact"><text class="fact__k">转移（Transitions）</text><text class="fact__v">{{ formatValue(summary.transition_count) }}</text></view>
              <view class="fact"><text class="fact__k">不同签名（Distinct signatures）</text><text class="fact__v">{{ formatValue(summary.distinct_signature_count) }}</text></view>
              <view class="fact"><text class="fact__k">冲突分组（Collision groups）</text><text class="fact__v">{{ formatValue(summary.signature_collision_count) }}</text></view>
              <view class="fact"><text class="fact__k">图结构校验（Graph schema）</text><text class="fact__v">{{ graphInfo && graphInfo.schema_valid ? '有效（VALID）' : '—' }}</text></view>
            </view>

            <view class="coverage-grid">
              <view class="coverage-card">
                <view class="coverage-card__head">
                  <text class="mini-label">全部事件</text>
                  <text class="pill pill--outline">{{ formatValue(summary.event_count) }} 事件（events）</text>
                </view>
                <text class="coverage-card__triple">{{ formatCoverageTriple(coverageAll) }}</text>
                <text class="coverage-card__caption">事件级 / 仅边界 / 缺失</text>
                <view class="coverage-bar">
                  <view class="coverage-bar__seg coverage-bar__seg--event" :style="{ width: coverageWidth(coverageAll, 'event_level') }"></view>
                  <view class="coverage-bar__seg coverage-bar__seg--boundary" :style="{ width: coverageWidth(coverageAll, 'boundary_only') }"></view>
                  <view class="coverage-bar__seg coverage-bar__seg--missing" :style="{ width: coverageWidth(coverageAll, 'missing') }"></view>
                </view>
              </view>
              <view class="coverage-card">
                <view class="coverage-card__head">
                  <text class="mini-label">动作事件</text>
                  <text class="pill pill--outline">{{ formatValue(summary.action_event_count) }} 动作（actions）</text>
                </view>
                <text class="coverage-card__triple">{{ formatCoverageTriple(coverageActions) }}</text>
                <text class="coverage-card__caption">事件级 / 仅边界 / 缺失</text>
                <view class="coverage-bar">
                  <view class="coverage-bar__seg coverage-bar__seg--event" :style="{ width: coverageWidth(coverageActions, 'event_level') }"></view>
                  <view class="coverage-bar__seg coverage-bar__seg--boundary" :style="{ width: coverageWidth(coverageActions, 'boundary_only') }"></view>
                  <view class="coverage-bar__seg coverage-bar__seg--missing" :style="{ width: coverageWidth(coverageActions, 'missing') }"></view>
                </view>
              </view>
            </view>

            <view v-if="coverageTypes.length" class="coverage-types">
              <text class="mini-label">按事件类型覆盖</text>
              <view class="coverage-types__grid">
                <view v-for="item in coverageTypes" :key="item.type" class="coverage-type">
                  <text class="coverage-type__name">{{ item.type }}</text>
                  <text class="coverage-type__value">{{ formatValue(item.total) }} 总数</text>
                  <text class="coverage-type__detail">EL {{ formatValue(item.event_level) }} · BO {{ formatValue(item.boundary_only) }} · M {{ formatValue(item.missing) }}</text>
                </view>
              </view>
              <text class="mini-note">按事件类型的覆盖分区来自 API 的 <text class="mono">summary.by_event_type</text>；boundary-only 事件不产生状态或边。</text>
            </view>

            <view class="graph-facts">
              <view class="kv-row"><text class="kv-row__k">图哈希（graph sha256）</text><text class="kv-row__v">{{ formatValue(graphInfo && graphInfo.sha256) }}</text></view>
              <view class="kv-row"><text class="kv-row__k">业务断言（business assertions）</text><text class="kv-row__v">{{ formatValue(graphInfo && graphInfo.business_assertions_passed) }} / {{ formatValue(graphInfo && graphInfo.business_assertions_total) }}</text></view>
              <view class="kv-row"><text class="kv-row__k">图产物（graph artifact）</text><text class="kv-row__v">{{ graphArtifact ? '已加载（loaded）' : '未加载（not loaded）' }}</text></view>
            </view>

            <view v-if="nodeList.length" class="nodes-panel">
              <text class="mini-label">来自 graph.json 的节点 · {{ nodeList.length }}</text>
              <view class="node-grid">
                <view v-for="node in nodeList" :key="node.state_id" class="node-card">
                  <view class="node-card__top">
                    <text class="node-card__id">{{ node.state_id }}</text>
                    <text class="node-card__sig">{{ node.signature }}</text>
                  </view>
                  <text class="node-card__meta">visit {{ formatValue(node.visit_count) }} · rid {{ formatValue(node.resource_id_count) }}</text>
                  <text class="node-card__meta">{{ formatValue(node.first_event) }}</text>
                </view>
              </view>
            </view>
            <text v-else class="mini-note">graph.json artifact 未加载；上方摘要仍来自 API 运行详情。{{ artifactHint('graph.json') }}</text>
          </template>
          <state-panel v-else kind="empty" title="图摘要未返回" message="GET /api/runs/{run_id} 没有返回 graph.summary；本页不填充任何假图数据。" />
        </view>

        <!-- 03 候选 -->
        <view id="candidate" class="section">
          <view class="section-head">
            <view class="section-head__left">
              <text class="section-head__no">03 / 候选</text>
              <text class="section-head__title">LLM 候选</text>
            </view>
            <text class="section-head__meta">结果 + candidate_keep.json</text>
          </view>

          <template v-if="candidateView.available">
            <view class="mock-banner" :class="{ 'mock-banner--real': !candidateView.mock }">
              <text class="pill" :class="candidateView.mock ? 'pill--warn' : 'pill--ok'">{{ runReducer.method === 'real-model-raw' ? '消融：无图直喂（RAW-TRACE）' : (runReducer.method === 'k2r' ? 'K2R · 无 LLM（NON-LLM）' : (candidateView.mock ? '历史 MOCK RUN（非实验方法）' : '非模拟（NON-MOCK）')) }}</text>
              <text>{{ candidateSourceNote }}</text>
            </view>

            <view class="fact-grid fact-grid--four">
              <view class="fact"><text class="fact__k">保留数量（Keep count）</text><text class="fact__v">{{ formatValue(candidateView.keepCount) }}</text></view>
              <view class="fact"><text class="fact__k">适配器（Adapter）</text><text class="fact__v">{{ formatValue(candidateView.adapterName) }}</text></view>
              <view class="fact"><text class="fact__k">模型（Model）</text><text class="fact__v">{{ formatValue(candidateView.adapterModel) }}</text></view>
              <view class="fact"><text class="fact__k">模拟运行（历史 mock_run）</text><text class="fact__v">{{ formatValue(candidateView.mock) }}</text></view>
            </view>

            <view class="candidate-body">
              <view class="candidate-keep">
                <text class="mini-label">保留事件 ID</text>
                <view v-if="candidateView.keep.length" class="keep-list">
                  <text v-for="eventId in candidateView.keep" :key="eventId" class="keep-chip">{{ eventId }}</text>
                </view>
                <text v-else class="mini-note">没有 keep 事件。</text>
                <text class="candidate-rationale">{{ formatValue(candidateView.rationale) }}</text>
                <text v-if="candidateView.note" class="mini-note">{{ candidateView.note }}</text>
              </view>
              <view class="raw-panel">
                <view class="raw-panel__head">
                  <text class="mini-label">原始输出</text>
                  <text class="pill" :class="candidateView.mock ? 'pill--warn' : 'pill--ok'">{{ runReducer.method === 'real-model-raw' ? '真实模型 · 消融无图直喂（RAW-TRACE）' : (runReducer.method === 'k2r' ? 'K2R（NO LLM）' : (candidateView.mock ? '历史 MOCK RUN（非实验方法）' : '真实模型（REAL-MODEL）')) }}</text>
                </view>
                <text v-if="rawResponseText" class="code-panel raw-panel__code">{{ rawResponseText }}</text>
                <view v-else class="raw-empty">
                  <text>原始响应 artifact 尚未加载；请查看上方 partial errors 或 artifacts 列表。</text>
                </view>
              </view>
            </view>
          </template>
          <state-panel v-else kind="empty" title="没有候选结果" message="result 与 candidate_keep artifact 均未返回可用候选；本页不生成占位候选。" />
        </view>

        <!-- 04 校验 -->
        <view id="validation" class="section">
          <view class="section-head">
            <view class="section-head__left">
              <text class="section-head__no">04 / 校验</text>
              <text class="section-head__title">校验</text>
            </view>
            <text class="section-head__meta">确定性 keep-list 闸门</text>
          </view>

          <template v-if="validationView.available">
            <view class="fact-grid fact-grid--four">
              <view class="fact"><text class="fact__k">有效（valid）</text><text class="fact__v">{{ formatValue(validationView.valid) }}</text></view>
              <view class="fact"><text class="fact__k">状态（status）</text><text class="fact__v">{{ formatValue(validationView.status) }}</text></view>
              <view class="fact"><text class="fact__k">保留数量（keep_count）</text><text class="fact__v">{{ formatValue(validationView.keepCount) }}</text></view>
              <view class="fact"><text class="fact__k">错误码（error codes）</text><text class="fact__v">{{ validationView.errorCodes.length ? validationView.errorCodes.join(', ') : '—' }}</text></view>
            </view>

            <view v-if="validationView.stats.total" class="validation-banner">
              <text class="pill" :class="validationView.stats.allPassed ? 'pill--ok' : 'pill--danger'">
                {{ validationView.stats.passed }} / {{ validationView.stats.total }} {{ validationView.stats.allPassed ? 'PASS' : 'CHECK' }}
              </text>
              <text class="validation-banner__text">确定性 keep-list 校验；不是回放或 Oracle 判定。</text>
            </view>

            <view v-if="validationView.checks.length" class="check-list">
              <view v-for="check in validationView.checks" :key="check.id" class="check-row">
                <text class="check-row__id">{{ formatValue(check.id) }}</text>
                <view class="check-row__body">
                  <text class="check-row__name">{{ formatValue(check.description || check.id) }}</text>
                  <text class="check-row__detail">{{ formatValue(check.detail) }}</text>
                </view>
                <text class="pill" :class="checkTone(check.status)">{{ formatValue(check.status) }}</text>
              </view>
            </view>
            <text v-else class="mini-note">完整断言未加载（仅有摘要）；可打开 validation.json artifact 查看。</text>

            <text v-if="validationView.scope" class="validation-scope">{{ validationView.scope }}</text>
            <view v-if="validationView.errors.length" class="issue-list">
              <view class="issue">
                <text class="issue__code">校验错误</text>
                <text class="issue__message">{{ prettyJson(validationView.errors, 2500) }}</text>
              </view>
            </view>
          </template>
          <state-panel v-else kind="empty" title="没有校验结果" message="result 与 validation artifact 均不可用；不显示假 PASS。" />
        </view>

        <!-- 05 回放 / 判定 -->
        <view id="replay" class="section">
          <view class="section-head">
            <view class="section-head__left">
              <text class="section-head__no">05 / 回放与判定</text>
              <text class="section-head__title">回放 / 判定 / 独立 Oracle 证据</text>
            </view>
            <text class="section-head__meta">回放 · 五态 · Oracle 证据</text>
          </view>

          <!-- 05.1 health / capability -->
          <view class="card replay-health">
            <view class="card__head">
              <view class="card__heading">
                <text class="card__label">获取 /api/health · 回放与 Oracle 能力</text>
                <text class="card__title">回放能力</text>
              </view>
              <text class="pill" :class="healthPillTone">{{ healthPillLabel }}</text>
            </view>
            <state-panel v-if="healthError" kind="error" :title="'health 读取失败 · ' + healthError.code" :message="healthError.message" :detail="healthErrorDetail" />
            <template v-else-if="health">
              <view class="fact-grid fact-grid--four">
                <view class="fact"><text class="fact__k">回放适配器已配置（replay_adapter_configured）</text><text class="fact__v">{{ formatRawValue(health.replay_adapter_configured) }}</text></view>
                <view class="fact"><text class="fact__k">真实设备回放已启用（replay_real_device_enabled）</text><text class="fact__v">{{ formatRawValue(health.replay_real_device_enabled) }}</text></view>
                <view class="fact"><text class="fact__k">Oracle 判定能力（oracle_verdict_capability）</text><text class="fact__v">{{ formatRawValue(health.oracle_verdict_capability) }}</text></view>
                <view class="fact"><text class="fact__k">启动选项（launch_options）</text><text class="fact__v fact__v--wrap">{{ formatValue(health.launch_options) }}</text></view>
              </view>
              <view class="fact-grid fact-grid--four">
                <view class="fact"><text class="fact__k">Reducer 模式（reducer mode）</text><text class="fact__v fact__v--wrap">{{ healthReducer.label }}</text></view>
                <view class="fact"><text class="fact__k">Reducer 模型（reducer model）</text><text class="fact__v">{{ formatValue(healthReducer.model) }}</text></view>
                <view class="fact"><text class="fact__k">可用模式（reduction_modes_available）</text><text class="fact__v fact__v--wrap">{{ listText(healthReducer.options) }}</text></view>
                <view class="fact"><text class="fact__k">真实模型可用（reduction_real_model_available）</text><text class="fact__v">{{ formatRawValue(healthReducer.realAvailable) }}</text></view>
              </view>
              <view class="kv-list">
                <view class="kv-row"><text class="kv-row__k">Reducer 选择策略（reducer selection policy）</text><text class="kv-row__v kv-row__v--wrap">{{ formatValue(healthReducer.policy) }}</text></view>
                <view class="kv-row"><text class="kv-row__k">回放适配器（replay_adapter）</text><text class="kv-row__v">{{ formatValue(health.replay_adapter) }} · is_mock={{ formatRawValue(health.replay_adapter_is_mock) }}</text></view>
                <view class="kv-row"><text class="kv-row__k">启动选项（launch_options）</text><text class="kv-row__v kv-row__v--wrap">{{ formatValue(health.launch_options) }}（replay_adapter={{ formatValue(health.launch_options && health.launch_options.replay_adapter) }} · allow_real_device={{ formatRawValue(health.launch_options && health.launch_options.allow_real_device) }} · allow_oracle_verdict={{ formatRawValue(health.launch_options && health.launch_options.allow_oracle_verdict) }}）</text></view>
                <view class="kv-row"><text class="kv-row__k">Oracle 判定已启用（oracle_verdict_enabled）</text><text class="kv-row__v">{{ formatRawValue(health.oracle_verdict_enabled) }} · mock_accepts_oracle_verdict={{ formatRawValue(health.mock_accepts_oracle_verdict) }}</text></view>
                <view class="kv-row"><text class="kv-row__k">真实设备回放策略（replay_real_device_policy）</text><text class="kv-row__v kv-row__v--wrap">{{ formatValue(health.replay_real_device_policy) }}</text></view>
                <view class="kv-row"><text class="kv-row__k">Oracle 判定策略（oracle_verdict_policy）</text><text class="kv-row__v kv-row__v--wrap">{{ formatValue(health.oracle_verdict_policy) }}</text></view>
                <view class="kv-row"><text class="kv-row__k">绑定 / 服务（bind / service）</text><text class="kv-row__v">{{ formatValue(health.bind) }} · {{ formatValue(health.service) }} v{{ formatValue(health.service_version) }}</text></view>
              </view>
              <text v-if="health.replay_adapter_configured" class="mini-note">当前后端已配置回放 adapter；是否真正启动设备/接受 Oracle verdict 取决于显式启动选项，历史 run 的判定仍按其落盘 replay-result 展示。</text>
              <text v-else class="mini-note">默认只读服务 adapter 未配置；历史 run 的 VERDICT 仍按其落盘 replay-result 与校验结果展示，不因当前 health 能力而改写；mock 候选与 adapter.is_mock 相互独立。</text>
            </template>
            <state-panel v-else kind="loading" title="正在读取 GET /api/health" message="replay_adapter_configured / replay_real_device_enabled / oracle_verdict_capability / launch_options …" />
          </view>

          <!-- 05.2 trigger + polling -->
          <view class="card replay-action">
            <view class="card__head">
              <view class="card__heading">
                <text class="card__label">触发 · POST /api/runs/{id}/replay → GET /api/runs/{id}</text>
                <text class="card__title">开始回放</text>
              </view>
              <text class="pill" :class="replayActionPillTone">{{ replayActionPillLabel }}</text>
            </view>
            <text class="lead-sm">仅 <text class="mono">state=VALIDATED</text> 允许触发回放。默认只读后端会真实返回 <text class="mono">503 REPLAY_ADAPTER_NOT_CONFIGURED</text>；202 入队后自动轮询 <text class="mono">QUEUED → REPLAYING → VERDICT</text>，进入 VERDICT、出错或页面卸载即停止轮询；对已完成运行再次触发会返回 409 REPLAY_ALREADY_FINISHED，只展示真实结果，不会重复执行；结果缺失或无效（REPLAY_RESULT_UNAVAILABLE / REPLAY_RESULT_INVALID）时按真实错误展示，不构成有效判定。</text>
            <view class="replay-action__row">
              <button class="btn btn--amber" :disabled="replayAction.disabled || replayActionBusy" @click="startReplay">{{ replayAction.label }}</button>
              <button v-if="replayPolling" class="btn btn--ghost" @click="stopReplayPolling('manual')">停止轮询</button>
              <button class="btn btn--ghost" :disabled="replayRefreshing" @click="refreshReplayState">{{ replayRefreshing ? '刷新中…' : '刷新状态 / 结果' }}</button>
            </view>
            <text class="mini-note">{{ replayAction.hint }}</text>
            <text v-if="replayPolling" class="mini-note replay-poll-note">轮询中 · 已请求 {{ replayPollAttempts }} 次 · 最近 state={{ replayPollLastState }}；最大次数/超时上限兜底，进入 VERDICT、出错或页面卸载即停止。</text>
            <view v-if="replayActionNotice" class="replay-notice">
              <text class="replay-notice__code">{{ replayActionNotice.code }} · HTTP {{ replayActionNotice.http_status || 202 }}</text>
              <text class="replay-notice__text">{{ replayActionNotice.message }}</text>
              <text v-if="replayActionNotice.details" class="replay-notice__details">{{ prettyJson(replayActionNotice.details, 1500) }}</text>
            </view>
            <view v-if="replayError" class="issue replay-error">
              <text class="issue__code">回放操作错误 · {{ replayError.code }}<text v-if="replayError.status !== null && replayError.status !== undefined"> · HTTP {{ replayError.status }}</text></text>
              <text class="issue__message">{{ replayError.message }}</text>
              <text v-if="replayError.title" class="issue__message">{{ replayError.title }} — {{ replayError.hint }}</text>
              <text v-if="replayError.details" class="issue__details">{{ prettyJson(replayError.details, 1800) }}</text>
            </view>
            <view v-if="replayPollLog.length" class="poll-log">
              <text class="mini-label">轮询轨迹 · {{ replayPollLog.length }} 条</text>
              <text v-for="(entry, idx) in replayPollLog" :key="'poll-' + idx" class="poll-log__line">{{ formatDateTime(entry.at) }} · {{ entry.event }} · state={{ entry.state || '—' }} · replay.status={{ entry.replay_status || '—' }}</text>
            </view>
          </view>

          <!-- 05.3 stage strip -->
          <view class="replay-stages">
            <view v-for="stage in replayStageCards" :key="'replay-stage-' + stage.state" class="replay-stage" :class="{ 'replay-stage--reached': stage.reached, 'replay-stage--active': stage.active }">
              <text class="replay-stage__state">{{ stage.state }}</text>
              <text class="replay-stage__label">{{ stage.label }}</text>
              <text class="pill" :class="stage.tone">{{ stage.statusLabel }}</text>
            </view>
          </view>

          <!-- 05.4 five-state verdict -->
          <view class="replay-panel">
            <text class="mini-label">五态判定 · 来自 API</text>
            <view class="replay-verdict-head">
              <text class="replay-verdict-head__label">当前判定视图</text>
              <text class="pill" :class="'pill--' + replayModel.verdictPill.tone">{{ replayModel.verdictPill.label }}</text>
              <text v-if="replayModel.isPreconditionMissing" class="mini-note">PRECONDITION_MISSING：缺失前置，未达成目标判定；target_reproduced 保持 null；仅展示缺失前置证据。</text>
              <text v-if="replayModel.isNotEvaluable" class="mini-note">NOT_EVALUABLE：未评估；target_reproduced=null（未评估），实际原因见下方。</text>
              <text v-if="replayModel.isInvalidResult" class="mini-note">invalid_result / is_replay_result=false：无效结果，不构成有效 VERDICT。</text>
            </view>
            <view class="fact-grid fact-grid--four">
              <view class="fact"><text class="fact__k">执行状态（execution_status）</text><text class="fact__v">{{ replayModel.execution.raw }}</text><text class="fact__note">{{ replayModel.execution.label }}</text></view>
              <view class="fact"><text class="fact__k">Oracle 状态（oracle_status）</text><text class="fact__v">{{ replayModel.oracle.raw }}</text><text class="fact__note">{{ replayModel.oracle.label }}</text></view>
              <view class="fact"><text class="fact__k">目标复现（target_reproduced）</text><text class="fact__v">{{ replayModel.target.raw }}</text><text class="fact__note">{{ replayModel.target.label }}</text></view>
              <view class="fact"><text class="fact__k">回放状态（replay.status）</text><text class="fact__v">{{ replayModel.replayStatus.raw }}</text><text class="fact__note">{{ replayModel.replayStatus.label }}</text></view>
            </view>
            <view class="fact-grid fact-grid--four">
              <view class="fact"><text class="fact__k">判定类型（verdict.kind）</text><text class="fact__v">{{ replayModel.verdictKind.raw }}</text><text class="fact__note">{{ replayModel.verdictKind.label }}</text></view>
              <view class="fact"><text class="fact__k">is_replay_result</text><text class="fact__v">{{ formatRawBool(replayModel.isReplayResult) }}</text><text class="fact__note">回放结果对象是否有效；false 不构成判定（whether the replay result object is valid; false is not a verdict）</text></view>
              <view class="fact"><text class="fact__k">设备已启动（device_started）</text><text class="fact__v">{{ formatRawBool(replayModel.deviceStarted) }}</text><text class="fact__note">是否启动设备执行（whether a device was started）</text></view>
              <view class="fact"><text class="fact__k">固定样例（fixture）</text><text class="fact__v">{{ formatRawValue(replayModel.fixture) }}</text><text class="fact__note">API 未提供时为 null（null when not provided by API）</text></view>
            </view>
            <view class="fact-grid fact-grid--four">
              <view class="fact"><text class="fact__k">已调用真实模型（real_model_called）</text><text class="fact__v">{{ formatRawBool(replayModel.realModelCalled) }}</text><text class="fact__note">真实模型调用标志（real-model call flag）</text></view>
              <view class="fact"><text class="fact__k">允许 Oracle 判定（oracle_verdict_allowed）</text><text class="fact__v">{{ formatRawBool(replayModel.oracleVerdictAllowed) }}</text><text class="fact__note">该 run 是否允许 Oracle verdict（whether this run allows an Oracle verdict）</text></view>
              <view class="fact"><text class="fact__k">状态 / 状态（state / status）</text><text class="fact__v">{{ formatValue(run.state) }} / {{ formatValue(run.status) }}</text><text class="fact__note">当前运行状态（current run state）</text></view>
              <view class="fact"><text class="fact__k">适配器（adapter）</text><text class="fact__v">{{ replayModel.adapter ? (replayModel.adapter.name || replayModel.adapter.kind || '—') : '—' }}</text><text class="fact__note">kind={{ replayModel.adapter ? formatRawValue(replayModel.adapter.kind) : 'null' }} · is_mock={{ replayModel.adapter ? formatRawBool(replayModel.adapter.is_mock) : 'null' }}</text></view>
            </view>
            <view class="kv-list">
              <view class="kv-row"><text class="kv-row__k">回放结果路径 / 哈希（replay_result_path / sha256）</text><text class="kv-row__v kv-row__v--wrap">{{ formatValue(run.replay_result_path || (replayInfo && replayInfo.replay_result_path)) }} · {{ formatValue(run.replay_result_sha256 || (replayInfo && replayInfo.result_sha256)) }}</text></view>
              <view class="kv-row"><text class="kv-row__k">回放任务 ID / 尝试（replay.job_id / attempt）</text><text class="kv-row__v">{{ formatValue(replayInfo && replayInfo.job_id) }} · attempt {{ formatValue(replayInfo && replayInfo.attempt) }}</text></view>
              <view class="kv-row"><text class="kv-row__k">适配器模拟标志 / 要求设备画像（adapter.is_mock / require_device_profile）</text><text class="kv-row__v">{{ replayModel.adapter ? formatRawValue(replayModel.adapter.is_mock) : 'null' }} · {{ formatRawBool(replayModel.requireDeviceProfile) }}</text></view>
              <view v-for="row in replayBindingRows" :key="'binding-' + row.key" class="kv-row"><text class="kv-row__k">{{ row.key }}</text><text class="kv-row__v kv-row__v--wrap">{{ row.value }}</text></view>
            </view>
            <view class="flag-grid">
              <view v-for="flag in replayFlagRows" :key="'rflag-' + flag.key" class="flag"><text class="flag__k">{{ flag.key }}</text><text class="flag__v">{{ flag.value }}</text></view>
            </view>
            <text v-if="replayModel.flags !== null && replayModel.flags !== undefined" class="mini-note">标志：{{ prettyJson(replayModel.flags, 1500) }}</text>
            <text v-else class="mini-note">标志：null；上表列出同源有效标志与 health 能力标志。</text>
            <view v-if="replayModel.isNotEvaluable && replayModel.notEvaluableReasons.length" class="issue-list">
              <view class="issue"><text class="issue__code">未评估 · 实际原因</text><text class="issue__message">{{ replayModel.notEvaluableReasons.join('；') }}</text></view>
            </view>
            <text class="mini-note">判定只来自 API 五态 + Agent 回放结果 + 独立 Oracle 证据；旧 raw <text class="mono">bug_reproduced</text> 不参与展示或替代。根/子请求绑定分列如上。</text>
          </view>

          <!-- 05.5 Oracle evidence -->
          <view class="oracle-evidence">
            <view class="card__head">
              <view class="card__heading">
                <text class="card__label">Oracle 证据 · GET /api/runs/{id}/replay-result</text>
                <text class="card__title">独立 Oracle 证据</text>
              </view>
              <text class="pill" :class="'pill--' + evidencePill.tone">{{ evidencePill.label }}</text>
            </view>
            <state-panel v-if="replayResultLoading" kind="loading" title="正在读取 replay-result-1" message="GET /api/runs/{id}/replay-result …" />
            <template v-else-if="replayResultError">
              <state-panel kind="error" :title="replayResultPanelTitle" :message="replayResultPanelMessage" :detail="replayResultPanelDetail" />
              <text class="mini-note">未完成、失效或不可用的结果不会被渲染为有效 VERDICT，也不展示伪造的 violation evidence。</text>
            </template>
            <template v-else-if="evidenceView.available">
              <view class="fact-grid fact-grid--four">
                <view class="fact"><text class="fact__k">Oracle 状态（oracle_status）</text><text class="fact__v">{{ replayModel.oracle.raw }}</text><text class="fact__note">{{ replayModel.oracle.label }}</text></view>
                <view class="fact"><text class="fact__k">违规明细（violation_details）</text><text class="fact__v">{{ evidenceView.summary.violationCount }}</text><text class="fact__note">逐条展示 observed/expected/step/…（render each observed/expected/step/… item）</text></view>
                <view class="fact"><text class="fact__k">输入事件 / 动作 / 实际动作（input events / actions / actual）</text><text class="fact__v">{{ formatValue(evidenceView.raw && evidenceView.raw.input_event_count) }} / {{ formatValue(evidenceView.raw && evidenceView.raw.input_action_count) }} / {{ formatValue(evidenceView.raw && evidenceView.raw.actual_action_count) }}</text><text class="fact__note">计数按 API 返回（counts exactly as returned by API）</text></view>
                <view class="fact"><text class="fact__k">证据文件（evidence.files）</text><text class="fact__v">{{ evidenceView.summary.evidenceFileCount }}</text><text class="fact__note">哈希/文件可点击预览或打开（click hashes/files to preview or open）</text></view>
              </view>
              <view v-if="replayModel.isNotEvaluable" class="issue-list">
                <view class="issue"><text class="issue__code">未评估 · target_reproduced=null</text><text class="issue__message">{{ replayModel.notEvaluableReasons.join('；') }}</text></view>
              </view>
              <text class="mini-label">违规明细 · {{ evidenceView.violation_details.length }}{{ replayModel.isPreconditionMissing ? ' · 缺失前置证据' : '' }}</text>
              <view v-if="evidenceView.violation_details.length" class="violation-list">
                <view v-for="item in evidenceView.violation_details" :key="'violation-' + item.index" class="violation-card">
                  <view class="violation-card__head">
                    <text class="violation-card__no">#{{ item.index + 1 }}</text>
                    <text class="pill pill--outline">{{ item.code }}</text>
                    <text class="pill pill--warn">步骤（step） {{ item.step }}</text>
                    <text v-if="item.is_precondition_evidence" class="pill pill--warn">前置缺失证据（Precondition Evidence） · 非目标违规（Not Target Violation）</text>
                    <text v-else class="pill pill--danger">目标违规证据（Target Violation Evidence）</text>
                  </view>
                  <view class="violation-grid">
                    <view class="violation-field"><text class="violation-field__k">观察值（observed）</text><text class="violation-field__v">{{ formatValue(item.observed) }}</text></view>
                    <view class="violation-field"><text class="violation-field__k">预期值（expected）</text><text class="violation-field__v">{{ formatValue(item.expected) }}</text></view>
                    <view class="violation-field"><text class="violation-field__k">步骤（step）</text><text class="violation-field__v">{{ formatValue(item.step) }}</text></view>
                    <view class="violation-field"><text class="violation-field__k">事件 ID（event_id）</text><text class="violation-field__v">{{ formatValue(item.event_id) }}</text></view>
                    <view class="violation-field"><text class="violation-field__k">属性 ID（pbt_id）</text><text class="violation-field__v">{{ formatValue(item.pbt_id) }}</text></view>
                    <view class="violation-field"><text class="violation-field__k">代码（code）</text><text class="violation-field__v">{{ formatValue(item.code) }}</text></view>
                  </view>
                  <view class="violation-context"><text class="violation-context__k">上下文（context）</text><text class="violation-context__v">{{ formatValue(item.context) }}</text></view>
                  <view class="evidence-link-row">
                    <button class="evidence-link" :disabled="!item.has_evidence_path" @click="openEvidence(item.evidence_path)">{{ item.evidence_path }}</button>
                    <button v-if="item.has_evidence_path" class="btn btn--small btn--ghost" @click="previewEvidence(item.evidence_path)">预览{{ item.is_image ? '截图' : '内容' }}</button>
                    <button v-if="item.has_evidence_path" class="btn btn--small btn--ghost" @click="openEvidence(item.evidence_path)">新窗口打开</button>
                  </view>
                </view>
              </view>
              <state-panel v-else kind="empty" title="violation_details 为空" :message="'oracle_status=' + formatValue(replayModel.oracle.raw) + '；PRECONDITION_MISSING / NOT_EVALUABLE / NOT_REPRODUCED 不应伪造违规证据。'" />

              <view v-if="evidencePreview" class="evidence-preview">
                <view class="evidence-preview__head">
                  <text class="evidence-preview__k">证据预览（EVIDENCE PREVIEW） · {{ evidencePreview.path }}</text>
                  <button class="btn btn--small btn--ghost" @click="clearEvidencePreview">收起预览</button>
                </view>
                <text v-if="evidencePreview.loading" class="mini-note">加载中…</text>
                <text v-else-if="evidencePreview.error" class="issue__message">{{ evidencePreview.error.code }} · {{ evidencePreview.error.message }}</text>
                <image v-else-if="evidencePreview.kind === 'image'" class="evidence-preview__image" :src="evidencePreview.url" mode="widthFix" />
                <text v-else class="evidence-preview__text">{{ evidencePreview.text }}</text>
              </view>

              <text class="mini-label">事件分组 · extra_violations / unresolved_events / skipped_events / precondition_missing_events</text>
              <view class="replay-groups">
                <view v-for="group in evidenceView.groups" :key="'group-' + group.key" class="replay-group">
                  <view class="replay-group__head">
                    <text class="mini-label">{{ group.label }} · {{ group.title }}</text>
                    <text class="pill" :class="group.count ? 'pill--outline' : 'pill--pending'">{{ group.count }}</text>
                  </view>
                  <text v-if="group.count" class="replay-group__text">{{ group.rawText }}</text>
                  <text v-else class="mini-note">无</text>
                </view>
              </view>
              <view v-if="evidenceView.errors.length" class="issue-list">
                <view class="issue"><text class="issue__code">回放结果错误</text><text class="issue__message">{{ prettyJson(evidenceView.errors, 3000) }}</text></view>
              </view>

              <view v-if="evidenceView.screenshot" class="replay-screenshot">
                <view class="replay-screenshot__head">
                  <text class="mini-label">截图预览 · {{ evidenceView.screenshot.path }}</text>
                  <button class="btn btn--small btn--ghost" @click="previewEvidence(evidenceView.screenshot.path)">预览截图</button>
                  <button class="btn btn--small btn--ghost" @click="openEvidence(evidenceView.screenshot.path)">新窗口打开</button>
                </view>
                <button class="evidence-link" @click="openEvidence(evidenceView.screenshot.path)">{{ evidenceView.screenshot.path }}</button>
                <image class="replay-screenshot__image" :src="replayScreenshotUrl" mode="widthFix" />
                <text class="mini-note">sha256 {{ evidenceView.screenshot.sha256 }} · 通过 /api/runs/{id}/artifacts/... 读取。</text>
              </view>

              <text class="mini-label">证据文件 · {{ evidenceView.evidenceFiles.length }}</text>
              <view class="evidence-file-list">
                <view v-for="file in evidenceView.evidenceFiles" :key="'ef-' + file.path" class="evidence-file-row">
                  <view class="evidence-file-row__body">
                    <text class="evidence-file-row__path">{{ file.path }}</text>
                    <text class="evidence-file-row__meta">{{ file.kind }} · {{ formatBytes(file.bytes) }} · sha256 {{ shortHash(file.sha256) }}</text>
                  </view>
                  <button class="btn btn--small btn--ghost" @click="previewEvidence(file.path)">预览</button>
                  <button class="btn btn--small btn--ghost" @click="openEvidence(file.path)">打开</button>
                </view>
              </view>
            </template>
            <template v-else>
              <state-panel kind="empty" title="未判定 / 未产出 VERDICT" :message="'state=' + formatValue(run.state) + '；replay.status=' + replayModel.replayStatus.raw + '；is_replay_result=' + formatRawBool(replayModel.isReplayResult) + '；尚无有效 replay-result-1。'" />
            </template>
          </view>
        </view>

        <!-- 06 请求与产物 -->
        <view id="artifacts" class="section">
          <view class="section-head">
            <view class="section-head__left">
              <text class="section-head__no">06 / 产物</text>
              <text class="section-head__title">请求与产物</text>
            </view>
            <text class="section-head__meta">获取产物</text>
          </view>

          <view class="outcome-grid">
            <view class="outcome-card outcome-card--rr" data-lt27="rr-card">
              <text class="mini-label">RR · 缩减率（按事件数）</text>
              <text class="outcome-card__value" data-lt27="rr-value">{{ reductionMetrics.rrText }}</text>
              <text class="outcome-card__flow" data-lt27="rr-flow">{{ reductionMetrics.flowText }}</text>
              <text class="outcome-card__formula" data-lt27="rr-formula">{{ reductionMetrics.formulaText }}</text>
              <text class="outcome-card__note" data-lt27="rr-note">{{ reductionMetrics.noteText }}</text>
            </view>
            <view class="outcome-card outcome-card--time" data-lt27="time-card">
              <text class="mini-label">缩减时间</text>
              <view class="timing-row">
                <text class="timing-row__k">模型调用耗时</text>
                <text class="timing-row__v" data-lt27="model-time">{{ timingMetrics.modelText }}</text>
              </view>
              <text class="timing-row__note" data-lt27="model-time-note">{{ timingMetrics.modelDetail }}</text>
              <view class="timing-row">
                <text class="timing-row__k">管线总耗时</text>
                <text class="timing-row__v" data-lt27="pipeline-time">{{ timingMetrics.pipelineText }}</text>
              </view>
              <text class="timing-row__note" data-lt27="pipeline-time-note">{{ timingMetrics.pipelineDetail }}</text>
            </view>
          </view>

          <view class="sequence-panel" data-lt27="sequence-panel">
            <view class="sequence-head">
              <view class="sequence-head__copy">
                <text class="mini-label">最终结果 · 操作序列</text>
                <text class="sequence-head__title">候选保留步骤与最终判定落点</text>
                <text class="sequence-head__sub">按候选保留（keep）顺序展开：动作、目标控件/输入文本、源事件行号，以及锚点、失败边界与违规证据。</text>
              </view>
              <text class="pill" :class="oracleConclusion.tone" data-lt27="oracle-pill">{{ oracleConclusion.pillText }}</text>
            </view>

            <view class="oracle-banner" :class="oracleConclusion.bannerClass" data-lt27="oracle-banner">
              <view class="oracle-banner__lead">
                <text class="oracle-banner__k">最终 Oracle 结论</text>
                <text class="oracle-banner__v" data-lt27="oracle-status">{{ oracleConclusion.statusText }}</text>
              </view>
              <view class="oracle-banner__meta">
                <text>目标复现（target_reproduced）：{{ oracleConclusion.targetText }}</text>
                <text>判定类型（verdict.kind）：{{ oracleConclusion.kindText }}</text>
                <text v-if="oracleConclusion.violationLine" class="oracle-banner__violation" data-lt27="oracle-violation">{{ oracleConclusion.violationLine }}</text>
              </view>
            </view>

            <view v-if="sequenceRows.length" class="step-list" data-lt27="step-list">
              <view
                v-for="row in sequenceRows"
                :key="row.eventId"
                class="step-row"
                :class="{ 'step-row--violation': row.isViolation, 'step-row--anchor': row.isAnchor && !row.isViolation }"
                :data-event-id="row.eventId"
                :data-step-seq="row.seq"
                :data-step-role="row.dataRole"
              >
                <view class="step-row__rail">
                  <text class="step-row__no">{{ row.seq }}</text>
                  <view class="step-row__line"></view>
                </view>
                <view class="step-row__body">
                  <view class="step-row__head">
                    <text class="step-row__action">{{ row.actionLabel }}</text>
                    <text v-if="row.isViolation" class="pill pill--danger">违规证据</text>
                    <text v-for="badge in row.badges" :key="badge.text" class="pill" :class="badge.tone">{{ badge.text }}</text>
                  </view>
                  <text v-if="row.targetText" class="step-row__target">{{ row.targetText }}</text>
                  <text v-if="row.inputText" class="step-row__input">输入文本 “{{ row.inputText }}”</text>
                  <text v-if="row.boundaryLabel" class="step-row__boundary">{{ row.boundaryLabel }}</text>
                  <view class="step-row__meta">
                    <text>源事件行 {{ row.lineText }}</text>
                    <text class="mono step-row__id">{{ row.eventId }}</text>
                  </view>
                  <view v-if="row.isViolation" class="step-row__evidence">
                    <text class="step-row__evidence-k">Oracle 违规证据 · {{ row.violation.code }}</text>
                    <text class="step-row__evidence-v">期望（expected）：“{{ row.violation.expected }}” → 观测（observed）：“{{ row.violation.observed }}”</text>
                    <text class="step-row__evidence-v">证据文件：{{ row.violation.evidence_path }}</text>
                  </view>
                </view>
              </view>
            </view>
            <state-panel v-else kind="empty" title="没有可展开的操作序列" :message="sequenceMeta.emptyMessage" />

            <text class="mini-note" data-lt27="sequence-source">序列数据来源：{{ sequenceMeta.sourceText }}</text>
          </view>

          <view class="request-panel">
            <text class="mini-label">请求 · 输入</text>
            <view class="kv-list">
              <view class="kv-row"><text class="kv-row__k">备注（note）</text><text class="kv-row__v">{{ formatValue(run.request && run.request.note) }}</text></view>
              <view class="kv-row"><text class="kv-row__k">锚点（anchors）</text><text class="kv-row__v">{{ listText(run.request && run.request.anchors) }}</text></view>
              <view class="kv-row"><text class="kv-row__k">来源（source）</text><text class="kv-row__v">{{ formatValue(run.source) }}</text></view>
              <view class="kv-row"><text class="kv-row__k">包 ID（package_id）</text><text class="kv-row__v kv-row__v--wrap">{{ formatValue(run.package_id) }}</text></view>
              <view class="kv-row"><text class="kv-row__k">包哈希（package_sha256）</text><text class="kv-row__v kv-row__v--wrap">{{ formatValue(run.package_sha256) }}</text></view>
              <view class="kv-row"><text class="kv-row__k">设备画像哈希（device_profile_hash）</text><text class="kv-row__v kv-row__v--wrap">{{ formatValue(run.device_profile_hash) }}</text></view>
              <view class="kv-row"><text class="kv-row__k">源包（source_package）</text><text class="kv-row__v kv-row__v--wrap">{{ formatValue(serverResolved && serverResolved.source_package) }}</text></view>
              <view class="kv-row"><text class="kv-row__k">规范化轨迹（normalized_trace）</text><text class="kv-row__v kv-row__v--wrap">{{ formatValue(serverResolved && serverResolved.normalized_trace) }}</text></view>
              <view class="kv-row"><text class="kv-row__k">规范文件（canonical）</text><text class="kv-row__v kv-row__v--wrap">{{ formatValue(serverResolved && serverResolved.canonical) }}</text></view>
              <view class="kv-row"><text class="kv-row__k">适配器（adapter）</text><text class="kv-row__v">{{ formatValue(serverResolved && serverResolved.adapter) }}</text></view>
            </view>
          </view>

          <view class="raw-artifacts" data-lt27="raw-artifacts">
            <button
              class="raw-artifacts__toggle"
              type="button"
              :aria-expanded="rawArtifactsExpanded ? 'true' : 'false'"
              data-lt27="raw-toggle"
              @click="toggleRawArtifacts"
            >
              <view class="raw-artifacts__toggle-copy">
                <text class="raw-artifacts__title">原始产物文件（Raw Artifacts）</text>
                <text class="raw-artifacts__sub">{{ rawArtifactsExpanded ? '点击收起' : '默认折叠 · 点击展开' }} · 共 {{ artifacts.length }} 个文件</text>
              </view>
              <text class="raw-artifacts__chevron">{{ rawArtifactsExpanded ? '收起 ▲' : '展开 ▼' }}</text>
            </button>
            <view v-if="rawArtifactsExpanded" class="raw-artifacts__body" data-lt27="raw-body">
              <view v-if="artifacts.length" class="artifact-list">
                <view v-for="artifact in artifacts" :key="artifact.path" class="artifact-row">
                  <view class="artifact-row__body">
                    <text class="artifact-row__name">{{ artifact.path }}</text>
                    <text class="artifact-row__meta">{{ formatBytes(artifact.bytes) }} · sha256 {{ shortHash(artifact.sha256) }} · {{ formatValue(artifact.media_type) }}</text>
                  </view>
                  <view class="artifact-row__actions">
                    <button class="btn btn--small btn--ghost" @click="openArtifact(artifact)">打开</button>
                    <button class="btn btn--small btn--ghost" @click="downloadArtifact(artifact)">下载</button>
                  </view>
                </view>
              </view>
              <state-panel v-else kind="empty" title="没有 artifact" message="API 没有返回 artifacts 列表。" />
            </view>
          </view>
        </view>

        <view class="detail-actions">
          <button class="btn btn--ghost" @click="goRuns">← 返回运行列表</button>
          <button class="btn btn--dark" @click="loadRun">刷新运行详情</button>
        </view>
      </template>

      <view class="footnote">
        <text>LLM-TR / 轨迹验证台</text>
        <text>本地 API· 离线 + 设备回放· 五态判定 / ORACLE 证据</text>
      </view>
    </view>
  </view>
</template>

<script setup>
import { computed, nextTick, ref } from 'vue'
import { onHide, onLoad, onShow, onUnload } from '@dcloudio/uni-app'
import ConsoleHeader from '@/components/ConsoleHeader.vue'
import StatePanel from '@/components/StatePanel.vue'
import {
  apiUrl,
  fetchArtifact,
  getHealth,
  getReplayResult,
  getRun,
  getRunResult,
  openUrl,
  startRunReplay,
  toErrorView,
} from '@/api/client'
import { healthReducerView, runReducerView } from '@/utils/reducer'
import {
  formatBytes,
  formatCoverageTriple,
  formatDateTime,
  formatValue,
  listText,
  prettyJson,
  shortHash,
} from '@/utils/format'
import {
  buildEvidenceView,
  buildReplayModel,
  classifyReplayResultError,
  createReplayPoller,
  isImagePath,
  replayActionModel,
  replayArtifactUrl,
  summarizeEvidencePill,
} from '@/utils/replay'

const sections = [
  { id: 'overview', no: '01', label: '概览' },
  { id: 'graph', no: '02', label: '图与覆盖' },
  { id: 'candidate', no: '03', label: '候选' },
  { id: 'validation', no: '04', label: '校验' },
  { id: 'replay', no: '05', label: '回放/判定' },
  { id: 'artifacts', no: '06', label: '产物' },
]

const runId = ref('')
const loading = ref(false)
const error = ref(null)
const run = ref(null)
const result = ref(null)
const graphArtifact = ref(null)
const validationArtifact = ref(null)
const candidateArtifact = ref(null)
const rawResponseArtifact = ref(null)
// LT-27: outcome-first artifacts section (model call, replay ledger, candidate script, graph report).
const reducerModelCall = ref(null)
const replayEventsText = ref('')
const replayCandidateText = ref('')
const graphBuildReport = ref(null)
const rawArtifactsExpanded = ref(false)
const partialErrors = ref([])
const activeSection = ref('overview')

// LT-26 scroll-spy: active tab follows the reading line below the sticky section nav.
const SECTION_SPY_OFFSET = 18
const SECTION_SPY_TOLERANCE = 1
const SECTION_SPY_BOTTOM_EPSILON = 4
let sectionSpyAttached = false
let sectionSpyRaf = 0
const initialSectionRequest = ref('')

// LT-WO-14: replay action / polling / five-state / Oracle evidence state.
const health = ref(null)
const healthError = ref(null)
const runReducer = computed(() => runReducerView(run.value))
const healthReducer = computed(() => healthReducerView(health.value))
const replayResult = ref(null)
const replayResultError = ref(null)
const replayResultLoading = ref(false)
const replayError = ref(null)
const replayActionNotice = ref(null)
const replayActionBusy = ref(false)
const replayPolling = ref(false)
const replayPollAttempts = ref(0)
const replayPollLog = ref([])
const replayRefreshing = ref(false)
const evidencePreview = ref(null)
let replayPoller = null

const graphInfo = computed(() => (
  (run.value && run.value.graph) || (result.value && result.value.graph) || null
))
const summary = computed(() => (
  graphInfo.value && graphInfo.value.summary ? graphInfo.value.summary : null
))
const rawAblationRun = computed(() => {
  const r = run.value || {}
  return Boolean(
    r.graph_generated === false
    || (r.reduction && (r.reduction.graph_generated === false || r.reduction.ablation === 'raw_trace_no_graph'))
    || (graphInfo.value && graphInfo.value.generated === false)
  )
})
const coverageAll = computed(() => (
  summary.value && summary.value.coverage ? summary.value.coverage.all_events : null
))
const coverageActions = computed(() => (
  summary.value && summary.value.coverage ? summary.value.coverage.action_events : null
))
const coverageTypes = computed(() => {
  const byType = summary.value && summary.value.by_event_type
  if (!byType || typeof byType !== 'object') return []
  return Object.keys(byType).map((type) => ({ type, ...(byType[type] || {}) }))
})
const nodeList = computed(() => (
  graphArtifact.value && Array.isArray(graphArtifact.value.nodes)
    ? graphArtifact.value.nodes
    : []
))
const replayInfo = computed(() => (
  (run.value && run.value.replay) || (result.value && result.value.replay) || null
))
const stateHistory = computed(() => (
  run.value && Array.isArray(run.value.state_history) ? run.value.state_history : []
))
const reachedStates = computed(() => new Set(stateHistory.value.map((item) => item.state)))
const reservedStates = computed(() => (
  run.value && Array.isArray(run.value.reserved_states) ? run.value.reserved_states : []
))
const artifacts = computed(() => (
  run.value && Array.isArray(run.value.artifacts) ? run.value.artifacts : []
))
const serverResolved = computed(() => (
  run.value && run.value.request ? run.value.request.server_resolved || null : null
))
const canRetry = computed(() => Boolean(runId.value))

// ---------------------------------------------------------------------------
// LT-WO-14 replay / five-state verdict / independent Oracle evidence.
// ---------------------------------------------------------------------------
const replayModel = computed(() => buildReplayModel({
  run: run.value,
  result: result.value,
  replayResult: replayResult.value,
  replayResultError: replayResultError.value,
  health: health.value,
}))

const evidenceView = computed(() => buildEvidenceView({
  replayResult: replayResult.value,
  replayResultError: replayResultError.value,
  run: run.value,
  result: result.value,
  artifacts: artifacts.value,
}))

const evidencePill = computed(() => summarizeEvidencePill(evidenceView.value, replayModel.value))

const replayAction = computed(() => replayActionModel(run.value, {
  polling: replayPolling.value,
  busy: replayActionBusy.value,
}))

const replayScreenshotUrl = computed(() => (
  evidenceView.value && evidenceView.value.screenshot
    ? apiUrl(evidenceView.value.screenshot.artifactUrl)
    : ''
))

const healthPillLabel = computed(() => {
  if (healthError.value) return '健康检查错误'
  if (!health.value) return '加载中'
  return health.value.replay_adapter_configured ? '适配器已配置' : '适配器未配置'
})

const healthPillTone = computed(() => {
  if (healthError.value) return 'pill--danger'
  if (!health.value) return 'pill--pending'
  return health.value.replay_adapter_configured ? 'pill--ok' : 'pill--warn'
})

const healthErrorDetail = computed(() => {
  if (!healthError.value) return ''
  const e = healthError.value
  const lines = [`code: ${e.code}`]
  if (e.status !== null && e.status !== undefined) lines.push(`http_status: ${e.status}`)
  if (e.message) lines.push(e.message)
  return lines.join('\n')
})

const replayActionPillLabel = computed(() => {
  const state = run.value && run.value.state ? run.value.state : '—'
  if (replayPolling.value) return `${state} · 轮询中`
  if (state === 'VALIDATED') return 'VALIDATED · 可触发'
  if (state === 'VERDICT') return 'VERDICT · 不可再次触发'
  return `${state} · 不可触发`
})

const replayActionPillTone = computed(() => {
  if (replayPolling.value) return 'pill--warn'
  if (run.value && run.value.state === 'VALIDATED') return 'pill--ok'
  if (run.value && run.value.state === 'VERDICT') return 'pill--outline'
  return 'pill--pending'
})

const replayPollLastState = computed(() => {
  if (!run.value) return '—'
  return `${formatValue(run.value.state)} / ${replayModel.value.replayStatus.raw}`
})

const replayStageCards = computed(() => {
  const currentState = run.value && run.value.state ? run.value.state : null
  const currentStatus = replayModel.value.replayStatus.raw
  const cards = [
    { state: 'QUEUED', label: '队列', activeWhen: currentState === 'QUEUED' || currentStatus === 'QUEUED' },
    { state: 'REPLAYING', label: '回放', activeWhen: currentState === 'REPLAYING' || currentStatus === 'REPLAYING' },
    { state: 'VERDICT', label: '判定', activeWhen: currentState === 'VERDICT' },
  ]
  return cards.map((card) => {
    const reached = reachedStates.value.has(card.state) || currentState === card.state
    let statusLabel = '未进入'
    let tone = 'pill--pending'
    if (reached) {
      statusLabel = currentState === card.state ? '当前' : '已进入'
      tone = 'pill--ok'
    } else if (card.activeWhen) {
      statusLabel = '进行中'
      tone = 'pill--warn'
    }
    if (card.state === 'VERDICT' && currentState === 'VERDICT') statusLabel = '当前 · 终态'
    return { state: card.state, label: card.label, reached, active: Boolean(card.activeWhen), statusLabel, tone }
  })
})

const replayBindingRows = computed(() => {
  const b = replayModel.value.binding || {}
  if (!b.available) {
    return [{ key: 'request_binding', value: '未提供' }]
  }
  return [
    { key: 'root_request_sha256', value: formatRawValue(b.root_request_sha256) },
    { key: 'root_request_path', value: formatRawValue(b.root_request_path) },
    { key: 'root_request_matches_record', value: formatRawBool(b.root_request_matches_record) },
    { key: 'root_request_replay_recorded_sha256', value: formatRawValue(b.root_request_replay_recorded_sha256) },
    { key: 'child_request_path', value: formatRawValue(b.child_request_path) },
    { key: 'child_request_sha256', value: formatRawValue(b.child_request_sha256) },
    { key: 'evidence_request_path', value: formatRawValue(b.evidence_request_path) },
    { key: 'bindings_separate', value: formatRawBool(b.bindings_separate) },
    { key: 'binding_schema', value: formatRawValue(b.schema) },
  ]
})

const replayFlagRows = computed(() => {
  const f = replayModel.value.effectiveFlags || {}
  return [
    { key: 'mock (candidate)', value: formatRawValue(f.mock) },
    { key: 'device_started', value: formatRawValue(f.device_started) },
    { key: 'real_model_called', value: formatRawValue(f.real_model_called) },
    { key: 'replay_started', value: formatRawValue(f.replay_started) },
    { key: 'offline_only', value: formatRawValue(f.offline_only) },
    { key: 'reserved_states_entered', value: formatRawValue(f.reserved_states_entered) },
    { key: 'oracle_verdict_allowed', value: formatRawValue(f.oracle_verdict_allowed) },
    { key: 'require_device_profile', value: formatRawValue(f.require_device_profile) },
    { key: 'health.replay_adapter_configured', value: formatRawValue(f.replay_adapter_configured) },
    { key: 'health.replay_real_device_enabled', value: formatRawValue(f.replay_real_device_enabled) },
    { key: 'health.oracle_verdict_capability', value: formatRawValue(f.oracle_verdict_capability) },
  ]
})

const replayResultPanelTitle = computed(() => {
  if (!replayResultError.value) return ''
  const classified = classifyReplayResultError(replayResultError.value)
  if (classified.code === 'REPLAY_NOT_COMPLETED' && run.value && run.value.state === 'VALIDATED') {
    return '未判定 / 未产出 VERDICT · 回放尚未执行'
  }
  return `未判定 / 未产出 VERDICT · ${classified.title}`
})

const replayResultPanelMessage = computed(() => {
  if (!replayResultError.value) return ''
  const e = replayResultError.value
  const classified = classifyReplayResultError(e)
  const parts = []
  parts.push(`${classified.code}${classified.status !== null && classified.status !== undefined ? ' · HTTP ' + classified.status : ''}`)
  parts.push(classified.message)
  if (run.value && run.value.state === 'VALIDATED' && classified.code === 'REPLAY_NOT_COMPLETED') {
    parts.push('离线未回放运行：replay.status=NOT_STARTED，is_replay_result=false；不伪造 Oracle 证据')
  }
  return parts.join(' — ')
})

const replayResultPanelDetail = computed(() => {
  if (!replayResultError.value) return ''
  const classified = classifyReplayResultError(replayResultError.value)
  const lines = [classified.hint]
  if (classified.details) lines.push(prettyJson(classified.details, 2500))
  if (run.value && run.value.errors && run.value.errors.length) {
    lines.push('run.errors: ' + prettyJson(run.value.errors, 1500))
  }
  return lines.join('\n')
})

const candidateView = computed(() => {
  const full = (result.value && result.value.candidate_keep)
    || candidateArtifact.value
    || null
  const brief = run.value && run.value.candidate ? run.value.candidate : null
  if (full) {
    const keep = Array.isArray(full.keep) ? full.keep : []
    const adapter = full.adapter || {}
    return {
      available: true,
      mock: Boolean(full.mock_run === true || adapter.mock === true),
      adapterName: adapter.name || adapter.provider || '—',
      adapterModel: adapter.model || '—',
      keep,
      keepCount: keep.length,
      rationale: full.rationale || '',
      note: full.note || '',
    }
  }
  if (brief) {
    const adapter = brief.adapter || {}
    const keep = Array.isArray(brief.keep_event_ids) ? brief.keep_event_ids : []
    return {
      available: true,
      mock: Boolean(brief.mock === true || adapter.mock === true),
      adapterName: adapter.name || adapter.provider || '—',
      adapterModel: adapter.model || '—',
      keep,
      keepCount: Number.isFinite(Number(brief.keep_count)) ? Number(brief.keep_count) : keep.length,
      rationale: brief.rationale || '',
      note: brief.note || '',
    }
  }
  return {
    available: false,
    mock: true,
    adapterName: '—',
    adapterModel: '—',
    keep: [],
    keepCount: 0,
    rationale: '',
    note: '',
  }
})

const candidateSourceNote = computed(() => {
  if (!candidateView.value.available) return ''
  if (candidateView.value.mock) {
    return '该候选来自历史离线 mock 运行（平台已移除 mock 方法，不计入实验对比）；回放/Oracle 判定由 05 区按落盘 replay-result 独立展示，不以候选 mock 标记替代。'
  }
  if (runReducer.value && runReducer.value.method === 'real-model-raw') {
    return '消融：无图直喂（raw_trace_no_graph）——未生成 graph.json，真实模型直接读取原始 steps.log/XML/包元数据/锚点；调用记录见 reducer_model_call.json，图区域显示未生成。'
  }
  if (runReducer.value && runReducer.value.method === 'k2r') {
    return '该候选来自现有 Kea2Reducer（K2R）脚本（设备重放裁决），不调用 LLM；来源/脚本哈希/stats 见 reducer_k2r_run.json；回放/Oracle 判定由 05 区独立展示。'
  }
  const label = (runReducer.value && runReducer.value.label)
    ? runReducer.value.label
    : `real-model · ${candidateView.value.adapterModel}`
  return `该候选由真实模型 reducer 产出；真实调用失败时不静默回退 mock，调用记录见 reducer_model_call.json；回放/Oracle 判定由 05 区独立展示。`
})

function normalizeAnchors(value) {
  if (Array.isArray(value)) return value
  if (value && Array.isArray(value.required)) return value.required
  return []
}

function validationCheckStats(checks) {
  let statuses = []
  if (Array.isArray(checks)) {
    statuses = checks.map((check) => check && check.status)
  } else if (checks && typeof checks === 'object') {
    statuses = Object.values(checks)
  }
  const total = statuses.length
  const passed = statuses.filter((status) => status === 'PASS').length
  return { passed, total, allPassed: total > 0 && passed === total }
}

const validationView = computed(() => {
  const full = (result.value && result.value.validation)
    || validationArtifact.value
    || null
  const brief = run.value && run.value.validation ? run.value.validation : null
  if (full) {
    const checks = Array.isArray(full.checks) ? full.checks : []
    return {
      available: true,
      valid: full.valid === true ? true : full.valid === false ? false : null,
      status: full.status || '—',
      checks,
      stats: validationCheckStats(checks),
      errorCodes: Array.isArray(full.error_codes) ? full.error_codes : [],
      errors: Array.isArray(full.errors) ? full.errors : [],
      keepCount: full.keep && Number.isFinite(Number(full.keep.count))
        ? Number(full.keep.count)
        : (Number.isFinite(Number(full.keep_count)) ? Number(full.keep_count) : null),
      eventsTotal: Number.isFinite(Number(full.events_total)) ? Number(full.events_total) : null,
      anchors: normalizeAnchors(full.anchors),
      scope: full.scope || '',
    }
  }
  if (brief) {
    return {
      available: true,
      valid: brief.valid === true ? true : brief.valid === false ? false : null,
      status: brief.status || '—',
      checks: [],
      stats: validationCheckStats(brief.checks),
      errorCodes: Array.isArray(brief.error_codes) ? brief.error_codes : [],
      errors: [],
      keepCount: Number.isFinite(Number(brief.keep_count)) ? Number(brief.keep_count) : null,
      eventsTotal: Number.isFinite(Number(brief.events_total)) ? Number(brief.events_total) : null,
      anchors: normalizeAnchors(brief.anchors),
      scope: '',
    }
  }
  return {
    available: false,
    valid: null,
    status: '—',
    checks: [],
    stats: { passed: 0, total: 0, allPassed: false },
    errorCodes: [],
    errors: [],
    keepCount: null,
    eventsTotal: null,
    anchors: [],
    scope: '',
  }
})

// ---------------------------------------------------------------------------
// LT-27: outcome-first artifacts section.
// RR uses the event-count definition: 1 - kept events / original events.
// Timing comes from reducer_model_call.json (model latency) and run timestamps
// (pipeline wall clock). Missing data is shown as "未记录", never fabricated.
// ---------------------------------------------------------------------------
function finiteNumber(value) {
  if (value === null || value === undefined || value === '') return null
  const numeric = Number(value)
  return Number.isFinite(numeric) ? numeric : null
}

function safeJsonParse(text) {
  if (typeof text !== 'string') return null
  try {
    return JSON.parse(text)
  } catch (caught) {
    return null
  }
}

function parseJsonLines(text) {
  if (Array.isArray(text)) return text.filter((item) => item && typeof item === 'object')
  if (typeof text !== 'string') return []
  const rows = []
  for (const rawLine of text.split(/\r?\n/)) {
    const line = rawLine.trim()
    if (!line) continue
    const parsed = safeJsonParse(line)
    if (parsed && typeof parsed === 'object') rows.push(parsed)
  }
  return rows
}

function compactJson(value) {
  if (value === null || value === undefined) return ''
  if (typeof value === 'string') return value
  try {
    return JSON.stringify(value)
  } catch (caught) {
    return String(value)
  }
}

function formatMilliseconds(ms) {
  const value = finiteNumber(ms)
  if (value === null) return '未记录'
  if (value >= 1000) return `${(value / 1000).toFixed(3)} 秒（${Math.round(value)} ms）`
  return `${Math.round(value)} ms`
}

function formatSecondsValue(seconds) {
  const value = finiteNumber(seconds)
  if (value === null) return '未记录'
  if (value >= 60) {
    const mins = Math.floor(value / 60)
    const rest = value - mins * 60
    return `${mins} 分 ${rest.toFixed(1)} 秒（${value.toFixed(1)} 秒）`
  }
  return `${value.toFixed(2)} 秒`
}

function lineFromEventId(eventId) {
  const match = String(eventId || '').match(/line-(\d+)$/)
  return match ? Number(match[1]) : null
}

const reductionMetrics = computed(() => {
  const validation = validationView.value
  const totalCandidates = [
    finiteNumber(validation.eventsTotal),
    finiteNumber(summary.value && summary.value.event_count),
    graphArtifact.value && Array.isArray(graphArtifact.value.event_state)
      ? graphArtifact.value.event_state.length
      : null,
  ]
  const total = totalCandidates.find((value) => value !== null && value > 0) || null
  const candidate = candidateView.value
  const keep = candidate.available
    ? (finiteNumber(candidate.keepCount) !== null ? finiteNumber(candidate.keepCount) : candidate.keep.length)
    : null
  const baseNote = '口径：按事件数（events）；RR = 1 - 保留事件数 / 原始事件数。平台当前没有其他缩减率字段，本卡片由原始事件数与保留事件数实时计算，不硬编码。'
  if (total === null || keep === null) {
    return {
      available: false,
      rrText: '未记录',
      flowText: '原始事件数 / 保留事件数未记录',
      formulaText: '口径：按事件数 · RR = 1 - 保留事件数 / 原始事件数',
      noteText: `${baseNote} 该 run 缺少原始事件数或保留事件数，因此显示“未记录”，不估算、不伪造。`,
    }
  }
  const ratio = 1 - (keep / total)
  const pct = `${(ratio * 100).toFixed(1)}%`
  const dropped = total - keep
  return {
    available: true,
    rrText: pct,
    flowText: `原始 ${total} 事件 → 保留 ${keep} 事件（丢弃 ${dropped}）`,
    formulaText: `口径：按事件数 · RR = 1 - 保留事件数 / 原始事件数 = 1 - ${keep} / ${total} = ${(ratio * 100).toFixed(2)}%`,
    noteText: baseNote,
  }
})

const timingMetrics = computed(() => {
  const reduction = (run.value && run.value.reduction) || {}
  const candidate = candidateView.value
  const briefAdapter = (run.value && run.value.candidate && run.value.candidate.adapter) || {}
  const isMock = Boolean(
    reduction.mock === true
    || candidate.mock === true
    || (run.value && run.value.mock === true)
    || briefAdapter.mock === true,
  )
  let modelText = '未记录'
  let modelDetail = '未记录（缺少 reducer_model_call.json 或 latency_ms，不估算）'

  if (isMock) {
    modelText = '历史离线 mock（非实验方法）'
    modelDetail = '无模型调用（历史 mock 未调用真实模型，不伪造耗时）'
  } else {
    const call = reducerModelCall.value && typeof reducerModelCall.value === 'object'
      ? reducerModelCall.value
      : null
    let ms = finiteNumber(call && call.latency_ms)
    let source = 'reducer_model_call.json · latency_ms'
    if (ms === null) {
      const fullCandidate = (result.value && result.value.candidate_keep) || candidateArtifact.value || null
      const modelCall = fullCandidate && fullCandidate.model_call ? fullCandidate.model_call : null
      ms = finiteNumber(modelCall && modelCall.latency_ms)
      if (ms === null) ms = finiteNumber(fullCandidate && fullCandidate.latency_ms)
      if (ms !== null) source = 'candidate_keep.json · model_call.latency_ms（未读取到 reducer_model_call.json）'
    }
    if (ms === null && call && call.started_at && call.finished_at) {
      const started = Date.parse(call.started_at)
      const finished = Date.parse(call.finished_at)
      if (Number.isFinite(started) && Number.isFinite(finished) && finished >= started) {
        ms = finished - started
        source = 'reducer_model_call.json · finished_at - started_at'
      }
    }
    if (ms !== null) {
      modelText = formatMilliseconds(ms)
      const modelName = (call && call.model) || candidate.adapterModel || '—'
      const callId = (call && call.call_id) || '未记录'
      modelDetail = `来源：${source} · 模型 ${modelName} · call_id ${callId}`
    }
  }

  let pipelineText = '未记录'
  let pipelineDetail = '未记录（缺少 run.created_at / run.updated_at，不估算）'
  const createdAt = run.value && run.value.created_at ? Date.parse(run.value.created_at) : NaN
  const updatedAt = run.value && run.value.updated_at ? Date.parse(run.value.updated_at) : NaN
  if (Number.isFinite(createdAt) && Number.isFinite(updatedAt) && updatedAt >= createdAt) {
    const seconds = (updatedAt - createdAt) / 1000
    pipelineText = formatSecondsValue(seconds)
    pipelineDetail = `run.created_at → run.updated_at（全流程墙钟时间；未回放 run 仅含缩减与校验）· ${run.value.created_at} → ${run.value.updated_at}`
  }

  return { isMock, modelText, modelDetail, pipelineText, pipelineDetail }
})

const violationDetails = computed(() => (
  replayResult.value && Array.isArray(replayResult.value.violation_details)
    ? replayResult.value.violation_details
    : []
))

const oracleConclusion = computed(() => {
  const replay = replayResult.value || null
  const verdict = (run.value && run.value.verdict) || {}
  const oracleStatus = (replay && replay.oracle_status)
    || verdict.oracle_status
    || (replayModel.value && replayModel.value.oracle && replayModel.value.oracle.raw)
    || null
  const targetReproduced = replay && replay.target_reproduced !== undefined
    ? replay.target_reproduced
    : (verdict.target_reproduced !== undefined ? verdict.target_reproduced : null)
  const verdictKind = verdict.kind
    || (replayModel.value && replayModel.value.verdictKind && replayModel.value.verdictKind.raw)
    || null
  const violation = violationDetails.value.length ? violationDetails.value[0] : null
  const hasVerdict = Boolean(oracleStatus || verdictKind)
  if (!hasVerdict) {
    return {
      available: false,
      tone: 'pill--pending',
      bannerClass: 'oracle-banner--pending',
      pillText: '未判定',
      statusText: '未判定 / 未产出 VERDICT',
      targetText: formatRawValue(targetReproduced),
      kindText: formatValue(verdictKind),
      violationLine: '',
    }
  }
  const status = String(oracleStatus || '未记录')
  const isViolation = status.toUpperCase().indexOf('VIOLATION') >= 0
  const isPositive = !isViolation && /(REPRODUCED|PASS|OK|SUCCESS)/i.test(status)
  const tone = isViolation ? 'pill--danger' : (isPositive ? 'pill--ok' : 'pill--warn')
  const bannerClass = isViolation
    ? 'oracle-banner--violation'
    : (isPositive ? 'oracle-banner--ok' : 'oracle-banner--pending')
  let violationLine = ''
  if (violation) {
    const stepLabel = violation.step !== undefined && violation.step !== null
      ? `L${violation.step}`
      : (violation.event_id || '未记录')
    violationLine = `关键违规步：${stepLabel} · ${formatValue(violation.code)} · 期望 “${formatValue(violation.expected)}” → 观测 “${formatValue(violation.observed)}” · 证据 ${formatValue(violation.evidence_path)}`
  }
  return {
    available: true,
    tone,
    bannerClass,
    pillText: status,
    statusText: status,
    targetText: targetReproduced === true ? 'true（已复现）' : (targetReproduced === false ? 'false（未复现）' : formatRawValue(targetReproduced)),
    kindText: formatValue(verdictKind),
    violationLine,
  }
})

const replayLedgerEvents = computed(() => {
  const map = {}
  for (const row of parseJsonLines(replayEventsText.value)) {
    if (row && row.event_id) map[row.event_id] = row
  }
  return map
})

const replayCandidateRows = computed(() => parseJsonLines(replayCandidateText.value))

function describeSelector(selector) {
  if (!selector || typeof selector !== 'object') return ''
  const parts = []
  if (selector.resourceId) parts.push(`resourceId=${selector.resourceId}`)
  if (selector.resource_id) parts.push(`resource_id=${selector.resource_id}`)
  if (selector.contentDescription) parts.push(`contentDescription=${selector.contentDescription}`)
  if (selector.content_desc) parts.push(`content_desc=${selector.content_desc}`)
  if (selector.text) parts.push(`text=${selector.text}`)
  if (!parts.length) return compactJson(selector)
  return parts.join(' · ')
}

function describeCandidateRow(row) {
  if (!row || typeof row !== 'object') {
    return { method: '', target: '', input: '', boundaryInfo: '' }
  }
  const info = safeJsonParse(row.Info)
  if (info && info.jsonrpc && info.method) {
    const method = String(info.method)
    const params = Array.isArray(info.params) ? info.params : []
    if (method === 'setText' || method === 'setTextSelection') {
      const selectorText = params[0] && typeof params[0] === 'object'
        ? `目标控件 ${describeSelector(params[0])}`
        : '目标控件（输入框未记录）'
      return {
        method,
        target: selectorText,
        input: params.length > 1 && params[1] !== null && params[1] !== undefined ? String(params[1]) : '',
        boundaryInfo: '',
      }
    }
    if (['click', 'longClick', 'swipe', 'drag', 'pressKey', 'back'].indexOf(method) >= 0) {
      const first = params[0]
      if (first && typeof first === 'object') {
        return { method, target: `目标控件 ${describeSelector(first)}`, input: '', boundaryInfo: '' }
      }
      const nums = params.filter((value) => typeof value === 'number')
      if (nums.length >= 2) {
        const extra = nums.length > 2 ? ` · 时长 ${nums[2]} ms` : ''
        return { method, target: `点击坐标 (${nums[0]}, ${nums[1]})${extra}`, input: '', boundaryInfo: '' }
      }
      return { method, target: params.length ? `参数 ${compactJson(params)}` : '无参数', input: '', boundaryInfo: '' }
    }
    return { method, target: params.length ? `参数 ${compactJson(params)}` : '无参数', input: '', boundaryInfo: '' }
  }
  if (info && (info.propName || info.state)) {
    const state = info.state || ''
    const label = state === 'start' ? '轮次起点' : (state === 'fail' ? '失败边界' : (state === 'pass' ? '通过边界' : '边界标记'))
    const propName = info.propName ? ` · ${info.propName}` : ''
    return { method: '', target: '', input: '', boundaryInfo: `${label}（ScriptInfo · state=${state || '—'}${propName}）` }
  }
  return { method: '', target: '', input: '', boundaryInfo: '' }
}

function buildGraphMetaMap(report) {
  const map = {}
  if (!report || typeof report !== 'object') return map
  const merge = (item) => {
    if (!item || !item.event_id) return
    const eventId = item.event_id
    const prev = map[eventId] || {}
    map[eventId] = {
      event_id: eventId,
      action: item.action !== undefined && item.action !== null ? item.action : prev.action,
      boundary: item.boundary || prev.boundary || '',
      pbt_id: item.pbt_id || prev.pbt_id || null,
      source_line_1based: item.source_line_1based !== undefined && item.source_line_1based !== null
        ? item.source_line_1based
        : prev.source_line_1based,
      event_type: item.event_type || prev.event_type || '',
    }
  }
  for (const key of ['pbt_marker_events', 'action_edge_decisions', 'boundary_only_details', 'missing_details']) {
    if (Array.isArray(report[key])) report[key].forEach(merge)
  }
  return map
}

const sequenceMeta = computed(() => {
  const hasLedger = Object.keys(replayLedgerEvents.value).length > 0 && replayCandidateRows.value.length > 0
  if (hasLedger) {
    return {
      hasLedger: true,
      sourceText: 'replay/events.jsonl（保留事件、锚点、执行/跳过状态）+ replay/candidate.jsonl（动作参数与输入文本）',
      emptyMessage: '候选保留事件为空；未生成操作序列。',
    }
  }
  if (graphBuildReport.value && typeof graphBuildReport.value === 'object') {
    return {
      hasLedger: false,
      sourceText: 'graph_build_report.json（候选事件类型与源行号；该 run 尚未回放，目标控件/输入文本未记录，不编造）',
      emptyMessage: '候选保留事件为空；未生成操作序列。',
    }
  }
  return {
    hasLedger: false,
    sourceText: 'candidate_keep.json（仅事件 ID 与行号；尚未回放，动作参数未记录）',
    emptyMessage: '未加载 candidate_keep 或候选为空，无法展开操作序列。',
  }
})

const sequenceRows = computed(() => {
  const keep = Array.isArray(candidateView.value.keep) ? candidateView.value.keep : []
  if (!keep.length) return []
  const anchors = Array.isArray(validationView.value.anchors) ? validationView.value.anchors : []
  const anchorMap = {}
  for (const anchor of anchors) {
    if (anchor && anchor.event_id) anchorMap[anchor.event_id] = anchor
  }
  const eventsMap = replayLedgerEvents.value
  const candidateRows = replayCandidateRows.value
  const graphMap = buildGraphMetaMap(graphBuildReport.value)
  const violationsMap = {}
  for (const violation of violationDetails.value) {
    if (violation && violation.event_id) violationsMap[violation.event_id] = violation
  }
  const boundaryLabels = { pbt_start: '轮次起点', pbt_fail: '失败边界', pbt_pass: '通过边界' }
  const anchorRoleLabels = {
    round_start: '锚点 · 轮次起点',
    key_input: '锚点 · 关键输入',
    fail_boundary: '锚点 · 失败边界',
  }
  return keep.map((eventId, index) => {
    const ledger = eventsMap[eventId] || null
    const graphMeta = graphMap[eventId] || null
    const candidateIndex = ledger && finiteNumber(ledger.candidate_index) !== null
      ? Number(ledger.candidate_index)
      : index
    const candidateRow = candidateRows[candidateIndex] || null
    const described = describeCandidateRow(candidateRow)
    const ledgerAction = ledger && ledger.action ? String(ledger.action) : ''
    const graphAction = graphMeta && graphMeta.action ? String(graphMeta.action) : ''
    const action = (ledgerAction || described.method || graphAction || '').trim()
    const isAction = Boolean(action && action !== 'null' && action !== '—')
    const boundary = (ledger && ledger.boundary) || (graphMeta && graphMeta.boundary) || ''
    const anchor = anchorMap[eventId] || null
    const anchorRole = anchor && anchor.role ? String(anchor.role) : ''
    const isAnchor = Boolean(anchorRole)
    const isFailBoundary = anchorRole === 'fail_boundary'
      || boundary === 'pbt_fail'
      || (described.boundaryInfo && described.boundaryInfo.indexOf('失败边界') >= 0)
    const violation = violationsMap[eventId] || null
    const isViolation = Boolean(violation)
    const line = finiteNumber(ledger && ledger.source_line_1based) !== null
      ? finiteNumber(ledger && ledger.source_line_1based)
      : (finiteNumber(graphMeta && graphMeta.source_line_1based) !== null
        ? finiteNumber(graphMeta && graphMeta.source_line_1based)
        : lineFromEventId(eventId))
    const badges = []
    if (isAnchor) {
      badges.push({ text: anchorRoleLabels[anchorRole] || `锚点 · ${anchorRole}`, tone: 'pill--warn' })
    }
    if (isFailBoundary && !isAnchor) {
      badges.push({ text: '失败边界', tone: 'pill--danger' })
    }
    if (!isAction && ledger && ledger.status === 'SKIPPED' && ledger.skip_reason === 'PBT_BOUNDARY_ONLY' && !badges.length) {
      badges.push({ text: '边界事件', tone: 'pill--outline' })
    }
    let targetText = ''
    if (isAction) {
      if (described.target) targetText = described.target
      else if (ledger && ledger.locator) targetText = `目标 ${compactJson(ledger.locator)}`
      else targetText = '目标控件/参数未记录（缺少 replay/candidate.jsonl 对应行）'
    }
    let inputText = isAction ? described.input : ''
    let boundaryLabel = ''
    if (!isAction) {
      boundaryLabel = described.boundaryInfo
        || boundaryLabels[boundary]
        || (candidateRow && candidateRow.Type === 'ScriptInfo' ? '边界标记（ScriptInfo）' : '边界事件（无动作）')
      if (boundary) boundaryLabel = `${boundaryLabel} · ${boundary}`
    } else if (boundary === 'pbt_fail' || isFailBoundary) {
      boundaryLabel = boundary ? `失败边界（${boundary}）` : '失败边界'
    }
    let dataRole = 'action'
    if (isViolation) dataRole = 'violation'
    else if (isFailBoundary) dataRole = 'fail-boundary'
    else if (isAnchor) dataRole = 'anchor'
    else if (!isAction) dataRole = 'boundary'
    return {
      seq: String(index + 1).padStart(2, '0'),
      eventId,
      line,
      lineText: line !== null ? `L${line}` : '未记录',
      actionLabel: isAction ? action : '边界标记',
      targetText,
      inputText,
      boundaryLabel,
      badges,
      isAnchor,
      isFailBoundary,
      isViolation,
      violation,
      dataRole,
    }
  })
})

const rawResponseText = computed(() => {
  if (rawResponseArtifact.value === null || rawResponseArtifact.value === undefined) return ''
  const text = typeof rawResponseArtifact.value === 'string'
    ? rawResponseArtifact.value
    : prettyJson(rawResponseArtifact.value, 12000)
  if (!text) return ''
  return text.length > 12000 ? `${text.slice(0, 12000)}\n…` : text
})

const errorDetail = computed(() => {
  if (!error.value) return ''
  const parts = [`code: ${error.value.code}`]
  if (error.value.status !== null && error.value.status !== undefined) {
    parts.push(`http_status: ${error.value.status}`)
  }
  if (error.value.url) parts.push(`url: ${error.value.url}`)
  if (error.value.details) parts.push(prettyJson(error.value.details, 2500))
  return parts.join('\n')
})

function formatRawBool(value) {
  if (value === true) return 'true'
  if (value === false) return 'false'
  return 'null'
}

function formatRawValue(value) {
  if (value === null || value === undefined) return 'null'
  if (typeof value === 'boolean') return value ? 'true' : 'false'
  if (typeof value === 'object') return formatValue(value)
  return String(value)
}

function stateTone(state) {
  if (state === 'VALIDATED' || state === 'VERDICT') return 'pill--ok'
  if (state === 'REDUCED' || state === 'QUEUED' || state === 'REPLAYING') return 'pill--warn'
  if (state === 'UPLOADED' || state === 'NORMALIZED') return 'pill--outline'
  return 'pill--pending'
}

function statusTone(status) {
  if (status === 'ok') return 'pill--outline'
  if (status === 'validation_failed' || status === 'error' || status === 'replay_failed' || status === 'replay_invalid_result') return 'pill--danger'
  if (status === 'replay_queued' || status === 'replay_running') return 'pill--warn'
  return 'pill--pending'
}

function checkTone(status) {
  if (status === 'PASS') return 'pill--ok'
  if (status === 'FAIL') return 'pill--danger'
  return 'pill--pending'
}

function reservedLabel(state) {
  const labels = { QUEUED: '队列', REPLAYING: '回放', VERDICT: '判定' }
  return labels[state] || state
}

function isReservedReached(state) {
  return Boolean(reachedStates.value.has(state))
}

function reservedStateLabel(state) {
  if (isReservedReached(state)) return '已进入'
  return '未进入'
}

function coverageWidth(coverage, key) {
  if (!coverage) return '0%'
  const total = ['event_level', 'boundary_only', 'missing']
    .map((field) => Number(coverage[field]))
    .filter((value) => Number.isFinite(value))
    .reduce((sum, value) => sum + value, 0)
  const value = Number(coverage[key])
  if (!total || !Number.isFinite(value)) return '0%'
  return `${Math.max(0, Math.min(100, (value / total) * 100))}%`
}

function artifactHint(label) {
  const issue = partialErrors.value.find((item) => item.label === label)
  return issue ? `` : ''
}

function openArtifact(artifact) {
  if (!artifact || !artifact.url) return
  openUrl(apiUrl(artifact.url))
}

function toggleRawArtifacts() {
  rawArtifactsExpanded.value = !rawArtifactsExpanded.value
}

function downloadArtifact(artifact) {
  if (!artifact || !artifact.url) return
  const url = apiUrl(artifact.url)
  const filename = artifact.name || artifact.path || 'artifact'
  if (typeof document !== 'undefined' && document.createElement) {
    const link = document.createElement('a')
    link.href = url
    link.download = filename
    link.rel = 'noopener'
    link.style.display = 'none'
    document.body.appendChild(link)
    link.click()
    document.body.removeChild(link)
    return
  }
  openUrl(url)
}

function resolveSectionId(value) {
  const id = String(value || '').trim().replace(/^#/, '')
  return sections.some((section) => section.id === id) ? id : ''
}

function resolveRequestedSection(options) {
  const candidates = []
  if (options && options.section) candidates.push(options.section)
  if (typeof window !== 'undefined') {
    try {
      const search = new URLSearchParams(window.location.search || '')
      if (search.get('section')) candidates.push(search.get('section'))
    } catch (caught) {
      // ignore malformed query strings
    }
    const rawHash = String(window.location.hash || '')
    if (rawHash) {
      let decoded = rawHash
      try { decoded = decodeURIComponent(rawHash) } catch (caught) { decoded = rawHash }
      const queryIndex = decoded.indexOf('?')
      if (queryIndex >= 0) {
        try {
          const hashQuery = new URLSearchParams(decoded.slice(queryIndex + 1).split('#')[0])
          if (hashQuery.get('section')) candidates.push(hashQuery.get('section'))
        } catch (caught) {
          // ignore malformed hash-route query strings
        }
      }
      const hashParts = decoded.split('#')
      if (hashParts.length > 2) candidates.push(hashParts[hashParts.length - 1])
      else if (!decoded.startsWith('#/')) candidates.push(decoded.slice(1))
    }
  }
  for (const candidate of candidates) {
    const id = resolveSectionId(candidate)
    if (id) return id
  }
  return ''
}

function getSectionNavHeight() {
  if (typeof document === 'undefined') return 50
  const nav = document.querySelector('.section-nav')
  if (!nav) return 50
  const rect = nav.getBoundingClientRect()
  return rect && rect.height ? Math.ceil(rect.height) : 50
}

function getSectionSpyLine() {
  return getSectionNavHeight() + SECTION_SPY_OFFSET
}

function ensureActiveTabVisible(id) {
  if (typeof document === 'undefined') return
  const nav = document.querySelector('.section-nav')
  if (!nav) return
  const tab = nav.querySelector('[data-section-id="' + id + '"]')
  if (!tab) return
  const navRect = nav.getBoundingClientRect()
  const tabRect = tab.getBoundingClientRect()
  const pad = 16
  if (tabRect.left < navRect.left + pad || tabRect.right > navRect.right - pad) {
    const targetLeft = nav.scrollLeft + (tabRect.left - navRect.left) - (nav.clientWidth - tabRect.width) / 2
    const left = Math.max(0, targetLeft)
    if (typeof nav.scrollTo === 'function') nav.scrollTo({ left, behavior: 'auto' })
    else nav.scrollLeft = left
  }
}

function computeActiveSection() {
  if (typeof window === 'undefined' || typeof document === 'undefined') return
  const nodes = sections
    .map((section) => ({ id: section.id, el: document.getElementById(section.id) }))
    .filter((item) => Boolean(item.el))
  if (!nodes.length) return
  const line = getSectionSpyLine()
  let currentId = nodes[0].id
  for (const item of nodes) {
    if (item.el.getBoundingClientRect().top <= line + SECTION_SPY_TOLERANCE) currentId = item.id
  }
  const docEl = document.documentElement
  const scrollHeight = Math.max(
    docEl ? docEl.scrollHeight : 0,
    document.body ? document.body.scrollHeight : 0
  )
  if (window.innerHeight + window.scrollY >= scrollHeight - SECTION_SPY_BOTTOM_EPSILON) {
    currentId = nodes[nodes.length - 1].id
  }
  if (activeSection.value !== currentId) {
    activeSection.value = currentId
    ensureActiveTabVisible(currentId)
  }
}

function scheduleSectionSpy() {
  if (typeof window === 'undefined') return
  if (sectionSpyRaf) return
  sectionSpyRaf = window.requestAnimationFrame(() => {
    sectionSpyRaf = 0
    computeActiveSection()
  })
}

function handleSectionHashChange() {
  const requested = resolveRequestedSection(null)
  if (!requested) return
  nextTick(() => {
    if (typeof document === 'undefined' || !document.getElementById(requested)) return
    scrollToSection(requested, 'auto')
    window.requestAnimationFrame(() => {
      computeActiveSection()
      ensureActiveTabVisible(requested)
    })
  })
}

function startSectionSpy() {
  if (typeof window === 'undefined') return
  if (!sectionSpyAttached) {
    window.addEventListener('scroll', scheduleSectionSpy, { passive: true })
    window.addEventListener('resize', scheduleSectionSpy, { passive: true })
    window.addEventListener('orientationchange', scheduleSectionSpy, { passive: true })
    window.addEventListener('hashchange', handleSectionHashChange)
    sectionSpyAttached = true
  }
  scheduleSectionSpy()
}

function stopSectionSpy() {
  if (typeof window === 'undefined') return
  if (sectionSpyAttached) {
    window.removeEventListener('scroll', scheduleSectionSpy)
    window.removeEventListener('resize', scheduleSectionSpy)
    window.removeEventListener('orientationchange', scheduleSectionSpy)
    window.removeEventListener('hashchange', handleSectionHashChange)
    sectionSpyAttached = false
  }
  if (sectionSpyRaf) {
    window.cancelAnimationFrame(sectionSpyRaf)
    sectionSpyRaf = 0
  }
}

function scrollToSection(id, behavior = 'smooth') {
  activeSection.value = id
  if (typeof document === 'undefined' || typeof window === 'undefined') return
  const target = document.getElementById(id)
  if (!target) return
  ensureActiveTabVisible(id)
  const line = getSectionSpyLine()
  const top = Math.max(0, Math.round(target.getBoundingClientRect().top + window.scrollY - line))
  const reduced = typeof window.matchMedia === 'function'
    && window.matchMedia('(prefers-reduced-motion: reduce)').matches
  const actualBehavior = behavior === 'auto' || reduced ? 'auto' : 'smooth'
  window.scrollTo({ top, behavior: actualBehavior })
  scheduleSectionSpy()
  if (actualBehavior === 'auto') {
    window.setTimeout(scheduleSectionSpy, 0)
  }
}

function applyInitialSectionRequest() {
  const requested = initialSectionRequest.value
  if (!requested) {
    computeActiveSection()
    return
  }
  initialSectionRequest.value = ''
  nextTick(() => {
    if (typeof document === 'undefined' || !document.getElementById(requested)) return
    scrollToSection(requested, 'auto')
    window.requestAnimationFrame(() => {
      computeActiveSection()
      ensureActiveTabVisible(requested)
    })
  })
}

function resetContent() {
  stopSectionSpy()
  stopReplayPolling('reload')
  result.value = null
  graphArtifact.value = null
  validationArtifact.value = null
  candidateArtifact.value = null
  rawResponseArtifact.value = null
  reducerModelCall.value = null
  replayEventsText.value = ''
  replayCandidateText.value = ''
  graphBuildReport.value = null
  rawArtifactsExpanded.value = false
  partialErrors.value = []
  run.value = null
  health.value = null
  healthError.value = null
  replayResult.value = null
  replayResultError.value = null
  replayResultLoading.value = false
  replayError.value = null
  replayActionNotice.value = null
  replayActionBusy.value = false
  replayPolling.value = false
  replayPollAttempts.value = 0
  replayPollLog.value = []
  replayRefreshing.value = false
  evidencePreview.value = null
}

// ---------------------------------------------------------------------------
// Replay action / polling.  Polling is bounded and stops on terminal state,
// error, explicit stop, page hide, or page unload.
// ---------------------------------------------------------------------------
function stopReplayPolling(reason = 'manual') {
  let wasActive = Boolean(replayPolling.value)
  if (replayPoller) {
    replayPoller.stop(reason)
    replayPoller = null
    wasActive = true
  }
  if (replayPolling.value) {
    replayPolling.value = false
    wasActive = true
  }
  if (wasActive && replayPollLog.value.length) {
    replayPollLog.value.push({
      at: new Date().toISOString(),
      event: `stop(${reason})`,
      state: run.value && run.value.state ? run.value.state : null,
      replay_status: replayModel.value ? replayModel.value.replayStatus.raw : null,
    })
  }
}

function startReplayPolling() {
  if (replayPolling.value && replayPoller) return
  stopReplayPolling('restart')
  replayPolling.value = true
  replayPollAttempts.value = 0
  replayPoller = createReplayPoller({
    fetchRun: () => getRun(runId.value),
    intervalMs: 1200,
    maxAttempts: 150,
    timeoutMs: 240000,
    onUpdate: (freshRun) => {
      replayPollAttempts.value += 1
      if (freshRun && typeof freshRun === 'object') run.value = freshRun
      replayPollLog.value.push({
        at: new Date().toISOString(),
        event: 'poll',
        state: freshRun && freshRun.state ? freshRun.state : null,
        replay_status: freshRun && freshRun.replay ? freshRun.replay.status : null,
      })
    },
    onTerminal: (freshRun) => {
      replayPoller = null
      replayPolling.value = false
      if (freshRun && typeof freshRun === 'object') run.value = freshRun
      replayPollLog.value.push({
        at: new Date().toISOString(),
        event: 'terminal',
        state: freshRun && freshRun.state ? freshRun.state : null,
        replay_status: freshRun && freshRun.replay ? freshRun.replay.status : null,
      })
      handleReplayTerminal(freshRun)
    },
    onError: (err) => {
      replayPoller = null
      replayPolling.value = false
      replayError.value = {
        ...err,
        title: '回放轮询失败',
        hint: '已停止轮询（有最大次数/超时上限，不会无限循环）；展示真实错误，未把失败当作有效判定。',
      }
      replayPollLog.value.push({
        at: new Date().toISOString(),
        event: 'poll-error',
        state: run.value && run.value.state ? run.value.state : null,
        replay_status: err && err.code ? err.code : null,
      })
    },
  })
  replayPoller.start()
}

async function handleReplayTerminal(freshRun) {
  const replay = (freshRun && freshRun.replay) || {}
  const verdict = (freshRun && freshRun.verdict) || {}
  replayActionNotice.value = {
    type: 'terminal',
    code: 'REPLAY_TERMINAL',
    http_status: 200,
    message: `轮询到终态：state=${formatValue(freshRun && freshRun.state)} · replay.status=${formatValue(replay.status)} · execution_status=${formatValue(replay.execution_status)} · oracle_status=${formatValue(replay.oracle_status)} · target_reproduced=${formatRawValue(replay.target_reproduced)} · verdict.kind=${formatValue(verdict.kind)}`,
  }
  replayError.value = null
  try {
    const detail = await refreshRunDetailOnly()
    if (detail) run.value = detail
    await refreshReplayResult()
  } catch (caught) {
    replayError.value = {
      ...toErrorView(caught),
      title: '终态后刷新失败',
      hint: '轮询已停止；请点击“刷新状态 / 结果”重试。',
    }
  }
}

async function refreshRunDetailOnly() {
  if (!runId.value) return null
  const detail = await getRun(runId.value)
  run.value = detail
  return detail
}

async function refreshReplayResult() {
  if (!runId.value) return
  replayResultLoading.value = true
  try {
    replayResult.value = await getReplayResult(runId.value)
    replayResultError.value = null
  } catch (caught) {
    replayResult.value = null
    replayResultError.value = toErrorView(caught)
  } finally {
    replayResultLoading.value = false
  }
}

async function refreshReplayState() {
  if (!runId.value || replayRefreshing.value) return
  replayRefreshing.value = true
  try {
    const detail = await refreshRunDetailOnly()
    await refreshReplayResult()
    replayError.value = null
    if (detail && ['QUEUED', 'REPLAYING'].includes(detail.state)) {
      if (!replayPolling.value) startReplayPolling()
    } else if (replayPolling.value) {
      stopReplayPolling('terminal-refresh')
    }
  } catch (caught) {
    replayError.value = {
      ...toErrorView(caught),
      title: '刷新回放状态失败',
      hint: '展示真实错误码与 message；已有落盘判定不被改写。',
    }
  } finally {
    replayRefreshing.value = false
  }
}

async function startReplay() {
  if (!runId.value || !run.value || replayActionBusy.value) return
  if (run.value.state !== 'VALIDATED') {
    replayError.value = {
      code: 'REPLAY_NOT_ALLOWED_BY_STATE',
      status: null,
      message: `仅 state=VALIDATED 允许触发回放；当前 state=${run.value.state}；未发送 POST /api/runs/${runId.value}/replay。`,
      details: null,
      title: '未触发回放',
      hint: '若对非 VALIDATED 运行直接 POST，后端将返回 409。',
    }
    return
  }
  stopReplayPolling('restart')
  replayError.value = null
  replayActionNotice.value = null
  replayActionBusy.value = true
  try {
    const response = await startRunReplay(runId.value)
    const responseReplay = (response && response.replay) || {}
    const nextReplay = Object.assign({}, (run.value && run.value.replay) || {}, responseReplay, {
      status: responseReplay.status || 'QUEUED',
      job_id: (response && response.job_id) || responseReplay.job_id || null,
    })
    run.value = Object.assign({}, run.value, {
      state: (response && response.state) || 'QUEUED',
      status: 'replay_queued',
      replay: nextReplay,
    })
    replayActionNotice.value = {
      type: 'accepted',
      code: 'REPLAY_ENQUEUED',
      http_status: 202,
      message: `202 Accepted：回放入队；state=${formatValue(response && response.state)} · job_id=${formatValue(response && response.job_id)}；开始自动轮询QUEUED → REPLAYING → VERDICT。`,
      details: {
        accepted: response && response.accepted,
        queued: response && response.queued,
        job_id: response && response.job_id,
        adapter: response && response.adapter,
      },
    }
    replayPollLog.value = [{
      at: new Date().toISOString(),
      event: '202 accepted',
      state: (response && response.state) || 'QUEUED',
      replay_status: responseReplay.status || 'QUEUED',
    }]
    startReplayPolling()
  } catch (caught) {
    const view = toErrorView(caught)
    const classified = classifyReplayResultError(view)
    replayError.value = Object.assign({}, view, { title: classified.title, hint: classified.hint })
  } finally {
    replayActionBusy.value = false
  }
}

function openEvidence(path) {
  if (!path || path === '—' || !runId.value) return
  openUrl(apiUrl(replayArtifactUrl(runId.value, path)))
}

async function previewEvidence(path) {
  if (!path || path === '—' || !runId.value) return
  const relativeUrl = replayArtifactUrl(runId.value, path)
  const fullUrl = apiUrl(relativeUrl)
  if (isImagePath(path)) {
    evidencePreview.value = { path, kind: 'image', url: fullUrl, loading: false, error: null, text: '' }
    return
  }
  evidencePreview.value = { path, kind: 'text', url: fullUrl, loading: true, error: null, text: '' }
  try {
    const mediaType = /\.json(?:\?|$)/i.test(path) ? 'application/json' : (/\.xml(?:\?|$)/i.test(path) ? 'application/xml' : 'text/plain')
    const content = await fetchArtifact({ url: relativeUrl, media_type: mediaType }, 20000)
    let text = typeof content === 'string' ? content : prettyJson(content, 12000)
    if (text.length > 12000) text = `${text.slice(0, 12000)}\n…`
    evidencePreview.value = { path, kind: 'text', url: fullUrl, loading: false, error: null, text }
  } catch (caught) {
    evidencePreview.value = { path, kind: 'text', url: fullUrl, loading: false, error: toErrorView(caught), text: '' }
  }
}

function clearEvidencePreview() {
  evidencePreview.value = null
}

async function loadRun() {
  if (loading.value) return
  if (!runId.value) {
    resetContent()
    error.value = {
      code: 'MISSING_RUN_ID',
      message: 'URL 缺少 ?id=<run_id> 参数；请从运行列表进入运行详情。',
      status: null,
      details: null,
      url: '',
      kind: 'client',
    }
    return
  }
  loading.value = true
  error.value = null
  resetContent()
  try {
    const [detailOutcome, healthOutcome] = await Promise.allSettled([getRun(runId.value), getHealth()])
    if (detailOutcome.status !== 'fulfilled') throw detailOutcome.reason
    const detail = detailOutcome.value
    run.value = detail
    if (healthOutcome.status === 'fulfilled') {
      health.value = healthOutcome.value
      healthError.value = null
    } else {
      health.value = null
      healthError.value = toErrorView(healthOutcome.reason)
    }
    const artifactByPath = {}
    for (const artifact of (Array.isArray(detail.artifacts) ? detail.artifacts : [])) {
      if (artifact && artifact.path) artifactByPath[artifact.path] = artifact
    }
    const issues = []
    const pending = []
    pending.push({
      label: 'result',
      promise: getRunResult(runId.value),
      assign: (value) => { result.value = value },
    })
    pending.push({
      label: 'replay-result',
      promise: getReplayResult(runId.value),
      assign: (value) => {
        replayResult.value = value
        replayResultError.value = null
      },
      onError: (view) => {
        replayResult.value = null
        replayResultError.value = view
      },
      handledError: true,
    })
    for (const [label, fileName, assign] of [
      ['graph.json', 'graph.json', (value) => { graphArtifact.value = value }],
      ['validation.json', 'validation.json', (value) => { validationArtifact.value = value }],
      ['candidate_keep.json', 'candidate_keep.json', (value) => { candidateArtifact.value = value }],
      ['reducer_raw_response.txt', 'reducer_raw_response.txt', (value) => { rawResponseArtifact.value = value }],
    ]) {
      const descriptor = artifactByPath[fileName]
      if (!descriptor) {
        issues.push({
          label,
          error: {
            code: 'ARTIFACT_NOT_LISTED',
            message: `detail.artifacts 中没有 ${fileName}`,
            status: null,
            details: null,
          },
        })
        continue
      }
      pending.push({
        label,
        promise: fetchArtifact(descriptor, 20000),
        assign,
      })
    }
    // LT-27: optional artifacts for outcome-first artifacts section.
    const hasReplayLedger = Boolean(artifactByPath['replay/events.jsonl'] && artifactByPath['replay/candidate.jsonl'])
    const optionalArtifacts = [
      ['reducer_model_call.json', 'reducer_model_call.json', (value) => { reducerModelCall.value = value }],
    ]
    if (hasReplayLedger) {
      optionalArtifacts.push(
        ['replay/events.jsonl', 'replay/events.jsonl', (value) => { replayEventsText.value = typeof value === 'string' ? value : '' }],
        ['replay/candidate.jsonl', 'replay/candidate.jsonl', (value) => { replayCandidateText.value = typeof value === 'string' ? value : '' }],
      )
    } else if (artifactByPath['graph_build_report.json']) {
      optionalArtifacts.push(
        ['graph_build_report.json', 'graph_build_report.json', (value) => { graphBuildReport.value = value }],
      )
    }
    for (const [label, fileName, assign] of optionalArtifacts) {
      const descriptor = artifactByPath[fileName]
      if (!descriptor) continue
      const fetchDescriptor = /\.jsonl$/i.test(fileName)
        ? Object.assign({}, descriptor, { media_type: 'text/plain; charset=utf-8' })
        : descriptor
      pending.push({
        label,
        promise: fetchArtifact(fetchDescriptor, 20000),
        assign,
      })
    }
    replayResultLoading.value = true
    const outcomes = await Promise.allSettled(pending.map((item) => item.promise))
    outcomes.forEach((outcome, index) => {
      const item = pending[index]
      if (outcome.status === 'fulfilled') {
        item.assign(outcome.value)
      } else {
        const view = toErrorView(outcome.reason)
        if (item.onError) item.onError(view)
        else issues.push({ label: item.label, error: view })
      }
    })
    replayResultLoading.value = false
    partialErrors.value = issues
    if (['QUEUED', 'REPLAYING'].includes(detail.state)) {
      replayActionNotice.value = {
        type: 'resume',
        code: 'REPLAY_POLL_RESUME',
        http_status: 200,
        message: `检测到进行中的回放，自动轮询QUEUED → REPLAYING → VERDICT；进入终态、出错或离开页面即停止。`,
      }
      startReplayPolling()
    }
  } catch (caught) {
    error.value = toErrorView(caught)
    run.value = null
  } finally {
    replayResultLoading.value = false
    loading.value = false
    nextTick(() => {
      if (run.value && !error.value) {
        startSectionSpy()
        applyInitialSectionRequest()
      } else {
        stopSectionSpy()
      }
    })
  }
}

function goRuns() {
  uni.reLaunch({ url: '/pages/runs/index' })
}

onLoad((options) => {
  initialSectionRequest.value = resolveRequestedSection(options)
  const raw = options && options.id ? String(options.id) : ''
  if (!raw) {
    loadRun()
    return
  }
  try {
    runId.value = decodeURIComponent(raw)
  } catch (caught) {
    runId.value = raw
  }
  loadRun()
})

onShow(() => {
  if (run.value && !error.value) {
    nextTick(() => {
      startSectionSpy()
      computeActiveSection()
    })
  }
})

onHide(() => {
  stopSectionSpy()
  stopReplayPolling('page-hide')
})

onUnload(() => {
  stopSectionSpy()
  stopReplayPolling('page-unload')
})
</script>

<style scoped>
.crumb {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  min-width: 0;
  margin-bottom: 10px;
}

.crumb .text-btn {
  flex: 0 0 auto;
  white-space: nowrap;
}

.crumb__id {
  min-width: 0;
  overflow: hidden;
  color: var(--muted);
  font-family: var(--mono);
  font-size: 14px;
  letter-spacing: 0.04em;
  line-height: 1.5;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.detail-head {
  display: grid;
  grid-template-columns: minmax(0, 1fr) auto;
  align-items: end;
  gap: 36px;
  padding: 18px 0 28px;
  border-bottom: 1px solid var(--line);
}

.detail-head__copy {
  min-width: 0;
  max-width: 100%;
}

.detail-head__lead {
  max-width: 780px;
  margin-top: 14px;
  font-size: 16px;
  line-height: 1.75;
}

.detail-head__package {
  display: flex;
  flex-wrap: wrap;
  column-gap: 16px;
  row-gap: 2px;
  max-width: 760px;
  margin-top: 7px;
  color: var(--muted);
  font-family: var(--mono);
  font-size: 14px;
  line-height: 1.65;
}

.detail-meta {
  display: inline-block;
  max-width: 100%;
  white-space: nowrap;
}

.head-pills {
  display: flex;
  flex: 0 0 auto;
  flex-direction: column;
  flex-wrap: wrap;
  align-items: flex-end;
  gap: 7px;
  max-width: 420px;
  min-width: 0;
}

.meta-strip {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  border-bottom: 1px solid var(--line);
}

.meta-strip__cell {
  display: flex;
  flex-direction: column;
  gap: 3px;
  min-width: 0;
  padding: 12px 16px;
  border-right: 1px solid var(--line);
}

.meta-strip__cell:first-child {
  padding-left: 0;
}

.meta-strip__cell:last-child {
  border-right: 0;
}

.meta-strip__k {
  display: block;
  color: var(--muted);
  font-family: var(--mono);
  font-size: 14px;
  letter-spacing: 0.08em;
  line-height: 1.5;
}

.meta-strip__v {
  display: block;
  overflow: hidden;
  color: var(--ink-2);
  font-size: 15px;
  line-height: 1.6;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.meta-strip__v--id {
  font-family: var(--mono);
  font-size: 14px;
}

.section-nav {
  position: sticky;
  top: 0;
  z-index: 30;
  display: flex;
  gap: 6px;
  overflow-x: auto;
  margin: 0 -28px;
  padding: 10px 28px 9px;
  border-bottom: 1px solid var(--line);
  background: rgba(242, 237, 227, 0.95);
  scrollbar-width: none;
}

.section-nav::-webkit-scrollbar {
  display: none;
}

.section-tab {
  display: inline-flex;
  flex: none;
  align-items: center;
  gap: 6px;
  min-height: 30px;
  margin: 0;
  padding: 0 11px;
  border: 1px solid var(--line);
  border-radius: 999px;
  background: transparent;
  color: var(--ink-2);
  font-family: var(--mono);
  font-size: 14px;
  line-height: 1.2;
  white-space: nowrap;
  cursor: pointer;
  transition: background-color 0.16s ease, border-color 0.16s ease, color 0.16s ease;
}

.section-tab:focus-visible {
  outline: 2px solid var(--amber-strong);
  outline-offset: 2px;
}

.section-tab__num {
  color: var(--line-strong);
  font-size: 14px;
  letter-spacing: 0.03em;
  line-height: 1;
}

.section-tab--active {
  border-color: var(--ink);
  background: var(--ink);
  color: #fffaf0;
  font-weight: 700;
  box-shadow: 0 2px 0 rgba(15, 29, 43, 0.18);
}

.section-tab--active .section-tab__num {
  color: #ffd28c;
}

.state-wrap {
  margin-top: 22px;
}

.issue-list {
  display: flex;
  flex-direction: column;
  gap: 9px;
  margin-top: 16px;
}

.issue {
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding: 11px 13px;
  border: 1px solid #e3bdb3;
  border-left: 3px solid var(--red);
  border-radius: 2px;
  background: rgba(243, 224, 219, 0.42);
}

.issue__code {
  display: block;
  color: var(--red);
  font-family: var(--mono);
  font-size: 14px;
  font-weight: 700;
  letter-spacing: 0.05em;
  line-height: 1.5;
}

.issue__message {
  display: block;
  color: var(--ink-2);
  font-size: 15px;
  line-height: 1.7;
  word-break: break-word;
}

.issue__details {
  display: block;
  overflow: auto;
  max-height: 140px;
  color: var(--muted);
  font-family: var(--mono);
  font-size: 14px;
  line-height: 1.65;
  white-space: pre-wrap;
  word-break: break-word;
}

.section {
  margin-top: 30px;
  scroll-margin-top: 76px;
}

.section-head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 18px;
  min-width: 0;
  margin-bottom: 16px;
  padding-top: 15px;
  border-top: 1px solid var(--ink);
}

.section-head__left {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  gap: 4px;
  min-width: 0;
}

.section-head__no {
  color: var(--amber-strong);
  font-family: var(--mono);
  font-size: 14px;
  font-weight: 700;
  letter-spacing: 0.12em;
  line-height: 1.5;
}

.section-head__title {
  display: block;
  color: var(--ink);
  font-family: var(--serif);
  font-size: 31px;
  font-weight: 600;
  letter-spacing: -0.01em;
  line-height: 1.28;
}

.section-head__meta {
  flex: 0 1 auto;
  max-width: 46%;
  color: var(--muted);
  font-family: var(--mono);
  font-size: 13px;
  letter-spacing: 0.04em;
  line-height: 1.55;
  text-align: right;
  overflow-wrap: anywhere;
  word-break: break-word;
}

.overview-grid {
  display: grid;
  grid-template-columns: minmax(0, 1.05fr) minmax(0, 0.95fr);
  gap: 16px;
}

.overview-card {
  padding: 17px;
}

.history-list {
  margin-top: 12px;
}

.history-item {
  display: flex;
  gap: 11px;
  padding-bottom: 14px;
}

.history-item:last-child {
  padding-bottom: 0;
}

.history-item__rail {
  position: relative;
  flex: none;
  width: 12px;
}

.history-item__dot {
  position: relative;
  z-index: 2;
  width: 9px;
  height: 9px;
  margin: 5px auto 0;
  border: 2px solid var(--surface);
  border-radius: 50%;
  background: var(--moss);
  box-shadow: 0 0 0 1px var(--line-strong);
}

.history-item__line {
  position: absolute;
  top: 16px;
  bottom: -18px;
  left: 50%;
  width: 1px;
  background: var(--line);
  transform: translateX(-50%);
}

.history-item__body {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.history-item__top {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
}

.history-item__state {
  color: var(--ink);
  font-family: var(--mono);
  font-size: 15px;
  font-weight: 700;
  line-height: 1.5;
}

.history-item__time {
  color: var(--muted);
  font-family: var(--mono);
  font-size: 14px;
  line-height: 1.5;
}

.history-item__detail {
  color: var(--muted);
  font-size: 15px;
  line-height: 1.65;
  word-break: break-word;
}

.reserved-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 8px;
  margin: 12px 0 12px;
}

.reserved-card {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 5px;
  padding: 11px;
  border: 1px dashed var(--line-strong);
  border-radius: 2px;
  background: rgba(242, 237, 227, 0.55);
}

.reserved-card__state {
  color: var(--ink-2);
  font-family: var(--mono);
  font-size: 14px;
  font-weight: 700;
  letter-spacing: 0.04em;
  line-height: 1.5;
}

.reserved-card__label {
  color: var(--ink);
  font-family: var(--serif);
  font-size: 23px;
  font-weight: 600;
  line-height: 1.3;
}

.flag-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 1px;
  overflow: hidden;
  margin-top: 14px;
  border: 1px solid var(--line);
  background: var(--line);
}

.flag {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 9px;
  background: var(--surface);
}

.flag__k {
  color: var(--muted);
  font-family: var(--mono);
  font-size: 14px;
  line-height: 1.5;
}

.flag__v {
  color: var(--ink-2);
  font-family: var(--mono);
  font-size: 14px;
  line-height: 1.5;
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
  padding: 11px 13px;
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
  line-height: 1.5;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.coverage-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
  margin-top: 12px;
}

.coverage-card {
  display: flex;
  flex-direction: column;
  gap: 5px;
  padding: 15px;
  border: 1px solid var(--line);
  border-radius: 2px;
  background: var(--surface);
}

.coverage-card__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}

.coverage-card__triple {
  display: block;
  margin-top: 4px;
  color: var(--ink);
  font-family: var(--mono);
  font-size: 29px;
  font-weight: 700;
  letter-spacing: 0.02em;
  line-height: 1.25;
}

.coverage-card__caption {
  color: var(--muted);
  font-family: var(--mono);
  font-size: 14px;
  letter-spacing: 0.03em;
  line-height: 1.5;
}

.coverage-bar {
  display: flex;
  overflow: hidden;
  height: 6px;
  margin-top: 6px;
  border-radius: 999px;
  background: var(--paper-deep);
}

.coverage-bar__seg {
  display: block;
  height: 100%;
}

.coverage-bar__seg--event {
  background: var(--moss);
}

.coverage-bar__seg--boundary {
  background: var(--amber);
}

.coverage-bar__seg--missing {
  background: var(--red);
}

.coverage-types {
  margin-top: 15px;
}

.coverage-types__grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 1px;
  overflow: hidden;
  margin: 9px 0;
  border: 1px solid var(--line);
  border-radius: 2px;
  background: var(--line);
}

.coverage-type {
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 10px 12px;
  background: var(--surface);
}

.coverage-type__name {
  color: var(--ink);
  font-family: var(--mono);
  font-size: 14px;
  font-weight: 700;
  line-height: 1.5;
}

.coverage-type__value {
  color: var(--ink-2);
  font-family: var(--mono);
  font-size: 14px;
  line-height: 1.5;
}

.coverage-type__detail {
  color: var(--muted);
  font-family: var(--mono);
  font-size: 14px;
  line-height: 1.5;
}

.graph-facts {
  margin-top: 14px;
  border-top: 1px solid var(--line);
  border-bottom: 1px solid var(--line);
}

.kv-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 16px;
  min-height: 31px;
  padding: 6px 0;
  border-bottom: 1px solid var(--line);
}

.kv-row:last-child {
  border-bottom: 0;
}

.kv-row__k {
  flex: none;
  color: var(--muted);
  font-family: var(--mono);
  font-size: 14px;
  line-height: 1.5;
}

.kv-row__v {
  overflow: hidden;
  color: var(--ink-2);
  font-family: var(--mono);
  font-size: 14px;
  line-height: 1.5;
  text-align: right;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.kv-row__v--wrap {
  overflow: visible;
  text-overflow: clip;
  white-space: normal;
  overflow-wrap: anywhere;
  word-break: break-all;
}

.nodes-panel {
  margin-top: 15px;
}

.node-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(190px, 1fr));
  gap: 8px;
  margin-top: 9px;
}

.node-card {
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 10px 11px;
  border: 1px solid var(--line);
  border-radius: 2px;
  background: var(--surface);
}

.node-card__top {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
}

.node-card__id {
  color: var(--ink);
  font-family: var(--mono);
  font-size: 15px;
  font-weight: 700;
  line-height: 1.5;
}

.node-card__sig {
  color: var(--amber-strong);
  font-family: var(--mono);
  font-size: 14px;
  line-height: 1.5;
}

.node-card__meta {
  overflow: hidden;
  color: var(--muted);
  font-family: var(--mono);
  font-size: 14px;
  line-height: 1.5;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.mock-banner {
  display: flex;
  align-items: flex-start;
  gap: 11px;
  padding: 12px 13px;
  border: 1px solid #e1c9a7;
  border-left: 3px solid var(--amber);
  border-radius: 2px;
  background: rgba(241, 223, 197, 0.42);
  color: var(--ink-2);
  font-size: 15px;
  line-height: 1.7;
}

.mock-banner--real {
  border-color: #bfd2c4;
  border-left-color: var(--moss);
  background: rgba(226, 236, 228, 0.45);
}

.mock-banner .pill {
  flex: none;
  margin-top: 2px;
}

.candidate-body {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  gap: 15px;
  margin-top: 15px;
}

.candidate-keep,
.raw-panel {
  min-width: 0;
}

.keep-list {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 9px;
}

.keep-chip {
  display: inline-flex;
  align-items: center;
  min-height: 23px;
  padding: 2px 7px;
  border: 1px solid var(--line);
  border-radius: 2px;
  background: var(--surface);
  color: var(--ink-2);
  font-family: var(--mono);
  font-size: 14px;
  line-height: 1.4;
  word-break: break-all;
}

.candidate-rationale {
  display: block;
  margin-top: 12px;
  color: var(--ink-2);
  font-size: 15px;
  line-height: 1.75;
}

.raw-panel__head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  margin-bottom: 9px;
}

.raw-panel__code {
  display: block;
  overflow: auto;
  max-height: 300px;
  padding: 13px;
  font-size: 14px;
  line-height: 1.75;
}

.raw-empty {
  padding: 14px;
  border: 1px dashed var(--line-strong);
  border-radius: 2px;
  color: var(--muted);
  font-size: 15px;
  line-height: 1.7;
}

.validation-banner {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 9px 11px;
  margin-top: 13px;
  padding: 11px 12px;
  border: 1px solid var(--line);
  border-left: 3px solid var(--moss);
  border-radius: 2px;
  background: rgba(226, 236, 228, 0.36);
}

.validation-banner__text {
  color: var(--ink-2);
  font-size: 15px;
  line-height: 1.65;
}

.check-list {
  margin-top: 14px;
  border-top: 1px solid var(--line);
}

.check-row {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  padding: 12px 0;
  border-bottom: 1px solid var(--line);
}

.check-row__id {
  flex: none;
  width: 118px;
  color: var(--amber-strong);
  font-family: var(--mono);
  font-size: 14px;
  line-height: 1.7;
  word-break: break-word;
}

.check-row__body {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  min-width: 0;
  gap: 2px;
}

.check-row__name {
  color: var(--ink);
  font-size: 15px;
  font-weight: 600;
  line-height: 1.55;
}

.check-row__detail {
  color: var(--muted);
  font-size: 15px;
  line-height: 1.65;
  word-break: break-word;
}

.check-row .pill {
  flex: none;
}

.validation-scope {
  display: block;
  margin-top: 13px;
  padding-top: 11px;
  border-top: 1px solid var(--line);
  color: var(--muted);
  font-size: 15px;
  line-height: 1.7;
}

.reserved-grid--wide {
  grid-template-columns: repeat(3, minmax(0, 1fr));
  margin-top: 0;
}

.reserved-card--wide {
  background: var(--surface);
}

.reserved-card--wide .reserved-card__label {
  font-size: 28px;
}

.replay-panel {
  margin-top: 15px;
  padding: 15px;
  border: 1px solid var(--line);
  border-radius: 2px;
  background: var(--surface);
}

.replay-panel .fact-grid {
  margin-top: 9px;
}

.replay-panel .kv-list {
  margin-top: 9px;
  border-top: 1px solid var(--line);
}

.replay-reason {
  margin-top: 10px;
}

.request-panel {
  margin-top: 15px;
  padding: 15px;
  border: 1px solid var(--line);
  border-radius: 2px;
  background: var(--surface);
}

.request-panel .kv-list {
  margin-top: 9px;
  border-top: 1px solid var(--line);
}

.outcome-grid {
  display: grid;
  grid-template-columns: minmax(0, 1fr) minmax(0, 1fr);
  gap: 15px;
  margin-top: 15px;
}

.outcome-card {
  display: flex;
  flex-direction: column;
  min-width: 0;
  padding: 16px 17px;
  border: 1px solid var(--line);
  border-radius: 2px;
  background: var(--surface);
}

.outcome-card--rr {
  border-top: 3px solid var(--moss);
}

.outcome-card--time {
  border-top: 3px solid var(--amber);
}

.outcome-card__value {
  display: block;
  margin-top: 8px;
  color: var(--ink);
  font-family: var(--mono);
  font-size: 40px;
  font-weight: 800;
  letter-spacing: -0.03em;
  line-height: 1.1;
  overflow-wrap: anywhere;
}

.outcome-card__flow {
  display: block;
  margin-top: 8px;
  color: var(--ink-2);
  font-size: 16px;
  font-weight: 700;
  line-height: 1.55;
  overflow-wrap: anywhere;
}

.outcome-card__formula {
  display: block;
  margin-top: 10px;
  padding-top: 10px;
  border-top: 1px solid var(--line);
  color: var(--ink-2);
  font-family: var(--mono);
  font-size: 14px;
  line-height: 1.65;
  overflow-wrap: anywhere;
}

.outcome-card__note {
  display: block;
  margin-top: 7px;
  color: var(--muted);
  font-size: 14px;
  line-height: 1.7;
  overflow-wrap: anywhere;
}

.timing-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 12px;
  margin-top: 10px;
  padding-top: 10px;
  border-top: 1px solid var(--line);
}

.timing-row:first-of-type {
  margin-top: 12px;
}

.timing-row__k {
  flex: none;
  color: var(--muted);
  font-size: 14px;
  line-height: 1.55;
}

.timing-row__v {
  min-width: 0;
  color: var(--ink);
  font-family: var(--mono);
  font-size: 15px;
  font-weight: 700;
  line-height: 1.5;
  text-align: right;
  overflow-wrap: anywhere;
}

.timing-row__note {
  display: block;
  margin-top: 4px;
  color: var(--muted);
  font-family: var(--mono);
  font-size: 13px;
  line-height: 1.65;
  overflow-wrap: anywhere;
}

.sequence-panel {
  margin-top: 15px;
  padding: 16px 17px;
  border: 1px solid var(--line);
  border-radius: 2px;
  background: var(--surface);
}

.sequence-head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 14px;
}

.sequence-head__copy {
  display: flex;
  flex-direction: column;
  min-width: 0;
  gap: 5px;
}

.sequence-head__title {
  color: var(--ink);
  font-size: 21px;
  font-weight: 800;
  line-height: 1.35;
  overflow-wrap: anywhere;
}

.sequence-head__sub {
  color: var(--muted);
  font-size: 14px;
  line-height: 1.7;
  overflow-wrap: anywhere;
}

.sequence-head > .pill {
  flex: none;
  margin-top: 2px;
}

.oracle-banner {
  display: flex;
  flex-direction: column;
  gap: 7px;
  margin-top: 13px;
  padding: 12px 13px;
  border: 1px solid var(--line);
  border-left: 3px solid var(--muted);
  border-radius: 2px;
  background: var(--paper, #fff);
}

.oracle-banner--violation {
  border-color: #e3b9b3;
  border-left-color: var(--red, #a43b32);
  background: rgba(237, 216, 211, 0.35);
}

.oracle-banner--ok {
  border-color: #bfd2c4;
  border-left-color: var(--moss, #486b52);
  background: rgba(226, 236, 228, 0.45);
}

.oracle-banner__lead {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 8px 12px;
}

.oracle-banner__k {
  color: var(--muted);
  font-family: var(--mono);
  font-size: 13px;
  letter-spacing: 0.06em;
  line-height: 1.5;
}

.oracle-banner__v {
  color: var(--ink);
  font-family: var(--mono);
  font-size: 17px;
  font-weight: 800;
  line-height: 1.45;
  overflow-wrap: anywhere;
}

.oracle-banner__meta {
  display: flex;
  flex-direction: column;
  gap: 2px;
  color: var(--ink-2);
  font-size: 14px;
  line-height: 1.65;
  overflow-wrap: anywhere;
}

.oracle-banner__violation {
  color: #7f2d26;
  font-weight: 700;
}

.step-list {
  margin-top: 14px;
  border-top: 1px solid var(--line);
}

.step-row {
  display: flex;
  align-items: stretch;
  gap: 12px;
  padding: 13px 0;
  border-bottom: 1px solid var(--line);
  min-width: 0;
}

.step-row--anchor {
  background: linear-gradient(90deg, rgba(241, 223, 197, 0.28), rgba(241, 223, 197, 0) 65%);
}

.step-row--violation {
  margin: 0 -10px;
  padding: 13px 10px;
  border: 1px solid #e3b9b3;
  border-left: 3px solid var(--red, #a43b32);
  border-radius: 2px;
  background: rgba(237, 216, 211, 0.32);
}

.step-row__rail {
  display: flex;
  flex: none;
  flex-direction: column;
  align-items: center;
  width: 34px;
  gap: 4px;
}

.step-row__no {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 30px;
  height: 30px;
  border: 1px solid var(--line);
  border-radius: 50%;
  background: var(--surface);
  color: var(--ink);
  font-family: var(--mono);
  font-size: 12px;
  font-weight: 800;
  line-height: 1;
}

.step-row--anchor .step-row__no {
  border-color: #c9a36f;
  color: var(--amber-strong, #8a5a1f);
}

.step-row--violation .step-row__no {
  border-color: var(--red, #a43b32);
  background: var(--red, #a43b32);
  color: #fffaf0;
}

.step-row__line {
  flex: 1 1 auto;
  width: 1px;
  min-height: 8px;
  background: var(--line);
}

.step-row:last-child .step-row__line {
  display: none;
}

.step-row__body {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  min-width: 0;
  gap: 4px;
}

.step-row__head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
}

.step-row__action {
  color: var(--ink);
  font-family: var(--mono);
  font-size: 17px;
  font-weight: 800;
  line-height: 1.4;
  overflow-wrap: anywhere;
}

.step-row__target {
  color: var(--ink-2);
  font-size: 15px;
  line-height: 1.65;
  overflow-wrap: anywhere;
}

.step-row__input {
  color: var(--ink);
  font-size: 15px;
  font-weight: 600;
  line-height: 1.65;
  overflow-wrap: anywhere;
}

.step-row__boundary {
  color: var(--ink-2);
  font-size: 15px;
  line-height: 1.65;
  overflow-wrap: anywhere;
}

.step-row__meta {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 3px 12px;
  margin-top: 2px;
  color: var(--muted);
  font-family: var(--mono);
  font-size: 13px;
  line-height: 1.6;
}

.step-row__id {
  min-width: 0;
  overflow-wrap: anywhere;
  word-break: break-all;
}

.step-row__evidence {
  display: flex;
  flex-direction: column;
  gap: 3px;
  margin-top: 7px;
  padding: 9px 10px;
  border: 1px solid #e3b9b3;
  border-radius: 2px;
  background: rgba(255, 250, 240, 0.72);
}

.step-row__evidence-k {
  color: #7f2d26;
  font-family: var(--mono);
  font-size: 14px;
  font-weight: 800;
  line-height: 1.55;
  overflow-wrap: anywhere;
}

.step-row__evidence-v {
  color: var(--ink-2);
  font-size: 14px;
  line-height: 1.65;
  overflow-wrap: anywhere;
}

.raw-artifacts {
  margin-top: 16px;
  border-top: 1px solid var(--line);
}

.raw-artifacts__toggle {
  display: flex;
  align-items: center;
  justify-content: space-between;
  width: 100%;
  gap: 14px;
  margin: 0;
  padding: 13px 15px;
  border: 1px solid var(--line);
  border-radius: 2px;
  background: var(--surface);
  color: var(--ink);
  text-align: left;
  cursor: pointer;
}

.raw-artifacts__toggle:hover {
  border-color: var(--ink-2);
}

.raw-artifacts__toggle:focus-visible {
  outline: 2px solid var(--amber-strong, #8a5a1f);
  outline-offset: 2px;
}

.raw-artifacts__toggle-copy {
  display: flex;
  flex-direction: column;
  min-width: 0;
  gap: 2px;
}

.raw-artifacts__title {
  color: var(--ink);
  font-size: 16px;
  font-weight: 800;
  line-height: 1.5;
  overflow-wrap: anywhere;
}

.raw-artifacts__sub {
  color: var(--muted);
  font-size: 13px;
  line-height: 1.6;
  overflow-wrap: anywhere;
}

.raw-artifacts__chevron {
  flex: none;
  color: var(--amber-strong, #8a5a1f);
  font-family: var(--mono);
  font-size: 13px;
  font-weight: 700;
  white-space: nowrap;
}

.raw-artifacts__body {
  margin-top: 10px;
}

.artifact-list {
  margin-top: 14px;
  border-top: 1px solid var(--line);
}

.artifact-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 14px;
  padding: 11px 0;
  border-bottom: 1px solid var(--line);
}

.artifact-row__body {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  min-width: 0;
  gap: 2px;
}

.artifact-row__name {
  display: block;
  overflow: hidden;
  color: var(--ink);
  font-family: var(--mono);
  font-size: 15px;
  font-weight: 700;
  line-height: 1.5;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.artifact-row__meta {
  display: block;
  overflow: hidden;
  color: var(--muted);
  font-family: var(--mono);
  font-size: 14px;
  line-height: 1.6;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.artifact-row__actions {
  display: flex;
  flex: none;
  flex-wrap: wrap;
  justify-content: flex-end;
  gap: 6px;
}

.artifact-row .btn {
  flex: none;
}

.detail-actions {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 10px;
  margin-top: 28px;
}

.mini-note {
  display: block;
  margin-top: 10px;
  color: var(--muted);
  font-size: 15px;
  line-height: 1.75;
}

@media (max-width: 1020px) {
  .detail-head {
    grid-template-columns: minmax(0, 1fr);
    align-items: stretch;
    gap: 16px;
  }

  .head-pills {
    max-width: none;
  }

  .head-pills {
    flex-direction: row;
    flex-wrap: wrap;
    align-items: center;
  }

  .meta-strip {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .meta-strip__cell:nth-child(2) {
    border-right: 0;
  }

  .meta-strip__cell:nth-child(-n + 2) {
    border-bottom: 1px solid var(--line);
  }

  .meta-strip__cell:nth-child(3) {
    padding-left: 0;
  }

  .overview-grid,
  .candidate-body {
    grid-template-columns: minmax(0, 1fr);
  }

  .fact-grid--four {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .coverage-grid {
    grid-template-columns: minmax(0, 1fr);
  }

  .check-row__id {
    width: 90px;
  }
}

@media (max-width: 720px) {
  .section-head__meta {
    max-width: 100%;
  }

  .section-nav {
    margin: 0 -16px;
    padding: 9px 16px 8px;
  }

  .section-head {
    align-items: flex-start;
    flex-direction: column;
    gap: 7px;
  }

  .section-head__meta {
    text-align: left;
  }

  .section-head__title {
    font-size: 30px;
  }

  .coverage-types__grid,
  .reserved-grid {
    grid-template-columns: minmax(0, 1fr);
  }

  .reserved-grid--wide {
    grid-template-columns: minmax(0, 1fr);
  }

  .flag-grid {
    grid-template-columns: minmax(0, 1fr);
  }

  .check-row {
    flex-wrap: wrap;
  }

  .check-row__id {
    width: 100%;
  }

  .check-row .pill {
    margin-left: auto;
  }

  .artifact-row {
    align-items: flex-start;
  }

  .outcome-grid {
    grid-template-columns: minmax(0, 1fr);
  }

  .outcome-card__value {
    font-size: 36px;
  }

  .sequence-head {
    flex-direction: column;
  }

  .sequence-head > .pill {
    margin-top: 0;
  }

  .artifact-row {
    flex-wrap: wrap;
  }

  .artifact-row__actions {
    width: 100%;
    justify-content: flex-start;
  }

  .detail-actions {
    flex-direction: column-reverse;
  }

  .detail-actions .btn {
    width: 100%;
  }
}

@media (max-width: 520px) {
  /* LT-25: mobile kv-row stacks and wraps long bilingual labels. */
  .kv-row {
    flex-direction: column;
    align-items: flex-start;
    gap: 3px;
  }

  .kv-row__k {
    flex: none;
    width: auto;
    max-width: 100%;
    overflow-wrap: anywhere;
    word-break: break-word;
  }

  .kv-row__v {
    max-width: 100%;
    text-align: left;
    white-space: normal;
    overflow-wrap: anywhere;
    word-break: break-word;
  }

  .meta-strip {
    grid-template-columns: minmax(0, 1fr);
  }

  .meta-strip__cell {
    padding: 10px 0;
    border-right: 0;
    border-bottom: 1px solid var(--line);
  }

  .meta-strip__cell:last-child {
    border-bottom: 0;
  }

  .meta-strip__cell:nth-child(2) {
    border-bottom: 1px solid var(--line);
  }

  .fact-grid--four {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .coverage-card__triple {
    font-size: 26px;
  }

  .node-grid {
    grid-template-columns: minmax(0, 1fr);
  }
}

/* ---------- LT-WO-14 replay / five-state / Oracle evidence ---------- */
.lead-sm {
  display: block;
  margin-top: 8px;
  color: var(--ink-2);
  font-size: 16px;
  line-height: 1.8;
}

.fact__note {
  display: block;
  margin-top: 4px;
  color: var(--muted);
  font-family: var(--mono);
  font-size: 14px;
  line-height: 1.65;
  word-break: break-word;
}

.fact__v--wrap {
  font-size: 14px;
  line-height: 1.6;
  word-break: break-all;
}

.replay-health,
.replay-action {
  margin-top: 14px;
}

.replay-health .fact-grid,
.replay-action .fact-grid {
  margin-top: 8px;
}

.replay-health .kv-list {
  margin-top: 9px;
  border-top: 1px solid var(--line);
}

.replay-action__row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 9px;
  margin-top: 13px;
}

.replay-action__row .btn[disabled] {
  cursor: not-allowed;
  opacity: 0.46;
}

.replay-poll-note {
  color: var(--amber-strong);
  font-family: var(--mono);
  font-size: 14px;
}

.replay-notice {
  display: flex;
  flex-direction: column;
  gap: 4px;
  margin-top: 12px;
  padding: 11px 12px;
  border: 1px solid #c6d8ca;
  border-left: 3px solid var(--moss);
  border-radius: 2px;
  background: rgba(226, 236, 228, 0.52);
}

.replay-notice__code {
  color: var(--moss);
  font-family: var(--mono);
  font-size: 14px;
  font-weight: 700;
  letter-spacing: 0.05em;
}

.replay-notice__text {
  color: var(--ink-2);
  font-size: 15px;
  line-height: 1.7;
  word-break: break-word;
}

.replay-notice__details {
  display: block;
  overflow: auto;
  max-height: 150px;
  color: var(--muted);
  font-family: var(--mono);
  font-size: 14px;
  line-height: 1.65;
  white-space: pre-wrap;
  word-break: break-word;
}

.replay-error {
  margin-top: 12px;
  border-left-color: var(--red);
  background: rgba(243, 224, 219, 0.42);
}

.poll-log {
  display: flex;
  flex-direction: column;
  gap: 3px;
  margin-top: 12px;
  padding: 10px 12px;
  border: 1px dashed var(--line-strong);
  border-radius: 2px;
  background: rgba(255, 253, 248, 0.7);
}

.poll-log__line {
  display: block;
  color: var(--muted);
  font-family: var(--mono);
  font-size: 14px;
  line-height: 1.65;
  word-break: break-all;
}

.replay-stages {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 10px;
  margin-top: 14px;
}

.replay-stage {
  display: flex;
  flex-direction: column;
  gap: 3px;
  padding: 12px 13px;
  border: 1px solid var(--line);
  border-radius: 2px;
  background: rgba(251, 249, 243, 0.72);
}

.replay-stage--reached {
  border-color: #b8cfbf;
  background: rgba(226, 236, 228, 0.4);
}

.replay-stage--active {
  border-color: #dec19d;
  background: rgba(241, 223, 197, 0.4);
}

.replay-stage__state {
  color: var(--ink);
  font-family: var(--mono);
  font-size: 15px;
  font-weight: 700;
  letter-spacing: 0.04em;
}

.replay-stage__label {
  color: var(--muted);
  font-size: 15px;
}

.replay-stage .pill {
  align-self: flex-start;
  margin-top: 3px;
}

.replay-verdict-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-top: 10px;
}

.replay-verdict-head__label {
  color: var(--ink);
  font-size: 16px;
  font-weight: 600;
}

.replay-verdict-head .mini-note {
  flex-basis: 100%;
  margin-top: 0;
}

.replay-panel > .flag-grid {
  margin-top: 10px;
}

.oracle-evidence {
  margin-top: 15px;
  padding: 15px;
  border: 1px solid var(--line);
  border-radius: 2px;
  background: var(--surface);
}

.oracle-evidence > .card__head {
  margin-bottom: 10px;
}

.oracle-evidence > .mini-label {
  display: block;
  margin-top: 15px;
}

.oracle-evidence .fact-grid {
  margin-top: 6px;
}

.violation-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
  margin-top: 8px;
}

.violation-card {
  padding: 13px;
  border: 1px solid var(--line);
  border-left: 3px solid var(--red);
  border-radius: 2px;
  background: var(--surface-strong);
}

.violation-card__head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 7px;
  margin-bottom: 9px;
}

.violation-card__no {
  color: var(--red);
  font-family: var(--mono);
  font-size: 15px;
  font-weight: 700;
}

.violation-grid {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: 9px 14px;
}

.violation-field {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.violation-field__k {
  color: var(--muted);
  font-family: var(--mono);
  font-size: 14px;
  letter-spacing: 0.04em;
}

.violation-field__v {
  color: var(--ink);
  font-family: var(--mono);
  font-size: 15px;
  line-height: 1.6;
  word-break: break-all;
}

.violation-context {
  display: flex;
  flex-direction: column;
  gap: 3px;
  margin-top: 10px;
  padding: 9px 10px;
  border: 1px dashed var(--line);
  border-radius: 2px;
  background: rgba(242, 237, 227, 0.55);
}

.violation-context__k {
  color: var(--muted);
  font-family: var(--mono);
  font-size: 14px;
  letter-spacing: 0.04em;
}

.violation-context__v {
  color: var(--ink-2);
  font-size: 15px;
  line-height: 1.7;
}

.evidence-link-row {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin-top: 10px;
}

.evidence-link {
  display: inline-block;
  max-width: 100%;
  margin: 0;
  padding: 6px 9px;
  border: 1px solid var(--line-strong);
  border-radius: 2px;
  background: rgba(255, 253, 248, 0.85);
  color: var(--amber-strong);
  font-family: var(--mono);
  font-size: 14px;
  line-height: 1.5;
  text-align: left;
  word-break: break-all;
}

.evidence-link--static {
  cursor: default;
}

.evidence-preview {
  margin-top: 12px;
  padding: 11px;
  border: 1px solid var(--line);
  border-radius: 2px;
  background: rgba(242, 237, 227, 0.42);
}

.evidence-preview__head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.evidence-preview__k {
  color: var(--ink-2);
  font-family: var(--mono);
  font-size: 14px;
  font-weight: 700;
  word-break: break-all;
}

.evidence-preview__image {
  display: block;
  width: 100%;
  max-width: 420px;
  margin-top: 9px;
  border: 1px solid var(--line);
}

.evidence-preview__text {
  display: block;
  overflow: auto;
  max-height: 280px;
  margin-top: 8px;
  padding: 9px;
  border: 1px solid var(--line);
  border-radius: 2px;
  background: var(--code-bg);
  color: var(--code-ink);
  font-family: var(--mono);
  font-size: 14px;
  line-height: 1.65;
  white-space: pre-wrap;
  word-break: break-word;
}

.replay-groups {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 10px;
  margin-top: 14px;
}

.replay-group {
  padding: 11px;
  border: 1px solid var(--line);
  border-radius: 2px;
  background: rgba(251, 249, 243, 0.72);
}

.replay-group__head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}

.replay-group__text {
  display: block;
  overflow: auto;
  max-height: 190px;
  margin-top: 7px;
  padding: 8px;
  border: 1px solid var(--line);
  border-radius: 2px;
  background: var(--code-bg);
  color: var(--code-ink);
  font-family: var(--mono);
  font-size: 14px;
  line-height: 1.65;
  white-space: pre-wrap;
  word-break: break-word;
}

.replay-screenshot {
  margin-top: 14px;
  padding: 11px;
  border: 1px solid var(--line);
  border-radius: 2px;
  background: rgba(251, 249, 243, 0.72);
}

.replay-screenshot__head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
}

.replay-screenshot__head .mini-label {
  flex: 1 1 100%;
  margin-bottom: 2px;
}

.replay-screenshot__image {
  display: block;
  width: 100%;
  max-width: 420px;
  margin-top: 9px;
  border: 1px solid var(--line-strong);
}

.evidence-file-list {
  overflow: auto;
  max-height: 290px;
  margin-top: 7px;
  border-top: 1px solid var(--line);
}

.evidence-file-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 8px 0;
  border-bottom: 1px solid var(--line);
}

.evidence-file-row__body {
  display: flex;
  flex: 1 1 auto;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}

.evidence-file-row__path {
  display: block;
  overflow: hidden;
  color: var(--ink);
  font-family: var(--mono);
  font-size: 14px;
  font-weight: 700;
  line-height: 1.5;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.evidence-file-row__meta {
  display: block;
  overflow: hidden;
  color: var(--muted);
  font-family: var(--mono);
  font-size: 14px;
  line-height: 1.55;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.evidence-file-row .btn {
  flex: none;
}

@media (max-width: 720px) {
  .replay-stages {
    grid-template-columns: repeat(3, minmax(0, 1fr));
  }

  .violation-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .replay-groups {
    grid-template-columns: minmax(0, 1fr);
  }

  .evidence-file-row {
    flex-wrap: wrap;
  }

  .evidence-file-row__body {
    flex-basis: 100%;
  }
}

@media (max-width: 520px) {
  .replay-stages {
    grid-template-columns: minmax(0, 1fr);
  }

  .replay-action__row .btn {
    flex: 1 1 100%;
  }

  .violation-grid {
    grid-template-columns: repeat(2, minmax(0, 1fr));
  }

  .violation-card {
    padding: 11px;
  }

  .oracle-evidence {
    padding: 12px;
  }
}

/* LT-WO-17B / LT17A-UI-02/03: mobile-readable long strings without page overflow.
   - screenshot caption / hash / long notes wrap anywhere (no clipping);
   - launch_options JSON in .fact__v--wrap wraps instead of being ellipsized;
   - section tabs remain a horizontal scroller inside .section-nav (page itself stays 390/360 wide);
   - containers get min-width:0 so their children can shrink/wrap. */
@media (max-width: 720px) {
  .page,
  .section,
  .replay-panel,
  .oracle-evidence,
  .replay-screenshot,
  .evidence-preview {
    min-width: 0;
    max-width: 100%;
  }

  .mini-note {
    min-width: 0;
    max-width: 100%;
    overflow-wrap: anywhere;
    word-break: break-word;
    white-space: normal;
  }

  .fact__v--wrap {
    overflow: visible;
    text-overflow: clip;
    white-space: normal;
    overflow-wrap: anywhere;
    word-break: break-all;
  }

  .section-nav {
    max-width: calc(100% + 32px);
    overflow-x: auto;
    overscroll-behavior-x: contain;
  }

  .oracle-evidence > .card__head {
    flex-wrap: wrap;
    gap: 8px;
  }

  .evidence-link-row {
    min-width: 0;
    max-width: 100%;
  }

  .evidence-link {
    overflow-wrap: anywhere;
    word-break: break-all;
  }
}

/* LT-25: mobile mock-banner wraps bilingual note safely. */
@media (max-width: 720px) {
  .mock-banner {
    flex-wrap: wrap;
    align-items: flex-start;
  }

  .mock-banner > uni-text {
    min-width: 0;
    max-width: 100%;
    overflow-wrap: anywhere;
    word-break: break-word;
  }

  .mock-banner > .pill {
    flex: none;
  }
}

/* LT-25B detail header: calm desktop title + readable line length. */
.display-title--compact {
  font-size: 34px;
  line-height: 1.25;
}

@media (max-width: 620px) {
  .display-title--compact {
    font-size: 28px;
    line-height: 1.3;
  }

  .detail-head .eyebrow {
    font-size: 12px;
    letter-spacing: 0.04em;
  }

  .head-pills .pill {
    flex: 0 0 auto;
    white-space: nowrap;
  }
}
</style>
