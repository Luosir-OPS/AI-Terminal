/* ═══════════════════════════════════════════════════════════
 * api.js — REST / SSE 封装
 * ═══════════════════════════════════════════════════════════ */
'use strict';

const API = {
  async request(path, opts = {}) {
    const res = await fetch(path, {
      method: opts.method || 'GET',
      headers: { 'Content-Type': 'application/json' },
      body: opts.body ? JSON.stringify(opts.body) : undefined,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) throw new Error(data.error || ('HTTP ' + res.status));
    return data;
  },

  health: () => API.request('/api/health'),
  connect: (p) => API.request('/api/connect', { method: 'POST', body: p }),
  disconnect: (sid) => API.request('/api/disconnect', { method: 'POST', body: { session_id: sid } }),
  sessions: () => API.request('/api/sessions'),
  checkRisk: (cmd) => API.request('/api/check-risk', { method: 'POST', body: { cmd } }),
  getConfig: () => API.request('/api/config'),
  saveConfig: (cfg) => API.request('/api/config', { method: 'POST', body: cfg }),
  aiTest: () => API.request('/api/ai/test', { method: 'POST' }),

  /**
   * AI 流式对话（SSE）
   * @param {object} req {mode, text, command, session_id}
   * @param {function} onDelta(text)
   * @param {function} onDone({mode, parsed})
   * @param {function} onError(message)
   */
  async aiChat(req, onDelta, onDone, onError) {
    try {
      const res = await fetch('/api/ai/chat', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(req),
      });
      if (!res.ok || !res.body) {
        const err = await res.json().catch(() => ({}));
        throw new Error(err.error || ('HTTP ' + res.status));
      }
      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buf = '';
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        let idx;
        while ((idx = buf.indexOf('\n\n')) !== -1) {
          const raw = buf.slice(0, idx);
          buf = buf.slice(idx + 2);
          const line = raw.split('\n').find(l => l.startsWith('data:'));
          if (!line) continue;
          let msg;
          try { msg = JSON.parse(line.slice(5).trim()); } catch (e) { continue; }
          if (msg.event === 'delta') onDelta(msg.data || '');
          else if (msg.event === 'done') onDone(msg.mode, msg.parsed);
          else if (msg.event === 'error') onError(msg.message || '未知错误');
          else if (msg.event === 'start') { /* ignore */ }
        }
      }
    } catch (e) {
      onError(e.message || '网络错误');
    }
  },
};
