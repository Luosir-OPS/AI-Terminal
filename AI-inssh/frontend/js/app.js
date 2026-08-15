/* ═══════════════════════════════════════════════════════════
 * app.js — 主控：标签页管理 / 分栏 / 状态栏 / 事件分发
 * ═══════════════════════════════════════════════════════════ */
'use strict';

window.AppCfg = { app: { auto_troubleshoot: true, confirm_medium: true }, ai: {} };

const App = {
  tabs: [],            // {sid, meta, ts: TermSession, tabEl, connected}
  activeSid: null,

  init() {
    this.el = {
      tabs: document.getElementById('tabs'),
      tabHint: document.getElementById('tab-hint'),
      chatPanel: document.getElementById('chat-panel'),
      splitter: document.getElementById('splitter'),
      terminal: document.getElementById('terminal'),
      placeholder: document.getElementById('term-placeholder'),
      termTitle: document.getElementById('term-title'),
      statusDot: document.getElementById('status-dot'),
      statusText: document.getElementById('status-text'),
      statusDevice: document.getElementById('status-device'),
      statusAI: document.getElementById('status-ai'),
      errorBadge: null,
    };

    // 事件绑定
    document.getElementById('btn-connect').addEventListener('click', () => Conn.open());
    document.getElementById('tab-add').addEventListener('click', () => Conn.open());
    document.getElementById('btn-ai-settings').addEventListener('click', () => Conn.openAISettings());
    document.getElementById('btn-toggle-chat').addEventListener('click', () => this.toggleChat());
    document.getElementById('btn-copy').addEventListener('click', () => this.copySelection());
    document.getElementById('btn-explain-sel').addEventListener('click', () => this.explainSelection());
    document.getElementById('btn-reconnect').addEventListener('click', () => this.reconnectActive());
    document.getElementById('btn-disconnect').addEventListener('click', () => this.disconnectActive());

    // 自动排错开关
    document.getElementById('auto-fix').addEventListener('change', (e) => {
      AppCfg.app.auto_troubleshoot = e.target.checked;
      API.saveConfig({ app: { auto_troubleshoot: e.target.checked } }).catch(() => {});
      toast(e.target.checked ? '已开启自动排错' : '已关闭自动排错', 'info', 1500);
    });

    // 键盘快捷键
    document.addEventListener('keydown', (e) => {
      if (e.ctrlKey && e.key === 'n') { e.preventDefault(); Conn.open(); }
    });

    // AI 设置更新
    window.addEventListener('cfg-updated', () => this.loadCfg());

    // 初始化 AI 聊天面板（绑定模式按钮/发送/输入事件，缓存 DOM）
    Chat.init();

    // 连接回调
    Conn.onConnected = (sid, meta) => this.addTab(sid, meta);
    Chat.onSendCommand = (cmd) => this.sendToActive(cmd);

    // 分栏拖拽
    this.initSplitter();

    // 状态栏时钟
    setInterval(() => {
      const c = document.getElementById('status-clock');
      if (c) c.textContent = new Date().toLocaleTimeString('zh-CN', { hour12: false });
    }, 1000);

    this.loadCfg();
    this.refreshStatus();
  },

  /* ── 配置 ─────────────────────────────────────── */
  async loadCfg() {
    try {
      const cfg = await API.getConfig();
      AppCfg = cfg;
      document.getElementById('auto-fix').checked = cfg.app.auto_troubleshoot !== false;
      const ai = cfg.ai || {};
      this.el.statusAI.textContent = 'AI: ' + (ai.model || '未配置');
    } catch (e) { /* backend 未就绪 */ }
  },

  /* ── 标签页 ───────────────────────────────────── */
  addTab(sid, meta) {
    // 同一主机去重：已有则激活
    const dup = this.tabs.find(t => t.meta.host === meta.host && t.connected !== false);
    if (dup && dup.sid !== sid) {
      // 仍旧建新 tab（多会话），不特殊处理
    }

    const tabEl = document.createElement('div');
    tabEl.className = 'tab';
    tabEl.innerHTML = `<span class="dot off"></span><span class="tab-host">${escapeHtml(meta.title)}</span><span class="tab-x">✕</span>`;
    tabEl.addEventListener('click', () => this.activate(sid));
    tabEl.querySelector('.tab-x').addEventListener('click', (e) => {
      e.stopPropagation();
      this.closeTab(sid);
    });
    this.el.tabs.appendChild(tabEl);

    const ts = new TermSession(sid, meta, {
      onRisk: (cmd, risk, source) => this.onRisk(sid, cmd, risk, source),
      onError: (cmd, error) => this.onTermError(sid, cmd, error),
      onDetect: (ctx) => this.onDetect(sid, ctx),
      onAIError: (payload) => this.onAIError(sid, payload),
      onClosed: (reason) => this.onClosed(sid, reason),
      onStatus: () => { if (this.activeSid === sid) this.refreshStatus(); },
    });
    this.tabs.push({ sid, meta, ts, tabEl, connected: false });
    this.el.tabHint.style.display = 'none';
    this.activate(sid);
    this.refreshStatus();
  },

  activeTab() {
    return this.tabs.find(t => t.sid === this.activeSid) || null;
  },

  activate(sid) {
    this.activeSid = sid;
    const tab = this.tabs.find(t => t.sid === sid);
    if (!tab) return;
    this.tabs.forEach(t => t.tabEl.classList.toggle('active', t.sid === sid));

    this.el.terminal.innerHTML = '';
    this.el.placeholder.classList.add('hidden');
    const host = document.createElement('div');
    host.style.cssText = 'height:100%;width:100%';
    this.el.terminal.appendChild(host);
    if (!tab.ts.term) tab.ts.open(host);
    else host.appendChild(tab.ts.term.element);

    this.el.termTitle.textContent = tab.meta.username + '@' + tab.meta.host + ':' + tab.meta.port;
    this.refreshStatus();

    // 同步设备上下文到聊天面板
    if (tab.ts.ctx) Chat.setDevice(tab, tab.ts.ctx);
    else Chat.setDevice(tab, null);
  },

  async closeTab(sid) {
    const tab = this.tabs.find(t => t.sid === sid);
    if (!tab) return;
    this.tabs = this.tabs.filter(t => t.sid !== sid);
    tab.tabEl.remove();
    tab.ts.dispose();
    try { await API.disconnect(sid); } catch (e) { /* noop */ }
    if (this.activeSid === sid) {
      this.activeSid = null;
      const next = this.tabs[this.tabs.length - 1];
      if (next) this.activate(next.sid);
      else {
        this.el.terminal.innerHTML = '';
        this.el.placeholder.classList.remove('hidden');
        this.el.termTitle.textContent = '未连接终端';
        Chat.setDevice(null, null);
      }
    }
    if (!this.tabs.length) this.el.tabHint.style.display = '';
    this.refreshStatus();
  },

  reconnectActive() {
    const tab = this.activeTab();
    if (!tab) return;
    const { host, port, username } = tab.meta;
    API.connect({ host, port, username, password: tab.meta.password || '',
                  key_file: tab.meta.key_file || '', key_data: tab.meta.key_data || '' })
      .then((res) => {
        // 复用 tab：替换 sid
        const oldSid = tab.sid;
        tab.sid = res.session_id;
        tab.connected = false;
        try { API.disconnect(oldSid); } catch (e) { /* noop */ }
        tab.ts = new TermSession(res.session_id, tab.meta, tab.ts.events);
        this.activate(res.session_id);
        toast('✅ 已重新连接 ' + host, 'ok');
      })
      .catch((e) => toast('重连失败: ' + e.message, 'error'));
  },

  async disconnectActive() {
    const tab = this.activeTab();
    if (!tab) return;
    try { await API.disconnect(tab.sid); } catch (e) { /* noop */ }
    this.closeTab(tab.sid);
  },

  /* ── 终端事件 ─────────────────────────────────── */
  onRisk(sid, cmd, risk, source) {
    Safety.showRiskModal({
      cmd, risk, source, sessionId: sid,
      onConfirm: () => {
        const tab = this.tabs.find(t => t.sid === sid);
        if (tab && tab.ts) tab.ts._send({ type: 'exec', cmd, source, confirm: true });
      },
      onCancel: () => {
        const tab = this.tabs.find(t => t.sid === sid);
        if (tab && tab.ts) tab.ts._send({ type: 'input', data: '\x15' });
      },
    });
  },

  onTermError(sid, cmd, error) {
    if (this.activeSid !== sid) return;
    this.showErrorBadge(cmd, error);
  },

  onDetect(sid, ctx) {
    const tab = this.tabs.find(t => t.sid === sid);
    if (!tab) return;
    tab.ts.ctx = ctx;
    tab.connected = true;
    const dot = tab.tabEl.querySelector('.dot');
    if (dot) { dot.classList.remove('off'); dot.classList.add('on'); }
    if (this.activeSid === sid) {
      Chat.setDevice(tab, ctx);
      this.el.statusDevice.textContent = '设备: ' +
        [ctx.vendor, ctx.os, ctx.platform, ctx.version].filter(x => x && x !== '未知').join(' ') || ctx.vendor;
      toast('🖧 已识别设备: ' + ctx.vendor + ' ' + ctx.os, 'ok', 2500);
    }
    this.refreshStatus();
  },

  onAIError(sid, payload) {
    if (this.activeSid !== sid) return;
    Chat.addTroubleshootCard(payload);
    this.hideErrorBadge();
  },

  onClosed(sid, reason) {
    const tab = this.tabs.find(t => t.sid === sid);
    if (!tab) return;
    tab.connected = false;
    const dot = tab.tabEl.querySelector('.dot');
    if (dot) { dot.classList.remove('on'); dot.classList.add('err'); }
    if (this.activeSid === sid) {
      this.refreshStatus();
      toast('⚠ ' + reason, 'warn', 3000);
    }
  },

  /* ── 终端错误角标 ─────────────────────────────── */
  showErrorBadge(cmd, error) {
    let badge = this.el.errorBadge;
    if (!badge) {
      badge = document.createElement('div');
      badge.id = 'term-error-badge';
      badge.addEventListener('click', () => {
        if (this.activeTab() && this.activeTab().ts.lastError) {
          const le = this.activeTab().ts.lastError;
          // 手动触发排错（走结构化排错：命令 + 报错 + 输出上下文）
          Chat.addSystem('已从终端抓取报错，交给 AI 分析…');
          Chat.mode = 'troubleshoot';
          document.querySelectorAll('.mode-btn').forEach(b =>
            b.classList.toggle('active', b.dataset.mode === 'troubleshoot'));
          Chat._updatePlaceholder();
          Chat.sendTroubleshoot(le.cmd, le.error, le.output);
          this.hideErrorBadge();
        }
      });
      document.getElementById('term-area').appendChild(badge);
      this.el.errorBadge = badge;
    }
    badge.textContent = '⚠ 终端报错 · 点击 AI 排错 (' + escapeHtml(String(error).slice(0, 40)) + ')';
    badge.classList.add('show');
  },

  hideErrorBadge() {
    if (this.el.errorBadge) this.el.errorBadge.classList.remove('show');
  },

  /* ── 工具栏动作 ───────────────────────────────── */
  copySelection() {
    const tab = this.activeTab();
    if (!tab || !tab.ts.term) return;
    const sel = tab.ts.term.getSelection();
    if (sel) {
      navigator.clipboard.writeText(sel).then(
        () => toast('已复制选中内容', 'ok', 1200),
        () => toast('复制失败（浏览器限制）', 'error', 2000));
    } else {
      toast('终端中没有选中内容', 'info', 1500);
    }
  },

  explainSelection() {
    const tab = this.activeTab();
    if (!tab || !tab.ts.term) return;
    const sel = tab.ts.term.getSelection().trim();
    if (!sel) { toast('请先在终端中选中命令文本', 'info', 1800); return; }
    // 截取第一行作为命令
    const cmd = sel.split(/\n/)[0].trim();
    document.querySelectorAll('.mode-btn').forEach(b =>
      b.classList.toggle('active', b.dataset.mode === 'explain'));
    Chat.mode = 'explain';
    Chat._updatePlaceholder();
    Chat.send(cmd);
    toast('正在用 AI 解释: ' + cmd, 'info', 2000);
  },

  sendToActive(cmd) {
    const tab = this.activeTab();
    if (!tab) { toast('请先连接设备（新建连接）', 'warn'); return; }
    if (!tab.connected) { toast('会话尚未就绪，请稍候', 'warn'); return; }
    tab.ts.execCommand(cmd);
    toast('⏎ 已发送: ' + cmd, 'ok', 1800);
  },

  /* ── 分栏 ─────────────────────────────────────── */
  initSplitter() {
    const splitter = this.el.splitter;
    const panel = this.el.chatPanel;
    let dragging = false;
    splitter.addEventListener('mousedown', (e) => {
      dragging = true;
      splitter.classList.add('dragging');
      document.body.style.cursor = 'col-resize';
      document.body.style.userSelect = 'none';
      e.preventDefault();
    });
    document.addEventListener('mousemove', (e) => {
      if (!dragging) return;
      const rect = document.getElementById('main').getBoundingClientRect();
      let w = e.clientX - rect.left;
      const max = rect.width * 0.65;
      w = Math.max(280, Math.min(w, max));
      panel.style.width = w + 'px';
      const tab = this.activeTab();
      if (tab && tab.ts && tab.ts.fit) setTimeout(() => { try { tab.ts.fit.fit(); } catch (err) {} }, 30);
    });
    document.addEventListener('mouseup', () => {
      if (!dragging) return;
      dragging = false;
      splitter.classList.remove('dragging');
      document.body.style.cursor = '';
      document.body.style.userSelect = '';
    });
  },

  toggleChat() {
    const panel = this.el.chatPanel;
    const collapsed = panel.classList.toggle('collapsed');
    document.getElementById('btn-toggle-chat').textContent = collapsed ? '◨ AI 面板' : '◧ AI 面板';
    const tab = this.activeTab();
    if (tab && tab.ts && tab.ts.fit) setTimeout(() => { try { tab.ts.fit.fit(); } catch (err) {} }, 80);
  },

  /* ── 状态栏 ───────────────────────────────────── */
  refreshStatus() {
    const tab = this.activeTab();
    if (!tab) {
      this.el.statusDot.className = 'status-dot off';
      this.el.statusText.textContent = '未连接';
      return;
    }
    if (tab.connected) {
      this.el.statusDot.className = 'status-dot on';
      this.el.statusText.textContent = '已连接 ' + tab.meta.username + '@' + tab.meta.host;
    } else {
      this.el.statusDot.className = 'status-dot err';
      this.el.statusText.textContent = '会话建立中… ' + tab.meta.host;
    }
  },
};

document.addEventListener('DOMContentLoaded', () => App.init());
