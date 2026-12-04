/* 云游旅行 · 导游工作台 —— Vue3 */
const { createApp, ref, computed, nextTick, onMounted, onBeforeUnmount } = Vue;
const TOKEN_KEY = 'yunyou_guide_token';

createApp({
  setup() {
    const logged = ref(false);
    const lgNo = ref('G1001');
    const lgPass = ref('123456');
    const lgErr = ref('');
    const lgBusy = ref(false);
    const guide = ref(null);
    const current = ref('work');
    const TITLES = { work: '📥 接单工作台', mine: '📋 我的预约', income: '💰 服务收入' };
    const pageTitle = computed(() => TITLES[current.value] || '');

    const bookings = ref([]);
    const chatOpen = ref(false);
    const chatBooking = ref(null);
    const chatMessages = ref([]);
    const chatContent = ref('');
    const chatBusy = ref(false);
    const chatCanSend = ref(false);
    const chatTitle = ref('与游客沟通');
    const chatError = ref('');
    const chatUnread = ref({});
    const chatLog = ref(null);
    let chatTimer = null;
    let unreadTimer = null;
    const stat = ref({
      pending: { count: 0, amount: 0 }, confirmed: { count: 0, amount: 0 },
      inService: { count: 0, amount: 0 }, completed: { count: 0, amount: 0 },
      cancelled: { count: 0, amount: 0 }, income: 0,
    });
    const pendingList = computed(() => bookings.value.filter(b => b.statusCode === 'pending'));
    const allList = computed(() => bookings.value);

    async function gapi(path, opt = {}) {
      const h = { 'Content-Type': 'application/json' };
      const token = sessionStorage.getItem(TOKEN_KEY);
      if (token) h['Authorization'] = 'Bearer ' + token;
      try {
        const r = await fetch('/api/v1/guide-portal' + path, {
          method: opt.method || 'GET', headers: h,
          body: opt.body ? JSON.stringify(opt.body) : undefined,
        });
        return await r.json();
      } catch (e) { return { detail: String(e) }; }
    }

    async function doLogin() {
      lgErr.value = ''; lgBusy.value = true;
      const d = await gapi('/login', { method: 'POST', body: { guideNo: lgNo.value.trim(), password: lgPass.value } });
      lgBusy.value = false;
      if (d.ok) {
        sessionStorage.setItem(TOKEN_KEY, d.token);
        guide.value = d.guide;
        logged.value = true;
        await loadAll();
        startChatUnreadPolling();
        nextTick(() => setupNotify());
      } else {
        lgErr.value = d.detail || '登录失败，请检查工号和密码';
      }
    }
    function setupNotify() {
      if (typeof window.initNotifyBell !== 'function') return;
      window.initNotifyBell({
        theme: 'dark',
        token: () => sessionStorage.getItem(TOKEN_KEY) || '',
        onOpen: (target) => openNotify(target),
      });
    }
    async function doLogout() {
      await gapi('/logout', { method: 'POST' });
      clearInterval(chatTimer);
      chatTimer = null;
      clearInterval(unreadTimer);
      unreadTimer = null;
      chatOpen.value = false;
      chatBooking.value = null;
      chatMessages.value = [];
      sessionStorage.removeItem(TOKEN_KEY);
      logged.value = false; guide.value = null; bookings.value = [];
    }
    async function changeGuidePassword() {
      const oldPassword = prompt('请输入当前导游密码');
      if (oldPassword === null) return;
      const newPassword = prompt('请输入新密码（至少 8 位）');
      if (newPassword === null) return;
      const d = await gapi('/change-password', {
        method: 'POST', body: { oldPassword, newPassword },
      });
      if (d.ok) {
        alert('密码已修改，请重新登录');
        sessionStorage.removeItem(TOKEN_KEY);
        logged.value = false;
        guide.value = null;
      } else {
        alert('修改失败：' + (d.detail || '未知错误'));
      }
    }
    function go(m) { current.value = m; }

    // 站内通知跳转：guide:work / guide:chat:{bookingId}
    function openNotify(target) {
      const t = String(target || '');
      if (t.indexOf('guide:chat:') === 0) {
        const bid = Number(t.split(':')[2]);
        const b = bookings.value.find((x) => Number(x.bookingId || x.id) === bid);
        go('work');
        if (b) openChat(b); else loadAll();
      } else if (t.indexOf('guide:') === 0) {
        go(t.slice(6));
      }
    }

    async function loadAll() {
      const [bs, st] = await Promise.all([gapi('/bookings'), gapi('/stats')]);
      if (bs && bs.list) bookings.value = bs.list;
      if (st && st.pending) stat.value = st;
      await loadChatUnread();
    }

    async function loadChatUnread() {
      if (document.visibilityState === 'hidden') return;   // 后台标签页不轮询
      const d = await gapi('/chat/unread');
      chatUnread.value = d && d.perBooking ? d.perBooking : {};
    }
    function startChatUnreadPolling() {
      clearInterval(unreadTimer);
      // 未读轮询 30s（原 10s）：导游端通常长时间挂着页面，过密轮询会把
      // 1.7G 小内存机器的连接池和 IO 打满，导致整站卡死。
      unreadTimer = setInterval(loadChatUnread, 30000);
    }
    function unreadFor(b) { return Number(chatUnread.value[String(b.bookingId)] || 0); }

    async function refreshChat() {
      if (!chatBooking.value) return;
      if (document.visibilityState === 'hidden') return;   // 后台标签页不拉聊天
      const d = await gapi('/chat/bookings/' + chatBooking.value.bookingId);
      if (!d || d.detail) {
        chatError.value = d?.detail || '聊天加载失败';
        return;
      }
      chatError.value = '';
      chatTitle.value = '与 ' + (d.counterpartName || '游客') + ' 沟通';
      chatMessages.value = d.messages || [];
      chatCanSend.value = !!d.canSend;
      delete chatUnread.value[String(chatBooking.value.bookingId)];
      await nextTick();
      if (chatLog.value) chatLog.value.scrollTop = chatLog.value.scrollHeight;
    }
    async function openChat(b) {
      chatBooking.value = b;
      chatOpen.value = true;
      chatError.value = '';
      chatMessages.value = [];
      await refreshChat();
      clearInterval(chatTimer);
      // 聊天刷新 10s（原 5s）：消息本身有发送即刷新，轮询只做兜底
      chatTimer = setInterval(refreshChat, 10000);
    }
    function closeChat() {
      chatOpen.value = false;
      chatBooking.value = null;
      chatMessages.value = [];
      clearInterval(chatTimer);
      chatTimer = null;
      loadAll();
    }
    async function sendChat() {
      const content = chatContent.value.trim();
      if (!content || !chatBooking.value || chatBusy.value) return;
      chatBusy.value = true;
      const d = await gapi('/chat/bookings/' + chatBooking.value.bookingId + '/messages', {
        method: 'POST', body: { content },
      });
      chatBusy.value = false;
      if (!d || d.detail) {
        chatError.value = d?.detail || '消息发送失败';
        return;
      }
      chatContent.value = '';
      await refreshChat();
    }

    async function act(b, action, body, okMsg) {
      const d = await gapi(`/bookings/${b.bookingId}/${action}`, { method: 'POST', body });
      if (d && d.bookingId && !d.detail) {
        await loadAll();
        alert(d.message || okMsg);
      } else {
        alert('操作失败：' + (d && d.detail ? d.detail : '未知错误'));
      }
    }
    function accept(b) { act(b, 'accept', { reply: '已接单，期待为您服务！' }, '✅ 接单成功，完整联系方式已解锁'); }
    function decline(b) {
      const reason = prompt('请填写拒单原因（系统会自动改派）', '抱歉，时间冲突无法接单');
      if (reason === null) return;
      act(b, 'decline', { reply: reason || '时间冲突无法接单' }, '已拒单，系统将自动改派');
    }
    function start(b) { act(b, 'start', { reply: '服务已开始' }, '已开始服务'); }
    function complete(b) { act(b, 'complete', { reply: '服务已完成，感谢同行！' }, '🏁 服务完成，进入待结算'); }

    // 切回前台时补一次数据（后台期间暂停了轮询）
    function onVisibilityChange() {
      if (document.visibilityState === 'visible' && logged.value) {
        loadChatUnread();
        if (chatBooking.value) refreshChat();
      }
    }
    onMounted(async () => {
      document.addEventListener('visibilitychange', onVisibilityChange);
      if (sessionStorage.getItem(TOKEN_KEY)) {
        const me = await gapi('/me');
        if (me && me.guideId) {
          guide.value = me; logged.value = true; await loadAll(); startChatUnreadPolling();
          nextTick(() => setupNotify());
        } else sessionStorage.removeItem(TOKEN_KEY);
      }
    });
    onBeforeUnmount(() => {
      clearInterval(chatTimer); clearInterval(unreadTimer);
      document.removeEventListener('visibilitychange', onVisibilityChange);
    });

    return {
      logged, lgNo, lgPass, lgErr, lgBusy, guide, current, pageTitle,
      stat, pendingList, allList, doLogin, doLogout, changeGuidePassword, go, loadAll,
      accept, decline, start, complete,
      chatOpen, chatBooking, chatMessages, chatContent, chatBusy, chatCanSend,
      chatTitle, chatError, chatLog, openChat, closeChat, sendChat, unreadFor,
    };
  },
}).mount('#app');
