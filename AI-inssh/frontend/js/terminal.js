/* ═══════════════════════════════════════════════════════════
 * terminal.js — SSH 终端会话（xterm.js + WebSocket）
 *
 * 协议（客户端 -> 服务端）：
 *   {type:"input", data}          普通按键（不含回车）
 *   {type:"exec", cmd, source, confirm}  整行命令（source: term|ai）
 *   {type:"resize", cols, rows}
 * 协议（服务端 -> 客户端）：
 *   {type:"output", data}   {type:"risk", cmd, risk, source}
 *   {type:"error", cmd, error, output}   {type:"ai_error", ...}
 *   {type:"detect", ctx}    {type:"closed", reason}
 * ═══════════════════════════════════════════════════════════ */
'use strict';

class TermSession {
  /**
   * @param {string} sid
   * @param {object} meta {host, username, port, title}
   * @param {object} events {onRisk, onError, onDetect, onAIError, onClosed, onStatus}
   */
  constructor(sid, meta, events) {
    this.sid = sid;
    this.meta = meta;
    this.events = events || {};
    this.ws = null;
    this.term = null;
    this.fit = null;
    this.connected = false;
    this.closed = false;
    this.ctx = null;            // 设备上下文
    this.lastError = null;      // 最近一次终端报错
    this.lastCmdOutput = null;  // 最近一次命令执行结果 {cmd, output}（供 AI 上下文）
    this._lastSentLine = '';    // 风险确认流程中记录
    this._inputBuf = '';        // 组装中的行（用于风险检查前取整行）
  }

  /* ── 生命周期 ─────────────────────────────────── */
  open(container) {
    this.term = new Terminal({
      fontFamily: 'Consolas, "Cascadia Mono", "Courier New", monospace',
      fontSize: 13,
      lineHeight: 1.12,
      cursorBlink: true,
      cursorStyle: 'bar',
      scrollback: 8000,
      allowProposedApi: true,
      theme: {
        background: '#101218', foreground: '#d6dae5', cursor: '#4d9fff',
        selectionBackground: 'rgba(77,159,255,.32)',
        black: '#282c34', red: '#e5534b', green: '#4caf7d', yellow: '#e5a24b',
        blue: '#4d9fff', magenta: '#c678dd', cyan: '#56b6c2', white: '#d6dae5',
        brightBlack: '#5d6375', brightRed: '#ff6b63', brightGreen: '#5fd393',
        brightYellow: '#f0b467', brightBlue: '#6fb1ff', brightMagenta: '#d79be8',
        brightCyan: '#76c7d0', brightWhite: '#ffffff',
      },
    });
    this.fit = new FitAddon.FitAddon();
    this.term.loadAddon(this.fit);
    this.term.open(container);
    this.fit.fit();

    this._bindInput();
    this._bindResize();

    this.connect();
  }

  connect() {
    if (this.ws) {
      try { this.ws.close(); } catch (e) { /* noop */ }
    }
    const proto = location.protocol === 'https:' ? 'wss' : 'ws';
    this.ws = new WebSocket(proto + '://' + location.host + '/ws/' + this.sid);
    this.ws.onopen = () => {
      this.connected = true;
      this.closed = false;
      this._send({ type: 'resize', cols: this.term.cols, rows: this.term.rows });
      if (this.events.onStatus) this.events.onStatus('connected');
    };
    this.ws.onmessage = (e) => this._onMessage(e.data);
    this.ws.onclose = () => {
      this.connected = false;
      if (!this.closed) {
        this.closed = true;
        if (this.events.onClosed) this.events.onClosed('WebSocket 连接已断开');
      }
    };
    this.ws.onerror = () => { /* onclose 会触发 */ };
  }

  close() {
    this.closed = true;
    this.connected = false;
    try { this.ws && this.ws.close(); } catch (e) { /* noop */ }
    try { this.term && this.term.dispose(); } catch (e) { /* noop */ }
  }

  _send(obj) {
    if (this.ws && this.ws.readyState === WebSocket.OPEN) {
      this.ws.send(JSON.stringify(obj));
    }
  }

  /* ── 消息分发 ─────────────────────────────────── */
  _onMessage(raw) {
    let msg;
    try { msg = JSON.parse(raw); } catch (e) { return; }
    switch (msg.type) {
      case 'output':
        this.term.write(msg.data);
        break;
      case 'risk': {
        this.lastError = null;
        if (this.events.onRisk) this.events.onRisk(msg.cmd, msg.risk, msg.source);
        break;
      }
      case 'error':
        this.lastError = { cmd: msg.cmd, error: msg.error, output: msg.output };
        if (this.events.onError) this.events.onError(msg.cmd, msg.error, msg.output);
        break;
      case 'ai_error':
        if (this.events.onAIError) this.events.onAIError(msg);
        break;
      case 'cmd_output':
        // 命令周期结束：缓存执行结果，供 AI 对话作为上下文回传
        this.lastCmdOutput = { cmd: msg.cmd, output: msg.output || '' };
        break;
      case 'detect':
        this.ctx = msg.ctx;
        if (this.events.onDetect) this.events.onDetect(msg.ctx);
        break;
      case 'closed':
        this.closed = true;
        this.connected = false;
        if (this.events.onClosed) this.events.onClosed(msg.reason || '连接已关闭');
        break;
      case 'ok':
        if (this.events.onExec) this.events.onExec(msg.cmd, msg.risk);
        break;
      case 'pong':
        break;
    }
  }

  /* ── 输入处理（含高危命令拦截） ─────────────────── */
  _bindInput() {
    const t = this.term;
    t.onData((data) => {
      if (data === '\r') {
        // 回车：取出当前行做风险检查后再放行
        const line = this._currentLine();
        if (line.trim()) {
          this._checkAndExec(line.trim(), 'term');
        } else {
          this._send({ type: 'exec', cmd: '', source: 'term' });
        }
        return;
      }
      if (data.includes('\r')) {
        // 粘贴多行：逐行处理
        const parts = data.split(/\r\n|\r/);
        const head = parts.shift();
        if (head) this._send({ type: 'input', data: head });
        for (const line of parts) {
          if (line.trim()) this._checkAndExec(line.trim(), 'term');
          else this._send({ type: 'exec', cmd: '', source: 'term' });
        }
        return;
      }
      this._send({ type: 'input', data });
    });
  }

  _currentLine() {
    try {
      const buf = this.term.buffer.active;
      const y = buf.cursorY;
      const line = buf.getLine(y);
      return line ? line.translateToString(true) : '';
    } catch (e) {
      return this._inputBuf;
    }
  }

  /** 风险检查 → 放行执行 / 弹窗确认 / 取消清行 */
  async _checkAndExec(cmd, source) {
    try {
      const risk = await API.checkRisk({ cmd });
      const need = Safety.shouldConfirm(cmd, risk, this.sid, window.AppCfg || { app: {} });
      if (need) {
        Safety.showRiskModal({
          cmd, risk, source, sessionId: this.sid,
          onConfirm: () => this._send({ type: 'exec', cmd, source, confirm: true }),
          onCancel: () => this._send({ type: 'input', data: '\x15' }), // Ctrl+U 清行
        });
        return;
      }
      this._send({ type: 'exec', cmd, source, confirm: false });
    } catch (e) {
      // 后端不可用时直接放行（本地工具容错）
      this._send({ type: 'exec', cmd, source });
    }
  }

  /** AI 面板一键下发（后端会二次风险检查） */
  execCommand(cmd) {
    this._send({ type: 'exec', cmd, source: 'ai' });
  }

  /** 发送纯文本输入（如对话密码等） */
  sendText(text) {
    this._send({ type: 'input', data: text });
  }

  _bindResize() {
    let timer = null;
    const doFit = () => {
      try {
        this.fit.fit();
        if (this.connected) {
          this._send({ type: 'resize', cols: this.term.cols, rows: this.term.rows });
        }
      } catch (e) { /* noop */ }
    };
    const ro = new ResizeObserver(() => {
      clearTimeout(timer);
      timer = setTimeout(doFit, 120);
    });
    if (this.term.element) ro.observe(this.term.element);
    this._ro = ro;
    setTimeout(doFit, 60);
  }

  dispose() {
    if (this._ro) this._ro.disconnect();
    this.close();
  }
}
