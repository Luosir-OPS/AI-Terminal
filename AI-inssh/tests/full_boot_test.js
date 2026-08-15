/* 完整启动冒烟测试：加载全部前端模块，模拟 DOMContentLoaded -> 连接 -> AI 联动 */
'use strict';
const fs = require('fs');
const path = require('path');

/* ---------- DOM stub（覆盖 index.html 全部 id） ---------- */
const ALL_IDS = ['tabs', 'tab-add', 'tab-hint', 'btn-connect', 'btn-ai-settings', 'btn-toggle-chat',
  'chat-panel', 'chat-messages', 'chat-input', 'btn-send', 'auto-fix', 'device-chip', 'device-chip-text',
  'chat-modes', 'splitter', 'terminal', 'term-placeholder', 'term-title', 'term-area',
  'btn-copy', 'btn-explain-sel', 'btn-reconnect', 'btn-disconnect', 'modal-root', 'toast-root',
  'status-dot', 'status-text', 'status-device', 'status-ai', 'status-safety', 'status-clock', 'main'];

class FakeEl {
  constructor(id) {
    this.id = id;
    this.listeners = {};
    this.classList = { add() {}, remove() {}, toggle() { return false; }, contains() { return false; } };
    this.dataset = {};
    this.style = {};
    this.value = '';
    this.textContent = '';
    this.innerHTML = '';
    this.placeholder = '';
    this.disabled = false;
    this.scrollTop = 0;
    this.scrollHeight = 100;
    this.children = [];
  }
  addEventListener(ev, fn) { this.listeners[ev] = fn; }
  appendChild(c) { this.children.push(c); return c; }
  removeChild(c) { this.children = this.children.filter(x => x !== c); }
  querySelector(sel) {
    // tab 元素需要 .tab-x 子节点
    if (sel === '.tab-x') {
      if (!this._tabX) { this._tabX = new FakeEl('tab-x-' + (this.id || Math.random())); }
      return this._tabX;
    }
    // AI 消息需要 .msg-body 子节点
    if (sel === '.msg-body') {
      if (!this._msgBody) { this._msgBody = new FakeEl('msg-body-' + (this.id || Math.random())); }
      return this._msgBody;
    }
    return null;
  }
  querySelectorAll() { return []; }
  remove() {}
  focus() {}
  getBoundingClientRect() { return { left: 0, top: 0, width: 1200, height: 800 }; }
}
const els = {};
global.document = {
  getElementById(id) {
    if (!els[id]) els[id] = new FakeEl(id);
    return els[id];
  },
  querySelectorAll(sel) {
    if (sel === '.mode-btn') {
      if (!this._modeBtns) {
        this._modeBtns = ['generate', 'chat', 'explain', 'troubleshoot'].map(m => {
          const b = new FakeEl('mode-' + m);
          b.dataset.mode = m;
          b.classList = { add() {}, remove() {}, toggle(flag) { return !!flag; } };
          return b;
        });
      }
      return this._modeBtns;
    }
    return [];
  },
  createElement(tag) {
    const el = new FakeEl('created');
    if (tag === 'textarea') {
      Object.defineProperty(el, 'innerHTML', {
        set(v) { this._html = v; this.value = v; },
        get() { return this._html || ''; },
      });
    }
    return el;
  },
  addEventListener() {},
  body: new FakeEl('body'),
};
global.window = {
  AppCfg: { app: { auto_troubleshoot: true, confirm_medium: true }, ai: {} },
  addEventListener() {}, dispatchEvent() {},
};
try { Object.defineProperty(global, 'navigator', { value: {}, configurable: true }); } catch (e) {}
global.location = { host: '127.0.0.1:8080', protocol: 'http:', href: 'http://127.0.0.1:8080/' };
global.localStorage = {
  _d: {}, getItem(k) { return this._d[k] ?? null; }, setItem(k, v) { this._d[k] = String(v); }, removeItem(k) { delete this._d[k]; },
};

/* ---------- xterm / fit stub ---------- */
global.Terminal = class {
  constructor(opts) { this.opts = opts; this.cols = 100; this.rows = 30; this.element = new FakeEl('xterm-el'); this._dataCb = null; }
  loadAddon() {}
  open() {}
  write() {}
  dispose() {}
  onData(cb) { this._dataCb = cb; }
  getSelection() { return ''; }
  buffer = { active: { cursorY: 0, getLine: () => ({ translateToString: () => '' }) } };
};
global.FitAddon = { FitAddon: class { fit() {} } };
global.ResizeObserver = class { observe() {} disconnect() {} };

/* ---------- fetch stub ---------- */
let lastChatBody = null;
let fetchLog = [];
const enc = new TextEncoder();
global.fetch = async (url, opts = {}) => {
  fetchLog.push(url);
  if (url === '/api/ai/chat') {
    lastChatBody = JSON.parse(opts.body);
    // 模拟完整 SSE 流：先发 done 事件（结束 busy），再 EOF
    const reader = {
      _sent: false,
      async read() {
        if (!this._sent) {
          this._sent = true;
          const payload = 'data: {"event":"done","mode":"' + (lastChatBody.mode || 'chat') + '","parsed":{"cause":"test","fix":["echo ok"],"risk":"low"}}\n\n';
          return { done: false, value: enc.encode(payload) };
        }
        return { done: true, value: undefined };
      },
    };
    return { ok: true, body: { getReader: () => reader } };
  }
  if (url === '/api/config') return { ok: true, json: async () => ({ ai: { model: 'qwen-max', api_key: '****' }, app: { auto_troubleshoot: true, confirm_medium: true } }) };
  if (url === '/api/connect') return { ok: true, json: async () => ({ session_id: 'test-sid-1' }) };
  return { ok: true, json: async () => ({ ok: true }) };
};

/* ---------- WebSocket stub ---------- */
global.WebSocket = class {
  static OPEN = 1; static CONNECTING = 0;
  constructor(url) { this.url = url; this.readyState = 0; this.sent = []; }
  send(d) { this.sent.push(d); }
  close() {}
};

/* ---------- 加载全部前端模块（按 index.html 顺序） ---------- */
function load(file) {
  let src = fs.readFileSync(path.join(__dirname, '..', 'frontend', 'js', file), 'utf8')
    .replace(/\bconst (Chat|API|Safety|TermSession|App|Conn|Profiles)\s*=/g, 'globalThis.$1 =')
    .replace(/^class (TermSession)\s*/m, 'globalThis.$1 = class ');
  src = src.replace(/^function (toast|escapeHtml|renderMarkdown|decodeHtml)\s*\(/gm, 'globalThis.$1 = function(');
  const fn = new Function('window', 'document', 'fetch', 'WebSocket', 'navigator', 'location', 'localStorage',
    'Terminal', 'FitAddon', 'ResizeObserver', src);
  fn(global.window, global.document, global.fetch, global.WebSocket, global.navigator, global.location,
    global.localStorage, global.Terminal, global.FitAddon, global.ResizeObserver);
}
['safety.js', 'api.js', 'terminal.js', 'chat.js', 'conn.js', 'app.js'].forEach(load);

let pass = 0, fail = 0;
function check(name, cond, detail = '') {
  if (cond) { pass++; console.log('  ✔ ' + name); }
  else { fail++; console.log('  ✘ ' + name + '  ' + detail); }
}

async function main() {
  const App = globalThis.App, Chat = globalThis.Chat, Conn = globalThis.Conn;

  /* 1. 模拟 DOMContentLoaded */
  const domReady = () => App.init();
  try { domReady(); } catch (e) { check('App.init() 无异常', false, String(e)); return; }
  check('App.init() 无异常', true);

  /* 2. Chat 面板初始化 */
  check('Chat.el 已初始化（欢迎语渲染）', !!Chat.el && Chat.el.messages.children.length >= 1,
    'messages children = ' + Chat.el.messages.children.length);

  /* 3. 模式按钮可点击 */
  const modeBtns = document.querySelectorAll('.mode-btn');
  modeBtns.find(b => b.dataset.mode === 'explain').listeners.click();
  check('模式按钮点击生效（explain）', Chat.mode === 'explain');
  modeBtns.find(b => b.dataset.mode === 'generate').listeners.click();
  check('模式按钮点击生效（generate）', Chat.mode === 'generate');

  /* 4. 模拟 SSH 连接成功回调 -> addTab -> activate -> Chat 联动 */
  Conn.onConnected('test-sid-1', { host: '192.168.23.129', port: 22, username: 'root', title: 'root@192.168.23.129' });
  check('连接后 AI 面板显示设备 IP', Chat.el.chipText.textContent.includes('192.168.23.129'),
    'chip = ' + Chat.el.chipText.textContent);
  check('连接后不再显示「未连接设备」', !Chat.el.chipText.textContent.includes('未连接'),
    'chip = ' + Chat.el.chipText.textContent);
  console.log('    chip =', Chat.el.chipText.textContent);

  /* 5. detect 事件 -> 厂商信息 */
  const tab = App.activeTab();
  tab.ts.ctx = { vendor: 'Linux', os: 'Ubuntu', platform: '', version: '5.15.0', hostname: '', address: '192.168.23.129', device_type: 'server' };
  App.onDetect('test-sid-1', tab.ts.ctx);
  check('设备识别后 chip 显示厂商', Chat.el.chipText.textContent.includes('Linux'), 'chip = ' + Chat.el.chipText.textContent);

  /* 6. 发送消息 -> AI 请求携带 session_id */
  Chat.busy = false;
  Chat.el.input.value = '查看磁盘使用情况';
  await Chat.send();
  check('AI 请求携带 session_id', lastChatBody && lastChatBody.session_id === 'test-sid-1',
    JSON.stringify(lastChatBody));
  check('AI 请求 mode 正确', lastChatBody && lastChatBody.mode === 'generate');

  /* 7. 命令卡片下发 -> 终端 execCommand */
  tab.ts.execCommand = (cmd) => { global._execCmd = cmd; };
  Chat._sendCmd('df -h');
  check('命令卡片下发到终端', global._execCmd === 'df -h');

  /* 8. 设备断开后 chip 恢复 */
  await App.closeTab('test-sid-1');
  check('断开后 chip 显示未连接', Chat.el.chipText.textContent.includes('未连接'),
    'chip = ' + Chat.el.chipText.textContent);

  /* ── 排错专项 ───────────────────────────────────── */
  // 重新连接一个会话，模拟终端存在报错
  Conn.onConnected('sid-t1', { host: '192.168.23.129', port: 22, username: 'root', title: 'x' });
  const t1 = App.activeTab();

  // 场景1：终端有最近报错（lastError）-> 点击排错按钮自动抓取
  t1.ts.lastError = {
    cmd: 'journalctl -p err -S "-1 hour ago"',
    error: 'Failed to parse timestamp',
    output: 'journalctl: invalid option -- \'S\'',
  };
  lastChatBody = null;
  Chat.mode = 'troubleshoot';
  const modeBtns2 = document.querySelectorAll('.mode-btn');
  modeBtns2.find(b => b.dataset.mode === 'troubleshoot').listeners.click(); // 触发 tryAutoTroubleshoot
  await new Promise(r2 => setTimeout(r2, 200));
  check('排错自动发送请求（mode）', lastChatBody && lastChatBody.mode === 'troubleshoot',
    JSON.stringify(lastChatBody));
  check('排错自动携带实际命令', lastChatBody && lastChatBody.command.includes('journalctl'),
    'command = ' + (lastChatBody || {}).command);
  check('排错自动携带报错文本', lastChatBody && lastChatBody.text.includes('Failed to parse'),
    'text = ' + (lastChatBody || {}).text);
  check('排错自动携带终端输出', lastChatBody && lastChatBody.last_output.includes('journalctl'),
    'last_output = ' + (lastChatBody || {}).last_output);

  // 场景2：只有最近命令输出（lastCmdOutput）-> 同样自动抓取
  t1.ts.lastError = null;
  t1.ts.lastCmdOutput = { cmd: 'systemctl status nginx', output: '● nginx.service - A high performance web server' };
  lastChatBody = null;
  Chat.busy = false;
  await Chat.tryAutoTroubleshoot();
  await new Promise(r2 => setTimeout(r2, 150));
  check('无报错时抓取最近命令输出', lastChatBody && lastChatBody.command.includes('systemctl'),
    'command = ' + (lastChatBody || {}).command);

  // 场景3：手动粘贴排错（无终端上下文）
  lastChatBody = null;
  Chat.busy = false;
  await Chat.sendTroubleshoot('', 'bash: ifconfig: command not found', null);
  check('手动粘贴排错可用', lastChatBody && lastChatBody.mode === 'troubleshoot'
    && lastChatBody.text.includes('command not found'), JSON.stringify(lastChatBody));

  // 场景4：排错结果结构化渲染（不再显示原始 JSON）
  const fakeBody = new FakeEl('fake-body');
  Chat._renderParsed(fakeBody, 'troubleshoot',
    { cause: '服务未启动', analysis: 'nginx 主进程不存在', fix: ['systemctl start nginx'],
      risk: 'medium', risk_note: '启动前确认配置无误' }, '');
  const html4 = fakeBody.innerHTML;
  check('渲染含「原因」', html4.includes('原因'));
  check('渲染含「修复命令」', html4.includes('修复命令'));
  check('渲染含「风险等级」', html4.includes('风险等级'));
  check('渲染含「操作建议」', html4.includes('操作建议'));
  check('渲染含风险 badge', html4.includes('risk-badge medium'));

  // 场景5：解析失败时不显示原始 JSON（折叠展示）
  const fakeBody2 = new FakeEl('fake-body2');
  Chat._renderParsed(fakeBody2, 'troubleshoot',
    { cause: '', analysis: '', fix: [], risk: 'unknown', risk_note: '', parse_failed: true, raw: '{"cause": "RAW"}' }, '');
  const html5 = fakeBody2.innerHTML;
  check('解析失败有友好提示', html5.includes('未能结构化解析'));
  check('解析失败原文折叠(不在正文)', html5.includes('details') && html5.includes('查看原始输出'));

  console.log();
  console.log('结果: ' + pass + ' 通过 / ' + fail + ' 失败');
  process.exit(fail ? 1 : 0);
}
main();
