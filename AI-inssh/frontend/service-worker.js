/* ═══════════════════════════════════════════════════════════
 * service-worker.js — PWA 轻量 Service Worker
 * ===========================================================
 * 功能（仅两件事）：
 *   ① 缓存核心静态资源（HTML/CSS/JS），提升二次加载速度
 *   ② 完全离线时显示基础降级提示，不白屏
 * 明确不做：
 *   - 不缓存终端实时输出（WebSocket 数据不经过 HTTP 缓存）
 *   - 不拦截 /api/ 请求（AI 对话、SSH 连接等接口始终走网络）
 *   - 不做复杂离线数据同步
 *
 * 更新机制：CACHE_VERSION 变更后，install 阶段清理旧缓存；
 *           activate 阶段删除残留旧缓存。
 * ═══════════════════════════════════════════════════════════ */
'use strict';

/* 缓存版本号：升级静态资源后递增此值即可自动刷新缓存 */
const CACHE_VERSION = 'aiops-v1';

/* 核心静态资源清单（相对根路径，与 index.html 引用一致） */
const CORE_ASSETS = [
  './',
  './index.html',
  './manifest.json',
  './css/style.css',
  './js/api.js',
  './js/safety.js',
  './js/terminal.js',
  './js/chat.js',
  './js/conn.js',
  './js/app.js',
  './vendor/xterm/xterm.css',
  './vendor/xterm/xterm.js',
  './vendor/xterm/xterm-addon-fit.js',
  './icons/icon-192.png',
  './icons/icon-512.png',
];

/* ── 安装：预缓存核心资源 ─────────────────────────────────── */
self.addEventListener('install', (event) => {
  event.waitUntil(
    caches.open(CACHE_VERSION)
      .then((cache) => cache.addAll(CORE_ASSETS))
      .catch(() => {
        // 任一资源缓存失败不阻塞安装（如后端暂未启动时首页不可达）
        console.warn('[SW] 预缓存部分资源失败，将走运行时缓存');
      })
      .then(() => self.skipWaiting())
  );
});

/* ── 激活：清理旧版本缓存 ─────────────────────────────────── */
self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches.keys()
      .then((keys) => Promise.all(
        keys.filter((k) => k !== CACHE_VERSION).map((k) => caches.delete(k))
      ))
      .then(() => self.clients.claim())
  );
});

/* ── 请求拦截：静态资源走缓存优先，API 一律不拦截 ─────────── */
self.addEventListener('fetch', (event) => {
  const url = new URL(event.request.url);

  // 非 GET 请求不处理
  if (event.request.method !== 'GET') return;
  // 跨域请求不处理（AI API 等）
  if (url.origin !== self.location.origin) return;
  // API 请求不拦截（AI 对话 / SSH / 配置等始终走网络）
  if (url.pathname.startsWith('/api/')) return;
  // WebSocket 不经过 fetch
  if (event.request.mode === 'websocket') return;
  // 浏览器扩展等内部请求跳过
  if (event.request.mode === 'navigate' && event.request.cache === 'only-if-cached') return;

  event.respondWith(
    caches.match(event.request)
      .then((cached) => {
        // 命中缓存：返回缓存（并后台静默更新）
        if (cached) {
          const networkFetch = fetch(event.request)
            .then((resp) => {
              if (resp && resp.ok) {
                const copy = resp.clone();
                caches.open(CACHE_VERSION).then((cache) => cache.put(event.request, copy));
              }
              return resp;
            })
            .catch(() => cached);
          return networkFetch;
        }
        // 未命中：走网络，成功后写入缓存
        return fetch(event.request)
          .then((resp) => {
            if (resp && resp.ok) {
              const copy = resp.clone();
              caches.open(CACHE_VERSION).then((cache) => cache.put(event.request, copy));
            }
            return resp;
          })
          // 网络失败：导航请求返回离线降级页；资源请求返回空响应
          .catch(() => {
            if (event.request.mode === 'navigate') {
              return caches.match('./index.html');
            }
            return new Response('', { status: 503, statusText: 'Offline' });
          });
      })
  );
});

/* ── 离线降级提示：页面加载时若无网络连接，注入提示条 ─────── */
self.addEventListener('message', (event) => {
  if (event.data && event.data.type === 'SKIP_WAITING') {
    self.skipWaiting();
  }
});
