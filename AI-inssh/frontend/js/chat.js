/* ═══════════════════════════════════════════════════════════
 * chat.js — AI 对话面板：流式渲染、命令卡片、一键下发、自动排错卡片
 * ═══════════════════════════════════════════════════════════ */
'use strict';

const Chat = {
  mode: 'generate',
  busy: false,
  currentSession: null,     // 由 app 注入（活动终端会话）
  onSendCommand: null,      // app 注入：cmd -> void
  deviceLabel: '未连接设备',
  _deviceCtx: null,

  init() {
    this.el = {
      messages: document.getElementById('chat-messages'),
      input: document.getElementById('chat-input'),
      send: document.getElementById('btn-send'),
      autoFix: document.getElementById('auto-fix'),
      chip: document.getElementById('device-chip'),
      chipText: document.getElementById('device-chip-text'),
    };
    const self = this;

    // 模式切换
    document.querySelectorAll('.mode-btn').forEach(btn => {
      btn.addEventListener('click', () => {
        document.querySelectorAll('.mode-btn').forEach(b => b.classList.remove('active'));
        btn.classList.add('active');
        self.mode = btn.dataset.mode;
        self._updatePlaceholder();
        // 排错模式：自动抓取终端最近输出与命令，无需手动粘贴
        if (self.mode === 'troubleshoot') {
          setTimeout(() => self.tryAutoTroubleshoot(), 60);
        }
      });
    });

    // 发送
    const send = () => this.send();
    this.el.send.addEventListener('click', send);
    this.el.input.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
        e.preventDefault();
        send();
      }
    });
    this._updatePlaceholder();

    // 欢迎语
    this.addSystem('👋 你好，我是 AI 运维助手。描述你想做的事（如「把 G0/0/1 口设为 access 加入 vlan 10」），我会生成对应厂商命令，可一键发送到终端执行。终端报错时我也会自动分析。');
  },

  _updatePlaceholder() {
    const tips = {
      generate: '例如：把 G0/0/1 口配置为 access，加入 vlan 10；或：查看 CPU 占用最高的进程',
      chat: '自由提问，例如：这个交换机怎么配置端口镜像？',
      explain: '粘贴要解释的命令，例如：show ip route bgp',
      troubleshoot: '粘贴终端报错内容，我会分析原因并给出修复命令',
    };
    this.el.input.placeholder = tips[this.mode] || '';
  },

  /* ── 排错：自动抓取终端上下文 ──────────────────── */
  tryAutoTroubleshoot() {
    const sess = this.currentSession;
    const ts = sess && sess.ts;
    if (!ts || !ts.term) {
      this.addSystem('未连接终端。可手动粘贴报错内容后发送，或先连接设备。');
      return;
    }
    // 优先：最近一次终端报错（命令 + 报错 + 输出）
    if (ts.lastError && (ts.lastError.cmd || ts.lastError.error)) {
      this.addSystem('已自动捕获终端报错（命令：' + (ts.lastError.cmd || '未知') + '），AI 分析中…');
      this.sendTroubleshoot(ts.lastError.cmd, ts.lastError.error || ts.lastError.output, ts.lastError.output);
      return;
    }
    // 其次：最近一次命令执行结果
    if (ts.lastCmdOutput && ts.lastCmdOutput.cmd) {
      this.addSystem('已自动抓取最近命令执行结果（' + ts.lastCmdOutput.cmd + '），AI 分析中…');
      this.sendTroubleshoot(ts.lastCmdOutput.cmd, ts.lastCmdOutput.output, ts.lastCmdOutput.output);
      return;
    }
    // 最后：终端 buffer 最近 50 行
    const lastLines = this._terminalLastLines(ts, 50);
    if (lastLines && lastLines.trim().length > 3) {
      this.addSystem('已自动截取终端最近 50 行输出，AI 分析中…');
      this.sendTroubleshoot('', lastLines, lastLines);
      return;
    }
    this.addSystem('终端暂无输出可分析。请手动粘贴报错内容后发送。');
  },

  _terminalLastLines(ts, n) {
    try {
      const buf = ts.term.buffer.active;
      const total = buf.length;
      const lines = [];
      for (let i = Math.max(0, total - n); i < total; i++) {
        const l = buf.getLine(i);
        if (l) lines.push(l.translateToString(true));
      }
      return lines.join('\n');
    } catch (e) {
      return '';
    }
  },

  /* ── 排错发送（自动抓取 / 手动粘贴共用） ────────── */
  async sendTroubleshoot(command, errorText, output) {
    if (this.busy) return;
    const text = (errorText || '').trim();
    if (!text) { toast('没有可分析的报错内容', 'warn'); return; }
    // 用户侧展示抓取到的内容
    this.addUser('🔍 排错：' + (command ? '命令 [' + command + ']' : '终端输出') + '\n' + text.slice(0, 260));

    const sessionId = this.currentSession ? this.currentSession.sid : '';
    this.busy = true;
    this.el.send.disabled = true;
    this.el.send.textContent = '分析中…';

    const msgEl = this.addAI('');
    const bodyEl = msgEl.querySelector('.msg-body');
    msgEl.classList.add('typing');
    let full = '';
    let parsed = null;

    const finish = () => {
      msgEl.classList.remove('typing');
      this.busy = false;
      this.el.send.disabled = false;
      this.el.send.textContent = '发送 ⏎';
      if (!full && !parsed) bodyEl.innerHTML = '<span style="color:var(--text-faint)">（无输出）</span>';
    };

    const req = {
      mode: 'troubleshoot',
      text: text,
      command: command || text.slice(0, 120),
      session_id: sessionId,
    };
    if (output) req.last_output = output;

    await API.aiChat(req,
      (delta) => {
        full += delta;
        bodyEl.innerHTML = renderMarkdown(full) + '<span class="cursor">▋</span>';
        this._scroll();
      },
      (mode, p) => {
        parsed = p;
        this._renderParsed(bodyEl, mode, p, full);
        finish();
      },
      (errMsg) => {
        bodyEl.innerHTML = '<span style="color:#ff8d85">⚠ ' + escapeHtml(errMsg) + '</span>';
        finish();
      }
    );
    this._scroll();
  },

  /* ── 设备上下文 ─────────────────────────────────── */
  setDevice(session, ctx) {
    this.currentSession = session;
    if (ctx) {
      this._deviceCtx = ctx;
      const parts = [ctx.vendor !== '未知' ? ctx.vendor : '', ctx.os !== '未知' ? ctx.os : '',
                     ctx.platform !== '未知' ? ctx.platform : '', ctx.version !== '未知' ? ctx.version : '']
        .filter(Boolean).join(' · ');
      this.deviceLabel = (ctx.hostname && ctx.hostname !== '未知' ? ctx.hostname + '  ' : '') + (parts || '未知设备');
      this.el.chip.classList.add('on');
      this.el.chipText.textContent = this.deviceLabel;
    } else if (session && session.meta && session.meta.host) {
      // SSH 已连接但设备探测未完成：先显示主机信息，避免「未连接设备」误报
      this._deviceCtx = null;
      this.deviceLabel = session.meta.username + '@' + session.meta.host + ':' + session.meta.port;
      this.el.chip.classList.add('on');
      this.el.chipText.textContent = this.deviceLabel + '（设备识别中…）';
    } else {
      this._deviceCtx = null;
      this.deviceLabel = '未连接设备';
      this.el.chip.classList.remove('on');
      this.el.chipText.textContent = '未连接设备（AI 将按通用设备生成）';
    }
  },

  /* ── 发送 ───────────────────────────────────────── */
  async send(text) {
    if (this.busy) return;
    const content = (text !== undefined ? text : this.el.input.value).trim();
    if (!content) return;
    this.el.input.value = '';
    this.addUser(content);

    const sessionId = this.currentSession ? this.currentSession.sid : '';
    this.busy = true;
    this.el.send.disabled = true;
    this.el.send.textContent = '生成中…';

    const msgEl = this.addAI('');
    const bodyEl = msgEl.querySelector('.msg-body');
    msgEl.classList.add('typing');
    let full = '';
    let parsed = null;

    const finish = () => {
      msgEl.classList.remove('typing');
      this.busy = false;
      this.el.send.disabled = false;
      this.el.send.textContent = '发送 ⏎';
      if (!full && !parsed) bodyEl.innerHTML = '<span style="color:var(--text-faint)">（无输出）</span>';
    };

    const req = { mode: this.mode, text: content, session_id: sessionId };
    if (this.mode === 'explain' || this.mode === 'troubleshoot') req.command = content;
    // 附带最近一次终端命令执行结果，作为 AI 分析上下文
    const sess = this.currentSession;
    if (sess && sess.ts && sess.ts.lastCmdOutput) {
      req.last_output = sess.ts.lastCmdOutput.output;
    }

    await API.aiChat(req,
      (delta) => {
        full += delta;
        bodyEl.innerHTML = renderMarkdown(full) + '<span class="cursor">▋</span>';
        this._scroll();
      },
      (mode, p) => {
        parsed = p;
        this._renderParsed(bodyEl, mode, p, full);
        finish();
      },
      (errMsg) => {
        bodyEl.innerHTML = '<span style="color:#ff8d85">⚠ ' + escapeHtml(errMsg) + '</span>';
        finish();
      }
    );
    if (!this.busy && !parsed) {
      // 流结束但无 done 事件兜底
    }
    this._scroll();
  },

  /* ── 结果渲染 ───────────────────────────────────── */
  _renderParsed(bodyEl, mode, p, full) {
    if (!p || typeof p !== 'object') {
      bodyEl.innerHTML = renderMarkdown(full || '');
      return;
    }
    if (mode === 'generate') {
      const cmds = Array.isArray(p.commands) ? p.commands.filter(Boolean) : [];
      let html = '';
      if (p.explanation) html += renderMarkdown(p.explanation);
      if (cmds.length) {
        html += cmds.map(cmd => this._cmdCard(cmd, p.risk)).join('');
        html += '<button class="btn-all-send" data-all-send>⏎ 全部发送到终端（' + cmds.length + ' 条）</button>';
      } else if (full) {
        html += renderMarkdown(full);
      }
      if (p.risk_note && p.risk_note !== '无' && p.risk_note !== '') {
        html += '<div class="verify-row">⚠ ' + escapeHtml(p.risk_note) + '</div>';
      }
      if (Array.isArray(p.verify) && p.verify.length) {
        html += '<div class="verify-row">✔ 验证命令: ' +
                p.verify.map(v => '<code>' + escapeHtml(v) + '</code>').join('  ') + '</div>';
      }
      bodyEl.innerHTML = html;
      bodyEl.querySelectorAll('[data-cmd-send]').forEach(btn => {
        btn.addEventListener('click', () => this._sendCmd(btn.dataset.cmdSend));
      });
      const allBtn = bodyEl.querySelector('[data-all-send]');
      if (allBtn) allBtn.addEventListener('click', () => {
        cmds.forEach((c, i) => setTimeout(() => this._sendCmd(c), i * 350));
      });
    } else if (mode === 'troubleshoot') {
      const lvText = { high: '高危', medium: '中危', low: '低危', unknown: '未标注' };
      let html = '<div class="fix-card">';
      if (p.cause) html += '<div><b>🔍 原因：</b>' + renderMarkdown(p.cause) + '</div>';
      if (p.analysis) html += '<div style="margin-top:6px">' + renderMarkdown(p.analysis) + '</div>';
      if (Array.isArray(p.fix) && p.fix.length) {
        html += '<div style="margin-top:8px"><b>🔧 修复命令：</b></div>';
        html += p.fix.map(cmd => this._cmdCard(cmd, p.risk)).join('');
      }
      if (p.risk) {
        html += '<div style="margin-top:6px"><b>⚠ 风险等级：</b>' +
                '<span class="risk-badge ' + (['high','medium','low'].includes(p.risk) ? p.risk : 'unknown') + '">' +
                (lvText[p.risk] || p.risk) + '</span></div>';
      }
      if (p.risk_note && p.risk_note !== '无' && p.risk_note) {
        html += '<div class="verify-row">💡 操作建议：' + escapeHtml(p.risk_note) + '</div>';
      }
      // 解析失败兜底：不回显原始 JSON，原文折叠展示
      if (p.parse_failed || (!p.cause && !p.analysis && (!Array.isArray(p.fix) || !p.fix.length))) {
        html += '<div style="margin-top:8px;color:#f0a9a5">⚠ 模型输出未能结构化解析，已折叠原文，可重试。</div>';
        const raw = p.raw || full;
        if (raw && raw.trim()) {
          html += '<details style="margin-top:4px"><summary style="cursor:pointer;font-size:11px;color:var(--text-faint)">查看原始输出</summary>' +
                  '<pre style="max-height:180px;overflow:auto;font-size:11px">' + escapeHtml(raw) + '</pre></details>';
        }
      }
      html += '</div>';
      bodyEl.innerHTML = html;
      bodyEl.querySelectorAll('[data-cmd-send]').forEach(btn => {
        btn.addEventListener('click', () => this._sendCmd(btn.dataset.cmdSend));
      });
    } else if (mode === 'explain') {
      let html = '';
      if (p.purpose) html += '<div><b>📌 作用：</b>' + renderMarkdown(p.purpose) + '</div>';
      if (p.effects) html += '<div style="margin-top:6px"><b>⚙ 影响：</b>' + renderMarkdown(p.effects) + '</div>';
      if (p.risks) html += '<div style="margin-top:6px"><b>⚠ 风险：</b>' + renderMarkdown(p.risks) + '</div>';
      if (p.usage) html += '<div style="margin-top:6px"><b>💡 场景与注意：</b>' + renderMarkdown(p.usage) + '</div>';
      if (p.alternative) html += '<div style="margin-top:6px"><b>🔁 替代：</b><code>' + escapeHtml(p.alternative) + '</code></div>';
      bodyEl.innerHTML = html;
    } else {
      bodyEl.innerHTML = renderMarkdown(full);
    }
  },

  _cmdCard(cmd, risk) {
    const lv = ['high', 'medium', 'low', 'unknown'].includes(risk) ? risk : 'unknown';
    const lvText = { high: '高危', medium: '中危', low: '低危', unknown: '风险?' }[lv];
    return `
      <div class="cmd-card">
        <div class="cmd-head">
          <span class="risk-badge ${lv}">${lvText}</span>
          <span class="cmd-text">${escapeHtml(cmd)}</span>
          <div class="cmd-actions">
            <button class="cmd-copy" data-cmd-copy="${escapeHtml(cmd)}">复制</button>
            <button class="cmd-send" data-cmd-send="${escapeHtml(cmd)}">发送 ▶</button>
          </div>
        </div>
      </div>`;
  },

  _sendCmd(cmd) {
    const raw = decodeHtml(cmd);
    if (this.onSendCommand) this.onSendCommand(raw);
    else toast('请先连接设备', 'warn');
  },

  /* ── 终端自动排错卡片 ───────────────────────────── */
  addTroubleshootCard(payload) {
    const p = payload.parsed || {};
    const msgEl = this.addAI('', 'fix');
    const bodyEl = msgEl.querySelector('.msg-body');
    let html = '<div class="fix-card">' +
      '<div class="fix-title">⚠ 终端报错 · AI 自动分析</div>' +
      '<div class="fix-err">' + escapeHtml(payload.error || '') + '</div>';
    if (p.cause) html += '<div style="margin-top:6px"><b>🔍 原因：</b>' + renderMarkdown(p.cause) + '</div>';
    if (p.analysis) html += '<div style="margin-top:6px">' + renderMarkdown(p.analysis) + '</div>';
    if (Array.isArray(p.fix) && p.fix.length) {
      html += '<div style="margin-top:6px"><b>🔧 修复命令：</b></div>' +
              p.fix.map(cmd => this._cmdCard(cmd, p.risk)).join('');
    }
    if (p.parse_failed || (!p.cause && !p.analysis && (!Array.isArray(p.fix) || !p.fix.length))) {
      html += '<div style="margin-top:6px;color:#f0a9a5">⚠ 模型输出未能结构化解析，已折叠原文。</div>';
      const raw = p.raw || payload.full || '';
      if (raw && raw.trim()) {
        html += '<details style="margin-top:4px"><summary style="cursor:pointer;font-size:11px;color:var(--text-faint)">查看原始输出</summary>' +
                '<pre style="max-height:180px;overflow:auto;font-size:11px">' + escapeHtml(raw) + '</pre></details>';
      }
    }
    html += '</div>';
    bodyEl.innerHTML = html;
    bodyEl.querySelectorAll('[data-cmd-send]').forEach(btn => {
      btn.addEventListener('click', () => this._sendCmd(btn.dataset.cmdSend));
    });
    this._scroll();
  },

  /* ── 消息构造 ───────────────────────────────────── */
  addUser(text) {
    const el = document.createElement('div');
    el.className = 'msg user';
    el.innerHTML = escapeHtml(text).replace(/\n/g, '<br>');
    this.el.messages.appendChild(el);
    this._scroll();
    return el;
  },

  addAI(html, cls) {
    const el = document.createElement('div');
    el.className = 'msg ai' + (cls ? ' ' + cls : '');
    const body = document.createElement('div');
    body.className = 'msg-body';
    body.innerHTML = html || '';
    el.appendChild(body);
    this.el.messages.appendChild(el);
    this._scroll();
    return el;
  },

  addSystem(text) {
    const el = document.createElement('div');
    el.className = 'msg sys';
    el.textContent = text;
    this.el.messages.appendChild(el);
    this._scroll();
    return el;
  },

  _scroll() {
    this.el.messages.scrollTop = this.el.messages.scrollHeight;
  },
};

function decodeHtml(s) {
  const ta = document.createElement('textarea');
  ta.innerHTML = s;
  return ta.value;
}
