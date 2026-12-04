/* 云游旅行 · 运营管理后台 —— Vue3 (Composition API) | 2026-12-01 增强版 */
const { createApp, ref, computed, onMounted, nextTick } = Vue;
const TOKEN_KEY = 'yunyou_admin_token';
const USER_KEY = 'yunyou_admin_user';
const charts = {};

createApp({
  setup() {
    /* ---------- 登录态 ---------- */
    const logged = ref(false);
    const lgUser = ref('admin');
    const lgPass = ref('123456');
    const lgErr = ref('');
    const lgBusy = ref(false);
    const who = ref('admin');

    /* ---------- 导航 ---------- */
    const navs = [
      { m: 'dash', ic: '📊', t: '数据概览' },
      { m: 'orders', ic: '📋', t: '订单管理' },
      { m: 'users', ic: '👥', t: '用户与会员' },
      { m: 'refunds', ic: '💰', t: '退款管理' },
      { m: 'guides', ic: '🧭', t: '导游管理' },
      { m: 'ai', ic: '🤖', t: 'AI 运营数据' },
      { m: 'site', ic: '🌐', t: '返回游客端', sep: true },
    ];
    const TITLES = {
      dash: '📊 数据概览', orders: '📋 订单管理', users: '👥 用户与会员',
      refunds: '💰 退款管理', guides: '🧭 导游管理', ai: '🤖 AI 运营数据',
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
          logged.value = false;
        }
        return await r.json();
      } catch (e) { return { ok: false, message: String(e) }; }
    }

    /* ---------- 表格配置：列 / 展示 / 纯文本 / 状态列 ---------- */
    const CFG = {
      orders: {
        cols: ['订单号', '用户', '类型', '状态', '应付', '实付', '创建时间'],
        cell: [r => esc(r.orderNo), r => esc(r.user), r => esc(r.type),
          r => `<span class="bdg ${stCls(r.status)}">${esc(r.status)}</span>`,
          r => '¥' + Number(r.payable || 0).toFixed(2), r => r.paid ? '¥' + Number(r.paid).toFixed(2) : '—', r => esc(r.createdAt)],
        plain: [r => r.orderNo, r => r.user, r => r.type, r => r.status, r => r.payable, r => r.paid, r => r.createdAt],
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
          r => r.status === '待处理'
            ? `<button onclick="window.__refundDecision(${r.id},'approve')" style="background:#16a34a;color:#fff;border:0;border-radius:4px;padding:3px 8px;cursor:pointer;margin-right:4px">通过</button>` +
              `<button onclick="window.__refundDecision(${r.id},'reject')" style="background:#dc2626;color:#fff;border:0;border-radius:4px;padding:3px 8px;cursor:pointer">驳回</button>`
            : '—'],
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

    /* 状态筛选选项（从数据实时提取） */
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

    /* 分页条（按钮走全局函数，避免 v-html 内的事件绑定问题） */
    function pager(k, page, pages, total) {
      if (!total) return '<div class="tfoot"><span>共 0 条</span></div>';
      let b = '';
      const from = Math.max(1, page - 2), to = Math.min(pages, page + 2);
      if (from > 1) b += `<button onclick="window.__ap('${k}',1)">«</button>`;
      for (let p = from; p <= to; p++) b += `<button class="${p === page ? 'on' : ''}" onclick="window.__ap('${k}',${p})">${p}</button>`;
      if (to < pages) b += `<button onclick="window.__ap('${k}',${pages})">»</button>`;
      return `<div class="tfoot"><span>共 <b>${total}</b> 条 · 第 ${page}/${pages} 页 · 每页 ${ui.value[k].size} 条</span><div class="pager">${b}</div></div>`;
    }

    /* 表格渲染：搜索 → 状态筛选 → 分页 */
    function renderTable(k) {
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

    /* 导出 CSV */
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
        enter();
        nextTick(() => setupNotify());
      } else lgErr.value = d.detail || d.message || '登录失败，请重试';
    }
    async function doLogout() {
      await aapi('/logout', { method: 'POST' });
      sessionStorage.removeItem(TOKEN_KEY); sessionStorage.removeItem(USER_KEY);
      logged.value = false;
    }
    async function changeAdminPassword() {
      const oldPassword = prompt('请输入当前管理员密码');
      if (oldPassword === null) return;
      const newPassword = prompt('请输入新密码（至少 8 位）');
      if (newPassword === null) return;
      const d = await aapi('/change-password', {
        method: 'POST', body: { oldPassword, newPassword },
      });
      if (d.ok) {
        alert('密码已修改，请重新登录');
        sessionStorage.removeItem(TOKEN_KEY);
        sessionStorage.removeItem(USER_KEY);
        logged.value = false;
      } else {
        alert('修改失败：' + (d.detail || d.message || '未知错误'));
      }
    }
    function enter() {
      who.value = sessionStorage.getItem(USER_KEY) || 'admin';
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
    /* 退款审批：通过=写流水并回写订单/积分/库存，驳回=释放明细可再次申请 */
    window.__refundDecision = async (id, action) => {
      const label = action === 'approve' ? '通过' : '驳回';
      if (!confirm('确认' + label + '退款申请 #' + id + '？')) return;
      const d = await aapi('/refund-requests/' + id + '/' + action, {
        method: 'POST', body: { note: '后台审批' + label },
      });
      if (d && d.detail) {
        alert('操作失败：' + (typeof d.detail === 'string' ? d.detail : JSON.stringify(d.detail)));
        return;
      }
      await loadRefunds();
      if (typeof loadDash === 'function') await loadDash();
      let msg = label + '成功：退款申请 #' + id;
      if (action === 'approve' && d && d.refundChannel === 'alipay_sandbox') {
        msg += '\n支付宝沙箱退款已提交，退款单号：' + (d.alipayRefundNo || '') +
               '\n支付宝交易号：' + (d.alipayTradeNo || '');
      }
      alert(msg);
    };
    async function loadGuides() {
      const d = await aapi('/guides?limit=200');
      tableData.value.guides = d.guides || []; tableData.value.bookings = d.bookings || [];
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
      enter();
      nextTick(() => setupNotify());
    });

    return {
      logged, lgUser, lgPass, lgErr, lgBusy, who,
      navs, current, pageTitle, todayLine,
      cards, tables, ui, statusOpts, aiMini, aiCaps, aiCities, aiModel,
      fmtNum, doLogin, doLogout, changeAdminPassword, go, exportCsv,
    };
  },
}).mount('#app');
