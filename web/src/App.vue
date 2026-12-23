<script>
export default {
  onLaunch() {
    // Data comes exclusively from the local API; there is no external service
    // bootstrap, real-model bootstrap, or device bootstrap in this app.
    console.info('[LLM-TR] H5 app launched; data source: local API (offline validation + replay/Oracle verdict from API).')
  },
}
</script>

<style>
:root,
page {
  --ink: #18222c;
  --ink-2: #34414d;
  --muted: #707871;
  --paper: #f2ede3;
  --paper-deep: #e9e2d4;
  --surface: #fbf9f3;
  --surface-strong: #fffdf8;
  --line: #d8d0c0;
  --line-strong: #b7ad9b;
  --amber: #b96c18;
  --amber-strong: #96530d;
  --amber-soft: #f1dfc5;
  --moss: #416754;
  --moss-soft: #e2ece4;
  --red: #a34b39;
  --red-soft: #f3e0db;
  --navy: #111a24;
  --navy-soft: #1b2733;
  --code-bg: #101b26;
  --code-ink: #ebe4d4;
  --mono: 'JetBrains Mono', 'Cascadia Mono', 'SFMono-Regular', Consolas, 'Liberation Mono', monospace;
  --sans: 'IBM Plex Sans', 'Noto Sans SC', 'Microsoft YaHei', 'PingFang SC', 'Segoe UI', sans-serif;
  --serif: 'Noto Serif SC', 'Source Han Serif SC', 'Songti SC', 'STSong', 'SimSun', Georgia, serif;
  --shadow: 4px 4px 0 rgba(24, 34, 44, 0.07);
}

page {
  background-color: var(--paper);
  color: var(--ink);
  font-family: var(--sans);
  font-size: 18px;
  line-height: 1.65;
  overflow-wrap: break-word;
  -webkit-font-smoothing: antialiased;
}

view,
text,
button,
scroll-view,
uni-input,
uni-button,
input {
  box-sizing: border-box;
}

/* LT-25B: uni-text defaults to pre-line in the H5 runtime; use normal wrapping
   unless a component explicitly opts into pre-line/pre-wrap. */
uni-text {
  white-space: normal;
}

button,
uni-button {
  margin: 0;
  padding: 0;
  border: 0;
  border-radius: 0;
  background: transparent;
  color: inherit;
  font: inherit;
  line-height: inherit;
  text-align: inherit;
  overflow: visible;
}

button::after,
uni-button::after {
  display: none !important;
  border: 0 !important;
  content: none !important;
}

/* ---------- layout ---------- */
.shell {
  width: 100%;
  max-width: 1280px;
  margin: 0 auto;
  padding: 32px 32px 64px;
}

.mono {
  font-family: var(--mono);
}

.eyebrow {
  display: block;
  margin-bottom: 12px;
  color: var(--amber-strong);
  font-family: var(--mono);
  font-size: 13px;
  font-weight: 700;
  letter-spacing: 0.08em;
  line-height: 1.6;
}

.lead .mono {
  font-size: 16px;
  letter-spacing: 0;
}

.display-title {
  display: block;
  margin: 0;
  color: var(--ink);
  font-family: var(--serif);
  font-size: 42px;
  font-weight: 600;
  letter-spacing: -0.015em;
  line-height: 1.22;
}

.display-title--compact {
  font-size: 34px;
  letter-spacing: -0.01em;
  line-height: 1.25;
}

.title-en {
  display: block;
  margin-top: 10px;
  color: var(--muted);
  font-family: var(--mono);
  font-size: 15px;
  font-weight: 500;
  letter-spacing: 0.04em;
  line-height: 1.5;
}

.lead {
  display: block;
  max-width: 780px;
  margin-top: 18px;
  color: var(--ink-2);
  font-size: 18px;
  line-height: 1.75;
  overflow-wrap: break-word;
  word-break: normal;
  line-break: strict;
}

/* ---------- controls ---------- */
.btn {
  display: inline-flex;
  box-sizing: border-box;
  align-items: center;
  justify-content: center;
  min-height: 42px;
  margin: 0;
  padding: 0 18px;
  border: 1px solid var(--ink);
  border-radius: 2px;
  font-family: var(--mono);
  font-size: 15px;
  font-weight: 700;
  letter-spacing: 0.06em;
  line-height: 1.3;
  text-align: center;
  max-width: 100%;
  white-space: normal;
  overflow-wrap: anywhere;
  transition: background-color 0.16s ease, color 0.16s ease, border-color 0.16s ease, transform 0.16s ease;
}

.btn:active {
  transform: translateY(1px);
}

.btn--dark {
  background: var(--ink);
  color: #f8f3e8;
}

.btn--amber {
  border-color: var(--amber);
  background: var(--amber);
  color: #fffaf1;
}

.btn--ghost {
  border-color: var(--line-strong);
  background: transparent;
  color: var(--ink);
}

.btn--block {
  width: 100%;
}

.btn--small {
  min-height: 34px;
  padding: 0 13px;
  font-size: 14px;
}

.btn.is-disabled {
  border-color: var(--line);
  background: var(--paper-deep);
  color: var(--muted);
  cursor: not-allowed;
}

.text-btn {
  display: inline-flex;
  align-items: center;
  min-height: 28px;
  margin: 0;
  padding: 0;
  border: 0;
  border-bottom: 1px solid var(--line-strong);
  border-radius: 0;
  background: transparent;
  color: var(--ink-2);
  font-family: var(--mono);
  font-size: 14px;
  letter-spacing: 0.05em;
  line-height: 1.2;
}

/* ---------- labels / status ---------- */
.pill {
  display: inline-flex;
  box-sizing: border-box;
  align-items: center;
  min-height: 22px;
  padding: 2px 8px;
  border: 1px solid transparent;
  border-radius: 999px;
  font-family: var(--mono);
  font-size: 14px;
  font-weight: 700;
  letter-spacing: 0.07em;
  line-height: 1.35;
  max-width: 100%;
  white-space: normal;
  text-align: left;
  overflow-wrap: anywhere;
}

.pill--pending {
  border-color: var(--line);
  background: var(--paper-deep);
  color: var(--muted);
}

.pill--outline {
  border-color: var(--line-strong);
  background: transparent;
  color: var(--ink-2);
}

.pill--ok {
  border-color: #bfd2c4;
  background: var(--moss-soft);
  color: var(--moss);
}

.pill--warn {
  border-color: #e1c9a7;
  background: var(--amber-soft);
  color: var(--amber-strong);
}

.pill--danger {
  border-color: #e3bdb3;
  background: var(--red-soft);
  color: var(--red);
}

.pill--dark {
  border-color: var(--navy);
  background: var(--navy);
  color: #f6f0e4;
}

/* ---------- cards ---------- */
.card {
  padding: 22px;
  border: 1px solid var(--line);
  border-radius: 3px;
  background: var(--surface);
  box-shadow: var(--shadow);
}

.card__head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  margin-bottom: 18px;
}

.card__heading {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.card__label {
  display: block;
  color: var(--amber-strong);
  font-family: var(--mono);
  font-size: 14px;
  font-weight: 700;
  letter-spacing: 0.12em;
  line-height: 1.5;
}

.card__title {
  display: block;
  color: var(--ink);
  font-family: var(--serif);
  font-size: 26px;
  font-weight: 600;
  letter-spacing: -0.01em;
  line-height: 1.35;
}

.card__note {
  display: block;
  color: var(--muted);
  font-size: 15px;
  line-height: 1.7;
}

/* ---------- banners / labels ---------- */
.notice {
  display: flex;
  align-items: flex-start;
  gap: 12px;
  padding: 13px 15px;
  border: 1px solid var(--line);
  border-left: 3px solid var(--amber);
  border-radius: 2px;
  background: rgba(251, 249, 243, 0.7);
  color: var(--ink-2);
  font-size: 15px;
  line-height: 1.7;
}

.notice__tag {
  flex: none;
  margin-top: 2px;
  color: var(--amber-strong);
  font-family: var(--mono);
  font-size: 14px;
  font-weight: 700;
  letter-spacing: 0.1em;
}

.mini-label {
  display: block;
  color: var(--muted);
  font-family: var(--mono);
  font-size: 14px;
  font-weight: 700;
  letter-spacing: 0.11em;
  line-height: 1.5;
}

.mini-note {
  display: block;
  color: var(--muted);
  font-size: 15px;
  line-height: 1.7;
}

.code-panel {
  display: block;
  overflow: hidden;
  padding: 16px;
  border: 1px solid #253543;
  border-radius: 2px;
  background: var(--code-bg);
  color: var(--code-ink);
  font-family: var(--mono);
  font-size: 15px;
  line-height: 1.8;
  white-space: pre-wrap;
  word-break: break-word;
}

.empty {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 16px;
  border: 1px dashed var(--line-strong);
  border-radius: 2px;
  background: rgba(242, 237, 227, 0.55);
  color: var(--muted);
  font-size: 15px;
  line-height: 1.7;
}

.empty__mark {
  flex: none;
  color: var(--line-strong);
  font-family: var(--serif);
  font-size: 28px;
  line-height: 1;
}

.footnote {
  display: flex;
  flex-wrap: wrap;
  justify-content: space-between;
  gap: 10px 18px;
  margin-top: 34px;
  padding-top: 16px;
  border-top: 1px solid var(--line);
  color: var(--muted);
  font-family: var(--mono);
  font-size: 14px;
  letter-spacing: 0.09em;
  line-height: 1.7;
  overflow-wrap: anywhere;
}

@media (max-width: 900px) {
  .display-title {
    font-size: 38px;
  }

  .display-title--compact {
    font-size: 32px;
  }
}

@media (max-width: 620px) {
  .shell {
    padding: 22px 16px 44px;
  }

  .display-title {
    font-size: 30px;
    line-height: 1.3;
  }

  .display-title--compact {
    font-size: 28px;
    line-height: 1.3;
  }

  .title-en {
    margin-top: 8px;
    font-size: 14px;
  }

  .lead {
    margin-top: 16px;
    font-size: 18px;
    line-height: 1.75;
  }

  .card {
    padding: 18px 16px;
  }

  .card__title {
    font-size: 23px;
  }

  .btn {
    min-height: 40px;
    padding: 0 14px;
  }
}

/* LT-25: long bilingual/technical labels wrap safely instead of overflowing. */
.fact__k, .kv-row__k, .card__label, .mini-label, .fact__note,
.result-key, .result-value, .state-panel__title, .state-panel__message {
  overflow-wrap: anywhere;
  word-break: break-word;
}

/* LT-25: long bilingual notice text wraps instead of widening the page. */
.notice {
  flex-wrap: wrap;
}
.notice > uni-text,
.notice > text,
.notice__text {
  min-width: 0;
  max-width: 100%;
  overflow-wrap: anywhere;
  word-break: break-word;
}
@media (max-width: 620px) {
  .notice {
    flex-direction: column;
    gap: 6px;
  }
}
</style>
