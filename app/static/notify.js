/* 云游旅行 · 三端通用站内通知铃铛
 * 用法：window.initNotifyBell({ theme:'light'|'dark', token:()=>string, onOpen:(targetUrl,item)=>void })
 * 容器：<span id="noti-slot"></span>
 */
(function (global) {
  'use strict';

  // 未读数轮询间隔。默认 30s 已足够（通知不是秒级业务），
  // 且页面在后台时完全暂停，避免多标签页叠加把服务器连接池打满。
  const POLL_MS = 30000;
  let cfg = null;
  let unread = 0;
  let items = [];
  let panelOpen = false;
  let timer = null;
  let stylesInjected = false;

  // 页面是否在前台：后台标签页不轮询，回到前台立即补一次
  function pageVisible() {
    return document.visibilityState !== 'hidden';
  }
  function startTimer() {
    if (timer) clearInterval(timer);
    timer = setInterval(refreshUnread, POLL_MS);
  }
  function stopTimer() {
    if (timer) { clearInterval(timer); timer = null; }
  }

  const esc = (v) => String(v == null ? '' : v).replace(/[&<>"']/g, (c) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[c]));

  function injectStyles() {
    if (stylesInjected) return;
    stylesInjected = true;
    const css = `
    .nb-wrap{position:relative;display:inline-flex;align-items:center;font-family:inherit}
    .nb-btn{position:relative;background:rgba(255,255,255,.10);border:1px solid rgba(255,255,255,.14);
      color:inherit;border-radius:9px;padding:7px 11px;cursor:pointer;font-size:15px;line-height:1;
      display:inline-flex;align-items:center;gap:6px;transition:.18s}
    .nb-btn:hover{background:rgba(255,255,255,.18)}
    .nb-dot{position:absolute;top:-6px;right:-7px;min-width:17px;height:17px;padding:0 4px;
      background:#e11d48;color:#fff;border-radius:10px;font-size:10px;font-weight:700;
      display:none;align-items:center;justify-content:center;box-shadow:0 2px 6px rgba(225,29,72,.5)}
    .nb-dot.show{display:flex}
    .nb-label{font-size:12px;font-weight:600}
    .nb-panel{position:absolute;top:calc(100% + 10px);right:0;width:340px;max-height:440px;
      background:#fff;color:#1e293b;border-radius:14px;box-shadow:0 20px 50px -12px rgba(15,23,42,.35);
      border:1px solid #e2e8f0;overflow:hidden;z-index:9999;display:none}
    .nb-panel.open{display:block}
    .nb-head{display:flex;align-items:center;justify-content:space-between;
      padding:12px 14px;border-bottom:1px solid #eef2f7;font-size:13px;font-weight:700}
    .nb-head button{background:none;border:0;color:#6366f1;font-size:11.5px;cursor:pointer;font-weight:600}
    .nb-head button:hover{text-decoration:underline}
    .nb-list{max-height:360px;overflow:auto}
    .nb-empty{padding:28px 14px;text-align:center;color:#94a3b8;font-size:12px}
    .nb-item{padding:11px 14px;border-bottom:1px solid #f1f5f9;cursor:pointer;transition:.15s;position:relative}
    .nb-item:hover{background:#f8fafc}
    .nb-item.unread{background:#eef2ff}
    .nb-item.unread:hover{background:#e0e7ff}
    .nb-item .nb-t{font-size:12.5px;font-weight:700;margin-bottom:3px;padding-right:14px}
    .nb-item .nb-b{font-size:11.5px;color:#64748b;line-height:1.5;
      display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
    .nb-item .nb-time{font-size:10px;color:#94a3b8;margin-top:5px}
    .nb-item .nb-new{position:absolute;top:13px;right:12px;width:7px;height:7px;
      background:#e11d48;border-radius:50%}
    .nb-dark .nb-btn{background:rgba(255,255,255,.08);border-color:rgba(255,255,255,.14);color:#e2e8f0}
    .nb-dark .nb-btn:hover{background:rgba(255,255,255,.16)}
    .nb-dark .nb-panel{background:#1e293b;color:#e2e8f0;border-color:#334155;
      box-shadow:0 20px 50px -12px rgba(0,0,0,.6)}
    .nb-dark .nb-head{border-color:#334155}
    .nb-dark .nb-head button{color:#818cf8}
    .nb-dark .nb-item{border-color:#334155}
    .nb-dark .nb-item:hover{background:#263449}
    .nb-dark .nb-item.unread{background:#25304a}
    .nb-dark .nb-item.unread:hover{background:#2d3a58}
    .nb-dark .nb-item .nb-b{color:#94a3b8}
    .nb-dark .nb-item .nb-time{color:#64748b}
    .nb-dark .nb-empty{color:#64748b}
    `;
    const s = document.createElement('style');
    s.textContent = css;
    document.head.appendChild(s);
  }

  async function req(path, opts) {
    const headers = { 'Content-Type': 'application/json' };
    const t = cfg.token ? cfg.token() : '';
    if (t) headers.Authorization = 'Bearer ' + t;
    const res = await fetch('/api' + path, Object.assign({ headers }, opts || {}));
    if (!res.ok) throw new Error('HTTP ' + res.status);
    return res.json();
  }

  function badge() {
    const slot = document.getElementById('noti-slot');
    if (!slot) return;
    let dot = slot.querySelector('.nb-dot');
    if (!dot) return;
    dot.textContent = unread > 99 ? '99+' : String(unread);
    dot.classList.toggle('show', unread > 0);
  }

  function renderList() {
    const list = document.getElementById('nb-list');
    if (!list) return;
    if (!items.length) {
      list.innerHTML = '<div class="nb-empty">暂无通知，有新的接单 / 退款 / 消息会显示在这里</div>';
      return;
    }
    list.innerHTML = items.map((n) => `
      <div class="nb-item ${n.isRead ? '' : 'unread'}" data-id="${n.id}" data-target="${esc(n.targetUrl)}">
        <div class="nb-t">${esc(n.title)}</div>
        <div class="nb-b">${esc(n.body)}</div>
        <div class="nb-time">${esc(n.createdAt || '')}</div>
        ${n.isRead ? '' : '<span class="nb-new"></span>'}
      </div>`).join('');
    list.querySelectorAll('.nb-item').forEach((el) => {
      el.addEventListener('click', () => openItem(el));
    });
  }

  async function loadList() {
    try {
      const d = await req('/notifications?limit=30');
      items = d.items || [];
      unread = Number(d.unreadCount || 0);
      renderList();
      badge();
    } catch (e) { /* 未登录或网络异常时静默 */ }
  }

  async function refreshUnread() {
    if (!cfg || (cfg.token && !cfg.token())) return;
    if (!pageVisible()) return;   // 后台标签页不发请求
    try {
      const d = await req('/notifications/unread');
      unread = Number(d.unreadCount || 0);
      badge();
      if (panelOpen) await loadList();
    } catch (e) { /* 静默 */ }
  }

  async function openItem(el) {
    const id = Number(el.dataset.id);
    const target = el.dataset.target || '';
    try { await req('/notifications/' + id + '/read', { method: 'POST' }); } catch (e) { /* ignore */ }
    items = items.map((n) => (n.id === id ? Object.assign({}, n, { isRead: true }) : n));
    unread = Math.max(0, unread - 1);
    renderList();
    badge();
    setPanel(false);
    if (cfg.onOpen) cfg.onOpen(target, items.find((n) => n.id === id));
  }

  async function readAll(e) {
    if (e) e.stopPropagation();
    try {
      await req('/notifications/read-all', { method: 'POST' });
      items = items.map((n) => Object.assign({}, n, { isRead: true }));
      unread = 0;
      renderList();
      badge();
    } catch (err) { /* ignore */ }
  }

  function setPanel(open) {
    panelOpen = open;
    const p = document.getElementById('nb-panel');
    if (p) p.classList.toggle('open', open);
    if (open) loadList();
  }

  function mount() {
    const slot = document.getElementById('noti-slot');
    if (!slot) return;
    injectStyles();
    slot.innerHTML = `
      <div class="nb-wrap ${cfg.theme === 'dark' ? 'nb-dark' : ''}">
        <button class="nb-btn" id="nb-btn" title="站内通知">
          <span>🔔</span><span class="nb-label">通知</span><span class="nb-dot"></span>
        </button>
        <div class="nb-panel" id="nb-panel">
          <div class="nb-head"><span>站内通知</span><button id="nb-readall">全部已读</button></div>
          <div class="nb-list" id="nb-list"><div class="nb-empty">加载中…</div></div>
        </div>
      </div>`;
    document.getElementById('nb-btn').addEventListener('click', (e) => {
      e.stopPropagation();
      setPanel(!panelOpen);
    });
    document.getElementById('nb-readall').addEventListener('click', readAll);
    document.addEventListener('click', (e) => {
      const w = slot.querySelector('.nb-wrap');
      if (panelOpen && w && !w.contains(e.target)) setPanel(false);
    });
    badge();
    // 可见性变化时启停轮询：切走暂停、切回立即刷新一次再恢复定时
    document.addEventListener('visibilitychange', () => {
      if (pageVisible()) { refreshUnread(); startTimer(); }
      else stopTimer();
    });
    startTimer();
    refreshUnread();
  }

  global.initNotifyBell = function (options) {
    cfg = options || {};
    if (document.readyState === 'loading') {
      document.addEventListener('DOMContentLoaded', mount);
    } else {
      mount();
    }
  };
  global.refreshNotifyBell = refreshUnread;
})(window);
