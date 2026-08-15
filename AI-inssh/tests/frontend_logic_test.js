/* 前端逻辑单元测试：验证 Chat.init 绑定 / 设备联动 / AI 请求构造 */
'use strict';
const fs = require('fs');
const path = require('path');

/* ---------- DOM stub ---------- */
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
    this.children = [];
    this.placeholder = '';
    this.disabled = false;
    this.scrollTop = 0;
    this.scrollHeight = 100;
  }
  addEventListener(ev, fn) { this.listeners[ev] = fn; }
  appendChild(c) { this.children.push(c); return c; }
  removeChild(c) { this.children = this.children.filter(x => x !== c); }
  querySelector() { return null; }
  querySelectorAll() { return []; }
  remove() {}
  focus() {}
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
      // decodeHtml 依赖 innerHTML -> value 同步
      Object.defineProperty(el, 'innerHTML', {
        set(v) { this._html = v; this.value = v; },
        get() { return this._html || ''; },
      });
    }
    return el;
  },
  addEventListener() {},
};
global.window = { AppCfg: { app: {}, ai: {} }, addEventListener() {}, dispatchEvent() {} };
try { Object.defineProperty(global, 'navigator', { value: { clipboard: { writeText: async () => {} } }, configurable: true }); } catch (e) {}
global.location = { host: '127.0.0.1:8080', protocol: 'http:' };
global.WebSocket = class { static OPEN = 1; };

/* ---------- fetch stub：捕获 /api/ai/chat 请求体 ---------- */
let lastChatBody = null;
global.fetch = async (url, opts) => {
  if (url === '/api/ai/chat') {
    lastChatBody = JSON.parse(opts.body);
    const reader = {
      async read() { return { done: true, value: undefined }; },
    };
    return { ok: true, body: { getReader: () => reader } };
  }
  return { ok: true, json: async () => ({ ok: true }) };
};

/* ---------- 加载前端模块 ---------- */
function load(file, extra = {}) {
  let src = fs.readFileSync(path.join(__dirname, '..', 'frontend', 'js', file), 'utf8')
    .replace(/\bconst (Chat|API|Safety|TermSession|App)\s*=/g, 'globalThis.$1 =');
  // 全局函数（safety.js 的 toast/escapeHtml/renderMarkdown）显式挂到 globalThis
  src = src.replace(/^function (toast|escapeHtml|renderMarkdown|decodeHtml)\s*\(/gm, 'globalThis.$1 = function(');
  src = src.replace(/(?<=\n)function (decodeHtml)\s*\(/gm, 'globalThis.$1 = function(');
  const fn = new Function('window', 'document', 'fetch', 'WebSocket', 'navigator', 'location', src);
  fn(global.window, global.document, global.fetch, global.WebSocket, global.navigator, global.location);
}
load('safety.js');
load('api.js');
load('chat.js');

let pass = 0, fail = 0;
function check(name, cond, detail = '') {
  if (cond) { pass++; console.log('  ✔ ' + name); }
  else { fail++; console.log('  ✘ ' + name + '  ' + detail); }
}

async function main() {
  const Chat = globalThis.Chat;

  /* 1. init 前 el 为 null（原 bug 场景） */
  check('修复前: init 未调用时 el 为 null', Chat.el === null || Chat.el === undefined);

  /* 2. Chat.init() 绑定事件 */
  Chat.init();
  check('init 后 el 已缓存', !!Chat.el && !!Chat.el.messages && !!Chat.el.input);
  check('init 后发送按钮已绑定 click', typeof Chat.el.send.listeners.click === 'function');
  check('init 后输入框已绑定 keydown', typeof Chat.el.input.listeners.keydown === 'function');
  const modeBtns = document.querySelectorAll('.mode-btn');
  check('模式按钮已绑定 click', modeBtns.every(b => typeof b.listeners.click === 'function'));

  /* 3. 模式切换生效 */
  const target = modeBtns.find(b => b.dataset.mode === 'explain');
  target.listeners.click();
  check('点击模式按钮可切换 mode', Chat.mode === 'explain');
  target.classList = { add() {}, remove() {} };
  modeBtns.find(b => b.dataset.mode === 'generate').listeners.click();
  check('切回 generate', Chat.mode === 'generate');

  /* 4. 设备联动：连接成功后显示 IP（不再显示未连接设备） */
  const fakeSession = { sid: 'abc123', meta: { host: '192.168.23.129', port: 22, username: 'root' }, ts: { lastCmdOutput: null } };
  Chat.setDevice(fakeSession, null);
  check('已连接时 chip 显示 IP', Chat.el.chipText.textContent.includes('192.168.23.129'));
  check('已连接时 chip 不含未连接字样', !Chat.el.chipText.textContent.includes('未连接'));
  console.log('    chip =', Chat.el.chipText.textContent);

  /* 5. 设备识别后显示厂商信息 */
  Chat.setDevice(fakeSession, { vendor: 'Linux', os: 'Ubuntu', platform: '', version: '5.15.0', hostname: '', address: '192.168.23.129', device_type: 'server' });
  check('识别后 chip 显示厂商', Chat.el.chipText.textContent.includes('Linux'));
  check('识别后 chip 显示版本', Chat.el.chipText.textContent.includes('5.15.0'));

  /* 6. AI 请求构造：携带 session_id */
  fakeSession.ts.lastCmdOutput = { cmd: 'uname -a', output: 'Linux ...' };
  Chat.setDevice(fakeSession, null);
  Chat.busy = false;
  Chat.el.input.value = '查看系统信息';
  await Chat.send();
  check('请求携带 session_id', lastChatBody && lastChatBody.session_id === 'abc123');
  check('请求携带 last_output 执行结果', lastChatBody && lastChatBody.last_output === 'Linux ...');
  console.log('    req =', JSON.stringify(lastChatBody));

  /* 7. 命令下发链路：onSendCommand 注入后 _sendCmd 触发 */
  let sent = null;
  Chat.onSendCommand = (cmd) => { sent = cmd; };
  const cardBtn = { dataset: { cmdSend: 'uname -a' } };
  Chat._sendCmd(cardBtn.dataset.cmdSend);
  check('命令卡片点击触发下发', sent === 'uname -a');

  console.log();
  console.log('结果: ' + pass + ' 通过 / ' + fail + ' 失败');
  process.exit(fail ? 1 : 0);
}
main();
