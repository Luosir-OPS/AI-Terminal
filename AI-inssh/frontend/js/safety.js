/* ═══════════════════════════════════════════════════════════
 * safety.js — 高危命令二次确认弹窗 / Toast 提示
 * ═══════════════════════════════════════════════════════════ */
'use strict';

const Safety = {
  /** 当前会话内已放行的命令（sid -> Set） */
  allowLists: new Map(),

  getAllowList(sid) {
    if (!this.allowLists.has(sid)) this.allowLists.set(sid, new Set());
    return this.allowLists.get(sid);
  },

  /**
   * 风险弹窗
   * @param {object} opts {cmd, risk:{level,category,reason,suggestion}, source, sessionId, onConfirm, onCancel}
   */
  showRiskModal(opts) {
    const { cmd, risk, sessionId } = opts;
    const level = risk.level === 'high' ? 'high' : 'medium';
    const lvText = level === 'high' ? '高危' : '中危';
    const lvTitle = level === 'high' ? '高危操作确认' : '中危操作确认';

    const root = document.getElementById('modal-root');
    const el = document.createElement('div');
    el.className = 'modal-backdrop';
    el.innerHTML = `
      <div class="modal risk-modal">
        <div class="risk-banner ${level}">⚠ ${lvTitle}</div>
        <div class="risk-cmd">${escapeHtml(cmd)}</div>
        <div class="risk-meta">
          <span>类别: <b>${escapeHtml(risk.category || '未知')}</b></span>
          <span class="risk-badge ${level}">${lvText}</span>
          <span>来源: ${opts.source === 'ai' ? 'AI 生成' : '终端输入'}</span>
        </div>
        <div class="risk-reason">${escapeHtml(risk.reason || '该命令存在较高风险，请确认后执行。')}</div>
        ${risk.suggestion ? '<div class="risk-suggest">' + escapeHtml(risk.suggestion) + '</div>' : ''}
        <label class="risk-remember"><input type="checkbox" id="risk-remember"> 本次会话中记住该命令，不再询问</label>
        <div class="risk-foot">
          <button class="btn ghost" data-act="cancel">取 消</button>
          <button class="btn danger" data-act="confirm">确认执行</button>
        </div>
      </div>`;

    const close = () => root.removeChild(el);
    el.addEventListener('click', (e) => {
      if (e.target === el) close();
      const act = e.target.closest('[data-act]')?.dataset.act;
      if (!act) return;
      if (act === 'confirm') {
        const remember = el.querySelector('#risk-remember')?.checked;
        if (remember && sessionId) this.getAllowList(sessionId).add(cmd.trim());
        if (opts.onConfirm) opts.onConfirm();
      } else {
        if (opts.onCancel) opts.onCancel();
      }
      close();
    });
    root.appendChild(el);
    el.querySelector('[data-act="confirm"]').focus();
  },

  /** 判断某命令是否需要弹窗（会话放行名单/中危开关） */
  shouldConfirm(cmd, risk, sessionId, cfg) {
    if (!cmd || !cmd.trim()) return false;
    if (this.getAllowList(sessionId).has(cmd.trim())) return false;
    if (risk.level === 'high') return true;
    if (risk.level === 'medium') return cfg.app?.confirm_medium !== false;
    return false;
  },
};

/* ── Toast ─────────────────────────────────────────────── */
function toast(message, type = 'info', timeout = 3800) {
  const root = document.getElementById('toast-root');
  const el = document.createElement('div');
  el.className = 'toast ' + type;
  el.textContent = message;
  root.appendChild(el);
  setTimeout(() => {
    el.style.opacity = '0';
    el.style.transition = 'opacity .3s';
    setTimeout(() => root.removeChild(el), 320);
  }, timeout);
}

/* ── 工具 ─────────────────────────────────────────────── */
function escapeHtml(s) {
  return String(s ?? '').replace(/[&<>"']/g, (c) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[c]));
}

/** 简易 Markdown 渲染（代码块/行内代码/粗体/斜体/列表/标题），XSS 安全 */
function renderMarkdown(text) {
  const esc = (s) => escapeHtml(s);
  // 代码块
  let html = '';
  const blocks = String(text).split(/```/);
  blocks.forEach((part, i) => {
    if (i % 2 === 1) {
      html += '<pre><code>' + esc(part) + '</code></pre>';
    } else {
      let seg = esc(part);
      seg = seg.replace(/&quot;/g, '"');
      // 标题
      seg = seg.replace(/^###\s+(.+)$/gm, '<div class="md-h">$1</div>')
               .replace(/^##\s+(.+)$/gm, '<div class="md-h">$1</div>')
               .replace(/^#\s+(.+)$/gm, '<div class="md-h">$1</div>');
      // 行内代码
      seg = seg.replace(/\x60([^\x60]+)\x60/g, '<code>$1</code>');
      // 粗体 / 斜体
      seg = seg.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
               .replace(/\*([^*\n]+)\*/g, '<em>$1</em>');
      // 列表
      seg = seg.replace(/^[-*]\s+(.+)$/gm, '<li>$1</li>');
      seg = seg.replace(/(<li>.*<\/li>)(\n?)/g, (m, lis) => {
        if (m.endsWith('\n')) return '<ul>' + lis + '</ul>\n';
        return '<ul>' + lis + '</ul>';
      });
      // 段落
      seg = seg.split(/\n{2,}/).map(p => p.trim() ? '<p>' + p.replace(/\n/g, '<br>') + '</p>' : '').join('');
      html += seg;
    }
  });
  return html;
}
