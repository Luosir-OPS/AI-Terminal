/* ═══════════════════════════════════════════════════════════
 * conn.js — 新建连接弹窗 / AI 设置弹窗 / 本地连接档案
 * ═══════════════════════════════════════════════════════════ */
'use strict';

const Profiles = {
  KEY: 'inssh_profiles',
  load() {
    try { return JSON.parse(localStorage.getItem(this.KEY)) || []; } catch (e) { return []; }
  },
  save(list) {
    localStorage.setItem(this.KEY, JSON.stringify(list));
  },
  remove(name) {
    this.save(this.load().filter(p => p.name !== name));
  },
};

const Conn = {
  onConnected: null,   // (sid, meta) => void

  open() {
    const root = document.getElementById('modal-root');
    const profiles = Profiles.load();
    const el = document.createElement('div');
    el.className = 'modal-backdrop';
    el.innerHTML = `
      <div class="modal" style="width:640px">
        <div class="modal-header">
          <span>🔌 新建 SSH 连接</span>
          <button class="modal-close" data-close>✕</button>
        </div>
        <div class="modal-body">
          <div class="conn-layout">
            <div class="conn-profiles">
              <h4>本地档案</h4>
              <div id="profile-list">
                ${profiles.length ? profiles.map(p => `
                  <div class="profile-item" data-profile="${escapeHtml(p.name)}">
                    <span>🖧</span>
                    <span class="p-name">${escapeHtml(p.name)}</span>
                    <span class="p-del" data-del="${escapeHtml(p.name)}">✕</span>
                  </div>`).join('') : '<div class="profile-empty">暂无档案</div>'}
              </div>
            </div>
            <div class="conn-form">
              <div class="form-row">
                <div class="field"><label>名称（可选）</label><input id="f-name" placeholder="如：核心交换机"></div>
              </div>
              <div class="form-row">
                <div class="field"><label>主机 / IP *</label><input id="f-host" placeholder="192.168.1.10" autofocus></div>
                <div class="field" style="flex:0 0 90px"><label>端口</label><input id="f-port" value="22"></div>
              </div>
              <div class="form-row">
                <div class="field"><label>用户名 *</label><input id="f-user" placeholder="admin"></div>
              </div>
              <div class="form-row">
                <div class="field">
                  <label>认证方式</label>
                  <select id="f-auth">
                    <option value="password">密码</option>
                    <option value="key">私钥文件</option>
                    <option value="keydata">私钥内容</option>
                  </select>
                </div>
                <div class="field"><label>密码</label><input id="f-pass" type="password" placeholder="••••••••"></div>
              </div>
              <div class="form-row" id="key-file-row" style="display:none">
                <div class="field"><label>私钥文件路径</label><input id="f-keyfile" placeholder="C:\\Users\\you\\.ssh\\id_rsa"></div>
              </div>
              <div class="form-row" id="key-data-row" style="display:none">
                <div class="field"><label>私钥内容</label><textarea id="f-keydata" rows="4" placeholder="-----BEGIN RSA PRIVATE KEY-----..."></textarea></div>
              </div>
              <label class="check-row"><input type="checkbox" id="f-save" checked> 保存为本地档案</label>
              <div class="hint" id="conn-err" style="color:var(--red);display:none"></div>
            </div>
          </div>
        </div>
        <div class="modal-foot">
          <button class="btn ghost" data-close>取消</button>
          <button class="btn primary" data-connect>连接</button>
        </div>
      </div>`;

    const close = () => root.removeChild(el);
    el.addEventListener('click', (e) => {
      if (e.target === el || e.target.closest('[data-close]')) close();
    });
    el.querySelector('[data-connect]').addEventListener('click', () => this._doConnect(el, close));

    // 认证方式切换
    const authSel = el.querySelector('#f-auth');
    const keyFileRow = el.querySelector('#key-file-row');
    const keyDataRow = el.querySelector('#key-data-row');
    authSel.addEventListener('change', () => {
      keyFileRow.style.display = authSel.value === 'key' ? '' : 'none';
      keyDataRow.style.display = authSel.value === 'keydata' ? '' : 'none';
    });

    // 档案点击：填充表单
    el.querySelectorAll('[data-profile]').forEach(item => {
      item.addEventListener('click', () => {
        const p = profiles.find(x => x.name === item.dataset.profile);
        if (!p) return;
        el.querySelector('#f-name').value = p.name;
        el.querySelector('#f-host').value = p.host;
        el.querySelector('#f-port').value = p.port;
        el.querySelector('#f-user').value = p.username;
        el.querySelector('#f-pass').value = p.password || '';
        el.querySelector('#f-save').checked = false;
        if (p.auth === 'key') {
          authSel.value = 'key';
          el.querySelector('#f-keyfile').value = p.key_file || '';
          keyFileRow.style.display = '';
        }
        toast('已载入档案：' + p.name, 'ok', 1500);
      });
    });
    el.querySelectorAll('[data-del]').forEach(item => {
      item.addEventListener('click', (e) => {
        e.stopPropagation();
        Profiles.remove(item.dataset.del);
        toast('已删除档案', 'info', 1200);
        close();
        this.open();
      });
    });

    root.appendChild(el);
    setTimeout(() => el.querySelector('#f-host').focus(), 50);
  },

  async _doConnect(el, close) {
    const host = el.querySelector('#f-host').value.trim();
    const user = el.querySelector('#f-user').value.trim();
    if (!host || !user) {
      this._err(el, '请填写主机与用户名');
      return;
    }
    const auth = el.querySelector('#f-auth').value;
    const body = {
      host, port: parseInt(el.querySelector('#f-port').value) || 22,
      username: user,
      password: auth === 'password' ? el.querySelector('#f-pass').value : '',
      key_file: auth === 'key' ? el.querySelector('#f-keyfile').value.trim() : '',
      key_data: auth === 'keydata' ? el.querySelector('#f-keydata').value : '',
    };
    if (auth === 'password' && !body.password) {
      this._err(el, '请填写密码');
      return;
    }
    const btn = el.querySelector('[data-connect]');
    btn.disabled = true;
    btn.textContent = '连接中…';

    try {
      const res = await API.connect(body);
      const name = el.querySelector('#f-name').value.trim() || (host + ':' + body.port);
      if (el.querySelector('#f-save').checked) {
        const list = Profiles.load().filter(p => p.name !== name);
        list.unshift({ name, host, port: body.port, username: user,
                       password: body.password, auth, key_file: body.key_file });
        Profiles.save(list);
      }
      close();
      if (this.onConnected) this.onConnected(res.session_id, { host, port: body.port, username: user, title: name });
      toast('✅ 已连接 ' + host, 'ok', 2500);
    } catch (e) {
      this._err(el, '连接失败: ' + e.message);
      btn.disabled = false;
      btn.textContent = '连接';
    }
  },

  _err(el, msg) {
    const box = el.querySelector('#conn-err');
    box.textContent = '⚠ ' + msg;
    box.style.display = '';
  },

  /* ── AI 设置 ────────────────────────────────────── */
  async openAISettings() {
    const root = document.getElementById('modal-root');
    let cfg = { ai: {}, app: {} };
    try { cfg = await API.getConfig(); } catch (e) { /* ignore */ }
    const el = document.createElement('div');
    el.className = 'modal-backdrop';
    el.innerHTML = `
      <div class="modal" style="width:520px">
        <div class="modal-header">
          <span>⚙ AI 模型设置</span>
          <button class="modal-close" data-close>✕</button>
        </div>
        <div class="modal-body">
          <div class="setting-row">
            <label>API 地址（OpenAI 兼容）</label>
            <input id="s-base" value="${escapeHtml(cfg.ai.base_url || 'https://api.deepseek.com/v1')}">
            <div class="setting-hint">支持 DeepSeek / OpenAI / Moonshot / Ollama(http://127.0.0.1:11434/v1) 等任意 OpenAI 兼容接口</div>
          </div>
          <div class="setting-row">
            <label>API Key</label>
            <input id="s-key" type="password" value="${escapeHtml(cfg.ai.api_key || '')}" placeholder="sk-...（留空则不修改）">
          </div>
          <div class="setting-row">
            <label>模型名称</label>
            <input id="s-model" value="${escapeHtml(cfg.ai.model || 'deepseek-chat')}">
            <div class="setting-hint">deepseek-chat / deepseek-reasoner / gpt-4o / qwen-max 等</div>
          </div>
          <div class="setting-row" style="display:flex;gap:20px">
            <label class="check-row"><input type="checkbox" id="s-auto-fix" ${cfg.app.auto_troubleshoot !== false ? 'checked' : ''}> 终端报错自动 AI 排错</label>
            <label class="check-row"><input type="checkbox" id="s-confirm-medium" ${cfg.app.confirm_medium !== false ? 'checked' : ''}> 中危命令弹确认框</label>
          </div>
          <div id="ai-test-result" class="setting-hint"></div>
        </div>
        <div class="modal-foot">
          <button class="btn ghost" data-test>🧪 测试连接</button>
          <button class="btn ghost" data-close>取消</button>
          <button class="btn primary" data-save>保存</button>
        </div>
      </div>`;

    const close = () => root.removeChild(el);
    const resultBox = el.querySelector('#ai-test-result');
    el.addEventListener('click', (e) => {
      if (e.target === el || e.target.closest('[data-close]')) close();
    });
    el.querySelector('[data-test]').addEventListener('click', async () => {
      resultBox.textContent = '测试中…';
      try {
        await API.saveConfig({ ai: { base_url: el.querySelector('#s-base').value.trim(),
                                     api_key: el.querySelector('#s-key').value.trim(),
                                     model: el.querySelector('#s-model').value.trim() } });
        const res = await API.aiTest();
        resultBox.textContent = '✅ 连接成功，模型回复: ' + res.reply;
        resultBox.style.color = 'var(--green)';
      } catch (e) {
        resultBox.textContent = '❌ ' + e.message;
        resultBox.style.color = 'var(--red)';
      }
    });
    el.querySelector('[data-save]').addEventListener('click', async () => {
      const cfgBody = {
        ai: { base_url: el.querySelector('#s-base').value.trim(),
              api_key: el.querySelector('#s-key').value.trim(),
              model: el.querySelector('#s-model').value.trim() },
        app: { auto_troubleshoot: el.querySelector('#s-auto-fix').checked,
               confirm_medium: el.querySelector('#s-confirm-medium').checked },
      };
      try {
        await API.saveConfig(cfgBody);
        toast('✅ AI 设置已保存', 'ok');
        close();
        window.dispatchEvent(new CustomEvent('cfg-updated'));
      } catch (e) {
        toast('保存失败: ' + e.message, 'error');
      }
    });
    root.appendChild(el);
  },
};
