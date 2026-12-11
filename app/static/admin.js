/* 云游旅行 · 运营管理后台 —— Vue3 (Composition API)
 * 2026-12-10 版：新增三角色分权（超管/运营/客服）、商品与库存管理、操作日志、账号管理。
 */
const { createApp, ref, computed, onMounted, nextTick } = Vue;
const TOKEN_KEY = 'yunyou_admin_token';
const USER_KEY = 'yunyou_admin_user';
const ROLE_KEY = 'yunyou_admin_role';
const charts = {};

const ROLE_LABEL = { super_admin: '超级管理员', operator: '运营', cs: '客服' };

createApp({
  setup() {
    /* ---------- 登录态 ---------- */
    // 安全约束：登录页不再预填任何账号密码，也不展示口令清单。
    // ?demo=1 只用于展示三种角色的权限说明，不含凭据。
    const demoTip = ref(/[?&]demo=1/.test(location.search));
    const logged = ref(false);
    const lgUser = ref('');
    const lgPass = ref('');
    const lgErr = ref('');
    const lgBusy = ref(false);
    const who = ref('admin');
    const role = ref(sessionStorage.getItem(ROLE_KEY) || '');

    /* ---------- 角色权限 ---------- */
    const isSuper = computed(() => role.value === 'super_admin');
    const canWriteCatalog = computed(() => ['super_admin', 'operator'].includes(role.value));
    const canReviewRefund = computed(() => ['super_admin', 'cs'].includes(role.value));
    const roleText = computed(() => ROLE_LABEL[role.value] || '—');

    /* ---------- 导航（按角色过滤） ---------- */
    const ALL_NAVS = [
      { m: 'dash', ic: '📊', t: '数据概览', roles: ['super_admin', 'operator', 'cs'] },
      { m: 'orders', ic: '📋', t: '订单管理', roles: ['super_admin', 'operator', 'cs'] },
      { m: 'users', ic: '👥', t: '用户与会员', roles: ['super_admin', 'operator', 'cs'] },
      { m: 'refunds', ic: '💰', t: '退款管理', roles: ['super_admin', 'operator', 'cs'] },
      { m: 'guides', ic: '🧭', t: '导游管理', roles: ['super_admin', 'operator'] },
      { m: 'catalog', ic: '🏨', t: '商品与库存', roles: ['super_admin', 'operator'] },
      { m: 'audit', ic: '📜', t: '操作日志', roles: ['super_admin'] },
      { m: 'accounts', ic: '🔑', t: '账号与权限', roles: ['super_admin'] },
      { m: 'ai', ic: '🤖', t: 'AI 运营数据', roles: ['super_admin', 'operator'] },
      { m: 'site', ic: '🌐', t: '返回游客端', roles: ['super_admin', 'operator', 'cs'], sep: true },
    ];
    const navs = computed(() =>
      ALL_NAVS.filter(n => n.roles.includes(role.value || 'super_admin'))
    );
    const TITLES = {
      dash: '📊 数据概览', orders: '📋 订单管理', users: '👥 用户与会员',
      refunds: '💰 退款管理', guides: '🧭 导游管理', catalog: '🏨 商品与库存',
      audit: '📜 操作日志', accounts: '🔑 账号与权限', ai: '🤖 AI 运营数据',
    };
    const current = ref('dash');
    const pageTitle = computed(() => TITLES[current.value] || '');
    const todayLine = ref('—');

    /* ---------- 数据 ---------- */
    const cards = ref([]);
    const tableData = ref({ orders: [], users: [], refunds: [], guides: [], bookings: [] });
    const ui = ref({
      orders: { kw: '', status: '', page: 1, size: 10 },
      users: { kw: '', status: '', page: 1, size: 10 },
      refunds: { kw: '', status: '', page: 1, size: 10 },
      guides: { kw: '', status: '', page: 1, size: 10 },
      bookings: { kw: '', status: '', page: 1, size: 10 },
    });
    const aiMini = ref([]); const aiCaps = ref([]); const aiCities = ref([]); const aiModel = ref('—');

    /* ---------- 工具 ---------- */
    function fmtNum(n) {
      const v = Number(n) || 0;
      return v >= 10000 ? v.toLocaleString('zh-CN', { maximumFractionDigits: 0 }) : String(v);
    }
    const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c =>
      ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
    const stCls = s => 'bd-' + String(s || '').replace(/\s/g, '_');
    const money = v => '¥' + Number(v || 0).toFixed(2);
    const todayStr = () => new Date().toISOString().slice(0, 10);

    async function aapi(path, opt = {}) {
      const h = { 'Content-Type': 'application/json' };
      const token = sessionStorage.getItem(TOKEN_KEY);
      if (token) h['Authorization'] = 'Bearer ' + token;
      try {
        const r = await fetch('/api/admin' + path, {
          method: opt.method || 'GET', headers: h,
          body: opt.body ? JSON.stringify(opt.body) : undefined,
        });
        if (r.status === 401) {
          sessionStorage.removeItem(TOKEN_KEY);
          sessionStorage.removeItem(USER_KEY);
          sessionStorage.removeItem(ROLE_KEY);
          logged.value = false;
        }
        return await r.json();
      } catch (e) { return { ok: false, message: String(e) }; }
    }
    function errText(d) {
      if (!d) return '操作失败';
      if (typeof d.detail === 'string') return d.detail;
      if (Array.isArray(d.detail)) return d.detail.map(x => x.msg || '').join('；');
      return d.message || '操作失败';
    }

    /* ---------- 表格配置 ---------- */
    const CFG = {
      orders: {
        cols: ['订单号', '用户', '类型', '状态', '应付', '实付', '创建时间', '操作'],
        cell: [r => esc(r.orderNo), r => esc(r.user), r => esc(r.type),
          r => `<span class="bdg ${stCls(r.status)}">${esc(r.status)}</span>`,
          r => '¥' + Number(r.payable || 0).toFixed(2), r => r.paid ? '¥' + Number(r.paid).toFixed(2) : '—', r => esc(r.createdAt),
          r => `<div style="display:flex;gap:4px;flex-wrap:wrap">
            <button class="btn mini" onclick="window.__orderDetail(${r.id})">详情</button>
            ${r.statusCode === 'pending_payment'
              ? `<button class="btn mini" style="border-color:#7f1d1d;color:#fca5a5" onclick="window.__orderCancel(${r.id})">取消</button>`
              : ''}
            ${['paid', 'in_progress', 'finished'].includes(r.statusCode) && canReviewRefund.value
              ? `<button class="btn mini" style="border-color:#854d0e;color:#fbbf24" onclick="window.__orderRefund(${r.id})">整单退款</button>`
              : ''}
          </div>`],
        plain: [r => r.orderNo, r => r.user, r => r.type, r => r.status, r => r.payable, r => r.paid, r => r.createdAt, r => ''],
        statusIdx: 3,
      },
      users: {
        cols: ['ID', '昵称', '手机号', '状态', '会员等级', '积分', '注册日期'],
        cell: [r => '<span class="mono">' + r.id + '</span>', r => esc(r.nickname), r => esc(r.phone),
          r => `<span class="bdg ${stCls(r.status)}">${esc(r.status)}</span>`,
          r => `<span class="bdg ${r.member === '金卡会员' ? 'bd-gold' : ''}">${esc(r.member)}</span>`,
          r => r.points, r => esc(r.createdAt)],
        plain: [r => r.id, r => r.nickname, r => r.phone, r => r.status, r => r.member, r => r.points, r => r.createdAt],
        statusIdx: 3,
      },
      refunds: {
        cols: ['退款单号', '商品', '状态', '申请金额', '核准金额', '退款渠道', '申请时间', '操作'],
        cell: [r => esc(r.no), r => esc(r.product || ('订单#' + r.orderId)),
          r => `<span class="bdg ${stCls(r.status)}">${esc(r.status)}</span>`,
          r => '¥' + Number(r.requested || 0).toFixed(2), r => r.approved ? '¥' + Number(r.approved).toFixed(2) : '—',
          r => r.refundChannel === 'alipay_sandbox'
            ? `<span title="${esc(r.alipayRefundNo || '')}" style="color:#1677ff">支付宝沙箱</span>`
            : '<span style="color:#94a3b8">演示支付</span>',
          r => esc(r.requestedAt),
          r => (r.status === '待处理' && canReviewRefund.value)
            ? `<button onclick="window.__refundDecision(${r.id},'approve')" style="background:#16a34a;color:#fff;border:0;border-radius:4px;padding:3px 8px;cursor:pointer;margin-right:4px">通过</button>` +
              `<button onclick="window.__refundDecision(${r.id},'reject')" style="background:#dc2626;color:#fff;border:0;border-radius:4px;padding:3px 8px;cursor:pointer">驳回</button>`
            : (r.status === '待处理' ? '<span style="color:#94a3b8;font-size:11px">无审批权限</span>' : '—')],
        plain: [r => r.no, r => r.product, r => r.status, r => r.requested, r => r.approved, r => r.refundChannel, r => r.requestedAt, r => ''],
        statusIdx: 2,
      },
      guides: {
        cols: ['导游', '城市', '等级', '评分', '带团数', '单价/天', '状态'],
        cell: [r => esc(r.name), r => esc(r.city), r => esc(r.level),
          r => '<span class="star">★ ' + Number(r.rating || 0).toFixed(2) + '</span>', r => r.services,
          r => '¥' + Number(r.price || 0).toFixed(2),
          r => `<span class="bdg ${stCls(r.status)}">${r.status === 'active' ? '可预约' : esc(r.status)}</span>`],
        plain: [r => r.name, r => r.city, r => r.level, r => r.rating, r => r.services, r => r.price, r => r.status === 'active' ? '可预约' : r.status],
        statusIdx: 6,
      },
      bookings: {
        cols: ['预约单号', '城市', '服务日期', '天数', '金额', '状态'],
        cell: [r => esc(r.no), r => esc(r.city), r => esc(r.date), r => r.days + ' 天',
          r => '¥' + Number(r.amount || 0).toFixed(2), r => `<span class="bdg ${stCls(r.status)}">${esc(r.status)}</span>`],
        plain: [r => r.no, r => r.city, r => r.date, r => r.days, r => r.amount, r => r.status],
        statusIdx: 5,
      },
    };

    const statusOpts = computed(() => {
      const out = {};
      Object.keys(CFG).forEach(k => {
        const idx = CFG[k].statusIdx, set = new Set();
        (tableData.value[k] || []).forEach(r => {
          const v = CFG[k].plain[idx](r);
          if (v != null && v !== '') set.add(String(v));
        });
        out[k] = [...set];
      });
      return out;
    });

    function pager(k, page, pages, total) {
      if (!total) return '<div class="tfoot"><span>共 0 条</span></div>';
      let b = '';
      const from = Math.max(1, page - 2), to = Math.min(pages, page + 2);
      if (from > 1) b += `<button onclick="window.__ap('${k}',1)">«</button>`;
      for (let p = from; p <= to; p++) b += `<button class="${p === page ? 'on' : ''}" onclick="window.__ap('${k}',${p})">${p}</button>`;
      if (to < pages) b += `<button onclick="window.__ap('${k}',${pages})">»</button>`;
      return `<div class="tfoot"><span>共 <b>${total}</b> 条 · 第 ${page}/${pages} 页 · 每页 ${ui.value[k].size} 条</span><div class="pager">${b}</div></div>`;
    }

    function renderTable(k) {
      role.value; // 角色变化时重算（退款操作列依赖权限）
      const cfg = CFG[k], st = ui.value[k];
      const kw = (st.kw || '').trim().toLowerCase();
      let list = tableData.value[k] || [];
      if (kw) list = list.filter(r => cfg.plain.some(fn => String(fn(r) == null ? '' : fn(r)).toLowerCase().includes(kw)));
      if (st.status) list = list.filter(r => String(cfg.plain[cfg.statusIdx](r)) === st.status);
      const total = list.length, pages = Math.max(1, Math.ceil(total / st.size));
      if (st.page > pages) st.page = pages;
      const slice = list.slice((st.page - 1) * st.size, st.page * st.size);
      if (!total) return '<div class="empty">没有匹配的数据，换个关键词或筛选条件试试</div>' + pager(k, st.page, pages, total);
      let html = '<div class="table-wrap"><table><thead><tr>' + cfg.cols.map(c => '<th>' + c + '</th>').join('') + '</tr></thead><tbody>';
      slice.forEach(r => { html += '<tr>' + cfg.cell.map(fn => '<td>' + fn(r) + '</td>').join('') + '</tr>'; });
      html += '</tbody></table></div>' + pager(k, st.page, pages, total);
      return html;
    }
    const tables = computed(() => {
      const out = {};
      Object.keys(CFG).forEach(k => { out[k] = renderTable(k); });
      return out;
    });
    window.__ap = (k, p) => { ui.value[k].page = p; };

    function exportCsv(k) {
      const cfg = CFG[k], rows = tableData.value[k] || [];
      const lines = [cfg.cols.join(',')];
      rows.forEach(r => lines.push(cfg.plain.map(fn => '"' + String(fn(r) == null ? '' : fn(r)).replace(/"/g, '""') + '"').join(',')));
      const blob = new Blob(['\ufeff' + lines.join('\n')], { type: 'text/csv;charset=utf-8' });
      const url = URL.createObjectURL(blob), a = document.createElement('a');
      a.href = url; a.download = k + '_' + new Date().toISOString().slice(0, 10) + '.csv';
      document.body.appendChild(a); a.click(); a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    }

    /* ---------- ECharts ---------- */
    const AXIS = {
      axisLine: { lineStyle: { color: '#2a3a5c' } },
      axisLabel: { color: '#94a3b8', fontSize: 10 },
      splitLine: { lineStyle: { color: '#ffffff0d' } },
    };
    const PIE_COLORS = ['#6366f1', '#22d3ee', '#a78bfa', '#34d399', '#fbbf24', '#f472b6', '#60a5fa'];
    function chart(id) {
      if (!window.echarts) return null;
      const el = document.getElementById(id);
      if (!el) return null;
      if (!charts[id]) charts[id] = echarts.init(el, 'dark');
      return charts[id];
    }
    function resizeCharts() { Object.values(charts).forEach(c => { try { c.resize(); } catch (e) {} }); }
    window.addEventListener('resize', resizeCharts);

    /* ---------- 登录 / 退出 ---------- */
    async function doLogin() {
      lgErr.value = ''; lgBusy.value = true;
      const d = await aapi('/login', { method: 'POST', body: { username: lgUser.value.trim(), password: lgPass.value } });
      lgBusy.value = false;
      if (d.ok) {
        sessionStorage.setItem(TOKEN_KEY, d.token);
        sessionStorage.setItem(USER_KEY, d.displayName || d.username || lgUser.value.trim());
        sessionStorage.setItem(ROLE_KEY, d.roleCode || 'super_admin');
        enter();
        nextTick(() => setupNotify());
      } else lgErr.value = d.detail || d.message || '登录失败，请重试';
    }
    async function doLogout() {
      await aapi('/logout', { method: 'POST' });
      sessionStorage.removeItem(TOKEN_KEY);
      sessionStorage.removeItem(USER_KEY);
      sessionStorage.removeItem(ROLE_KEY);
      logged.value = false;
      lgPass.value = '';
      lgUser.value = '';
      role.value = '';
    }
    /* ---------- 修改密码 ---------- */
    const pw = ref({ open: false, oldPassword: '', newPassword: '', confirm: '', busy: false, err: '' });

    function changeAdminPassword() {
      pw.value = { open: true, oldPassword: '', newPassword: '', confirm: '', busy: false, err: '' };
    }

    // 与后端 security.password_problem 同一套规则，先在本地拦一道，省一次往返
    function passwordIssue(v) {
      if (!v || v.length < 10) return '密码至少 10 位';
      if (v.length > 64) return '密码最长 64 位';
      if (!/[A-Za-z]/.test(v) || !/\d/.test(v)) return '密码需要同时包含字母和数字';
      if (new Set(v).size < 4) return '密码字符重复过多，请换一个';
      const low = v.toLowerCase();
      for (const seq of ['0123456789', 'abcdefghijklmnopqrstuvwxyz', 'qwertyuiop', 'asdfghjkl', 'zxcvbnm']) {
        for (let i = 0; i + 4 <= seq.length; i++) {
          if (low.includes(seq.slice(i, i + 4))) return '密码包含连续序列，请换一个';
        }
      }
      return '';
    }

    async function submitPassword() {
      const f = pw.value;
      f.err = '';
      const issue = passwordIssue(f.newPassword);
      if (issue) { f.err = issue; return; }
      if (f.newPassword !== f.confirm) { f.err = '两次输入的新密码不一致'; return; }
      if (f.oldPassword === f.newPassword) { f.err = '新密码不能与原密码相同'; return; }
      f.busy = true;
      const d = await aapi('/change-password', {
        method: 'POST',
        body: { oldPassword: f.oldPassword, newPassword: f.newPassword },
      });
      f.busy = false;
      if (d.ok) {
        f.open = false;
        sessionStorage.removeItem(TOKEN_KEY);
        sessionStorage.removeItem(USER_KEY);
        sessionStorage.removeItem(ROLE_KEY);
        logged.value = false;
        role.value = '';
        lgUser.value = '';
        lgPass.value = '';
        lgErr.value = '密码已修改，请用新密码重新登录';
      } else {
        f.err = errText(d);
      }
    }
    function enter() {
      who.value = sessionStorage.getItem(USER_KEY) || 'admin';
      role.value = sessionStorage.getItem(ROLE_KEY) || '';
      logged.value = true;
      nextTick(() => go('dash'));
    }
    function setupNotify() {
      if (typeof window.initNotifyBell !== 'function') return;
      window.initNotifyBell({
        theme: 'dark',
        token: () => sessionStorage.getItem(TOKEN_KEY) || '',
        onOpen: (target) => {
          const t = String(target || '');
          if (t.indexOf('admin:') === 0) go(t.slice(6));
        },
      });
    }

    /* ---------- 导航切换 ---------- */
    function go(m) {
      if (m === 'site') { window.open('/', '_blank'); return; }
      current.value = m;
      if (m === 'dash') loadDash();
      else if (m === 'orders') loadOrders();
      else if (m === 'users') loadUsers();
      else if (m === 'refunds') loadRefunds();
      else if (m === 'guides') loadGuides();
      else if (m === 'catalog') loadCatalog();
      else if (m === 'audit') { loadAudit(); loadLoginAttempts(); }
      else if (m === 'accounts') loadAccounts();
      else if (m === 'ai') loadAI();
    }

    /* ---------- 数据概览 ---------- */
    async function loadDash() {
      const d = await aapi('/overview');
      if (d.cards) {
        cards.value = d.cards;
        if (d.today) todayLine.value = '今日 ' + d.today.orders + ' 单 · ¥' + fmtNum(d.today.amount);
      }
      const t = await aapi('/order-trend?days=14');
      const c1 = chart('chart-trend');
      if (c1 && t.labels) c1.setOption({
        backgroundColor: 'transparent', tooltip: { trigger: 'axis' },
        legend: { data: ['订单量', '营收(元)'], textStyle: { color: '#94a3b8' } },
        grid: { left: 40, right: 50, top: 40, bottom: 30 },
        xAxis: { type: 'category', data: t.labels, ...AXIS },
        yAxis: [{ type: 'value', ...AXIS }, { type: 'value', ...AXIS }],
        series: [
          { name: '订单量', type: 'bar', data: t.counts, itemStyle: { color: '#6366f1', borderRadius: [4, 4, 0, 0] }, barMaxWidth: 18 },
          { name: '营收(元)', type: 'line', yAxisIndex: 1, data: t.amounts, smooth: true, symbolSize: 5,
            lineStyle: { color: '#22d3ee', width: 2 }, itemStyle: { color: '#22d3ee' },
            areaStyle: { color: new echarts.graphic.LinearGradient(0, 0, 0, 1,
              [{ offset: 0, color: '#22d3ee33' }, { offset: 1, color: '#22d3ee00' }]) } },
        ],
      });
      const dist = await aapi('/order-distribution');
      const c2 = chart('chart-type');
      if (c2 && dist.types) c2.setOption({
        backgroundColor: 'transparent', color: PIE_COLORS, tooltip: { trigger: 'item' },
        legend: { bottom: 0, textStyle: { color: '#94a3b8', fontSize: 11 } },
        series: [{ type: 'pie', radius: ['42%', '68%'], center: ['50%', '44%'], avoidLabelOverlap: true,
          itemStyle: { borderColor: '#1a2740', borderWidth: 2 },
          label: { color: '#e2e8f0', fontSize: 11, formatter: '{b}\n{c}' }, data: dist.types }],
      });
      const c3 = chart('chart-status');
      if (c3 && dist.statuses) c3.setOption({
        backgroundColor: 'transparent', tooltip: { trigger: 'axis' },
        grid: { left: 70, right: 30, top: 20, bottom: 30 },
        xAxis: { type: 'value', ...AXIS },
        yAxis: { type: 'category', data: dist.statuses.map(s => s.name), ...AXIS },
        series: [{ type: 'bar', data: dist.statuses.map(s => s.value), barMaxWidth: 20,
          itemStyle: { color: new echarts.graphic.LinearGradient(0, 0, 1, 0,
            [{ offset: 0, color: '#8b5cf6' }, { offset: 1, color: '#22d3ee' }]), borderRadius: [0, 5, 5, 0] },
          label: { show: true, position: 'right', color: '#e2e8f0' } }],
      });
      setTimeout(resizeCharts, 50);
    }

    /* ---------- 列表模块 ---------- */
    async function loadOrders() { const d = await aapi('/orders?limit=200'); tableData.value.orders = d.items || []; }
    async function loadUsers() { const d = await aapi('/users?limit=200'); tableData.value.users = d.items || []; }
    async function loadRefunds() { const d = await aapi('/refunds?limit=200'); tableData.value.refunds = d.items || []; }
    window.__refundDecision = async (id, action) => {
      const label = action === 'approve' ? '通过' : '驳回';
      if (!confirm('确认' + label + '退款申请 #' + id + '？')) return;
      const d = await aapi('/refund-requests/' + id + '/' + action, {
        method: 'POST', body: { note: '后台审批' + label },
      });
      if (d && d.detail) { alert('操作失败：' + errText(d)); return; }
      await loadRefunds();
      if (typeof loadDash === 'function') await loadDash();
      let msg = label + '成功：退款申请 #' + id;
      if (action === 'approve' && d && d.refundChannel === 'alipay_sandbox') {
        msg += '\n支付宝沙箱退款已提交，退款单号：' + (d.alipayRefundNo || '') +
               '\n支付宝交易号：' + (d.alipayTradeNo || '');
      }
      alert(msg);
    };

    /* ---------- 订单详情 / 取消 / 整单退款 ---------- */
    function overlay(title, innerHtml, width) {
      const mask = document.createElement('div');
      mask.style.cssText = 'position:fixed;inset:0;background:#000b;display:flex;align-items:center;' +
        'justify-content:center;z-index:200;padding:20px';
      mask.innerHTML = `<div class="modal wide" style="width:${width || 720}px;max-width:100%;max-height:88vh;overflow:auto;background:#151f3a;border:1px solid #26345a;border-radius:14px">
        <h3 style="padding:16px 20px;border-bottom:1px solid #26345a">${title}</h3>
        <div style="padding:16px 20px">${innerHtml}</div>
        <div class="modal-foot" style="padding:12px 20px;border-top:1px solid #26345a;text-align:right">
          <button class="btn" id="ov-close">关闭</button>
        </div></div>`;
      document.body.appendChild(mask);
      const close = () => mask.remove();
      mask.querySelector('#ov-close').onclick = close;
      mask.addEventListener('click', (e) => { if (e.target === mask) close(); });
      return close;
    }

    window.__orderDetail = async (id) => {
      const d = await aapi('/orders/' + id);
      if (!d || !d.order) { alert('加载失败：' + errText(d)); return; }
      const o = d.order;
      const itemRows = (d.items || []).map(it => `<tr>
        <td>${esc(it.productName)}</td><td>${esc(it.status)}</td>
        <td>¥${Number(it.saleAmount).toFixed(2)}</td>
        <td>${it.refundedAmount ? '¥' + Number(it.refundedAmount).toFixed(2) : '—'}</td>
        <td>${it.settlementAmount ? '¥' + Number(it.settlementAmount).toFixed(2) : '—'}</td>
        <td>${esc(it.travelTime || '—')}</td></tr>`).join('');
      const payRows = (d.payments || []).map(p => `<tr>
        <td class="mono">${esc(p.paymentNo)}</td><td>${esc(p.method)}</td>
        <td>¥${Number(p.amount).toFixed(2)}</td><td>${esc(p.status)}</td>
        <td>${esc(p.paidAt || '—')}</td></tr>`).join('');
      const rfRows = (d.refunds || []).map(r => `<tr>
        <td class="mono">${esc(r.no)}</td><td>¥${Number(r.requested).toFixed(2)}</td>
        <td>${r.approved ? '¥' + Number(r.approved).toFixed(2) : '—'}</td>
        <td>${esc(r.statusCode)}</td><td>${esc(r.requestedAt || '—')}</td></tr>`).join('');
      const html = `
        <div style="display:grid;grid-template-columns:repeat(3,1fr);gap:10px;margin-bottom:14px;font-size:12.5px;color:#cbd5e1">
          <div>订单号：<b>${esc(o.orderNo)}</b></div><div>用户：<b>${esc(o.user)}</b> ${esc(o.phone)}</div>
          <div>类型：<b>${esc(o.type)}</b></div>
          <div>状态：<b>${esc(o.status)}</b></div><div>应付：<b>¥${o.payable.toFixed(2)}</b></div>
          <div>实付：<b>¥${o.paid.toFixed(2)}</b></div>
          <div>已退：<b>¥${o.refunded.toFixed(2)}</b></div><div>成本：¥${o.settlement.toFixed(2)}</div>
          <div>创建：${esc(o.createdAt)}</div>
        </div>
        <div style="font-size:12px;color:#93a3c4;margin:10px 0 6px">订单明细</div>
        <table><thead><tr><th>商品</th><th>状态</th><th>售价</th><th>已退</th><th>结算价</th><th>出行时间</th></tr></thead>
          <tbody>${itemRows || '<tr><td colspan="6">无</td></tr>'}</tbody></table>
        <div style="font-size:12px;color:#93a3c4;margin:14px 0 6px">支付单</div>
        <table><thead><tr><th>支付单号</th><th>方式</th><th>金额</th><th>状态</th><th>支付时间</th></tr></thead>
          <tbody>${payRows || '<tr><td colspan="5">无</td></tr>'}</tbody></table>
        <div style="font-size:12px;color:#93a3c4;margin:14px 0 6px">退款申请</div>
        <table><thead><tr><th>退款单号</th><th>申请金额</th><th>核准金额</th><th>状态</th><th>申请时间</th></tr></thead>
          <tbody>${rfRows || '<tr><td colspan="5">无</td></tr>'}</tbody></table>`;
      overlay('订单详情 · ' + esc(o.orderNo), html, 780);
    };

    window.__orderCancel = async (id) => {
      if (!confirm('确认取消订单 #' + id + '？取消后释放占用的库存，不可恢复。')) return;
      const d = await aapi('/orders/' + id + '/cancel', { method: 'POST', body: {} });
      if (d && d.detail) { alert('取消失败：' + errText(d)); return; }
      await loadOrders();
      alert(d.message || '已取消');
    };

    window.__orderRefund = async (id) => {
      if (!confirm('确认对订单 #' + id + ' 整单退款？将逐条明细创建退款申请并立即审批。')) return;
      const d = await aapi('/orders/' + id + '/refund-all', { method: 'POST', body: {} });
      if (d && d.detail) { alert('退款失败：' + errText(d)); return; }
      await loadOrders();
      await loadRefunds();
      alert((d.message || '已退款') + (d.results && d.results.length ? '\n明细结果：' +
        d.results.map(r => '#' + r.refundRequestId + (r.ok ? ' 成功' : ' 失败')).join('，') : ''));
    };

    async function loadGuides() {
      const d = await aapi('/guides?limit=200');
      tableData.value.guides = d.guides || []; tableData.value.bookings = d.bookings || [];
    }

    /* ---------- 商品与库存 ---------- */
    const cat = ref({
      tab: 'hotels', kw: '', status: '', page: 1, size: 12,
      items: [], total: 0, loading: false, summary: {},
      editOpen: false, editKind: 'hotel', editId: 0, editForm: {},
      subOpen: false, subKind: 'room', subItems: [], subTitle: '', subTargetId: 0,
      subForm: { name: '', categoryCode: '', maxGuests: 2 },
      invOpen: false, invKind: 'ticket', invTargetId: 0, invTargetName: '',
      invRows: [], invFrom: '', invTo: '',
      invForm: { fromDate: '', toDate: '', salePrice: '', totalInventory: '', statusCode: '' },
      createOpen: false,
      createForm: { name: '', areaId: 0, supplierId: 0, typeCode: '', star: '', address: '', summary: '', salePrice: 399, totalInventory: 10 },
      areas: [], suppliers: [],
      supOpen: false, supList: [], supLoading: false,
      supForm: { name: '', typeCode: 'hotel', areaId: 0, contactName: '', contactPhone: '' },
      busy: false,
    });

    function resetCatForm() {
      cat.value.invForm = { fromDate: todayStr(), toDate: '', salePrice: '', totalInventory: '', statusCode: '' };
    }

    async function loadCatalog() {
      cat.value.loading = true;
      const isHotel = cat.value.tab === 'hotels';
      const q = '?keyword=' + encodeURIComponent(cat.value.kw) +
        '&status=' + encodeURIComponent(cat.value.status) +
        '&page=' + cat.value.page + '&size=' + cat.value.size;
      const d = await aapi('/catalog/' + (isHotel ? 'hotels' : 'spots') + q);
      cat.value.items = d.items || [];
      cat.value.total = d.total || 0;
      cat.value.loading = false;
      const s = await aapi('/catalog/summary');
      if (s.ok) cat.value.summary = s;
    }
    function switchCatTab(t) {
      if (cat.value.tab === t) return;
      cat.value.tab = t; cat.value.page = 1; cat.value.kw = ''; cat.value.status = '';
      loadCatalog();
    }
    function catPage(delta) {
      const pages = Math.max(1, Math.ceil(cat.value.total / cat.value.size));
      const next = cat.value.page + delta;
      if (next < 1 || next > pages) return;
      cat.value.page = next; loadCatalog();
    }

    function openEdit(kind, row) {
      cat.value.editKind = kind;
      cat.value.editId = row.id;
      cat.value.editForm = kind === 'hotel'
        ? { name: row.hotel_name, code: row.hotel_code, address: row.address, summary: row.summary, statusCode: row.status_code, typeCode: row.hotel_type_code, star: row.star_rating_code }
        : { name: row.scenic_name, code: row.scenic_code, address: row.address, summary: row.summary, statusCode: row.status_code, typeCode: row.scenic_type_code, star: row.rating_code };
      cat.value.editOpen = true;
    }

    async function saveEdit() {
      if (!canWriteCatalog.value) return alert('当前角色无商品写入权限');
      const f = cat.value.editForm, isHotel = cat.value.editKind === 'hotel';
      if (!String(f.name || '').trim()) return alert('名称不能为空');
      const body = isHotel
        ? { hotelName: f.name, address: f.address, summary: f.summary, statusCode: f.statusCode, hotelTypeCode: f.typeCode, starRatingCode: f.star }
        : { scenicName: f.name, address: f.address, summary: f.summary, statusCode: f.statusCode, scenicTypeCode: f.typeCode, ratingCode: f.star };
      cat.value.busy = true;
      const d = await aapi('/catalog/' + (isHotel ? 'hotels' : 'spots') + '/' + cat.value.editId, { method: 'PUT', body });
      cat.value.busy = false;
      if (!d.ok) return alert('保存失败：' + errText(d));
      cat.value.editOpen = false;
      await loadCatalog();
    }

    /* ---------- 新建商品（平台自营上新货） ---------- */
    async function loadCatOptions() {
      if (cat.value.areas.length) return;
      const d = await aapi('/catalog/options');
      if (d.ok) {
        cat.value.areas = d.areas || [];
        cat.value.suppliers = d.suppliers || [];
      }
    }

    function openCreate() {
      if (!canWriteCatalog.value) return alert('当前角色无商品写入权限');
      loadCatOptions();
      const isHotel = cat.value.tab === 'hotels';
      cat.value.createForm = {
        name: '', areaId: 0, supplierId: 0,
        typeCode: isHotel ? 'business' : 'heritage',
        star: isHotel ? '4' : '4A',
        address: '', summary: '',
        salePrice: 399, totalInventory: 10,
      };
      cat.value.createOpen = true;
    }

    async function saveCreate() {
      if (!canWriteCatalog.value) return alert('当前角色无商品写入权限');
      const f = cat.value.createForm;
      if (!String(f.name || '').trim()) return alert('名称不能为空');
      if (!f.areaId) return alert('请选择城市');
      if (!f.supplierId) return alert('请选择供应商');
      const isHotel = cat.value.tab === 'hotels';
      const body = isHotel
        ? { hotelName: f.name, address: f.address, summary: f.summary, hotelTypeCode: f.typeCode,
            starRatingCode: f.star, areaId: f.areaId, supplierId: f.supplierId, statusCode: 'pending',
            salePrice: Number(f.salePrice) || 399, totalInventory: Number(f.totalInventory) || 0 }
        : { scenicName: f.name, address: f.address, summary: f.summary, scenicTypeCode: f.typeCode,
            ratingCode: f.star, areaId: f.areaId, supplierId: f.supplierId, statusCode: 'pending',
            salePrice: Number(f.salePrice) || 399, totalInventory: Number(f.totalInventory) || 0 };
      cat.value.busy = true;
      const d = await aapi('/catalog/' + (isHotel ? 'hotels' : 'spots'), { method: 'POST', body });
      cat.value.busy = false;
      if (!d.ok) return alert('创建失败：' + errText(d));
      cat.value.createOpen = false;
      alert(d.message || '已创建');
      cat.value.status = '';
      cat.value.page = 1;
      await loadCatalog();
    }

    /* ---------- 供应商管理 ---------- */
    async function openSuppliers() {
      if (!canWriteCatalog.value) return alert('当前角色无商品写入权限');
      cat.value.supOpen = true;
      await loadCatOptions();
      await loadSuppliers();
    }

    async function loadSuppliers() {
      cat.value.supLoading = true;
      try {
        const d = await aapi('/suppliers');
        cat.value.supList = d.items || [];
      } finally {
        cat.value.supLoading = false;
      }
    }

    async function saveSupplier() {
      if (!canWriteCatalog.value) return alert('当前角色无商品写入权限');
      const f = cat.value.supForm;
      if (!String(f.name || '').trim()) return alert('请填写供应商名称');
      if (!f.areaId) return alert('请选择城市');
      const d = await aapi('/suppliers', { method: 'POST', body: f });
      if (!d.ok) return alert('新增失败：' + errText(d));
      alert(d.message || '已新增');
      cat.value.supForm = { name: '', typeCode: 'hotel', areaId: 0, contactName: '', contactPhone: '' };
      await loadSuppliers();
      await loadCatOptions();
    }

    async function toggleSupplier(s) {
      if (!canWriteCatalog.value) return alert('当前角色无商品写入权限');
      const next = s.statusCode === 'active' ? 'inactive' : 'active';
      if (!confirm((next === 'inactive' ? '停用' : '启用') + '供应商「' + s.name + '」？')) return;
      const d = await aapi('/suppliers/' + s.id, { method: 'PUT', body: { statusCode: next } });
      if (!d.ok) return alert('操作失败：' + errText(d));
      await loadSuppliers();
      await loadCatOptions();
    }

    /* ---------- 新增房型 / 票种 ---------- */
    async function saveSub() {
      if (!canWriteCatalog.value) return alert('当前角色无商品写入权限');
      const kind = cat.value.subKind;
      const name = String(cat.value.subForm.name || '').trim();
      if (!name) return alert('请填写名称');
      const isRoom = kind === 'room';
      const base = isRoom
        ? '/catalog/hotels/' + cat.value.subTargetId + '/rooms'
        : '/catalog/spots/' + cat.value.subTargetId + '/tickets';
      const body = isRoom
        ? {
            roomTypeName: name,
            categoryCode: cat.value.subForm.categoryCode || 'standard',
            maxGuests: Number(cat.value.subForm.maxGuests) || 2,
          }
        : { ticketTypeName: name, categoryCode: cat.value.subForm.categoryCode || 'adult' };
      cat.value.busy = true;
      const d = await aapi(base, { method: 'POST', body });
      cat.value.busy = false;
      if (!d.ok) return alert('添加失败：' + errText(d));
      cat.value.subForm = { name: '', categoryCode: isRoom ? 'standard' : 'adult', maxGuests: 2 };
      await loadCatalog();
      // 重新拉子项列表，让新加的那条立刻出现
      const sub = await aapi(base);
      cat.value.subItems = sub.items || [];
    }

    async function openSub(kind, row) {
      cat.value.subKind = kind;
      cat.value.subTargetId = row.id;
      cat.value.subForm = { name: '', categoryCode: kind === 'room' ? 'standard' : 'adult', maxGuests: 2 };
      cat.value.subTitle = (kind === 'room' ? '房型' : '票种') + ' · ' + (row.hotel_name || row.scenic_name);
      const base = kind === 'room' ? '/catalog/hotels/' + row.id + '/rooms' : '/catalog/spots/' + row.id + '/tickets';
      const d = await aapi(base);
      cat.value.subItems = d.items || [];
      cat.value.subOpen = true;
    }

    async function openInventory(kind, id, name) {
      cat.value.invKind = kind;
      cat.value.invTargetId = id;
      cat.value.invTargetName = name;
      resetCatForm();
      cat.value.invOpen = true;
      await loadInventory();
    }

    async function loadInventory() {
      const d = await aapi('/catalog/inventory?kind=' + cat.value.invKind + '&targetId=' + cat.value.invTargetId + '&days=14');
      cat.value.invRows = d.items || [];
      cat.value.invFrom = d.fromDate || ''; cat.value.invTo = d.toDate || '';
    }

    async function saveInventory() {
      if (!canWriteCatalog.value) return alert('当前角色无商品写入权限');
      const f = cat.value.invForm;
      const body = { kind: cat.value.invKind, targetId: cat.value.invTargetId, fromDate: f.fromDate, toDate: f.toDate || null };
      if (f.salePrice !== '' && f.salePrice != null) body.salePrice = Number(f.salePrice);
      if (f.totalInventory !== '' && f.totalInventory != null) body.totalInventory = Number(f.totalInventory);
      if (f.statusCode) body.statusCode = f.statusCode;
      if (body.salePrice == null && body.totalInventory == null && !body.statusCode) {
        return alert('请至少填写价格、库存或状态中的一项');
      }
      cat.value.busy = true;
      const d = await aapi('/catalog/inventory', { method: 'PUT', body });
      cat.value.busy = false;
      if (!d.ok) return alert('调整失败：' + errText(d));
      alert(d.message || '已保存');
      await loadInventory();
    }

    /* ---------- 操作日志 ---------- */
    const audit = ref({ items: [], total: 0, page: 1, size: 30, action: '', loading: false });
    async function loadAudit() {
      audit.value.loading = true;
      const d = await aapi('/operation-logs?page=' + audit.value.page + '&size=' + audit.value.size +
        '&action=' + encodeURIComponent(audit.value.action));
      audit.value.items = d.items || [];
      audit.value.total = d.total || 0;
      audit.value.loading = false;
    }
    function auditPage(delta) {
      const pages = Math.max(1, Math.ceil(audit.value.total / audit.value.size));
      const next = audit.value.page + delta;
      if (next < 1 || next > pages) return;
      audit.value.page = next; loadAudit();
    }

    /* ---------- 后台登录尝试 ---------- */
    const login = ref({ items: [], total: 0, page: 1, size: 15, onlyFailed: 1, fails: 0, ips: 0, accounts: 0, loading: false });
    async function loadLoginAttempts() {
      login.value.loading = true;
      const d = await aapi('/login-attempts?page=' + login.value.page + '&size=' + login.value.size +
        '&onlyFailed=' + login.value.onlyFailed);
      login.value.items = d.items || [];
      login.value.total = d.total || 0;
      const s = d.last24h || {};
      login.value.fails = s.fails || 0;
      login.value.ips = s.ips || 0;
      login.value.accounts = s.accounts || 0;
      login.value.loading = false;
    }
    function loginPage(delta) {
      const pages = Math.max(1, Math.ceil(login.value.total / login.value.size));
      const next = login.value.page + delta;
      if (next < 1 || next > pages) return;
      login.value.page = next; loadLoginAttempts();
    }

    /* ---------- 账号管理 ---------- */
    const acc = ref({ items: [], roles: [], form: { username: '', password: '', displayName: '', roleCode: 'cs' }, busy: false, creating: false });
    async function loadAccounts() {
      const d = await aapi('/accounts');
      acc.value.items = d.items || [];
      acc.value.roles = d.roles || [];
    }
    function toggleCreate() { acc.value.creating = !acc.value.creating; }
    async function createAccount() {
      const f = acc.value.form;
      if (!f.username.trim()) return alert('请填写账号');
      if (f.password.length < 8) return alert('密码至少 8 位');
      acc.value.busy = true;
      const d = await aapi('/accounts', { method: 'POST', body: { username: f.username.trim(), password: f.password, displayName: f.displayName || f.username, roleCode: f.roleCode } });
      acc.value.busy = false;
      if (!d.ok) return alert('创建失败：' + errText(d));
      acc.value.form = { username: '', password: '', displayName: '', roleCode: 'cs' };
      acc.value.creating = false;
      await loadAccounts();
    }
    async function changeRole(row, code) {
      if (code === row.role_code) return;
      if (!confirm(`把「${row.username}」的角色改为 ${ROLE_LABEL[code] || code}？`)) { await loadAccounts(); return; }
      const d = await aapi('/accounts/' + row.id, { method: 'PUT', body: { roleCode: code } });
      if (!d.ok) alert('修改失败：' + errText(d));
      await loadAccounts();
    }
    async function toggleStatus(row) {
      const next = row.status_code === 'active' ? 'inactive' : 'active';
      if (!confirm(`确认${next === 'inactive' ? '停用' : '启用'}账号「${row.username}」？`)) return;
      const d = await aapi('/accounts/' + row.id, { method: 'PUT', body: { statusCode: next } });
      if (!d.ok) alert('操作失败：' + errText(d));
      await loadAccounts();
    }

    /* ---------- AI 运营 ---------- */
    async function loadAI() {
      const d = await aapi('/ai-ops');
      if (!d.kb) return;
      const p = d.products || {};
      aiMini.value = [
        { l: '知识库分片', n: d.kb.chunks },
        { l: '覆盖城市', n: (d.kb.cities || []).length },
        { l: '商品总量', n: (p.hotels || 0) + (p.scenic || 0) + (p.flights || 0) + (p.trains || 0) },
        { l: 'AI联动预约', n: d.aiLinkedBookings },
      ];
      aiModel.value = d.model || '—';
      aiCaps.value = d.capabilities || [];
      aiCities.value = d.kb.cities || [];
      const bt = d.kb.byType || {};
      const c = chart('chart-kb');
      if (c) {
        c.setOption({
          backgroundColor: 'transparent', color: PIE_COLORS, tooltip: { trigger: 'item' },
          legend: { bottom: 0, textStyle: { color: '#94a3b8', fontSize: 10 } },
          series: [{ type: 'pie', radius: '62%', center: ['50%', '43%'],
            itemStyle: { borderColor: '#1a2740', borderWidth: 2 },
            label: { color: '#e2e8f0', fontSize: 10 },
            data: Object.entries(bt).map(([k, v]) => ({ name: k, value: v })) }],
        });
        setTimeout(() => c.resize(), 50);
      }
    }

    /* ---------- 启动 ---------- */
    onMounted(async () => {
      if (!sessionStorage.getItem(TOKEN_KEY)) return;
      const me = await aapi('/me');
      if (!me.ok) return;
      sessionStorage.setItem(USER_KEY, me.displayName || me.username || '管理员');
      sessionStorage.setItem(ROLE_KEY, me.roleCode || 'super_admin');
      enter();
      nextTick(() => setupNotify());
    });

    return {
      logged, lgUser, lgPass, lgErr, lgBusy, who, role, roleText, demoTip,
      isSuper, canWriteCatalog, canReviewRefund,
      navs, current, pageTitle, todayLine,
      cards, tables, ui, statusOpts, aiMini, aiCaps, aiCities, aiModel,
      fmtNum, money, esc, stCls, doLogin, doLogout, changeAdminPassword,
      pw, submitPassword, passwordIssue, go, exportCsv,
      cat, loadCatalog, switchCatTab, catPage, openEdit, saveEdit, openSub,
    openCreate, saveCreate, saveSub,
      openSuppliers, loadSuppliers, saveSupplier, toggleSupplier,
      openInventory, loadInventory, saveInventory, errText,
      audit, loadAudit, auditPage,
      login, loadLoginAttempts, loginPage,
      acc, loadAccounts, toggleCreate, createAccount, changeRole, toggleStatus,
      ROLE_LABEL,
    };
  },
}).mount('#app');
