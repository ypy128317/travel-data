
/* 按景点名/城市智能选图：关键词权重匹配 + 城市兜底 + 同类多图轮换 */
const PHOTO_ALIAS = [
  ['panda',['熊猫','panda','竹子']],
  ['greatwall',['长城','八达岭','慕田峪','居庸关']],
  ['forbidden',['故宫','博物院','颐和园','天坛','紫禁','天安门','王府','园林']],
  ['temple',['寺','庙','塔','观音','灵隐','南山','布达拉','佛','道观','教堂']],
  ['peak',['张家界','天门','黄山','泰山','华山','峨眉','山峰','云海','乾坤','玻璃栈道','石峰','武陵源']],
  ['mountain',['山','岭','峰','九寨','黄龙','森林公园','雪山','峡谷']],
  ['lake',['西湖','湖','洱海','滇池','千岛湖','太湖','湖光','池塘']],
  ['karst',['桂林','阳朔','漓江','石林','喀斯特','云南','昆明','山水','九乡','西双版纳']],
  ['oldstreet',['古镇','古城','古街','巷','宽窄','锦里','丽江','大理','周庄','乌镇','民居','村落','老街','街']],
  ['forest',['森林','雨林','植物园','竹海','林海','氧吧','热带天堂','绿道']],
  ['surf',['冲浪','潜水','海浪','玩海','水上','漂流']],
  ['beach',['海滩','沙滩','亚龙湾','海棠湾','大东海','三亚湾','海湾','天涯海角','蜈支洲','西岛','椰','海滨']],
  ['coast',['海岛','海岸','海边','鼓浪屿','屿','湾','海','岛']],
  ['skyline',['外滩','城市','CBD','夜景','天际','都市','上海','广州','深圳','大厦']]
];
const CITY_PHOTO={'三亚':'beach','厦门':'coast','成都':'panda','杭州':'lake','北京':'forbidden',
  '张家界':'peak','云南':'karst','昆明':'karst','丽江':'oldstreet','大理':'lake',
  '上海':'skyline','桂林':'karst','青岛':'coast','西安':'forbidden','海南':'beach'};
const PHOTO_GROUP={beach:['beach','coast','surf'],coast:['coast','beach','karst'],surf:['surf','beach','coast'],
  mountain:['mountain','peak','forest'],peak:['peak','mountain'],lake:['lake','karst'],
  karst:['karst','lake','mountain'],panda:['panda','forest'],temple:['temple','forbidden','oldstreet'],
  forbidden:['forbidden','greatwall','temple'],greatwall:['greatwall','mountain'],
  oldstreet:['oldstreet','forbidden'],forest:['forest','mountain'],skyline:['skyline','forbidden']};
function hashStr(s){let h=0;for(let i=0;i<s.length;i++)h=(h*31+s.charCodeAt(i))|0;return Math.abs(h);}
function spotPhoto(name,city,type){
  const text=String(name||'')+' '+String(city||'');
  let key=null;
  for(const pair of PHOTO_ALIAS){ if(pair[1].some(w=>text.indexOf(w)>=0)){key=pair[0];break;} }
  // 强特征：唯一图，不参与轮换（熊猫/长城/故宫等一眼可辨的地标）
  const LOCKED={panda:'panda',greatwall:'greatwall',forbidden:'forbidden'};
  if(LOCKED[key])return (window.SPOT_IMGS||{})[LOCKED[key]]||'';
  const cleanCity=String(city||'').replace(/[市省]$/,'');
  // 城市强绑定：明确海岛/海滨城市时优先用海景图，避免「亚龙湾森林公园」被 mountains 抢走
  const CITY_STRONG={'三亚':'beach','厦门':'coast','青岛':'coast'};
  if(CITY_STRONG[cleanCity])key=CITY_STRONG[cleanCity];
  else if(!key&&cleanCity)key=CITY_PHOTO[cleanCity];
  if(!key)key=(type==='scenic')?'mountain':(type==='hotel')?'skyline':'beach';
  const imgs=window.SPOT_IMGS||{};
  const group=PHOTO_GROUP[key]||[key];
  const pick=group[hashStr(text)%group.length];
  return imgs[pick]||imgs[group[0]]||imgs['beach']||'';
}
/* ==================== 照片库 END ==================== */

const API = '';
// 全量城市从后端接口加载（数据库 level=2 共 375 个），默认保留几个避免首屏空白
let CITIES = [[2,'北京市'],[786,'上海市'],[2278,'成都市'],[1945,'深圳市'],
  [20,'天津市'],[1922,'广州市'],[2476,'贵阳市'],[1348,'青岛市'],[804,'南京市'],
  [915,'杭州市'],[2197,'三亚市'],[2238,'重庆市'],[2802,'西安市'],[1668,'武汉市'],
  [1785,'长沙市'],[2154,'桂林市'],[2441,'昆明市'],[2540,'丽江市'],[2522,'大理市']];
let CITY_EXTRA = {};  // id -> fullName
async function loadCities(){
  try{
    const r = await api('/api/meta/cities');
    if(r.ok && r.data.cities && r.data.cities.length){
      CITIES = r.data.cities.map(c=>[c.id, c.name]);
      CITY_EXTRA = Object.fromEntries(r.data.cities.map(c=>[c.id, c.fullName||'']));
      // 已渲染的下拉组件刷新选项
      document.querySelectorAll('.combo[data-city]').forEach(comboRenderList);
    }
  }catch(e){ console.warn('城市列表加载失败，使用默认', e); }
}
const uid = () => currentUid();   // 全站统一用户 ID，不再各面板各读一份
const fmtDate = d => d.toISOString().slice(0,10);
const daysFromNow = n => { const d=new Date(); d.setDate(d.getDate()+n); return fmtDate(d); };
const CITYNAME = id => (CITIES.find(c=>c[0]==id)||[,'#'+id])[1];

/* ---- 自定义城市下拉组件（原生 select 在 webview 中弹层会错位） ---- */
function cityCombo(inputId, sel){
  const selId = Number(sel||2);
  const name = CITYNAME(selId);
  return `<div class="combo" data-city data-input="${inputId}" data-sel="${selId}">
    <div class="combo-toggle" tabindex="0">${esc(name)}</div>
    <div class="combo-panel">
      <input class="combo-search" type="text" placeholder="搜索城市…" autocomplete="off">
      <div class="combo-list"></div>
    </div>
    <input type="hidden" id="${inputId}" value="${selId}">
  </div>`;
}
function comboRenderList(combo){
  const kw=(combo.querySelector('.combo-search')?.value||'').trim();
  const sel=Number(combo.dataset.sel);
  const list=combo.querySelector('.combo-list'); if(!list)return;
  const matched=CITIES.filter(([id,n])=>!kw||n.includes(kw)||String(id).includes(kw));
  if(!matched.length){ list.innerHTML='<div class="combo-empty">未找到匹配城市</div>'; return; }
  list.innerHTML=matched.slice(0,300).map(([id,n])=>
    `<div class="combo-item ${id==sel?'sel':''}" data-id="${id}"><span>${esc(n)}</span>${CITY_EXTRA[id]?`<small>${esc(CITY_EXTRA[id])}</small>`:''}</div>`
  ).join('');
}
function comboCloseAll(except){
  document.querySelectorAll('.combo.open').forEach(c=>{ if(c!==except)c.classList.remove('open'); });
}
function comboInit(){
  document.addEventListener('click', e=>{
    const toggle=e.target.closest('.combo-toggle');
    if(toggle){
      if(toggle.closest('[data-select-combo]')) return;   // 原生 select 升级成的 combo 自带逻辑
      const combo=toggle.closest('.combo'); const willOpen=!combo.classList.contains('open');
      comboCloseAll(combo);
      if(willOpen){ comboRenderList(combo); combo.classList.add('open'); const s=combo.querySelector('.combo-search'); if(s){s.value='';setTimeout(()=>s.focus(),0);} }
      else combo.classList.remove('open');
      return;
    }
    const item=e.target.closest('.combo-item');
    if(item){
      const combo=item.closest('.combo');
      if(combo.dataset.selectCombo) return;               // 同上，避免两套逻辑打架
      const id=item.dataset.id;
      combo.dataset.sel=id;
      combo.querySelector('input[type=hidden]').value=id;
      combo.querySelector('.combo-toggle').textContent=CITYNAME(Number(id));
      combo.classList.remove('open');
      combo.dispatchEvent(new CustomEvent('citychange',{bubbles:true,detail:{id:Number(id),inputId:combo.dataset.input}}));
      return;
    }
    if(!e.target.closest('.combo')) comboCloseAll();
  });
  document.addEventListener('input', e=>{
    if(!e.target.classList.contains('combo-search')) return;
    const combo=e.target.closest('.combo');
    if(combo && combo.dataset.selectCombo) return;         // 城市 combo 的搜索才走 CITIES 过滤
    if(combo) comboRenderList(combo);
  });
}
const esc = s => String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));

/* ==================== 全局会话状态：所有面板共享一份数据 ====================
   用户 ID / 城市 / 行程 / 商品 / 订单 / 支付单 / 退款单一处设定，处处可见，
   顶栏状态条可点击跳转，关键动作后自动给出下一步入口。 */
const CTX_KEY='yunyou_ctx_v1';
const CTX={userId:1, city:'', cityId:null, plan:null, product:null,
           orderId:null, amount:null, paymentNo:null, payMethod:null, paid:false, refundId:null,
           bookingId:null, guideId:null, guideName:null};
function restoreCtx(){
  try{const s=localStorage.getItem(CTX_KEY);if(s)Object.assign(CTX,JSON.parse(s));}catch(e){}
}
function saveCtx(){try{localStorage.setItem(CTX_KEY,JSON.stringify(CTX));}catch(e){}}
const currentUid=()=>String(CTX.userId||1);

/* ==================== C 端辅助：收藏 + 搜索历史（本地持久化） ====================
   不依赖登录，不建新表；收藏商品/导游/攻略，历史可一键重搜。 */
const FAV_KEY='yunyou_favorites_v1';
const HIST_KEY='yunyou_search_history_v1';
function _readLocal(key){try{const s=localStorage.getItem(key);const v=s?JSON.parse(s):[];return Array.isArray(v)?v:[];}catch(e){return[];}}
function _writeLocal(key,list){try{localStorage.setItem(key,JSON.stringify(list.slice(0,50)));}catch(e){}}
function _arg(o){return encodeURIComponent(JSON.stringify(o)).replace(/'/g,'%27');}
function _unarg(s){try{return JSON.parse(decodeURIComponent(s));}catch(e){return{};}}
function favoriteKey(type,refId){return String(type||'')+'|'+String(refId||'');}
function isFavorite(type,refId){return _readLocal(FAV_KEY).some(x=>x.id===favoriteKey(type,refId));}
function favButton(type,refId,name,price,extra){
  const id=favoriteKey(type,refId);
  const on=isFavorite(type,refId);
  const item={id,type:String(type||''),refId:String(refId||''),name:String(name||'商品'),price:price==null?null:Number(price),extra:String(extra||'')};
  return `<button data-fav-key="${esc(id)}" class="btn sm ghost" style="padding:2px 8px;margin-left:6px;font-size:14px;color:${on?'#db2777':'#9ca3af'}" title="${on?'取消收藏':'收藏'}" onclick="event.stopPropagation();toggleFavorite('${_arg(item)}')">${on?'♥':'♡'}</button>`;
}
function toggleFavorite(raw){
  const item=_unarg(raw);if(!item.id)return;
  let list=_readLocal(FAV_KEY);
  const hit=list.find(x=>x.id===item.id);
  if(hit){list=list.filter(x=>x.id!==item.id);toast('已取消收藏');}
  else{list.unshift({...item,ts:Date.now()});toast('已收藏：'+item.name);}
  _writeLocal(FAV_KEY,list);
  if(document.getElementById('panel-fav')?.classList.contains('active'))loadFavorites();
  // 同步刷新当前页面上的心形状态
  document.querySelectorAll('[data-fav-key]').forEach(b=>{
    if(b.dataset.favKey===item.id){b.textContent=hit?'♡':'♥';b.style.color=hit?'#9ca3af':'#db2777';}
  });
}
function removeFavorite(id){_writeLocal(FAV_KEY,_readLocal(FAV_KEY).filter(x=>x.id!==id));loadFavorites();toast('已移除收藏');}
function clearFavorites(){if(!confirm('确定清空全部收藏吗？'))return;_writeLocal(FAV_KEY,[]);loadFavorites();toast('收藏已清空');}
function loadFavorites(){
  const box=document.getElementById('fav-list');if(!box)return;
  const list=_readLocal(FAV_KEY);
  const cnt=document.getElementById('fav-count');if(cnt)cnt.textContent=list.length;
  box.innerHTML=list.length?list.map(x=>{
    const label={hotel:'酒店',scenic:'景点',flight:'机票',transfer:'接送',guide:'导游',kb:'攻略'}[x.type]||x.type||'商品';
    const price=x.price!=null?' · ¥'+Number(x.price).toFixed(0):'';
    const go=x.type==='guide'?"switchPanel('guides');toast('已定位到真人导游，可按姓名查找')":
             x.type==='kb'?"switchPanel('kb');toast('已切换到旅游知识库')":
             `aiBuy('${esc(x.refId)}','${esc(x.type)}','${esc(x.name)}')`;
    return `<div class="item"><div class="main" style="cursor:pointer" onclick="${go}"><h4>${esc(x.name)} <span class="tag">${esc(label)}</span></h4><div class="sub">${esc(x.extra||'')}${price} · 收藏于 ${new Date(x.ts||Date.now()).toLocaleString('zh-CN')}</div></div><div class="side"><button class="btn sm ghost" onclick="removeFavorite('${esc(x.id)}')">移除</button></div></div>`;
  }).join(''):'<div class="empty">还没有收藏，去 AI 行程商品、导游或攻略结果上点 ♡ 吧</div>';
}
function pushSearchHistory(kind,text){
  const q=String(text||'').trim();if(!q)return;
  let list=_readLocal(HIST_KEY).filter(x=>!(x.kind===kind&&x.text===q));
  list.unshift({id:Date.now()+'_'+Math.random().toString(36).slice(2,7),kind,text:q,ts:Date.now()});
  _writeLocal(HIST_KEY,list);
}
function loadSearchHistory(){
  const box=document.getElementById('history-list');if(!box)return;
  const list=_readLocal(HIST_KEY);
  const cnt=document.getElementById('hist-count');if(cnt)cnt.textContent=list.length;
  box.innerHTML=list.length?list.map(x=>{
    const label={plan:'行程规划',kb:'攻略检索',chat:'AI 提问'}[x.kind]||x.kind;
    return `<div class="item"><div class="main" style="cursor:pointer" onclick="replayHistory('${esc(x.id)}')"><h4>${esc(x.text)} <span class="tag">${esc(label)}</span></h4><div class="sub">${new Date(x.ts||Date.now()).toLocaleString('zh-CN')} · 点击重新执行</div></div><div class="side"><button class="btn sm ghost" onclick="removeHistory('${esc(x.id)}')">删除</button></div></div>`;
  }).join(''):'<div class="empty">还没有搜索记录，用一句话规划、知识库检索或 AI 客服提问后会自动记录</div>';
}
function removeHistory(id){_writeLocal(HIST_KEY,_readLocal(HIST_KEY).filter(x=>x.id!==id));loadSearchHistory();}
function clearSearchHistory(){if(!confirm('确定清空全部搜索历史吗？'))return;_writeLocal(HIST_KEY,[]);loadSearchHistory();toast('搜索历史已清空');}
function replayHistory(id){
  const x=_readLocal(HIST_KEY).find(y=>y.id===id);if(!x)return;
  if(x.kind==='plan'){switchPanel('ai');const el=document.getElementById('agent-query');if(el)el.value=x.text;agentPlan();}
  else if(x.kind==='kb'){switchPanel('kb');const el=document.getElementById('kb-q');if(el)el.value=x.text;doKbSearch();}
  else{switchPanel('ai');const el=document.getElementById('ai-question');if(el)el.value=x.text;aiChat();}
}

/* ==================== 登录 / 注册 ==================== */
const AUTH_KEY='yunyou_auth_v1';
const AUTH={token:'', userId:null, nickname:''};
function restoreAuth(){
  try{const s=localStorage.getItem(AUTH_KEY);if(s)Object.assign(AUTH,JSON.parse(s));}catch(e){}
}
function saveAuth(){try{localStorage.setItem(AUTH_KEY,JSON.stringify(AUTH));}catch(e){}}
function authToken(){return AUTH.token||'';}
function isLoggedIn(){return !!(AUTH.token && AUTH.userId);}
const LOGIN_PANELS=['trade','guides','coupons','refund'];  // 这些面板登录后才能用
let pendingPanel='';
function renderAuthSlot(){
  const slot=document.getElementById('auth-slot');
  if(slot){
    if(isLoggedIn()){
      const initial=(AUTH.nickname||'U').slice(0,1).toUpperCase();
      slot.innerHTML='<span class="auth-user"><span class="auth-avatar">'+esc(initial)+'</span>'+esc(AUTH.nickname||('用户'+AUTH.userId))+
        '<button class="auth-logout" onclick="doLogout()" title="退出登录">退出</button></span>';
    }else{
      slot.innerHTML='<button class="auth-btn" onclick="openAuth()">🔑 登录 / 注册</button>';
    }
  }
  // 导航上的锁标识：未登录显示 🔒，登录后消失
  document.querySelectorAll('header nav button').forEach(b=>{
    if(!LOGIN_PANELS.includes(b.dataset.panel))return;
    const locked=!isLoggedIn();
    b.classList.toggle('locked',locked);
    const tag=b.querySelector('.lock-tag');
    if(locked&&!tag)b.insertAdjacentHTML('beforeend',' <span class="lock-tag">🔒</span>');
    if(!locked&&tag)tag.remove();
  });
}
/** 登录门禁：未登录时弹登录框并提示，返回 false 表示应中断当前操作 */
function requireLogin(feature){
  if(isLoggedIn())return true;
  openAuth();
  authShowErr('🔒 '+(feature||'该功能')+'需要先登录，请登录或注册后重试');
  return false;
}
function openAuth(){
  switchAuthTab('login');
  document.getElementById('auth-overlay').classList.add('open');
}
function closeAuth(){document.getElementById('auth-overlay').classList.remove('open');}
let authTab='login';
function switchAuthTab(tab){
  authTab=tab;
  document.getElementById('auth-tab-login').classList.toggle('active',tab==='login');
  document.getElementById('auth-tab-register').classList.toggle('active',tab==='register');
  document.getElementById('auth-title').textContent=tab==='login'?'欢迎回来':'创建账号';
  document.getElementById('auth-subtitle').textContent=tab==='login'?'登录后可用真实账号身份下单、查看会员积分':'注册即得 100 积分，开启完整旅程';
  document.getElementById('auth-submit').textContent=tab==='login'?'登录':'注册并登录';
  document.getElementById('auth-hint').textContent=tab==='login'
    ?'演示账号：13000000001 / 密码 123456（也可直接注册新账号）'
    :'手机号作登录账号，密码至少 6 位；邮箱可留空。';
  const err=document.getElementById('auth-err');err.className='auth-err';err.textContent='';
  const f=document.getElementById('auth-fields');
  if(tab==='login'){
    f.innerHTML='<div><label>手机号 / 邮箱</label><input id="auth-account" placeholder="13000000001" autocomplete="username"></div>'+
      '<div><label>密码</label><input id="auth-password" type="password" placeholder="请输入密码" autocomplete="current-password"></div>';
  }else{
    f.innerHTML='<div><label>昵称（选填）</label><input id="auth-nickname" placeholder="怎么称呼你"></div>'+
      '<div><label>手机号 *</label><input id="auth-phone" placeholder="11 位手机号" inputmode="numeric" maxlength="11"></div>'+
      '<div><label>邮箱（选填）</label><input id="auth-email" placeholder="you@example.com"></div>'+
      '<div><label>密码 *</label><input id="auth-password" type="password" placeholder="至少 6 位" autocomplete="new-password"></div>';
  }
}
function authShowErr(msg){const e=document.getElementById('auth-err');e.textContent=msg;e.className='auth-err show';}
async function submitAuth(){
  const btn=document.getElementById('auth-submit');
  const pwd=(document.getElementById('auth-password')||{}).value||'';
  let path,body;
  if(authTab==='login'){
    const account=((document.getElementById('auth-account')||{}).value||'').trim();
    if(!account||!pwd){authShowErr('请输入账号和密码');return;}
    path='/api/auth/login';body={account,password:pwd};
  }else{
    const phone=((document.getElementById('auth-phone')||{}).value||'').trim();
    const nickname=(document.getElementById('auth-nickname')||{}).value||'';
    const email=(document.getElementById('auth-email')||{}).value||'';
    if(!/^1\d{10}$/.test(phone)){authShowErr('请输入 11 位手机号');return;}
    if(pwd.length<6){authShowErr('密码至少 6 位');return;}
    path='/api/auth/register';body={phone,password:pwd,nickname:nickname.trim(),email:email.trim()};
  }
  btn.disabled=true;btn.textContent='处理中…';
  const r=await api(path,{method:'POST',body});
  btn.disabled=false;btn.textContent=authTab==='login'?'登录':'注册并登录';
  if(!r.ok){authShowErr((r.data&&(r.data.detail||r.data.message))||'操作失败，请重试');return;}
  AUTH.token=r.data.token;
  AUTH.userId=r.data.user.userId;
  AUTH.nickname=r.data.user.nickname;
  saveAuth();
  // 换账号登录：清掉上一个用户残留的城市/行程/订单/预约等旧状态，避免状态条串数据
  if(String(CTX.userId)!==String(AUTH.userId))resetBizCtx();
  setCtx({userId:AUTH.userId});   // 全站业务身份切到登录用户
  renderAuthSlot();
  closeAuth();
  toast(authTab==='login'?'✓ 登录成功，欢迎回来':'✓ 注册成功，已送 100 积分');
  if(pendingPanel){const dest=pendingPanel;pendingPanel='';setTimeout(()=>switchPanel(dest),150);}
}
async function doLogout(){
  await api('/api/auth/logout',{method:'POST'});
  AUTH.token='';AUTH.userId=null;AUTH.nickname='';
  saveAuth();renderAuthSlot();
  resetBizCtx();  // 退出时清掉业务上下文，避免下一位登录者看到旧状态
  toast('已退出登录，当前为游客模式');
}
function toast(msg){
  let t=document.getElementById('app-toast');
  if(!t){t=document.createElement('div');t.id='app-toast';t.className='app-toast';document.body.appendChild(t);}
  t.textContent=msg;t.classList.add('show');
  clearTimeout(t._timer);t._timer=setTimeout(()=>t.classList.remove('show'),3400);
}
function syncUidInputs(u){
  document.querySelectorAll('input[id$="-uid"]').forEach(el=>{if(String(el.value)!==String(u))el.value=String(u);});
}
function setCtx(patch){
  Object.assign(CTX,patch);
  saveCtx();renderCtxBar();syncUidInputs(currentUid());
  if(document.getElementById('panel-console')?.classList.contains('active'))renderConsoleCtx();
}
// 清空业务上下文：换账号 / 退出 / 手动重置时调用，避免上一次的旧状态一直显示
function resetBizCtx(){
  Object.assign(CTX,{city:'',cityId:null,plan:null,product:null,
    orderId:null,amount:null,paymentNo:null,payMethod:null,paid:false,refundId:null,
    bookingId:null,guideId:null,guideName:null});
  try{trade={step:1,orderId:null,items:[],paymentNo:null,amount:null,preset:null};}catch(e){}
  saveCtx();renderCtxBar();syncUidInputs(currentUid());
}
function clearCtx(){resetBizCtx();toast('状态条已清空，可以重新开始演示');}
function ctxChip(k,v,goto){
  return `<span class="ctx-chip set" onclick="gotoCtx('${goto}')"><span class="ctx-k">${k}</span><b>${esc(v)}</b></span>`;
}
function renderCtxBar(){
  const bar=document.getElementById('ctxbar');if(!bar)return;
  const chips=[ctxChip('用户','#'+currentUid(),'coupons')];
  if(CTX.city)chips.push(ctxChip('城市',CTX.city,'ai'));
  if(CTX.plan&&CTX.plan.days)chips.push(ctxChip('行程',CTX.plan.days+' 天','ai'));
  if(CTX.product)chips.push(ctxChip('商品',String(CTX.product.name||'').slice(0,16),'trade'));
  if(CTX.orderId)chips.push(ctxChip('订单','#'+CTX.orderId,'trade'));
  if(CTX.paymentNo)chips.push(ctxChip('支付',String(CTX.paymentNo).slice(0,18),'trade'));
  if(CTX.guideName)chips.push(ctxChip('导游',CTX.guideName,'guides'));
  if(CTX.bookingId)chips.push(ctxChip('预约','#'+CTX.bookingId,'guides'));
  if(CTX.refundId)chips.push(ctxChip('退款','#'+CTX.refundId,'refund'));
  bar.innerHTML=chips.join('<span class="ctx-sep">›</span>')+'<span class="ctx-hint">点击状态可跳转</span>'+
    '<button class="ctx-clear" onclick="clearCtx()" title="清空所有状态，重新开始">清空</button>';
}
function gotoCtx(p){
  if(p==='trade'&&CTX.orderId){
    // 刷新页面后 trade 内存对象已清空，先用全局状态回填，避免凭证显示 #null / ¥0.00
    if(!trade.orderId){
      trade.orderId=CTX.orderId;
      trade.paymentNo=CTX.paymentNo;
      trade.amount=CTX.amount;
      trade.payMethod=CTX.payMethod;
      trade.user=CTX.userId||currentUid();
    }
    trade.step=4;setFlow('pay');
  }
  else if(p==='refund')setFlow('refund');
  else if(p==='guides'){switchPanel('guides');return;}
  switchPanel(p);
}
/* 把城市同步到 AI / 知识库 / 地图三处，保持全站上下文一致 */
function setCityContext(name,id){
  if(!name)return;
  const clean=String(name).replace(/[市省]$/,'');
  const aid=+(id||KB_AREA[clean]||0)||null;
  setCtx({city:clean,cityId:aid});
  const ai=document.getElementById('ai-city');
  if(ai){
    let v=KB_AREA[clean]?'kb|'+clean:null;
    if(!v){const hit=CITIES.find(c=>+c[0]===+aid||c[1]===clean||c[1]===clean+'市');if(hit)v=hit[0]+'|'+clean;}
    if(v){ai.value=v;syncComboOf('ai-city');}
  }
  const kb=document.getElementById('kb-city');
  if(kb&&['三亚','云南','厦门','张家界','成都','杭州'].includes(clean)){kb.value=clean;syncComboOf('kb-city');}
}
function applyPlanContext(d){
  window.__lastPlan=d;
  const clean=String(d.city||'').replace(/[市省]$/,'');
  setCityContext(clean,d.areaId||KB_AREA[clean]);
  setCtx({plan:d,product:null,orderId:null,paymentNo:null,paid:false,refundId:null});
}
function syncPlanEverywhere(){
  const d=window.__lastPlan;if(!d){toast('请先生成一份行程');return;}
  applyPlanContext(d);
  toast('已同步：城市「'+CTX.city+'」带入知识库与地图');
}

/* ---- 原生 select → 自定义下拉 ----
   webview 里原生 <select> 的弹层会脱离元素画到页面左上角（就是"下拉条飞了"），
   所以把所有 select 包成页内渲染的 combo。原 select 保留在 DOM 里（display:none），
   选中时回写 .value 并派发 change，业务代码读 .value / onchange 全部照旧。 */
function selectGroups(sel){
  const groups=[];
  Array.from(sel.children).forEach(node=>{
    if(node.tagName==='OPTGROUP'){
      groups.push({label:node.label||'', items:Array.from(node.children).map(o=>({v:o.value,t:(o.textContent||'').trim(),dis:o.disabled}))});
    }else if(node.tagName==='OPTION'){
      if(!groups.length) groups.push({label:'',items:[]});
      groups[groups.length-1].items.push({v:node.value,t:(node.textContent||'').trim(),dis:node.disabled});
    }
  });
  return groups;
}
function upgradeSelect(sel){
  if(!sel || sel.dataset.upgraded==='1' || sel.closest('.combo')) return;
  sel.dataset.upgraded='1';
  const needSearch = sel.options.length>8;
  const wrap=document.createElement('div');
  wrap.className='combo';
  wrap.dataset.selectCombo='1';
  wrap.innerHTML='<div class="combo-toggle" tabindex="0"></div>'+
    '<div class="combo-panel">'+(needSearch?'<input class="combo-search" type="text" placeholder="搜索…" autocomplete="off">':'')+
    '<div class="combo-list"></div></div>';
  sel.parentNode.insertBefore(wrap,sel);
  wrap.appendChild(sel);
  sel.style.display='none';
  const toggle=wrap.querySelector('.combo-toggle');
  const search=wrap.querySelector('.combo-search');
  const list=wrap.querySelector('.combo-list');
  const syncToggle=()=>{const o=sel.options[sel.selectedIndex];toggle.textContent=o?(o.textContent||'').trim():'';};
  const render=()=>{
    const kw=(search?search.value:'').trim();
    let html='';
    selectGroups(sel).forEach(g=>{
      const items=g.items.filter(it=>!kw||it.t.includes(kw)||String(it.v).includes(kw));
      if(!items.length) return;
      if(g.label) html+='<div class="combo-group">'+esc(g.label)+'</div>';
      html+=items.map(it=>'<div class="combo-item'+(it.v===sel.value?' sel':'')+(it.dis?' dis':'')+'" data-val="'+esc(it.v)+'">'+esc(it.t)+'</div>').join('');
    });
    list.innerHTML=html||'<div class="combo-empty">无匹配选项</div>';
  };
  toggle.onclick=e=>{
    e.stopPropagation();
    const willOpen=!wrap.classList.contains('open');
    comboCloseAll(wrap);
    if(willOpen){render();wrap.classList.add('open');if(search){search.value='';setTimeout(()=>search.focus(),0);}}
    else wrap.classList.remove('open');
  };
  if(search) search.oninput=render;
  list.onclick=e=>{
    const item=e.target.closest('.combo-item');
    if(!item||item.classList.contains('dis')) return;
    e.stopPropagation();
    sel.value=item.dataset.val;
    syncToggle();
    wrap.classList.remove('open');
    sel.dispatchEvent(new Event('change',{bubbles:true}));
  };
  syncToggle();
  sel._syncCombo=syncToggle;   // 供程序化改值时手动同步显示
  // 浏览器刷新会恢复表单状态，稍后再同步一次显示文字
  window.addEventListener('pageshow',syncToggle);
}
function upgradeAllSelects(){ document.querySelectorAll('select').forEach(upgradeSelect); }
function syncComboOf(id){const s=document.getElementById(id);if(s&&s._syncCombo)s._syncCombo();}

async function api(path, {method='GET', params={}, body, headers={}, timeout=45000}={}){
  let url = API + path;
  const q = new URLSearchParams(Object.entries(params).filter(([,v])=>v!=='' && v!=null));
  if (q.toString()) url += '?' + q;
  // 超时保护：请求挂起（断网/代理卡死/后端无响应）时自动中断，避免页面永久"提交中..."
  const ctrl = (typeof AbortController!=='undefined') ? new AbortController() : null;
  const timer = ctrl ? setTimeout(()=>ctrl.abort(), timeout) : null;
  const opt = {method, headers:{'Content-Type':'application/json',...headers}};
  // 登录后自动带令牌：全站接口用真实账号身份，未登录则走游客模式（X-User-Id）
  const tk = (typeof authToken==='function') ? authToken() : '';
  if (tk && !('Authorization' in headers)) opt.headers.Authorization = 'Bearer ' + tk;
  if (body) opt.body = JSON.stringify(body);
  if (ctrl) opt.signal = ctrl.signal;
  try{
    const resp = await fetch(url, opt);
    let data; try{ data = await resp.json(); }catch{ data = {raw:await resp.text()}; }
    return {ok:resp.ok, status:resp.status, data};
  }catch(e){
    const aborted = e && (e.name==='AbortError' || /abort/i.test(String(e.message||'')));
    return {ok:false, status:0, data:{message: aborted ? '请求超时，请检查网络后重试' : '网络异常：'+(e.message||'请求失败')}};
  }finally{
    if (timer) clearTimeout(timer);
  }
}

/* ==================== 支付宝沙箱支付 ==================== */
let ALIPAY_CFG=null;
async function getAlipayConfig(){
  if(ALIPAY_CFG!==null)return ALIPAY_CFG;
  const r=await api('/api/v1/alipay/config');
  // 只缓存成功可用态；网络抖动或配置未就绪时允许下次重试
  if(r.ok&&r.data.enabled)ALIPAY_CFG=r.data;
  return r.ok?r.data:{enabled:false};
}
// 生成支付宝收银台链接并跳转；返回 false 表示沙箱不可用（调用方回退 mock）
async function tryAlipayCheckout(orderId){
  const cfg=await getAlipayConfig();
  if(!cfg.enabled)return false;
  const r=await api(`/api/v1/alipay/orders/${orderId}/pay`,{
    method:'POST',body:{paymentMethodCode:'alipay',subject:'云游旅行订单 #'+orderId}
  });
  if(!r.ok||!r.data.payUrl){toast('支付宝支付发起失败：'+((r.data&&r.data.detail)||'未知错误'));return true;}
  toast('正在打开支付宝沙箱收银台，请用沙箱买家账号付款');
  window.open(r.data.payUrl,'_blank','noopener');
  return true;
}

/* 复用全站状态里的上一个商品，不必回搜索页重新挑 */
function reuseCtxProduct(){
  const p=CTX.product;if(!p)return;
  const typeMap={hotel:'hotel_room',scenic:'scenic_ticket',transfer:'transfer_service'};
  const ptype=typeMap[p.type]||p.type||'hotel_room';
  const item={productTypeCode:ptype,productId:+p.refId||1,productName:p.name||'所选商品',quantity:1};
  if(ptype==='hotel_room'){item.checkInDate=daysFromNow(6);item.checkOutDate=daysFromNow(8);}
  else item.travelTime=daysFromNow(6)+' 09:00:00';
  trade={step:1,orderId:null,items:[],paymentNo:null,amount:null,
    preset:{ok:true,orderTypeCode:ptype,item,needsTraveler:false}};
  renderTrade();
  toast('已复用商品：'+p.name);
}
/* 从业务面板直达接口控制台，并预填当前会话参数 */
function openConsoleFor(path){
  switchPanel('console');
  const idx=ENDPOINTS.findIndex(e=>e[2]===path);
  if(idx>=0)showEndpoint(idx);
}
/* ==================== 交易演示 ==================== */
let trade={step:1,orderId:null,items:[],paymentNo:null,amount:null,callbackToken:null};
const PRODUCTS={
  hotel_room:[['1','北京饭店诺金 · 大床房'],['2','北京饭店诺金 · 套房'],['3','和平饭店 · 大床房']],
  scenic_ticket:[['1','故宫博物院 · 成人票'],['2','故宫博物院 · 学生票']],
  flight_cabin:[],train_seat:[],bus_seat:[],transfer_service:[]
};
const TYPE_LABEL={hotel_room:'酒店',scenic_ticket:'景点',flight_cabin:'机票',train_seat:'火车',bus_seat:'汽车',transfer_service:'接送'};
function renderTrade(){
  document.querySelectorAll('#steps .step').forEach(s=>{
    const n=+s.dataset.s;
    s.classList.toggle('active',n===trade.step);
    s.classList.toggle('done',n<trade.step);
  });
  const b=document.getElementById('trade-body');
  const hdr=(title,api)=>`<div class="card"><h2>${title} <span class="api-tag">${api}</span></h2>`;
  if(trade.step===1){
    const opts=Object.entries(TYPE_LABEL).map(([k,v])=>`<option value="${k}">${v}</option>`).join('');
    const pre=trade.preset;
    const it=pre?pre.item:null;
    const ptype=it?it.productTypeCode:'hotel_room';
    const pid=it?it.productId:1, pname=it?it.productName:'演示商品';
    const d1=it?(it.checkInDate||(it.travelTime||'').slice(0,10)):daysFromNow(6);
    const d2=it?(it.checkOutDate||daysFromNow(8)):daysFromNow(8);
    const reuse=(!pre&&CTX.product)?`<div class="actions" style="margin-top:0"><button class="btn sm ghost" id="t-reuse">↺ 用上次选的商品：${esc(String(CTX.product.name||'').slice(0,22))}</button></div>`:'';
    b.innerHTML=hdr('第 1 步 · 创建订单','POST /api/v1/orders')+
      `<div class="note">${pre?'已从 AI 行程带入参数，确认后直接下单。':'可点 AI 行程里的商品标签自动带入，也可以手动填写。'}</div>${reuse}
       <div class="fields">
        <div class="field"><label>订单类型</label><select id="t-type">${Object.entries(TYPE_LABEL).map(([k,v])=>`<option value="${k}" ${k===ptype?'selected':''}>${v}</option>`).join('')}</select></div>
        <div class="field"><label>商品 ID（productId）</label><input id="t-pid" value="${pid}" type="number"></div>
        <div class="field"><label>商品名称</label><input id="t-pname" value="${esc(pname)}"></div>
        <div class="field"><label>入住/出行日期</label><input id="t-date" type="date" value="${d1}"></div>
         <div class="field"><label>离店日期（酒店）</label><input id="t-date2" type="date" value="${d2}"></div>
         <div class="field"><label>用户 ID</label><input id="t-uid" value="${currentUid()}" type="number"></div>
         <div class="field"><label>使用优惠券（可选）</label><select id="t-coupon"><option value="">— 不使用优惠券 —</option></select></div>
        </div>
        <div class="actions"><button class="btn" id="t-submit">创建订单</button></div><div id="t-resp"></div></div>`;
    document.getElementById('t-submit').onclick=createOrder;
    if(!pre&&CTX.product)document.getElementById('t-reuse').onclick=reuseCtxProduct;
    document.getElementById('t-type').onchange=fillTradeCoupons;  // 切换商品类型时重填可用券
    fillTradeCoupons();  // 异步填充当前用户的可用券
  } else if(trade.step===2){
    b.innerHTML=hdr('第 2 步 · 发起支付',`POST /api/v1/orders/${trade.orderId}/pay`)+
      `<div class="note">订单 <b>#${trade.orderId}</b> 已创建，应付 <b>¥${trade.amount}</b>。发起支付后得到一个支付单。</div>
       <div class="fields">
        <div class="field"><label>支付方式</label><select id="t-paymethod"><option value="alipay">支付宝</option><option value="wechat">微信支付</option><option value="unionpay">银联</option></select></div>
        <div class="field"><label>客户端类型</label><select id="t-client"><option value="app">App</option><option value="web">Web</option><option value="miniapp">小程序</option></select></div>
       </div>
       <div class="actions"><button class="btn" id="t-submit">发起支付</button></div><div id="t-resp"></div></div>`;
    document.getElementById('t-submit').onclick=startPay;
  } else if(trade.step===3){
    b.innerHTML=hdr('第 3 步 · 支付回调','POST /api/v1/payments/callback')+
      `<div class="note">支付单 <b>${esc(trade.paymentNo||'')}</b>。回调使用本次支付签发的短期令牌，页面已自动带上。</div>
       <div class="fields">
        <div class="field"><label>回传状态</label><select id="t-cbstatus"><option value="success">支付成功</option><option value="failed">支付失败</option></select></div>
        <div class="field"><label>支付方式</label><select id="t-cbmethod"><option value="alipay">支付宝</option><option value="wechat">微信支付</option><option value="unionpay">银联</option></select></div>
       </div>
       <div class="actions"><button class="btn" id="t-submit">发送回调</button></div><div id="t-resp"></div></div>`;
    document.getElementById('t-submit').onclick=payCallback;
  } else {
    b.innerHTML=hdr('第 4 步 · 查看订单详情',`GET /api/v1/orders/${trade.orderId}`)+
      `<div class="note">交易完成。订单、支付单与金额已进入全站状态条，可以直接跳转到领券中心或售后退款继续演示，无需重新填参数。</div>
       <div class="actions">
         <button class="btn" id="t-submit">查询订单详情</button>
         <button class="btn" id="t-goto-refund" style="background:var(--price)">带此订单去退款 →</button>
         <button class="btn ghost" id="t-goto-coupons">去领券中心 →</button>
         <button class="btn ghost" id="t-goto-console">在控制台调试 →</button>
         <button class="btn gray" id="t-again">重新开始演示</button>
       </div>
       <div id="t-resp"></div></div>`;
    document.getElementById('t-submit').onclick=getOrder;
    document.getElementById('t-goto-refund').onclick=gotoRefundWithOrder;
    document.getElementById('t-goto-coupons').onclick=()=>{switchPanel('coupons');toast('已打开领券中心');};
    document.getElementById('t-goto-console').onclick=()=>openConsoleFor('/api/v1/orders/{orderId}');
    document.getElementById('t-again').onclick=()=>{trade={step:1,orderId:null,items:[],paymentNo:null,amount:null,preset:null};setCtx({orderId:null,paymentNo:null,paid:false,refundId:null});renderTrade();};
  }
}
function tradeResp(box,{ok,data}){
  box.innerHTML=`<div class="result-head"><h3>响应</h3><span class="badge ${ok?'ok':'err'}">${ok?'成功':'失败'}</span></div><div class="resp">${esc(JSON.stringify(data,null,2))}</div>`;
}
async function createOrder(){
  if(!requireLogin('创建订单'))return;
  const type=document.getElementById('t-type').value;
  const pid=+document.getElementById('t-pid').value;
  const pname=document.getElementById('t-pname').value;
  const d1=document.getElementById('t-date').value, d2=document.getElementById('t-date2').value;
  const u=document.getElementById('t-uid').value;
  // 联程：preset.items 是两段完整商品，全部下单，一次支付合计金额
  const multi=trade.preset && Array.isArray(trade.preset.items) && trade.preset.items.length>1;
  let items;
  if(multi){
    items=trade.preset.items.map(x=>({...x}));
    // 同一订单内所有明细类型必须一致，提前给出友好提示而不是等后端 400
    if(new Set(items.map(x=>x.productTypeCode)).size>1){
      toast('联程各段商品类型不一致，无法合并为同一订单');return;
    }
  } else {
    let item;
    if(trade.preset && trade.preset.item && +document.getElementById('t-pid').value===trade.preset.item.productId){
      // 用 suggest 返回的完整参数（保留 travelTime / travelerIds）
      item={...trade.preset.item};
      item.productName=pname;
    } else {
      item={productTypeCode:type,productId:pid,productName:pname,quantity:1};
      if(type==='hotel_room'){item.checkInDate=d1;item.checkOutDate=d2;}
      else { item.travelTime=d1+' 10:00:00'; }
    }
    items=[item];
  }
  // 统一兜底：机票/火车/汽车等需要出行人的商品，无论从哪个入口进入，
  // 只要缺 travelerIds 就自动查第一个出行人补齐，避免"必须传入 travelerId"报错
  let travelers=null;
  for(const item of items){
    if(REQUIRES_TRAVELER.has(item.productTypeCode||type)){
      const hasIds=Array.isArray(item.travelerIds)&&item.travelerIds.length>0;
      if(!hasIds){
        if(!travelers){
          const tr=await api('/api/v1/me/travelers',{params:{pageNo:1,pageSize:20},headers:{'X-User-Id':u}});
          travelers=tr.data?.list||[];
        }
        const qty=Math.max(1,+item.quantity||1);
        const ids=travelers.slice(0,qty).map(t=>t.travelerId).filter(x=>x!=null);
        if(ids.length)item.travelerIds=ids;
      }
    }
  }
  // 以明细自身的商品类型为准，避免隐藏字段与联程明细不一致导致 400
  const orderType=(items[0]&&items[0].productTypeCode)||type;
  const couponSel=document.getElementById('t-coupon');
  const couponId=couponSel&&couponSel.value?+couponSel.value:null;
  const body={orderTypeCode:orderType,sourceChannelCode:'app',currencyCode:'CNY',items,usePoints:false};
  if(couponId)body.userCouponIds=[couponId];
  const box=document.getElementById('t-resp'); box.innerHTML='<div class="loading"><span class="spin"></span>提交中...</div>';
  try{
    const r=await api('/api/v1/orders',{method:'POST',body,headers:{'X-User-Id':u}});
    tradeResp(box,r);
    if(!r.ok){
      const btn=document.getElementById('t-submit'); if(btn){btn.disabled=false;btn.textContent='重新下单 →';}
      return;
    }
    if(r.ok){
      trade.orderId=r.data.orderId;trade.orderNo=r.data.orderNo;trade.amount=r.data.payableAmount;trade.user=u;
      const it=trade.preset&&trade.preset.item;
      setCtx({userId:u,orderId:trade.orderId,amount:trade.amount,paymentNo:null,paid:false,refundId:null,
        product:it?{name:it.productName,refId:it.productId,type:it.productTypeCode}:CTX.product});
      toast('订单 #'+trade.orderId+' 已创建，已进入支付环节');
      setTimeout(()=>{trade.step=2;renderTrade();setFlow('trade');},600);
    }
  }catch(e){
    if(box)box.innerHTML='<div class="note" style="color:#c0392b">下单失败：'+esc(String(e&&e.message||e))+'，请重试。</div>';
    const btn=document.getElementById('t-submit'); if(btn){btn.disabled=false;btn.textContent='重新下单 →';}
  }
}
const REQUIRES_TRAVELER=new Set(['flight_cabin','train_seat','bus_seat']);
async function startPay(){
  if(!requireLogin('发起支付'))return;
  const method=document.getElementById('t-paymethod').value, client=document.getElementById('t-client').value;
  const box=document.getElementById('t-resp'); box.innerHTML='<div class="loading"><span class="spin"></span>处理中...</div>';
  // 支付宝且沙箱已配置 → 走真实收银台（支付成功由支付宝服务器异步通知入账）
  if(method==='alipay'&&await getAlipayConfig().then(c=>c.enabled)){
    const r=await api(`/api/v1/orders/${trade.orderId}/pay`,{method:'POST',body:{paymentMethodCode:method,clientType:client}});
    if(r.ok){trade.paymentNo=r.data.paymentNo;trade.amount=r.data.amount;trade.payMethod=method;setCtx({paymentNo:trade.paymentNo,amount:trade.amount,payMethod:method});}
    const opened=await tryAlipayCheckout(trade.orderId);
    if(opened){box.innerHTML='<div class="note" style="color:#1a7f37">已打开支付宝沙箱收银台。付款完成后订单自动生效，可回到此页面点"查询订单详情"确认。</div>';return;}
  }
  const r=await api(`/api/v1/orders/${trade.orderId}/pay`,{method:'POST',body:{paymentMethodCode:method,clientType:client},headers:{'X-User-Id':trade.user}});
  tradeResp(box,r);
  if(r.ok){
    trade.paymentNo=r.data.paymentNo;trade.amount=r.data.amount;trade.payMethod=method;
    trade.callbackToken=r.data.paymentPayload?.callbackToken||null;
    setCtx({paymentNo:trade.paymentNo,amount:trade.amount,payMethod:method});
    toast('支付单 '+trade.paymentNo+' 已生成');
    setTimeout(()=>{trade.step=3;renderTrade();setFlow('pay');},600);
  }
}
async function payCallback(){
  if(!requireLogin('支付回调'))return;
  const status=document.getElementById('t-cbstatus').value, method=document.getElementById('t-cbmethod').value;
  const body={paymentNo:trade.paymentNo,orderId:trade.orderId,paymentMethodCode:method,amount:trade.amount,statusCode:status,paidAt:status==='success'?'2026-11-19 10:45:00':null};
  const box=document.getElementById('t-resp'); box.innerHTML='<div class="loading"><span class="spin"></span>处理中...</div>';
  const r=await api('/api/v1/payments/callback',{method:'POST',body,headers:{'X-Demo-Payment-Signature':trade.callbackToken||''}});
  tradeResp(box,r);
  if(r.ok){
    setCtx({paid:status==='success',refundId:null});
    toast(status==='success'?'支付成功！订单 #'+trade.orderId+' 可退款，积分已同步':'支付失败，可重新发起');
    setTimeout(()=>{trade.step=4;renderTrade();setFlow('pay');},600);
  }
}
async function getOrder(){
  const box=document.getElementById('t-resp'); box.innerHTML='<div class="loading"><span class="spin"></span>查询中...</div>';
  tradeResp(box,await api(`/api/v1/orders/${trade.orderId}`,{headers:{'X-User-Id':trade.user}}));
}
/* 交易完成 → 带订单进入售后退款，自动填好刚支付的明细 */
async function gotoRefundWithOrder(){
  const u=trade.user||currentUid();
  setCtx({userId:u});
  const r=await api(`/api/v1/orders/${trade.orderId}`,{headers:{'X-User-Id':u}});
  if(!r.ok){alert('查询订单失败：'+JSON.stringify(r.data));return}
  switchPanel('refund');
  document.getElementById('refund-uid').value=u;
  await loadRefundableItems();
  // 联程/多明细订单优先走「整单退款」，不再只带入第一条明细
  const picker=document.getElementById('refund-picker');
  const opts=[...picker.options];
  const allIdx=opts.findIndex(o=>o.value===`all:${trade.orderId}`);
  if(allIdx>=0){
    picker.selectedIndex=allIdx;
    syncComboOf('refund-picker');
    pickRefundItem();
    return;
  }
  // 单明细订单：优先选中刚支付的可退明细
  const items=r.data.items||[];
  const paid=items.find(it=>['paid','ticketed','completed'].includes(it.statusCode));
  if(paid){
    const singleOpts=[...document.getElementById('refund-picker').options];
    const idx=singleOpts.findIndex(o=>String(o.value)!==''&&REFUNDABLE_ITEMS[+o.value]?.itemId===paid.orderItemId);
    if(idx>=0){
      document.getElementById('refund-picker').selectedIndex=idx;
      syncComboOf('refund-picker');
      pickRefundItem();
    } else {
      // 该明细可能状态未同步，仍直接带入
      document.getElementById('refund-order').value=trade.orderId;
      document.getElementById('refund-item').value=paid.orderItemId;
      document.getElementById('refund-amount').value=Number(paid.saleAmount||0).toFixed(2);
    }
  }
  document.getElementById('refund-create-resp').innerHTML=`<div class="note" style="color:#1a7f37">已从订单 #${trade.orderId} 带入明细，确认金额后即可发起退款。</div>`;
}

/* ==================== 领券中心 / 我的券包 / 活动列表 ==================== */
function couponMoney(n){return n==null?'—':'¥'+Number(n).toFixed(0);}
function couponDate(v){return v?String(v).slice(0,10):'长期有效';}
async function loadCouponTemplates(){
  const box=document.getElementById('coupon-template-list');
  if(!box)return;
  box.innerHTML='<div class="loading"><span class="spin"></span>加载中...</div>';
  if(!requireLogin('领券'))return;
  const r=await api('/api/v1/coupon-center/templates');
  if(!r.ok){box.innerHTML=`<div class="empty">${esc(JSON.stringify(r.data))}</div>`;return}
  const list=r.data.list||[];
  box.innerHTML=list.length?list.map(t=>{
    const left=(t.totalQuantity!=null&&t.claimedCount!=null)?` · 剩余 ${Math.max(0,t.totalQuantity-t.claimedCount)} 张`:'';
    const limit=t.perUserLimit?` · 每人限领 ${t.perUserLimit} 张`:'';
    const can=t.claimable===false;
    return `<div class="item"><div class="main"><h4>${esc(t.templateName||t.templateCode)} <span class="badge">${esc(t.couponTypeCode||'券')}</span></h4>
      <div class="sub">满 ${couponMoney(t.minSpendAmount)} 可用 · 优惠 ${couponMoney(t.discountAmount)}${t.maxDiscountAmount!=null?'（封顶 '+couponMoney(t.maxDiscountAmount)+'）':''} · 适用 ${esc(t.applicableProductType||'全部')}${limit}${left} · 有效期至 ${couponDate(t.validUntil)}</div></div>
      <div class="side"><button class="btn sm" ${can?'disabled':''} onclick="claimCoupon(${t.templateId})">${can?'已领完':'立即领取'}</button></div></div>`;
  }).join(''):'<div class="empty">暂无可领取的优惠券</div>';
}
async function claimCoupon(templateId){
  if(!requireLogin('领券'))return;
  const r=await api('/api/v1/coupon-center/claim',{method:'POST',params:{templateId:+templateId}});
  if(r.ok){toast('领取成功，已放入我的券包');loadCouponTemplates();loadMyCoupons();}
  else toast('领取失败：'+(r.data?.detail||r.data?.message||JSON.stringify(r.data)));
}
async function loadMyCoupons(){
  const box=document.getElementById('mycoupon-list');
  if(!box)return;
  if(!requireLogin('查看券包'))return;
  const sel=document.getElementById('mycoupon-status');
  const params={};if(sel&&sel.value)params.statusCode=sel.value;
  const r=await api('/api/v1/me/coupons',{params});
  if(!r.ok){box.innerHTML=`<div class="empty">${esc(JSON.stringify(r.data))}</div>`;return}
  const list=r.data.list||[];
  box.innerHTML=list.length?list.map(c=>{
    const st=c.statusCode||'available';
    const stLabel={available:'可用',used:'已使用',expired:'已过期'}[st]||st;
    const stColor=st==='available'?'#1a7f37':st==='used'?'#6b7280':'#c0392b';
    return `<div class="item"><div class="main"><h4>${esc(c.templateName||c.couponTypeCode||'优惠券')} <span class="badge" style="color:${stColor}">${stLabel}</span></h4>
      <div class="sub">券码 ${esc(c.couponCode||'')} · 满 ${couponMoney(c.minSpendAmount)} 减 ${couponMoney(c.discountAmount)} · 有效期至 ${couponDate(c.validUntil)}${c.usedAt?' · 使用于 '+couponDate(c.usedAt):''}</div></div></div>`;
  }).join(''):'<div class="empty">券包里还没有券，去领券中心看看吧</div>';
}
async function loadPromotions(){
  const box=document.getElementById('promotion-list');
  if(!box)return;
  const r=await api('/api/v1/promotions');
  if(!r.ok){box.innerHTML=`<div class="empty">${esc(JSON.stringify(r.data))}</div>`;return}
  const list=r.data.list||[];
  box.innerHTML=list.length?list.map(x=>{
    const scope=(x.bindings||[]).map(b=>b.productName||b.productTypeCode||b.bindingTypeCode).filter(Boolean).join('、');
    return `<div class="item"><div class="main"><h4>${esc(x.promotionName||x.promotionCode)} <span class="badge">${esc(x.promotionTypeCode||'活动')}</span></h4>
      <div class="sub">${couponDate(x.startTime)} 至 ${couponDate(x.endTime)}${scope?' · 适用 '+esc(scope):' · 全场通用'}</div></div></div>`;
  }).join(''):'<div class="empty">暂无进行中的活动</div>';
}
/* 交易面板第一步的券下拉：填充当前用户可用券 */
async function fillTradeCoupons(){
  const sel=document.getElementById('t-coupon');
  if(!sel||!isLoggedIn())return;
  const typeSel=document.getElementById('t-type');
  const orderType=typeSel?typeSel.value:'hotel_room';
  const r=await api('/api/v1/me/coupons',{params:{statusCode:'available'}});
  if(!r.ok)return;
  // 券必须与订单商品类型一致，否则后端会拒绝；按当前订单类型过滤
  const usable=(r.data.list||[]).filter(c=>!c.applicableProductType||c.applicableProductType===orderType);
  const list=usable.map(c=>`<option value="${c.couponId}">${esc(c.templateName||'优惠券')} · 满 ${couponMoney(c.minSpendAmount)} 减 ${couponMoney(c.discountAmount)}</option>`).join('');
  sel.innerHTML='<option value="">— 不使用优惠券 —</option>'+list+
    (usable.length?'':'<option value="" disabled>当前商品类型暂无可用券，可到领券中心领取</option>');
}

/* ==================== 售后退款 ==================== */
let REFUNDABLE_ITEMS=[];
async function loadRefundableItems(){
  const u=currentUid();
  const sel=document.getElementById('refund-picker');
  sel.innerHTML='<option value="">加载中…</option>';
  syncComboOf('refund-picker');
  const r=await api('/api/meta/refundable-items');
  REFUNDABLE_ITEMS=(r.ok&&r.data.items)||[];
  if(!REFUNDABLE_ITEMS.length){
    sel.innerHTML='<option value="">该用户暂无可退明细</option>';
    syncComboOf('refund-picker');
    return;
  }
  // 按订单分组：多明细订单（联程「一单两段」）额外提供「整单退款」，避免只退第一段
  const groups={};
  REFUNDABLE_ITEMS.forEach((x,i)=>{(groups[x.orderId]=groups[x.orderId]||[]).push(i);});
  let html='<option value="">— 请选择退款方式 —</option>';
  Object.keys(groups).forEach(oid=>{
    const idxs=groups[oid];
    if(idxs.length<2)return;
    const total=idxs.reduce((s,i)=>s+Number(REFUNDABLE_ITEMS[i].saleAmount||0),0);
    html+=`<option value="all:${oid}">【整单退款】订单#${oid} · ${idxs.length} 项合计 ¥${total.toFixed(2)}</option>`;
  });
  html+=REFUNDABLE_ITEMS.map((x,i)=>
    `<option value="${i}">订单#${x.orderId} · 明细#${x.itemId} · ${esc(x.productName)} · 可退 ¥${Number(x.remainingAmount).toFixed(2)}${x.canApply===0?'（已有申请进行中）':''}</option>`
  ).join('');
  sel.innerHTML=html;
  syncComboOf('refund-picker');
}
function pickRefundItem(){
  const v=document.getElementById('refund-picker').value;
  const box=document.getElementById('refund-create-resp');
  if(v==='')return;
  if(String(v).startsWith('all:')){
    const oid=+String(v).slice(4);
    const list=REFUNDABLE_ITEMS.filter(x=>x.orderId===oid);
    const total=list.reduce((s,x)=>s+Number(x.saleAmount||0),0);
    document.getElementById('refund-order').value=oid;
    document.getElementById('refund-item').value='';
    document.getElementById('refund-amount').value=total.toFixed(2);
    box.innerHTML=`<div class="note" style="color:#1a7f37">已选择 <b>整单退款</b>：订单 #${oid} 共 ${list.length} 项，合计 <b>¥${total.toFixed(2)}</b>。`+
      list.map(x=>`<br>· 明细#${x.itemId} ${esc(x.productName)} ¥${Number(x.saleAmount||0).toFixed(2)}`+
        (x.canApply===0?` <span style="color:var(--muted)">（¥${Number(x.pendingAmount||0).toFixed(2)} 已申请，将跳过不重复提交）</span>`:'')).join('')+
      `<br>点「发起退款申请」即一次性处理全部明细。</div>`;
    return;
  }
  const x=REFUNDABLE_ITEMS[+v]; if(!x)return;
  document.getElementById('refund-order').value=x.orderId;
  document.getElementById('refund-item').value=x.itemId;
  document.getElementById('refund-amount').value=Number(x.remainingAmount).toFixed(2);
}
async function createRefund(){
  if(!requireLogin('发起退款'))return;
  const u=currentUid();
  const oid=document.getElementById('refund-order').value, iid=document.getElementById('refund-item').value;
  const amount=+document.getElementById('refund-amount').value;
  const respBox=document.getElementById('refund-create-resp');
  // 整单退款：联程/多明细订单一次处理全部明细，避免只退第一段
  const pickerVal=String(document.getElementById('refund-picker').value||'');
  if(pickerVal.startsWith('all:')){
    const allOid=+pickerVal.slice(4);
    respBox.innerHTML=`<div class="note">正在为订单 #${allOid} 的全部明细发起退款…</div>`;
    const ar=await api(`/api/v1/orders/${allOid}/refund-all`,{method:'POST',body:{reason:document.getElementById('refund-reason').value}});
    if(ar.ok){
      const d=ar.data||{};
      const covered=Number(d.requestedAmount||0)+Number(d.inProgressAmount||0);
      respBox.innerHTML=`<div class="result-head"><h3>响应</h3><span class="badge ok">成功</span></div>`+
        `<div class="resp" style="white-space:normal">整单退款已处理：订单 #${allOid} 共 ${d.orderItemCount} 项，应付合计 <b>¥${Number(d.orderTotalAmount||0).toFixed(2)}</b>。<br>`+
        `本次新申请 <b>${d.createdCount}</b> 笔，合计 <b>¥${Number(d.requestedAmount||0).toFixed(2)}</b>；`+
        (Number(d.inProgressAmount||0)>0?`另有 <b>¥${Number(d.inProgressAmount||0).toFixed(2)}</b> 为已在途申请，已跳过不重复提交；`:'')+
        `累计已覆盖 <b>¥${covered.toFixed(2)}</b>。<br>`+
        `<pre style="max-height:200px;overflow:auto">${esc(JSON.stringify(d,null,2))}</pre></div>`;
      setCtx({refundId:(d.items&&d.items[0]&&d.items[0].refundRequestNo)||'整单'});
      toast(`整单退款已发起：${d.createdCount} 项`);
    }else{
      respBox.innerHTML=`<div class="result-head"><h3>响应</h3><span class="badge err">失败</span></div><div class="resp">${esc(JSON.stringify(ar.data,null,2))}</div>`;
    }
    loadRefundList();loadRefundableItems();
    return;
  }
  if(!oid||!iid){
    respBox.innerHTML=`<div class="result-head"><h3>响应</h3><span class="badge err">失败</span></div><div class="resp">请先点"加载可退明细"并选择一条明细，不要手动留空。</div>`;
    return;
  }
  if(!(amount>0)){
    respBox.innerHTML=`<div class="result-head"><h3>响应</h3><span class="badge err">失败</span></div><div class="resp">退款金额必须大于 0。</div>`;
    return;
  }
  const picked=REFUNDABLE_ITEMS[+pickerVal];
  if(picked&&picked.canApply===0){
    respBox.innerHTML=`<div class="result-head"><h3>响应</h3><span class="badge err">失败</span></div><div class="resp">明细 #${picked.itemId} 已有进行中的退款申请（¥${Number(picked.pendingAmount||0).toFixed(2)}），不可重复提交。请改选【整单退款】一次处理其余明细。</div>`;
    return;
  }
  const body={requestedAmount:amount,reason:document.getElementById('refund-reason').value};
  const r=await api(`/api/v1/orders/${oid}/items/${iid}/refund-requests`,{method:'POST',body,headers:{'X-User-Id':u}});
  respBox.innerHTML=`<div class="result-head"><h3>响应</h3><span class="badge ${r.ok?'ok':'err'}">${r.ok?'成功':'失败'}</span></div><div class="resp">${esc(JSON.stringify(r.data,null,2))}</div>`;
  if(r.ok){
    setCtx({refundId:r.data.refundRequestId||r.data.refundRequestNo||r.data.id||'新'});
    toast('退款申请已创建，已同步到全站状态条');
    loadRefundList();loadRefundableItems();document.getElementById('refund-picker').value='';syncComboOf('refund-picker');document.getElementById('refund-order').value='';document.getElementById('refund-item').value='';
  }
}
async function loadRefundList(){
  const u=currentUid();
  const r=await api('/api/v1/refund-requests',{params:{pageNo:1,pageSize:20},headers:{'X-User-Id':u}});
  const box=document.getElementById('refund-list');
  if(!r.ok){box.innerHTML=`<div class="empty">${esc(JSON.stringify(r.data))}</div>`;return}
  const RS={pending:'待处理',approved:'已通过',rejected:'已驳回',success:'已退款'};
  box.innerHTML=(r.data.list||[]).map(x=>{
    const st=RS[x.statusCode]||x.statusCode;
    const amt=(x.statusCode==='success'&&x.approvedAmount!=null)?x.approvedAmount:x.requestedAmount;
    const color=x.statusCode==='success'?'#1a7f37':x.statusCode==='rejected'?'#b91c1c':'';
    return `<div class="item"><div class="main"><h4>${esc(x.refundRequestNo)} · <span style="color:${color}">${esc(st)}</span></h4><div class="sub">订单 #${x.orderId} · 明细 #${x.orderItemId} · ${esc(x.requestedAt)}</div></div><div class="side"><div class="price">¥${Number(amt||0).toFixed(2)}</div></div></div>`;
  }).join('')||'<div class="empty">暂无退款申请</div>';
}

/* ==================== 接口控制台 ==================== */
const ENDPOINTS = [
  ['商品', 'GET','/api/v1/hotels','酒店搜索'],['商品','GET','/api/v1/hotels/{hotelId}','酒店详情'],['商品','GET','/api/v1/hotels/{hotelId}/room-types','酒店房型'],
  ['商品','GET','/api/v1/scenic-spots','景点搜索'],['商品','GET','/api/v1/scenic-spots/{scenicSpotId}','景点详情'],['商品','GET','/api/v1/scenic-spots/{scenicSpotId}/ticket-types','景点票种'],
  ['商品','GET','/api/v1/flights/search','机票搜索'],['商品','GET','/api/v1/flights/{departureId}','机票详情'],
  ['商品','GET','/api/v1/trains/search','火车搜索'],['商品','GET','/api/v1/trains/{departureId}','火车详情'],
  ['商品','GET','/api/v1/buses/search','汽车搜索'],['商品','GET','/api/v1/buses/{departureId}','汽车详情'],
  ['商品','GET','/api/v1/transfers','接送搜索'],['商品','GET','/api/v1/transfers/{serviceId}','接送详情'],['商品','GET','/api/v1/transfers/{serviceId}/pricing','接送定价'],
  ['营销','GET','/api/v1/coupon-center/templates','领券中心'],['营销','POST','/api/v1/coupon-center/claim','领取优惠券'],['营销','GET','/api/v1/me/coupons','我的券包'],['营销','GET','/api/v1/promotions','活动列表'],
  ['订单','POST','/api/v1/orders','创建订单'],['订单','GET','/api/v1/orders','订单列表'],['订单','GET','/api/v1/orders/{orderId}','订单详情'],['订单','POST','/api/v1/orders/{orderId}/cancel','取消订单'],['订单','POST','/api/v1/orders/{orderId}/pay','发起支付'],['订单','POST','/api/v1/orders/{orderId}/payments','创建支付单'],['订单','GET','/api/v1/orders/{orderId}/payments','订单支付单'],['订单','POST','/api/v1/payments/callback','支付回调'],['订单','GET','/api/v1/payments/{paymentId}','支付单详情'],['订单','POST','/api/v1/payments/{paymentId}/close','关闭支付单'],
  ['退款','POST','/api/v1/orders/{orderId}/items/{itemId}/refund-requests','单条明细退款'],['退款','POST','/api/v1/orders/{orderId}/refund-all','整单退款'],['退款','GET','/api/v1/refund-requests','退款列表'],['退款','GET','/api/v1/refund-requests/{refundRequestId}','退款详情'],['退款','GET','/api/v1/orders/{orderId}/refund-records','退款流水']
];
let consoleFilter='全部';
function ctxParam(name){
  const p=String(name||'');
  const v={orderId:CTX.orderId, refundRequestId:CTX.refundId, paymentNo:CTX.paymentNo,
           hotelId:CTX.product&&CTX.product.refId, scenicSpotId:CTX.product&&CTX.product.refId,
           serviceId:CTX.product&&CTX.product.refId, departureId:CTX.product&&CTX.product.refId}[p];
  return v!=null?v:'';
}
function renderConsoleCtx(){
  const el=document.getElementById('console-ctx');if(!el)return;
  el.innerHTML='<b>当前会话：</b> 用户 #'+esc(currentUid())+
    ' · 城市 '+esc(CTX.city||'未设置')+
    ' · 商品 '+esc(CTX.product?(CTX.product.name||'').slice(0,18):'未选择')+
    ' · 订单 '+esc(CTX.orderId?'#'+CTX.orderId:'未创建')+
    ' · 支付单 '+esc(CTX.paymentNo||'未生成')+
    ' &nbsp;<button class="btn sm ghost" onclick="openConsoleFor(\'/api/v1/orders/{orderId}\')">调试当前订单</button>'+
    ' <button class="btn sm ghost" onclick="openConsoleFor(\'/api/v1/payments/callback\')">调试支付回调</button>';
}
function renderConsole(){
  renderConsoleCtx();
  const cats=['全部',...new Set(ENDPOINTS.map(e=>e[0]))];
  document.getElementById('console-tabs').innerHTML=cats.map(c=>`<button class="${c===consoleFilter?'active':''}" onclick="consoleFilter='${c}';renderConsole()">${c}</button>`).join('');
  const list=ENDPOINTS.filter(e=>consoleFilter==='全部'||e[0]===consoleFilter);
  document.getElementById('console-list').innerHTML=`<table><tr><th>方法</th><th>路径</th><th>说明</th><th></th></tr>${list.map((e,i)=>`<tr><td><span class="method m-${e[1].toLowerCase()}">${e[1]}</span></td><td class="epi">${esc(e[2])}</td><td>${esc(e[3])}</td><td><button class="btn sm ghost" onclick="showEndpoint(${ENDPOINTS.indexOf(e)})">调用</button></td></tr>`).join('')}</table>`;
}
function showEndpoint(i){
  const e=ENDPOINTS[i];
  document.getElementById('console-panel').innerHTML=`<div class="card" style="margin-top:14px;background:#f9fafb;box-shadow:none">
    <h2><span class="method m-${e[1].toLowerCase()}">${e[1]}</span> ${esc(e[3])}</h2>
    <p class="desc epi">${esc(e[2])}</p>
    <div id="ep-params"></div>
    <div id="ep-body"></div>
    <div class="actions"><button class="btn sm" id="ep-send">发送请求</button><button class="btn sm gray" id="ep-fillctx">带入当前会话参数</button></div>
    <div id="ep-resp"></div></div>`;
  // 解析路径参数
  const params=[...e[2].matchAll(/\{(\w+)\}/g)].map(m=>m[1]);
  let html='<div class="fields">';
  html+=`<div class="field"><label>用户 ID（X-User-Id）</label><input id="ep-uid" value="${currentUid()}"></div>`;
  params.forEach(p=>html+=`<div class="field"><label>${esc(p)}（路径参数）</label><input id="ep-p-${p}" value="${esc(ctxParam(p))}" placeholder="必填"></div>`);
  if(e[2].includes('/search')||['/api/v1/hotels','/api/v1/scenic-spots','/api/v1/transfers','/api/v1/orders','/api/v1/refund-requests','/api/v1/me/travelers','/api/v1/me/point-ledger'].includes(e[2])){
    html+=`<div class="field"><label>pageNo</label><input id="ep-q-pageNo" value="1"></div><div class="field"><label>pageSize</label><input id="ep-q-pageSize" value="10"></div>`;
  }
  html+='</div>';
  document.getElementById('ep-params').innerHTML=html;
  if(['POST','PUT'].includes(e[1])){
    document.getElementById('ep-body').innerHTML=`<div class="field" style="margin-top:12px"><label>请求体 JSON（按需修改）</label><textarea id="ep-json">${esc(defaultBody(e[2]))}</textarea></div>`;
  }
  document.getElementById('ep-send').onclick=()=>sendEndpoint(e,params);
  document.getElementById('ep-fillctx').onclick=()=>fillCtxIntoConsole(params);
  document.getElementById('console-panel').scrollIntoView({behavior:'smooth',block:'nearest'});
}
function fillCtxIntoConsole(params){
  document.getElementById('ep-uid').value=currentUid();
  (params||[]).forEach(p=>{const v=ctxParam(p);if(v){const el=document.getElementById('ep-p-'+p);if(el)el.value=v;}});
  const ta=document.getElementById('ep-json');
  if(ta){
    try{
      const b=JSON.parse(ta.value);
      if('orderId' in b&&CTX.orderId)b.orderId=CTX.orderId;
      if('paymentNo' in b&&CTX.paymentNo)b.paymentNo=CTX.paymentNo;
      if('amount' in b&&CTX.amount)b.amount=CTX.amount;
      if('requestedAmount' in b&&CTX.amount)b.requestedAmount=Math.min(100,CTX.amount);
      ta.value=JSON.stringify(b,null,2);
    }catch(e){}
  }
  toast('已带入当前用户 / 订单 / 支付单');
}
function defaultBody(path){
  if(path==='/api/v1/orders')return JSON.stringify({orderTypeCode:'hotel_room',sourceChannelCode:'app',currencyCode:'CNY',items:[{productTypeCode:'hotel_room',productId:1,productName:'演示房型',checkInDate:daysFromNow(6),checkOutDate:daysFromNow(8),quantity:1}],usePoints:false},null,2);
  if(path.endsWith('/pay'))return JSON.stringify({paymentMethodCode:'alipay',clientType:'app'},null,2);
  if(path==='/api/v1/payments/callback')return JSON.stringify({paymentNo:CTX.paymentNo||'PAY...',orderId:CTX.orderId||0,paymentMethodCode:CTX.payMethod||'alipay',amount:CTX.amount||0,statusCode:'success',paidAt:'2026-11-19 10:45:00'},null,2);
  if(path.includes('/refund-all'))return JSON.stringify({reason:'整单退款演示'},null,2);
  if(path.includes('refund-requests'))return JSON.stringify({requestedAmount:100,reason:'演示退款'},null,2);
  if(path.includes('travelers'))return JSON.stringify({travelerName:'张三',identityTypeCode:'id_card',identityNo:'110101199001011234',genderCode:'male',birthDate:'1990-01-01',phone:'13800000000',statusCode:'active'},null,2);
  if(path.includes('/cancel'))return JSON.stringify({cancelReason:'演示取消'},null,2);
  if(path.includes('/close'))return JSON.stringify({closeReason:'演示关闭'},null,2);
  return '{}';
}
async function sendEndpoint(e,params){
  let path=e[2];
  params.forEach(p=>{const v=document.getElementById('ep-p-'+p)?.value;path=path.replace('{'+p+'}',v||ctxParam(p)||'1');});
  const headers={'X-User-Id':document.getElementById('ep-uid').value};
  const qParams={};
  ['pageNo','pageSize'].forEach(k=>{const el=document.getElementById('ep-q-'+k);if(el)qParams[k]=el.value;});
  let body; const ta=document.getElementById('ep-json'); if(ta){try{body=JSON.parse(ta.value);}catch{document.getElementById('ep-resp').innerHTML='<div class="resp">JSON 格式错误</div>';return;}}
  const box=document.getElementById('ep-resp');box.innerHTML='<div class="loading"><span class="spin"></span>请求中...</div>';
  const r=await api(path,{method:e[1],params:qParams,body,headers});
  box.innerHTML=`<div class="result-head"><h3>响应 · ${r.status}</h3><span class="badge ${r.ok?'ok':'err'}">${r.ok?'成功':'失败'}</span></div><div class="resp">${esc(JSON.stringify(r.data,null,2))}</div>`;
}

/* ==================== 数据概览 ==================== */
async function loadStats(){
  const box=document.getElementById('stats');
  box.innerHTML='<div class="loading"><span class="spin"></span>加载中...</div>';
  const r=await api('/api/meta/overview');
  if(!r.ok){box.innerHTML=`<div class="empty">${esc(JSON.stringify(r.data))}</div>`;return}
  box.innerHTML=Object.entries(r.data.stats).map(([k,v])=>`<div class="stat"><div class="num">${Number(v).toLocaleString()}</div><div class="label">${esc(k)}</div></div>`).join('');
}

/* ==================== 事件绑定 ==================== */
/* ==================== AI 行程助手 ==================== */
const AI_CITY_NAME = id => (CITIES.find(c=>c[0]==id)||[,'该城市'])[1];
// 攻略城市 → 真实 area_id：让后端检索到本地真实商品，避免用占位 areaId 拿到外地商品
const KB_AREA = {'三亚':2197,'云南':2574,'厦门':1154,'张家界':1857,'成都':2278,'杭州':915};
const ALL_CITIES = {'三亚':2197,'云南':2574,'厦门':1154,'张家界':1857,'成都':2278,'杭州':915,
  '北京':2,'上海':786,'天津':20,'重庆':2238,'深圳':1945,'武汉':1668,'西安':2802,'长沙':1785,
  '桂林':2154,'丽江':2540,'大理':2522,'青岛':651,'南京':581,'苏州':639,'广州':1910,'昆明':2441};

/* ===== 一句话解析：从自然语言中抽出城市 / 天数 / 预算 / 偏好 ===== */
/* 中文数字转整数：支持 一~十、十一、十五、二十、两 等 */
function cnToInt(s){
  s=String(s||'').trim();
  if(/^\d+$/.test(s))return +s;
  const D={零:0,一:1,二:2,两:2,三:3,四:4,五:5,六:6,七:7,八:8,九:9};
  if(s==='十')return 10;
  if(s.indexOf('十')>=0){
    const parts=s.split('十');
    return (parts[0]?(D[parts[0]]||1):1)*10 + (parts[1]?(D[parts[1]]||0):0);
  }
  let n=0;for(const ch of s){if(D[ch]!=null)n=n*10+D[ch];}return n;
}
function parseOneSentence(q){
  q=String(q||'');
  let city='', areaId=null;
  for(const [name,id] of Object.entries(ALL_CITIES)){
    if(q.includes(name)){city=name;areaId=id;break;}
  }
  // 同时支持阿拉伯数字(5天)与中文数字(五天/五日/十五天)
  const dm=q.match(/(\d+)\s*[天日]/)||q.match(/([一二两三四五六七八九十]+)\s*[天日]/);
  const days=dm?Math.min(7,Math.max(1,cnToInt(dm[1]))):3;
  const bm=q.match(/(?:预算|花费|价钱|钱)?\s*(\d{3,6})\s*(?:元|块|rmb)?/i);
  const budget=bm?Math.min(99999,+bm[1]):3000;
  let pref='';
  const prefHits=['亲子','海鲜','美食','小吃','历史文化','自然风光','购物','拍照','看海','度假','古镇','爬山','泡温泉','夜生活'];
  const hit=prefHits.filter(p=>q.includes(p));
  pref=hit.length?hit.join('、'):(q.replace(/去|玩|天|日|预算|元|块|我|想|要|的|，|,|。|下周末|周末|左右|大约/g,'').trim().slice(0,20)||'休闲观光');
  return {city,areaId,days,budget,pref};
}

/* ===== Agent 执行进度条：让每一步联动看得见 ===== */
const AGENT_STEPS=[
  {k:'parse', t:'理解你的需求', d:'AI 解析城市、天数、预算与偏好'},
  {k:'plan',  t:'生成专属行程', d:'结合真实商品 + 知识库攻略规划每日安排'},
  {k:'match', t:'匹配真实航班与商品', d:'从平台 2850 条航班、真实商品库筛选'},
  {k:'budget',t:'计算真实花费', d:'汇总门票、住宿、交通的平台上架价格'},
  {k:'map',   t:'联动高德地图', d:'按天着色打点，生成可视化路线'},
  {k:'poster',t:'导出分享海报', d:'生成可下载的竖版行程海报'}
];
function renderAgentSteps(cur,detail){
  const box=document.getElementById('agent-steps');if(!box)return;
  box.innerHTML=AGENT_STEPS.map((s,i)=>{
    let cls='',ic='·';
    if(cur==='done'||(typeof cur==='number'&&i<cur)){cls='done';ic='✓';}
    else if(typeof cur==='number'&&i===cur){cls='doing';ic='◌';}
    else if(cur==='doing'&&s.k===detail){cls='doing';ic='◌';}
    const dd=(detail&&s.k===detail&&typeof detail==='string')?detail:s.d;
    return `<div class="agent-step ${cls}"><span class="ic">${ic}</span><span class="sb"><b>${s.t}</b><div class="sd">${esc(dd)}</div></span></div>`;
  }).join('');
}
const sleep=ms=>new Promise(r=>setTimeout(r,ms));

/* ===== AI Agent 一句话全自动编排 ===== */
let agentBusy=false;
async function agentPlan(){
  if(agentBusy)return;
  const q=document.getElementById('agent-query')?.value.trim();
  if(!q){toast('请先用一句话描述你的旅行需求');return;}
  pushSearchHistory('plan',q);
  agentBusy=true;
  const btn=document.getElementById('btn-agent');if(btn)btn.disabled=true;
  try{
    // 步骤1：解析需求
    renderAgentSteps('doing','parse');
    const info=parseOneSentence(q);
    if(!info.city){renderAgentSteps('done');toast('没识别出城市，请说清楚目的地，如"去三亚玩3天"');return;}
    await sleep(450);
    renderAgentSteps(1);
    // 把解析结果填进现有表单，保持界面同步
    const ai=document.getElementById('ai-city');
    if(ai){const v=KB_AREA[info.city]?'kb|'+info.city:(info.areaId+'|'+info.city);ai.value=v;syncComboOf('ai-city');}
    const daySel=document.getElementById('ai-days');if(daySel)daySel.value=String(info.days);
    const bud=document.getElementById('ai-budget');if(bud)bud.value=info.budget;
    const pref=document.getElementById('ai-pref');if(pref)pref.value=info.pref;
    renderAgentSteps('done');
    await sleep(300);

    // 步骤2：生成行程（多人开关打开时走折中接口，两个入口共用同一开关）
    renderAgentSteps('doing','plan');
    const areaId=KB_AREA[info.city]||info.areaId||2;
    const multi=collectMulti();
    if(!multi.valid){renderAgentSteps('done');toast('多人模式请至少填写 2 位同行者的偏好');return;}
    const payload=multi.on
      ?{areaId,city:info.city,days:info.days,budget:info.budget,travelers:multi.travelers}
      :{areaId,city:info.city,days:info.days,budget:info.budget,preferences:info.pref,raw_input:q};
    const r=await api(multi.on?'/api/ai/group-plan':'/api/ai/plan',{method:'POST',body:payload});
    if(!r.ok){renderAgentSteps('done');toast('行程生成失败，请重试');return;}
    if(multi.on)r.data.is_group_plan=true;   // 让结果渲染折中说明卡片
    window.__planChat=[];
    applyPlanContext(r.data);
    renderAIPlan(r.data);
    renderAgentSteps(2);
    await sleep(350);

    // 步骤3：匹配真实航班（直飞优先，无直飞给中转联程，终点始终是目的地）
    renderAgentSteps('doing','match');
    window.__agentFlightCtx={destId:areaId,destName:info.city,departId:2};
    const match=await agentMatchFlights(info.city,areaId,2);
    window.__agentFlightMatch=match;
    const n=match.direct.length+match.connecting.length;
    const matchDetail=n?('已匹配 '+n+' 个 '+CITYNAME(2)+'→'+info.city+' 的航班方案（含中转联程）'):'已匹配平台真实酒店 / 门票商品';
    renderAgentSteps('doing',matchDetail);
    // 在行程结果顶部插入航班推荐卡
    insertAgentFlights(match,info.city);
    await sleep(400);

    // 步骤4：预算汇总
    renderAgentSteps('doing','budget');
    renderAgentSteps(4);
    await sleep(300);

    // 步骤5：联动地图
    renderAgentSteps('doing','map');
    renderAgentSteps(5);
    await sleep(300);

    // 步骤6：海报就绪
    renderAgentSteps('done');
    toast('✦ AI 助手已为你办妥全部 '+info.days+' 天行程！');
    document.getElementById('ai-result')?.scrollIntoView({behavior:'smooth',block:'start'});
  }finally{
    agentBusy=false;if(btn)btn.disabled=false;
  }
}

/* 联程数据完整性校验：两段都要有班次 ID / 航班号 / 正数价格，缺一段就不展示，避免 ¥0 残缺卡 */
function validConnecting(c){
  const legs=c&&c.legs;
  return Array.isArray(legs)&&legs.length===2&&legs.every(l=>l&&l.departureId&&l.flightNo&&Number(l.price)>0);
}
/* 匹配真实航班：优先「用户选择的出发地」→目的地；无直飞则给平台热门航线作参考
   departId 为用户在卡片上选的出发城市 areaId，默认北京(2) */
async function agentMatchFlights(city,areaId,departId){
  const date=daysFromNow(6);
  const destId=areaId||KB_AREA[city]||2;
  const from=Number(departId||2);
  const result={direct:[],connecting:[],sameDep:false,date};
  if(Number(from)===Number(destId))return result;  // 同城跳过

  // ① 先查「用户出发地 → 目的地」的直飞
  try{
    const r=await api('/api/v1/flights/search',{params:{departureAreaId:from,arrivalAreaId:destId,departureDate:date,pageNo:1,pageSize:3}});
    if(r.ok&&r.data?.list?.length){result.direct=r.data.list.slice(0,3);result.sameDep=true;}
  }catch(e){}

  // ② 无论直飞有没有，都查联程中转方案（给用户更多选择；无直飞时尤其重要）
  try{
    const r=await api('/api/v1/flights/connecting',{params:{departureAreaId:from,arrivalAreaId:destId,departureDate:date,limit:3}});
    if(r.ok&&r.data?.list?.length)result.connecting=r.data.list.filter(validConnecting).slice(0,3);
  }catch(e){}

  // ③ 没有任何方案时，退而求其次：换成其他出发城市的直飞（终点仍锁定目的地）
  if(!result.direct.length&&!result.connecting.length){
    const candidates=[786,20,1922,2476,1945,2802,1668,915];
    for(const d of candidates){
      if(Number(d)===Number(destId))continue;
      try{
        const r=await api('/api/v1/flights/search',{params:{departureAreaId:d,arrivalAreaId:destId,departureDate:date,pageNo:1,pageSize:3}});
        if(r.ok&&r.data?.list?.length){result.direct=r.data.list.slice(0,3);break;}
      }catch(e){}
    }
  }
  return result;
}
function insertAgentFlights(match,city){
  const box=document.getElementById('ai-result');if(!box)return;
  const ctx=window.__agentFlightCtx||{destId:KB_AREA[city]||2,destName:city,departId:2};
  const direct=match.direct||[], connecting=match.connecting||[];
  // 把所有可下单的航班段（直飞 + 中转各段）注册进查找表，供 agentBuyFlight 使用
  const allFlights=[...direct];
  connecting.forEach(c=>(c.legs||[]).forEach(l=>allFlights.push({...l,departureDate:l.departureTime?.slice(0,10),minSalePriceAmount:l.price,_via:c.viaAreaId,_total:c.totalPrice})));
  window.__agentFlights=allFlights;

  const userDepName=CITYNAME(ctx.departId)||'你选的城市';
  const route=userDepName+' → '+(ctx.destName||city);
  const hasAny=direct.length||connecting.length;
  const tip=!hasAny
    ? '暂未匹配到飞往'+city+'的航班，可切换出发城市再试，或体验平台酒店 / 门票商品。'
    : direct.length&&match.sameDep
      ? '以下航班从'+userDepName+'直达你的目的地'+city+'，来自平台真实航班库；也为你准备了中转方案可选。'
      : '你选的'+userDepName+'暂无直飞'+city+'的航班，已为你规划经中转城市抵达的联程方案（终点仍是'+city+'）。';

  const directHtml=direct.length?`<div style="margin:12px 0 4px;font-size:13px;font-weight:600;color:#0369a1">✈️ 直飞航班</div>`+
    direct.map(f=>`<div class="item" style="padding:9px 0;border-bottom:1px solid var(--line)">
      <div class="main"><h4>${esc(f.flightNo||'航班')} · ${esc(CITYNAME(f.departureAreaId)||'北京')} → ${esc(CITYNAME(f.arrivalAreaId)||city)}</h4>
      <div class="sub">${esc((f.departureTime||'').slice(11,16))} 出发 · ${esc((f.arrivalTime||'').slice(11,16))} 到达 · ${esc(f.durationMinutes||'')} 分钟</div></div>
      <div class="side"><div class="price">¥${Number(f.minSalePriceAmount||0).toFixed(0)}</div>
      <button class="btn sm" style="margin-top:5px" onclick="agentBuyFlight(${f.departureId})">选这班 →</button></div></div>`).join(''):'';

  const connHtml=connecting.length?`<div style="margin:14px 0 4px;font-size:13px;font-weight:600;color:#7c3aed">🔁 中转联程（无直飞 / 更省钱可选）</div>`+
    connecting.map((c,idx)=>{
      const [a,b]=c.legs||[];
      const via=CITYNAME(c.viaAreaId)||('城市'+c.viaAreaId);
      return `<div class="item" style="padding:11px 0;border-bottom:1px dashed var(--line);background:#faf5ff;border-radius:10px;margin-bottom:8px;padding-left:10px;padding-right:10px">
        <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:6px">
          <b style="color:#6d28d9;font-size:13px">${esc(CITYNAME(a?.departureAreaId)||userDepName)} → ${esc(via)} → ${esc(city)}</b>
          <span style="font-size:12px;color:#7c3aed">中转 ${c.waitHours>0?Math.round(c.waitHours)+'h':'—'} · 全程约 ${c.waitHours>0?Math.round(c.waitHours)+'h+':'以航司为准'}</span>
        </div>
        <div style="font-size:12px;color:var(--muted);margin:6px 0">
          <div>① ${esc(a?.flightNo||'—')} · ${esc(CITYNAME(a?.departureAreaId)||'')} ${esc((a?.departureTime||'').slice(5,16))} → ${esc((a?.arrivalTime||'').slice(5,16))} · ${Number(a?.price)>0?'¥'+Number(a.price).toFixed(0):'价格详询'}</div>
          <div>② ${esc(b?.flightNo||'—')} · ${esc(via)} ${esc((b?.departureTime||'').slice(5,16))} → ${esc(city)} ${esc((b?.arrivalTime||'').slice(5,16))} · ${Number(b?.price)>0?'¥'+Number(b.price).toFixed(0):'价格详询'}</div>
        </div>
        <div style="display:flex;justify-content:space-between;align-items:center">
          <span class="price" style="color:#6d28d9">联程合计 ${Number(c.totalPrice)>0?'¥'+Number(c.totalPrice).toFixed(0):'价格详询'}</span>
          <button class="btn sm" style="background:#7c3aed;color:#fff" onclick="agentBuyConnecting(${idx})">预订此联程 →</button>
        </div>
      </div>`;
    }).join(''):'';

  const html=`<div class="card" id="agent-flight-card" style="border-color:#bae6fd;background:linear-gradient(180deg,#f0f9ff,#fff);margin-bottom:14px">
    <h2>✈️ AI 为你匹配的真实航班 <span class="api-tag" id="agent-route-tag">${esc(route)}</span></h2>
    <div class="agent-flight-bar" style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin:10px 0 4px">
      <span style="font-size:12px;color:#475569">出发城市</span>
      ${cityCombo('agent-depart-input',ctx.departId)}
      <span style="color:#94a3b8">→</span>
      <span style="font-size:12px;color:#475569">目的地</span>
      <b style="font-size:13px">${esc(ctx.destName||city)}</b>
      <button class="btn sm" id="btn-agent-flight-refresh" style="margin-left:auto" onclick="refreshAgentFlights()">重新匹配</button>
    </div>
    <div class="desc" id="agent-flight-tip">${esc(tip)}</div>
    <div id="agent-flight-list">${directHtml}${connHtml||(!direct.length?'<div class="desc" style="color:#b45309">暂无合适航线，试试切换出发城市。</div>':'')}</div>
  </div>`;
  const old=document.getElementById('agent-flight-card');
  if(old){old.outerHTML=html;}else{box.insertAdjacentHTML('afterbegin',html);}
  const combo=document.querySelector('#agent-flight-card .combo[data-city]');
  if(combo){
    combo.addEventListener('citychange',ev=>{
      window.__agentFlightCtx.departId=ev.detail.id;
      refreshAgentFlights();
    });
  }
}
/* 预订联程：两段航班合并成一个订单，一次支付合计票价 */
async function agentBuyConnecting(idx){
  if(!requireLogin('下单购买'))return;
  const combo=(window.__agentFlightMatch?.connecting||[])[idx];
  if(!validConnecting(combo)){toast('联程信息不完整或舱位价格缺失，请重新匹配');return;}
  toast('正在为联程两段匹配可售舱位…');
  const items=[];
  for(const leg of combo.legs){
    const date=(leg.departureTime||'').slice(0,10)||daysFromNow(6);
    let sug=null;
    try{
      sug=await api('/api/meta/order-suggest',{method:'POST',body:{
        type:'flight',refId:leg.departureId,date,
        inventoryId:leg.minPriceInventoryId||null
      }});
    }catch(e){}
    if(!sug||!sug.ok||!sug.data?.ok){
      toast('航班 '+leg.flightNo+' 当前无可售舱位，换一个联程试试');
      return;
    }
    items.push({...sug.data.item});
  }
  const names=items.map(x=>x.productName||'航班');
  const total=Number(combo.totalPrice)>0?Number(combo.totalPrice):combo.legs.reduce((sum,l)=>sum+Number(l.price||0),0);
  trade={step:1,orderId:null,items,paymentNo:null,amount:null,
    preset:{items,connecting:true,label:names.join(' + ')}};
  setCtx({product:{name:names.join(' + '),refId:items[0]?.productId,type:'flight_cabin',price:total},
    orderId:null,paymentNo:null,paid:false,refundId:null});
  setFlow('trade');switchPanel('trade');renderTrade();
  const resp=document.getElementById('t-resp');
  if(resp)resp.innerHTML=`<div class="note" style="color:#1a7f37">已从 AI 规划带入联程 ${names.length} 段：<b>${esc(names.join(' + '))}</b>。合计 ¥${total.toFixed(0)}，一次下单即可。</div>`;
  toast('已带入联程 '+names.length+' 段，合计 ¥'+total.toFixed(0));
}
/* 切换出发城市后重新匹配航班 */
async function refreshAgentFlights(){
  const ctx=window.__agentFlightCtx;if(!ctx)return;
  const btn=document.getElementById('btn-agent-flight-refresh');
  if(btn){btn.disabled=true;btn.textContent='匹配中…';}
  const tip=document.getElementById('agent-flight-tip');
  if(tip)tip.textContent='正在为你重新匹配 '+CITYNAME(ctx.departId)+' → '+ctx.destName+' 的真实航班…';
  const match=await agentMatchFlights(ctx.destName,ctx.destId,ctx.departId);
  window.__agentFlightMatch=match;
  insertAgentFlights(match,ctx.destName);
  const n=match.direct.length+match.connecting.length;
  toast(n?('已匹配 '+CITYNAME(ctx.departId)+' → '+ctx.destName+' 的 '+n+' 个航班方案'):('暂无飞往'+ctx.destName+'的航班，可换出发城市再试'));
}
async function agentBuyFlight(depId){
  if(!requireLogin('下单购买'))return;
  const f=(window.__agentFlights||[]).find(x=>x.departureId===depId);if(!f)return;
  // 关键修复：departureId 是"班次ID"，不是可下单的"舱位库存ID"。
  // 必须走 order-suggest 让后端把班次ID转换成正确的舱位商品ID + 出行人，
  // 否则直接拿 depId 当 productId 会买错舱位（价格对不上）甚至报错。
  let sug=null;
  try{
    sug=await api('/api/meta/order-suggest',{method:'POST',body:{
      type:'flight',refId:depId,date:f.departureDate||daysFromNow(6),
      inventoryId:f.minPriceInventoryId||null
    }});
  }catch(e){}
  if(!sug||!sug.ok||!sug.data?.ok){
    toast('这班航班当前无可售舱位，换一班试试');
    return;
  }
  const picked=sug.data.item||{};
  trade={step:1,orderId:null,items:[],paymentNo:null,amount:null,preset:sug.data};
  setCtx({product:{name:picked.productName||f.flightNo+' 航班',refId:picked.productId||depId,type:'flight_cabin',price:f.minSalePriceAmount},orderId:null,paymentNo:null,paid:false,refundId:null});
  setFlow('trade');switchPanel('trade');renderTrade();
  document.getElementById('t-resp').innerHTML=`<div class="note" style="color:#1a7f37">已从 AI 规划带入：<b>${esc(picked.productName||f.flightNo+' 航班')}</b>。已自动匹配可售舱位和出行人，点击下单即可。</div>`;
  toast('已从 AI 规划带入航班：'+f.flightNo);
}

/* ==================== 多人协作规划：各人填偏好，AI 生成折中方案 ==================== */
const DEFAULT_TRAVELERS=[
  {name:'我', preferences:'历史文化、美食'},
  {name:'家人', preferences:'自然风光、拍照、节奏轻松'}
];
function renderTravelers(){
  const box=document.getElementById('traveler-list'); if(!box)return;
  const list=window.__travelers||(window.__travelers=DEFAULT_TRAVELERS.map(x=>({...x})));
  box.innerHTML=list.map((t,i)=>`<div class="traveler-row">
    <span class="traveler-idx">${i+1}</span>
    <input class="tr-name" value="${esc(t.name||'')}" placeholder="称呼（如：爸爸）" oninput="window.__travelers[${i}].name=this.value">
    <input class="tr-pref" value="${esc(t.preferences||'')}" placeholder="想怎么玩（如：想爬山、不吃辣、带小孩）" oninput="window.__travelers[${i}].preferences=this.value">
    <button class="tr-del" title="移除" onclick="removeTraveler(${i})" ${list.length<=2?'disabled':''}>×</button>
  </div>`).join('');
}
function addTraveler(){
  const list=window.__travelers||(window.__travelers=DEFAULT_TRAVELERS.map(x=>({...x})));
  if(list.length>=6){toast('最多支持 6 位同行者');return;}
  list.push({name:'同行者'+(list.length+1),preferences:''});renderTravelers();
}
function removeTraveler(i){
  const list=window.__travelers||[];
  if(list.length<=2){toast('至少需要 2 位同行者');return;}
  list.splice(i,1);renderTravelers();
}
// 多人同行开关：在同一张卡片里切换单人 / 多人模式，避免两次规划割裂
function toggleMultiMode(){
  const on=!!(document.getElementById('ai-multi-toggle')||{}).checked;
  const wrap=document.getElementById('multi-travelers');
  const btn=document.getElementById('btn-ai-plan');
  if(wrap)wrap.style.display=on?'':'none';
  if(btn)btn.textContent=on?'✦ 生成多人折中行程':'生成我的行程';
  if(on)renderTravelers();
}
// 读取多人开关与同行者（一句话规划和表单规划共用）
function collectMulti(){
  const on=!!(document.getElementById('ai-multi-toggle')||{}).checked;
  const travelers=on?(window.__travelers||[]).filter(t=>(t.preferences||'').trim()):[];
  return {on,travelers,valid:!on||travelers.length>=2};
}

let aiPlanBusy=false, aiPlanTimer=null;
async function aiGeneratePlan(){
  if(aiPlanBusy) return;                       // 防重复点击
  aiPlanBusy=true;
  const btn=document.getElementById('btn-ai-plan'); if(btn)btn.disabled=true;
  const [aid,city]=document.getElementById('ai-city').value.split('|');
  const areaId = aid==='kb' ? (KB_AREA[city]||2) : +aid;   // 攻略城市按真实 areaId 取本地商品
  const isKb = aid==='kb';
  const days=+document.getElementById('ai-days').value;
  const budget=+document.getElementById('ai-budget').value;
  const pref=document.getElementById('ai-pref').value;
  pushSearchHistory('plan',`去${city}玩${days}天，预算${budget}，喜欢${pref}`);
  const box=document.getElementById('ai-result');
  const t0=Date.now();
  // 按上方共用开关分流：单人走 /plan，多人走 /group-plan，结果都进同一个渲染函数
  const multi=collectMulti();
  if(!multi.valid){
    aiPlanBusy=false;if(btn)btn.disabled=false;
    toast('多人模式请至少填写 2 位同行者的偏好');return;
  }
  const loadingTip=multi.on
    ?`AI 正在分析 ${multi.travelers.length} 位同行者的偏好并寻找折中方案…`
    :`AI 正在结合${isKb?'平台商品 + 旅游攻略知识':'平台真实商品'}规划行程…`;
  box.innerHTML=`<div class="card"><div class="loading"><span class="spin"></span>${loadingTip} 已等待 <b id="ai-elapsed" style="color:var(--primary)">0</b> 秒</div><div class="note" style="margin-top:8px">首次生成约需 8-15 秒，请耐心等待，生成期间按钮已锁定，无需重复点击。</div></div>`;
  aiPlanTimer=setInterval(()=>{const el=document.getElementById('ai-elapsed');if(el)el.textContent=Math.round((Date.now()-t0)/1000);},1000);
  try{
    const payload=multi.on
      ?{areaId,city,days,budget,travelers:multi.travelers}
      :{areaId,city,days,budget,preferences:pref,raw_input:pref};
    const r=await api(multi.on?'/api/ai/group-plan':'/api/ai/plan',{method:'POST',body:payload});
    if(!r.ok){box.innerHTML=`<div class="card"><div class="empty">生成失败：${esc(JSON.stringify(r.data))}</div></div>`;return}
    if(multi.on)r.data.is_group_plan=true;   // 标记：让 renderAIPlan 额外渲染折中说明卡片
    window.__planChat=[];   // 新行程：清空微调对话历史
    applyPlanContext(r.data);
    renderAIPlan(r.data);
    box.scrollIntoView({behavior:'smooth',block:'start'});
    toast(multi.on?'✦ 已为 '+multi.travelers.length+' 位同行者生成折中行程':'✦ 行程已生成');
  }catch(e){
    box.innerHTML=`<div class="card"><div class="empty">请求出错：${esc(e.message||String(e))}</div></div>`;
  }finally{
    aiPlanBusy=false; if(btn)btn.disabled=false;
    if(aiPlanTimer){clearInterval(aiPlanTimer);aiPlanTimer=null;}
  }
}
/* 选一个适合讲解的景点名：优先当天的主题标题，过滤掉酒店/房型这类非景点 */
function pickGuideSpot(day,city){
  const bad=/酒店|大床房|双床房|房型|客栈|民宿|迎宾馆|宾馆|度假村|套房|标间/;
  // 优先用行程里的真实景点商品（type=scenic），不要用"江城印象"这类诗意标题当景点名
  const scenic=(day&&day.recommendations||[])
    .filter(x=>x&&/scenic|景点|attraction/i.test(String(x.type||'')))
    .map(x=>x.name).find(n=>n&&!bad.test(n));
  if(scenic) return String(scenic).split(/[（(-]/)[0].trim();
  // 再从当天安排里抓具体景点名（博物馆/公园/楼/湖/街等）
  const slot=[day&&day.morning,day&&day.afternoon,day&&day.evening].filter(Boolean).join(' ');
  const m=slot.match(/[\u4e00-\u9fa5A-Za-z0-9]{2,14}(?:博物馆|美术馆|艺术馆|纪念馆|公园|景区|古镇|黄鹤楼|长江大桥|步行街|老街|广场|水族馆|海底世界|乐园|寺庙|古塔|沙滩|海湾|湖|山)/);
  if(m){const s=m[0].replace(/^(前往|参观|游览|去|到|上午|下午|晚上|抵达)+/,'');if(s&&!bad.test(s))return s;}
  const t=String(day&&day.title||'').replace(/^第?\s*\d+\s*天[\s:：·—\-]*/,'').trim();
  if(t&&!bad.test(t)) return t;
  return slot.slice(0,14)||city||'景点';
}
/* 行程卡片配图点击看大图 */
function showDayPhoto(src){
  let box=document.getElementById('day-photo-lightbox');
  if(!box){
    box=document.createElement('div');box.id='day-photo-lightbox';box.className='img-lightbox';
    box.innerHTML='<img alt="行程景点大图">';
    box.onclick=()=>box.classList.remove('show');
    document.body.appendChild(box);
  }
  box.querySelector('img').src=src;
  box.classList.add('show');
}
function renderAIPlan(d){
  const box=document.getElementById('ai-result');
  saveRecentTrip(d);   // 落一份到「我的旅行」，移动端首页与行程页读取
  const powered=d.ai_powered?'<span class="ai-badge">✦ 真实 AI 生成</span>':'<span class="ai-badge" style="background:#d97706">本地推荐</span>';
  const notice=d.notice?`<div class="note" style="color:#b45309;margin-bottom:12px">${esc(d.notice)}</div>`:'';
  // 实时天气提示条（工具调用注入 prompt 的可视化凭证）
  let weatherHtml='';
  const wx=d.weather;
  if(wx&&wx.days&&wx.days.length){
    const chips=wx.days.map(x=>`<span class="wx-chip" style="display:inline-flex;flex-direction:column;align-items:center;gap:2px;padding:6px 10px;margin:3px 5px 0 0;border:1px solid ${x.bad?'#fcd34d':'#bae6fd'};border-radius:9px;background:${x.bad?'#fffbeb':'#f0f9ff'};font-size:12px;min-width:64px">
      <b style="color:${x.bad?'#b45309':'#0369a1'}">${esc(String(x.date||'').slice(5))}</b>
      <span>${x.bad?'🌧':'☀️'} ${esc(x.desc||'')}</span>
      <span style="color:var(--muted)">${x.tempMin!=null&&x.tempMax!=null?x.tempMin+'~'+x.tempMax+'℃':''}</span>
    </span>`).join('');
    const badNote=(wx.badDays&&wx.badDays.length)
      ?`<div style="margin-top:8px;color:#b45309;font-size:13px">🌧 检测到 <b>${wx.badDays.length}</b> 天有降雨/恶劣天气，已让 AI 把当天的户外景点替换为室内备选（博物馆、展馆、商圈等）。</div>`
      :`<div style="margin-top:8px;color:#0e7490;font-size:13px">☀️ 行程期间天气良好，已按晴天优先安排户外观景项目。</div>`;
    weatherHtml=`<div style="border:1px solid #bae6fd;background:linear-gradient(180deg,#f0f9ff,#fff);border-radius:12px;padding:12px 14px;margin-bottom:14px">
      <div style="font-weight:700;color:#0369a1;font-size:14px">🌤️ 已接入实时天气 · 智能调整行程 <span class="api-tag" style="background:#e0f2fe;color:#0369a1">实时数据注入</span></div>
      <div style="margin-top:6px">${chips}</div>${badNote}
      <div style="margin-top:6px;font-size:11px;color:var(--muted)">数据来源：${esc(wx.source||'实时天气 API')} · 生成时通过工具调用拉取并注入 AI</div>
    </div>`;
  }
  // 隐式需求识别卡片：AI 从原话里推断没说出口的约束，用户可一键采纳/忽略（关键节点主动确认）
  let needsHtml='';
  const needs=d.inferred_needs||[];
  if(needs.length){
    const needCards=needs.map((n,i)=>{
      const col=['#7c3aed','#0369a1','#b45309','#047857'][i%4];
      return `<div class="need-card" data-need="${i}" style="border-left:3px solid ${col};padding:10px 12px;margin:8px 0;background:#fff;border-radius:8px;border-top:1px solid #eef0ff;border-right:1px solid #eef0ff;border-bottom:1px solid #eef0ff">
        <div style="display:flex;align-items:center;gap:8px;flex-wrap:wrap">
          <b style="color:${col};font-size:14px">✦ ${esc(n.need||'隐性需求')}</b>
          <span class="api-tag" style="background:#ede9fe;color:#6d28d9">隐式识别</span>
        </div>
        <div style="margin-top:6px;font-size:12.5px;line-height:1.7;color:#475569">
          <div>🔎 从你的描述「<b>${esc(n.from||'—')}</b>」推断</div>
          <div>💭 ${esc(n.reason||'—')}</div>
          <div>✅ 行程调整：${esc(n.adjusted||'—')}</div>
        </div>
        <div style="margin-top:8px;display:flex;gap:8px">
          <button class="btn sm need-accept" data-i="${i}" style="background:#7c3aed;color:#fff;padding:3px 12px;font-size:12px">✓ 采纳</button>
          <button class="btn sm ghost need-ignore" data-i="${i}" style="padding:3px 12px;font-size:12px">✗ 不用</button>
        </div>
      </div>`;
    }).join('');
    needsHtml=`<div class="card" style="border-color:#ddd6fe;background:linear-gradient(180deg,#faf8ff,#fff)" id="needs-card">
      <h2>🔍 AI 识别到的隐性需求 <span class="api-tag" style="background:#ede9fe;color:#6d28d9">可解释 · 从你的话里推断</span></h2>
      <p class="desc" style="margin:6px 0 10px">你没明说，AI 从描述里读出了这些约束，并已写进行程。如果判断有误，点「不用」即可忽略——不替你做主。</p>
      ${needCards}
      <div id="needs-feedback" style="font-size:12px;color:#6d28d9;margin-top:6px"></div>
    </div>`;
  }
  // 多人协作折中说明卡片（仅 group-plan 返回时渲染）
  let groupHtml='';
  if(d.is_group_plan){
    const comps=(d.compromises||[]).map((c,i)=>{
      const colors=['#be185d','#7c3aed','#0369a1','#b45309','#047857','#4338ca'];
      const col=colors[i%colors.length];
      return `<div class="comp-card" style="border-left:3px solid ${col}">
        <div class="comp-name" style="color:${col}">${esc(c.name||('同行者'+(i+1)))}</div>
        <div class="comp-line"><b style="color:#047857">✓ 保留</b><span>${esc(c.kept||'—')}</span></div>
        <div class="comp-line"><b style="color:#b45309">↔ 让步</b><span>${esc(c.gaveUp||'—')}</span></div>
        <div class="comp-line"><b style="color:#0369a1">✦ 换来</b><span>${esc(c.gained||'—')}</span></div>
      </div>`;
    }).join('');
    groupHtml=`<div class="card" style="border-color:#f9a8d4;background:linear-gradient(180deg,#fffafc,#fff)">
      <h2>🤝 多人折中方案 <span class="api-tag" style="background:#fce7f3;color:#be185d">AI 协商结果</span></h2>
      ${d.consensus?`<div class="consensus-box"><b>共同点</b><span>${esc(d.consensus)}</span></div>`:''}
      <div class="comp-grid">${comps||'<div class="empty">暂无折中说明</div>'}</div>
      ${d.balance_note?`<div class="note" style="margin-top:10px">⚖️ ${esc(d.balance_note)}</div>`:''}
    </div>`;
  }
  // 住宿是「整段区间总价」，直接甩一个 ¥2316 会被当成一晚房费。
  // 有 pricePerNight/nightCount 就摊开写，让人一眼看到单价和晚数。
  const recPrice=x=>{
    const total=Number(x&&x.price), per=Number(x&&x.pricePerNight), nights=Number(x&&x.nightCount);
    if(!(total>0))return '价格详询';
    if(String(x&&x.type||'')==='hotel'&&per>0&&nights>1)
      return `¥${per.toFixed(0)}/晚 × ${nights}晚 = ¥${total.toFixed(0)}`;
    return `¥${total.toFixed(0)}`;
  };
  const recHtml=recs=>(recs||[]).filter(x=>x&&x.refId!=null).map(x=>
    `<span class="ai-rec" onclick="aiBuy(${x.refId},'${esc(x.type||'')}','${esc(x.name||'')}')">${esc(x.name||'商品')} ${recPrice(x)} →</span>${favButton(x.type||'',x.refId,x.name||'商品',x.price,(d.city||'')+' · AI 推荐')}`
  ).join('');
  let html=`<div class="card" style="border-color:#fcd34d">${notice}${weatherHtml}${needsHtml}${groupHtml}
    <h2>🗺️ ${esc(d.city||'')} ${esc(d.days||'')} 日行程 ${powered}</h2>
    <p style="color:var(--muted);margin:8px 0 4px">${esc(d.summary||'')}</p>
    <div style="margin-top:10px;font-size:13px">
      <span class="tag">💰 预估花费 ¥${Number(d.estimated_cost||0).toFixed(0)}</span>
      <span class="tag">🎯 预算 ¥${Number(d.budget||0).toFixed(0)}</span>
      ${d.tips?`<div style="margin-top:10px;color:#b45309">💡 ${esc(d.tips)}</div>`:''}
    </div>
    <div class="actions" style="margin-top:12px">
      <button class="btn sm poster-btn" onclick="makePoster()">📷 生成行程海报</button>
      <button class="btn sm ghost" onclick="syncPlanEverywhere()">↔ 同步城市到知识库 / 地图</button>
    </div></div>`;
  // 对话式微调：在现有行程基础上用大白话继续改
  const changes=d.changes?`<div class="note" style="color:#6d28d9;margin-bottom:10px">✦ 本次调整：${esc(d.changes)}</div>`:'';
  const changedSet=new Set(d.changed_days||[]);
  const chatLog=(window.__planChat||[]).map(m=>`<div class="refine-msg ${m.role}">${esc(m.text)}</div>`).join('');
  html+=`<div class="refine-box">
    <h3>💬 对话式微调 <span class="api-tag" style="background:#ede9fe;color:#6d28d9">AI 多轮</span></h3>
    <div class="rhint">对行程不满意？直接用大白话告诉 AI，比如「第二天太赶了换成轻松点」「我不吃海鲜，去掉海鲜餐厅」。AI 会在原行程基础上修改，并高亮改动的那天。</div>
    ${changes}
    <div class="refine-log" id="refine-log">${chatLog||'<div style="font-size:12px;color:var(--muted)">还没有调整对话，试试下面的快捷要求或直接输入</div>'}</div>
    <div class="refine-quick">
      <span onclick="quickRefine('第二天安排轻松一点')">第二天轻松点</span>
      <span onclick="quickRefine('去掉海鲜类的餐厅')">不吃海鲜</span>
      <span onclick="quickRefine('多安排一些拍照打卡的地方')">多些拍照点</span>
      <span onclick="quickRefine('整体预算再降低一些')">降低预算</span>
    </div>
    <div class="refine-input">
      <input id="refine-text" placeholder="输入修改要求，回车发送…" onkeydown="if(event.key==='Enter')aiRefine()">
      <button class="btn sm" id="btn-refine" style="background:#6d28d9;color:#fff" onclick="aiRefine()">调整行程</button>
    </div>
  </div>`;
  (d.days_plan||[]).forEach(day=>{
    const guideSpot=pickGuideSpot(day,d.city);
    const scenicRec=(day.recommendations||[]).find(x=>x&&x.type==='scenic');
    const photo=pickDayPhoto(day, d.city||'')||spotPhoto((scenicRec&&scenicRec.name)||guideSpot, d.city||'', 'scenic');
    const hero=photo?`<img class="ai-day-photo" src="${photo}" alt="${esc(day.title||'')}" loading="lazy" onclick="showDayPhoto(this.src)">`:'';
    const isChanged=changedSet.has(day.day)||changedSet.has(Number(day.day));
    const guideDayCtx=[day.morning,day.afternoon,day.evening].filter(Boolean).join(' / ');
    html+=`<div class="ai-day${isChanged?' day-changed':''}"><h3>📅 ${esc(day.title||('第'+day.day+'天'))}${isChanged?'<span class="change-flag">已调整</span>':''}<button class="guide-mini" style="margin-left:auto" onclick="openGuide('${esc(guideSpot)}','${esc(d.city||'')}','${encodeURIComponent(guideDayCtx)}')">🎧 讲讲这天</button></h3>
      <div class="ai-day-main">${hero}<div class="ai-day-body">
      <div class="slot"><b>上午</b>${esc(day.morning||'自由活动')}</div>
      <div class="slot"><b>下午</b>${esc(day.afternoon||'')}</div>
      <div class="slot"><b>晚上</b>${esc(day.evening||'')}</div>
      <div>${recHtml(day.recommendations)}</div></div></div></div>`;
  });
  if((d.hotels||[]).length){
    html+=`<div class="card"><h2>🏨 推荐住宿</h2><div>${recHtml(d.hotels)}</div></div>`;
  }
  const refs=d.references||[];
  if(refs.length){
    html+=`<div class="card" style="border-color:#bbf7d0"><h2>📚 引用的攻略出处</h2><div class="tags">${refs.map(x=>`<span class="tag">${esc(x)}</span>`).join('')}</div><div class="note" style="margin-top:8px">本次行程参考了以上知识库攻略内容，来源可追溯。</div><button class="btn sm ghost" style="margin-top:8px" onclick="showKbForCity('${esc(d.city||'')}')">查看这些攻略 →</button></div>`;
  }
  // 一键把「完整行程对象」推送给地图，按天着色 + 时间轴可视化
  const spots=[];
  (d.days_plan||[]).forEach(day=>(day.recommendations||[]).forEach(x=>{if(x&&x.name&&!spots.includes(x.name))spots.push(x.name.split('-')[0]);}));
  const dayCount=(d.days_plan||[]).length;
  window.__lastPlan=d;   // 存完整对象，避免把大 JSON 塞进 onclick
  html+=`<div class="card" style="border-color:#c7d2fe;background:linear-gradient(180deg,#fafbff,#fff)">
    <h2>✦ 把这份行程画到地图上 <span class="api-tag" style="background:#eef0ff;color:#4f46e5">AI × 地图联动</span></h2>
    <p class="desc" style="margin:6px 0 10px">按 <b>${dayCount}</b> 天分色打点连线，生成每日时间轴、景点详情气泡与逐天聚焦视图；行程的时段安排、推荐商品、预算花费和攻略出处会一并同步到地图页。</p>
    <div class="tags" style="margin-bottom:10px">${(d.days_plan||[]).map((day,i)=>`<span class="tag" style="border-left:3px solid ${['#e11d48','#2563eb','#059669','#d97706','#7c3aed'][i%5]}">第${i+1}天 ${(day.recommendations||[]).length} 个点</span>`).join('')}</div>
    <div class="actions" style="margin-top:0">
      <button class="btn" style="background:#4f46e5" onclick="openPlanOnMap()">✦ 在地图上查看完整行程</button>
      ${spots.length?`<button class="btn sm ghost" onclick="sendPlanToMap(${JSON.stringify(spots.slice(0,8)).replace(/\"/g,'&quot;')},'${esc(d.city||'')}')">仅看简化线路</button>`:''}
    </div></div>`;
  html+='<div class="note">点击带价格的商品标签即可跳到下单流程，系统会自动带入商品参数。</div>';
  box.innerHTML=html;
  // 隐式需求：关键节点主动确认（采纳/忽略），轻量交互不替用户做主
  box.querySelectorAll('.need-accept,.need-ignore').forEach(btn=>{
    btn.onclick=()=>{
      const card=btn.closest('.need-card');
      const i=+btn.dataset.i, need=(d.inferred_needs||[])[i]||{};
      const accept=btn.classList.contains('need-accept');
      if(card){card.style.opacity=accept?'1':'.5';card.style.borderLeftColor=accept?'#047857':'#9ca3af';
        card.querySelectorAll('button').forEach(b=>b.disabled=true);}
      const fb=document.getElementById('needs-feedback');
      const done=box.querySelectorAll('.need-card button[disabled]').length;
      const total=box.querySelectorAll('.need-card').length;
      if(fb)fb.textContent=(accept?'✓ 已采纳「'+(need.need||'该需求')+'」，行程已按此调整':'✗ 已忽略「'+(need.need||'该需求')+'」')+'（'+done+'/'+total+' 项已确认）';
      toast(accept?'✓ 已采纳，行程保持该调整':'✗ 已忽略该项调整');
    };
  });
}
/* AI 推荐商品 → 跳到下单：refId 已是房型/票种/服务ID，直接构造 suggest 结果 */
async function aiBuy(refId,type,name){
  if(!requireLogin('下单购买'))return;
  const typeMap={hotel:'hotel_room',scenic:'scenic_ticket',transfer:'transfer_service'};
  const ptype=typeMap[type]||type||'hotel_room';
  const item={productTypeCode:ptype,productId:+refId,productName:name,quantity:1};
  if(ptype==='hotel_room'){item.checkInDate=daysFromNow(6);item.checkOutDate=daysFromNow(8);}
  else {item.travelTime=daysFromNow(6)+' 09:00:00';}
  if(['flight_cabin','train_seat','bus_seat'].includes(ptype)){
    const r=await api('/api/v1/me/travelers',{params:{pageNo:1,pageSize:1},headers:{'X-User-Id':currentUid()}});
    const tid=r.data?.list?.[0]?.travelerId; if(tid)item.travelerIds=[tid];
  }
  setCtx({product:{name,refId:+refId,type:ptype,price:null},orderId:null,paymentNo:null,paid:false,refundId:null});
  trade={step:1,orderId:null,items:[],paymentNo:null,amount:null,
    preset:{ok:true,orderTypeCode:ptype,item,needsTraveler:false}};
  setFlow('trade'); switchPanel('trade'); renderTrade();
  document.getElementById('t-resp').innerHTML=`<div class="note" style="color:#1a7f37">已从 AI 行程带入：<b>${esc(name)}</b>。下单后订单与积分会自动同步到全站状态条。</div>`;
  toast('已从 AI 行程带入商品：'+name);
}
let aiChatBusy=false;
async function aiChat(){
  if(aiChatBusy)return;
  aiChatBusy=true;
  const btn=document.getElementById('btn-ai-chat'); if(btn)btn.disabled=true;
  const q=document.getElementById('ai-question').value.trim();
  const box=document.getElementById('ai-chat-answer');
  if(!q){box.innerHTML='<div class="empty">请输入问题</div>';aiChatBusy=false;if(btn)btn.disabled=false;return}
  pushSearchHistory('chat',q);
  const [aid,city]=document.getElementById('ai-city').value.split('|');
  const areaId=aid==='kb'?(KB_AREA[city]||2):+aid;
  const t0=Date.now();
  box.innerHTML='<div class="loading"><span class="spin"></span>AI 思考中… <b id="chat-elapsed">0</b> 秒</div>';
  const timer=setInterval(()=>{const el=document.getElementById('chat-elapsed');if(el)el.textContent=Math.round((Date.now()-t0)/1000);},1000);
  try{
    const r=await api('/api/ai/chat',{method:'POST',body:{message:q,areaId, city:city||''}});
    let srcHtml='';
    const srcs=r.data.kb_sources||[];
    if(srcs.length)srcHtml=`<div class="tags" style="margin-top:8px">${srcs.map(s=>`<span class="tag">📚 ${esc(s.source)}</span>`).join('')}</div>
      <div class="actions" style="margin-top:8px"><button class="btn sm ghost" onclick="showKbForCity('${esc(city||'')}')">在知识库查看来源 →</button></div>`;
    const scopedHtml=r.data.accountScoped?'<span class="api-tag" style="background:#dcfce7;color:#166534">已登录 · 仅读取本人订单</span>':'';
    box.innerHTML=`<div class="card" style="margin:0;border-color:#fcd34d"><div style="display:flex;gap:8px;align-items:flex-start;flex-wrap:wrap"><b>✦ AI：</b>${scopedHtml}<div>${esc(r.data.answer||JSON.stringify(r.data))}</div></div>${srcHtml}</div>`;
  }catch(e){
    box.innerHTML=`<div class="empty">请求出错：${esc(e.message||String(e))}</div>`;
  }finally{
    aiChatBusy=false; if(btn)btn.disabled=false; clearInterval(timer);
  }
}

/* ==================== AI 对话式微调行程 ==================== */
let aiRefineBusy=false;
async function aiRefine(){
  if(aiRefineBusy)return;
  const inp=document.getElementById('refine-text');
  const msg=(inp?.value||'').trim();
  const plan=window.__lastPlan;
  if(!msg){toast('请输入修改要求');return;}
  if(!plan||!plan.days_plan){toast('请先生成一份行程');return;}
  aiRefineBusy=true;
  const btn=document.getElementById('btn-refine');if(btn)btn.disabled=true;
  if(inp)inp.value='';
  const chat=(window.__planChat||(window.__planChat=[]));
  chat.push({role:'user',text:msg});
  const log=document.getElementById('refine-log');
  if(log)log.innerHTML=chat.map(m=>`<div class="refine-msg ${m.role}">${esc(m.text)}</div>`).join('')+'<div class="refine-msg ai">正在调整…</div>';
  try{
    const r=await api('/api/ai/refine',{method:'POST',body:{
      plan, message:msg, city:plan.city||'',
      history:chat.slice(0,-1).map(m=>({role:m.role==='user'?'user':'assistant',content:m.text}))
    }});
    if(!r.ok){chat.push({role:'ai',text:'调整失败：'+JSON.stringify(r.data)});renderAIPlan(plan);return;}
    const d=r.data;
    // 微调接口不返回天气，沿用原行程的实时天气数据，保证天气条不消失
    if(plan.weather) d.weather=plan.weather;
    // 把 AI 的说明追加进对话（行程卡片本身会随 renderAIPlan 重建）
    chat.push({role:'ai',text:d.changes||'已按要求调整好行程'});
    applyPlanContext(d);
    renderAIPlan(d);
    // 若当前正显示地图，同步刷新为调整后的行程
    if(pendingPlan&&document.getElementById('panel-map')?.classList.contains('active')){
      pendingPlan=Object.assign({},d,{_uid:Date.now()+'_'+Math.random().toString(36).slice(2,7)});
      pushPlanToFrame();
    }
    toast('行程已调整'+(d.changes?'：'+d.changes:''));
  }catch(e){
    chat.push({role:'ai',text:'请求出错：'+(e.message||String(e))});renderAIPlan(plan);
  }finally{
    aiRefineBusy=false;if(btn)btn.disabled=false;
  }
}
function quickRefine(text){
  const inp=document.getElementById('refine-text');
  if(inp){inp.value=text;aiRefine();}
}

/* ==================== AI 随行导游（景点讲解） ==================== */
let guideBusy=false;
let guideCtx={spot:'',city:'',history:[],context:''};
function openGuide(spot,city,ctx){
  if(!spot)return;
  guideCtx={spot,city:city||'',history:[],context:ctx?decodeURIComponent(ctx):''};
  const mask=document.getElementById('guide-mask');
  const drawer=document.getElementById('guide-drawer');
  const body=document.getElementById('guide-body');
  if(!mask||!drawer||!body)return;
  mask.classList.add('show');drawer.classList.add('show');
  const spotTag=`<div class="guide-spot">📍 ${esc(spot)}${city?' · '+esc(city):''}</div>`;
  body.innerHTML=spotTag+'<div class="loading" style="margin:18px 0"><span class="spin"></span>小云正在熟悉这个景点…</div>';
  guideCall('');
}
function closeGuide(){
  document.getElementById('guide-mask')?.classList.remove('show');
  document.getElementById('guide-drawer')?.classList.remove('show');
}
function renderGuideBody(){
  const body=document.getElementById('guide-body');if(!body)return;
  let html=`<div class="guide-spot">📍 ${esc(guideCtx.spot)}${guideCtx.city?' · '+esc(guideCtx.city):''}</div>`;
  const h=guideCtx.history||[];
  if(h.length){
    // history 存的是 [user,assistant] 成对；首条 user 是触发讲解的占位
    for(let i=0;i<h.length;i+=2){
      if(h[i]?.content)html+=`<div class="guide-msg u">${esc(h[i].content)}</div>`;
      if(h[i+1]?.content)html+=`<div class="guide-msg g">✦ ${esc(h[i+1].content)}</div>`;
    }
    const srcs=guideCtx.sources||[];
    if(srcs.length)html+=`<div class="guide-src">📚 讲解参考：${srcs.map(s=>esc(s.source)).filter((v,i,a)=>a.indexOf(v)===i).join('、')}</div>`;
  }
  body.innerHTML=html;body.scrollTop=body.scrollHeight;
}
async function guideCall(question){
  if(guideBusy)return;
  guideBusy=true;
  const body=document.getElementById('guide-body');
  try{
    const r=await api('/api/ai/guide',{method:'POST',body:{
      spot:guideCtx.spot,city:guideCtx.city,question:question||'',
      history:guideCtx.history,context:guideCtx.context||''
    }});
    const ans=r.data?.ok?r.data.answer:('讲解暂时不可用：'+(r.data?.answer||'未知错误'));
    guideCtx.sources=r.data?.kb_sources||[];
    // 成对记录，供重绘：user 问 + assistant 答
    guideCtx.history.push({role:'user',content:question||''});
    guideCtx.history.push({role:'assistant',content:ans});
    renderGuideBody();
  }catch(e){
    if(body)body.innerHTML=`<div class="guide-spot">📍 ${esc(guideCtx.spot)}</div><div class="guide-msg g">讲解服务出错：${esc(e.message||String(e))}</div>`;
  }finally{guideBusy=false;}
}
async function guideAsk(){
  if(guideBusy)return;
  const inp=document.getElementById('guide-input');
  const q=(inp?.value||'').trim();
  if(!q){toast('请输入想问的问题');return;}
  if(inp)inp.value='';
  const body=document.getElementById('guide-body');
  if(body)body.insertAdjacentHTML('beforeend',`<div class="guide-msg u">${esc(q)}</div>`);
  await guideCall(q);
}
document.addEventListener('keydown',e=>{if(e.key==='Escape')closeGuide();});

/* 统一面板切换 + 顶部流程条状态 */
let flowStage='trade';
function setFlow(stage){
  flowStage=stage;
  const activePanel={trade:'trade',pay:'trade',refund:'refund'}[stage]||stage;
  const order=['trade','pay','refund'];
  const cur=order.indexOf(stage);
  document.querySelectorAll('.flow-step').forEach(el=>{
    const s=el.dataset.fs, i=order.indexOf(s);
    el.classList.toggle('active',s===stage);
    el.classList.toggle('done',i<cur);
  });
  return activePanel;
}
function switchPanel(p){
  // 登录门禁：交易 / 导游 / 领券 / 退款 必须先登录，弹登录框并记录目标，登录后自动跳转
  if(LOGIN_PANELS.includes(p)&&!isLoggedIn()){
    pendingPanel=p;
    openAuth();
    authShowErr('🔒 '+(p==='trade'?'交易收银台':p==='guides'?'真人导游':p==='coupons'?'领券中心':'售后退款')+'需要登录后使用，请先登录或注册');
    return;
  }
  document.querySelectorAll('header nav button').forEach(x=>x.classList.toggle('active',x.dataset.panel===p));
  document.querySelectorAll('.panel').forEach(x=>x.classList.remove('active'));
  const el=document.getElementById('panel-'+p); if(el)el.classList.add('active');
  syncTabbar(p);
  if(p==='home')renderHomeTrips();
  if(p==='trips')renderTrips();
  if(p==='me')renderMe();
  if(p==='trade')renderTrade();
  if(p==='overview')loadStats();
  if(p==='console')renderConsole();
  if(p==='coupons'){loadCouponTemplates();loadMyCoupons();loadPromotions();}
  if(p==='fav'){loadFavorites();loadSearchHistory();}
  if(p==='refund'){loadRefundableItems();loadRefundList();}
  if(p==='guides'){loadGuides();loadMyBookings();}
  if(p==='kb')loadKbStats();
  if(p==='map'){
    renderMapCitySpots();
    // 面板刚变为可见，通知 iframe 重算尺寸并重绘（隐藏时容器宽高为 0 会导致建图失败）
    const f=document.getElementById('map-frame');
    if(f&&f.contentWindow)setTimeout(()=>{try{f.contentWindow.postMessage({type:'map-show'},'*');}catch(e){}},120);
  }
  window.scrollTo({top:0,behavior:'smooth'});
}
/* 底部 tabBar 高亮：地图/知识库/领券/收藏/退款/概览等次级页面统一归到「我的」 */
const TAB_OF={home:'home',trips:'trips',ai:'ai'};
function syncTabbar(p){
  const tab=TAB_OF[p]||'me';
  document.querySelectorAll('#tabbar button').forEach(b=>b.classList.toggle('active',b.dataset.tab===tab));
}
/* 「我的」页：账号状态 + 全部功能入口 */
function renderMe(){
  const box=document.getElementById('me-profile');
  if(!box)return;
  if(isLoggedIn()){
    const name=AUTH.nickname||('用户'+AUTH.userId);
    box.innerHTML='<div class="me-avatar">'+esc(name.slice(0,1).toUpperCase())+'</div>'+
      '<div style="min-width:0"><div class="me-name">'+esc(name)+'</div>'+
      '<div class="me-sub">已登录 · 下方入口可查看订单、导游预约与退款</div></div>'+
      '<button class="btn sm ghost" style="margin-left:auto;flex:none" onclick="doLogout()">退出</button>';
  }else{
    box.innerHTML='<div class="me-avatar" style="background:#cbd5e1">?</div>'+
      '<div style="min-width:0"><div class="me-name">未登录</div>'+
      '<div class="me-sub">登录后可下单、预约导游、查看订单与退款</div></div>'+
      '<button class="btn sm" style="margin-left:auto;flex:none" onclick="openAuth()">登录</button>';
  }
}
/* ==================== 移动端：我的旅行 ====================
   行程生成成功后落一份到本地，首页「我的旅行」和「行程」页都读它。
   只保留最近 3 份（含精简 raw，用于回看时重新渲染）。 */
const TRIP_KEY='yunyou_trips_v1';
function saveRecentTrip(d){
  if(!d||!Array.isArray(d.days_plan)||!d.days_plan.length)return;
  try{
    const names=new Set();
    d.days_plan.forEach(day=>(day.recommendations||[]).forEach(x=>{if(x&&x.name)names.add(String(x.name).split('-')[0]);}));
    const trip={
      city:d.city||d.dest_city||'未命名',
      days:d.days_plan.length,
      spots:names.size,
      budget:d.budget||d.total_budget||0,
      ts:Date.now(),
      raw:{city:d.city,days_plan:d.days_plan,weather:d.weather,budget:d.budget,ai_powered:d.ai_powered,summary:d.summary}
    };
    let list=_readLocal(TRIP_KEY).filter(t=>!(t.city===trip.city&&t.days===trip.days));
    list.unshift(trip);
    localStorage.setItem(TRIP_KEY,JSON.stringify(list.slice(0,3)));
    renderHomeTrips();
  }catch(e){console.warn('行程本地留存失败',e);}
}
function tripTitle(t){return esc(t.city)+(t.days>1?t.days+'日游':'一日游');}
function tripMeta(t){
  const d=new Date(t.ts);
  return t.days+' 天 · '+t.spots+' 个景点'+(t.budget?' · 预算 ¥'+t.budget:'')+' · '+(d.getMonth()+1)+'月'+d.getDate()+'日';
}
function tripCardHtml(t,idx){
  return '<div class="mh-trip"'+(idx?' style="margin-bottom:10px"':'')+'>'+
    '<div class="mh-trip-hd"><div style="min-width:0">'+
      '<div class="mh-trip-t">'+tripTitle(t)+'</div>'+
      '<div class="mh-trip-m">'+tripMeta(t)+'</div>'+
    '</div><span class="mh-trip-tag">已生成</span></div>'+
    '<div class="mh-trip-acts">'+
      '<button class="p" onclick="openRecentTrip('+idx+')">查看完整行程</button>'+
      '<button class="s" onclick="switchPanel(\'map\')">地图</button>'+
    '</div></div>';
}
function renderHomeTrips(){
  const box=document.getElementById('mh-trips');
  if(!box)return;
  const list=_readLocal(TRIP_KEY);
  box.innerHTML=list.length
    ? tripCardHtml(list[0],0)
    : '<div class="mh-empty">还没有行程<br>在上面输入目的地，30 秒生成第一份</div>';
}
function renderTrips(){
  const box=document.getElementById('trips-list');
  if(!box)return;
  const list=_readLocal(TRIP_KEY);
  box.innerHTML=list.length
    ? list.map((t,i)=>tripCardHtml(t,i)).join('')
    : '<div class="mh-empty">还没有生成过行程<br>去首页输入目的地试试</div>';
}
function openRecentTrip(idx){
  const list=_readLocal(TRIP_KEY);
  const t=list[idx||0];
  switchPanel('ai');
  if(!t||!t.raw){toast('这份行程的详细内容已过期，请重新生成');return;}
  setTimeout(()=>{
    try{renderAIPlan(t.raw);toast('已载入行程');}
    catch(e){toast('行程已载入，可重新生成以查看完整内容');}
  },240);
}
/* 首页输入框：把一句话交给现有的 AI Agent 流程，不在移动端重复实现一遍逻辑 */
function mhPlan(){
  const q=document.getElementById('mh-query');
  const v=((q&&q.value)||'').trim();
  if(!v){toast('先说说你想去哪');if(q)q.focus();return;}
  switchPanel('ai');
  const el=document.getElementById('agent-query');
  if(el)el.value=v;
  setTimeout(()=>{try{agentPlan();}catch(e){console.warn(e);}},280);
}
/* 四张能力卡：都落到已有能力上，不新建假页面 */
function mhCap(kind){
  const list=_readLocal(TRIP_KEY);
  if(kind==='weather'||kind==='route'){
    if(!list.length){
      switchPanel('ai');
      toast(kind==='weather'?'先生成行程，AI 会自动拉取目的地实时天气':'先生成行程，AI 会按天气与人流动态调整路线');
      return;
    }
    openRecentTrip(0);
    setTimeout(()=>toast(kind==='weather'?'行程顶部已标注每日实时天气':'路线已按天气与风险重新排序'),600);
    return;
  }
  if(kind==='advisor'){
    switchPanel('ai');
    setTimeout(()=>{try{document.getElementById('ai-question').scrollIntoView({behavior:'smooth',block:'center'});}catch(e){}},260);
    return;
  }
  if(kind==='risk'){switchPanel('map');toast('地图会标出天气、拥堵与景区关闭等风险点');}
}
/* 手机键盘弹起时收起 tabBar，避免挡住输入框和提交按钮 */
(function(){
  const isField=el=>el&&/^(INPUT|TEXTAREA|SELECT)$/.test(el.tagName);
  document.addEventListener('focusin',e=>{
    if(isField(e.target)&&window.innerWidth<=820)document.body.classList.add('kb-open');
  });
  document.addEventListener('focusout',e=>{
    if(!isField(e.target))return;
    setTimeout(()=>{if(!isField(document.activeElement))document.body.classList.remove('kb-open');},80);
  });
})();
/* ==================== 真人导游对接 ==================== */
let GUIDE_LIST=[];
let GUIDE_CHAT_UNREAD={};
let GUIDE_CHAT_TIMER=null;
let GUIDE_CHAT_BOOKING=null;
let GUIDE_CHAT_BUSY=false;
const GUIDE_COLORS=['#f59e0b','#6366f1','#0ea5e9','#10b981','#ec4899','#8b5cf6','#ef4444','#14b8a6'];
function guideAvatar(name,idx){
  const ch=String(name||'导').slice(0,1);
  return `<div class="gavatar" style="background:${GUIDE_COLORS[idx%GUIDE_COLORS.length]}">${esc(ch)}</div>`;
}
async function loadGuides(){
  const grid=document.getElementById('guide-grid');if(!grid)return;
  grid.innerHTML='<div class="empty">正在加载导游…</div>';
  const params={};
  const city=document.getElementById('g-city')?.value.trim();
  const level=document.getElementById('g-level')?.value;
  const kw=document.getElementById('g-kw')?.value.trim();
  if(city)params.cityName=city;
  if(level)params.levelCode=level;
  if(kw)params.keyword=kw;
  const r=await api('/api/v1/guides',{params});
  if(!r.ok){grid.innerHTML=`<div class="empty">加载失败：${esc(JSON.stringify(r.data))}</div>`;return}
  GUIDE_LIST=r.data.list||[];
  if(!GUIDE_LIST.length){grid.innerHTML='<div class="empty">没有匹配的导游，换个条件试试</div>';return}
  grid.innerHTML=GUIDE_LIST.map((g,i)=>`
    <div class="gcard ${esc(g.levelCode)}">
      <div class="gcard-banner"></div>
      <div class="gcard-body">
        <div class="gcard-hd">
          ${guideAvatar(g.guideName,i)}
           <div><h4>${esc(g.guideName)} <span class="glvl ${esc(g.levelCode)}">${esc(g.levelLabel)}</span>${favButton('guide',g.guideId,g.guideName,g.pricePerDay,(g.cityName||'')+' · '+g.levelLabel)}</h4>
             <div class="gmeta">${esc(g.cityName)} · ${g.yearsExperience} 年经验 · 带团 ${g.serviceCount} 次</div>
            <div class="gmeta"><span class="grating">★ ${Number(g.rating).toFixed(2)}</span> · ${g.reviewCount} 条评价</div>
          </div>
        </div>
        <div class="gtags">${(g.tags||[]).map(t=>`<span>${esc(t)}</span>`).join('')}</div>
        <div class="gintro">${esc(g.intro)}</div>
        <div class="gmeta" style="margin-top:9px">🗣 ${esc(g.languages)} · 擅长：${esc(g.specialties)}</div>
      </div>
      <div class="gcard-ft">
        <div class="gprice"><b>¥${Number(g.pricePerDay).toFixed(0)}</b><small> /天</small></div>
        <button class="btn sm ghost" onclick="openGuideReviews(${g.guideId},'${esc(g.guideName)}')">看评价</button>
        <button class="btn sm" onclick="openBookingModal(${g.guideId})">立即预约 →</button>
      </div>
    </div>`).join('');
}
function guideUseCtx(){
  const city=CTX.city||'';
  const pref=(document.getElementById('ai-pref')?.value||'').trim()||CTX.plan?.preferences||'';
  document.getElementById('gm-city').value=city;
  document.getElementById('gm-pref').value=pref;
  toast(city?`已带入城市「${city}」`:'当前会话暂无城市，请手动输入');
}
async function guideMatch(){
  const city=document.getElementById('gm-city').value.trim();
  const pref=document.getElementById('gm-pref').value.trim();
  const box=document.getElementById('gm-result');
  if(!city){box.innerHTML='<div class="note" style="color:#c0392b">请填写服务城市</div>';return}
  box.innerHTML='<div class="loading"><span class="spin"></span>AI 正在匹配导游…</div>';
  const areaId=CITIES.find(c=>c[1]===city||c[1]===city+'市')?.[0]||null;
  const r=await api('/api/v1/guides/match',{method:'POST',body:{city,preferences:pref,areaId}});
  if(!r.ok||!r.data.list?.length){box.innerHTML='<div class="empty">暂无匹配结果，试试其它城市</div>';return}
  window.__matchGuides=r.data.list;
  box.innerHTML=`<div class="guide-grid" style="margin-top:6px">${r.data.list.map((g,i)=>`
    <div class="gcard ${esc(g.levelCode)}">
      <div class="gcard-banner"></div>
      <div class="gcard-body">
        <div class="gcard-hd">${guideAvatar(g.guideName,i)}
          <div><h4>${esc(g.guideName)} <span class="glvl ${esc(g.levelCode)}">${esc(g.levelLabel)}</span></h4>
            <div class="gmeta"><span class="grating">★ ${Number(g.rating).toFixed(2)}</span> · ${esc(g.cityName)}</div></div>
        </div>
        <div class="match-reason">✦ AI 匹配分 ${g.matchScore} · ${(g.matchReasons||[]).join(' / ')}</div>
        <div class="gtags">${(g.tags||[]).map(t=>`<span>${esc(t)}</span>`).join('')}</div>
        <div class="gintro">${esc(g.intro)}</div>
      </div>
      <div class="gcard-ft"><div class="gprice"><b>¥${Number(g.pricePerDay).toFixed(0)}</b><small> /天</small></div>
        <button class="btn sm" onclick="openBookingModal(${g.guideId})">预约 TA →</button></div>
    </div>`).join('')}</div>`;
  toast('AI 已按偏好为你推荐 '+r.data.list.length+' 位导游');
}
let BOOKING_GUIDE=null;
function openBookingModal(guideId){
  // AI 匹配结果可能不在当前筛选后的 GUIDE_LIST 中，先查匹配缓存
  const g=GUIDE_LIST.find(x=>x.guideId===guideId)
    ||(window.__matchGuides||[]).find(x=>x.guideId===guideId)
    ||null;
  BOOKING_GUIDE=g;
  const planSummary=CTX.plan?(String(CTX.plan.city||'')+' '+CTX.plan.days+'日游 '+(CTX.plan.summary||'')).slice(0,180):'';
  document.getElementById('booking-modal-body').innerHTML=`
    <div class="note" style="margin-bottom:14px">${g?`正在预约 <b>${esc(g.guideName)}</b>（${esc(g.levelLabel)} · ¥${Number(g.pricePerDay).toFixed(0)}/天）`:'填写预约信息'}</div>
    <div class="fields">
      <div class="field"><label>服务城市</label><input id="bk-city" value="${esc(g?.cityName||CTX.city||'')}"></div>
      <div class="field"><label>服务日期</label><input id="bk-date" type="date" value="${daysFromNow(6)}"></div>
      <div class="field"><label>服务天数</label><input id="bk-days" type="number" value="1" min="1" max="15" onchange="calcBookingTotal()"></div>
      <div class="field"><label>出行人数</label><input id="bk-people" type="number" value="2" min="1" max="30"></div>
      <div class="field"><label>接单方式</label>
        <select id="bk-mode" style="width:100%;padding:10px 12px;border:1px solid var(--line);border-radius:9px">
          <option value="direct">指定 TA 接单</option>
          <option value="platform">平台多导游派单</option>
        </select>
      </div>
      <div class="field"><label>联系人</label><input id="bk-name" placeholder="您的称呼"></div>
      <div class="field"><label>联系电话</label><input id="bk-phone" placeholder="方便导游联系"></div>
    </div>
    <div class="field" style="margin-top:13px"><label>游玩需求备注</label><input id="bk-remark" placeholder="如：想去小众景点、带老人小孩、需要拍照"></div>
    ${planSummary?`<div class="match-reason">✦ 将自动带入你的 AI 行程：${esc(planSummary)}</div>`:''}
    <div class="co-total"><span>预估服务费</span><b id="bk-total">¥${g?Number(g.pricePerDay).toFixed(0):'0'}</b></div>`;
  document.getElementById('booking-mask').classList.add('show');
}
function calcBookingTotal(){
  if(!BOOKING_GUIDE)return;
  const days=Math.max(1,+document.getElementById('bk-days').value||1);
  const el=document.getElementById('bk-total');
  if(el)el.textContent='¥'+(Number(BOOKING_GUIDE.pricePerDay)*days).toFixed(0);
}
function closeBookingModal(){document.getElementById('booking-mask').classList.remove('show');}
// 预约提交成功后，滚动定位到新预约的"去支付"按钮并呼吸高亮，省得用户自己找
function focusBookingPay(bookingId){
  const el=document.getElementById('booking-pay-'+bookingId);
  const row=document.getElementById('booking-row-'+bookingId);
  if(!el){toast('新预约已创建，支付入口在下方"我的预约"里，请往下看');return}
  el.scrollIntoView({behavior:'smooth',block:'center'});
  if(row){row.style.transition='box-shadow .4s,background .4s';row.style.background='rgba(245,158,11,.08)';}
  let n=0;
  const timer=setInterval(()=>{
    n++;
    el.style.boxShadow=n%2?'0 0 0 5px rgba(245,158,11,.5)':'0 0 0 0 rgba(245,158,11,0)';
    if(n>=6){clearInterval(timer);el.style.boxShadow='';if(row)row.style.background='';}
  },480);
}
async function submitBooking(){
  if(!requireLogin('预约导游'))return;
  if(!BOOKING_GUIDE){toast('导游信息丢失，请重新选择');return}
  const body={
    guideId:BOOKING_GUIDE.guideId,
    allocationMode:document.getElementById('bk-mode')?.value||'direct',
    serviceDate:document.getElementById('bk-date').value,
    days:+document.getElementById('bk-days').value||1,
    peopleCount:+document.getElementById('bk-people').value||1,
    contactName:document.getElementById('bk-name').value||null,
    contactPhone:document.getElementById('bk-phone').value||null,
    remark:document.getElementById('bk-remark').value||null,
    planSummary:CTX.plan?(String(CTX.plan.city||'')+' '+CTX.plan.days+'日游 '+(CTX.plan.summary||'')).slice(0,300):null
  };
  const btn=document.getElementById('btn-booking-submit');
  btn.disabled=true;btn.textContent='提交中…';
  const r=await api('/api/v1/guide-bookings',{method:'POST',body,headers:{'X-User-Id':currentUid()}});
  btn.disabled=false;btn.textContent='确认预约';
  if(!r.ok){toast('预约失败：'+(r.data.detail||r.data.message||'未知错误'));return}
  setCtx({bookingId:r.data.bookingId,guideId:BOOKING_GUIDE.guideId,guideName:BOOKING_GUIDE.guideName});
  closeBookingModal();
  toast('预约单已创建，待支付 ¥'+Number(r.data.payableAmount||r.data.totalAmount).toFixed(0)+'；付款后才会进入导游派单');
  await loadMyBookings();
  focusBookingPay(r.data.bookingId);
}
async function loadMyBookings(){
  const box=document.getElementById('booking-list');if(!box)return;
  const [r,unread]=await Promise.all([
    api('/api/v1/guide-bookings',{headers:{'X-User-Id':currentUid()}}),
    api('/api/v1/guide-chat/unread')
  ]);
  if(!r.ok){box.innerHTML=`<div class="empty">加载失败：${esc(JSON.stringify(r.data))}</div>`;return}
  GUIDE_CHAT_UNREAD=(unread.ok&&unread.data.perBooking)?unread.data.perBooking:{};
  const list=r.data.list||[];
  if(!list.length){box.innerHTML='<div class="empty">还没有预约导游，去上面挑一位吧</div>';return}
  const FLOW=['pending_payment','pending','confirmed','in_service','completed'];
  const FLOW_LABEL=['待支付','导游接单','已接单','服务中','已完成'];
  box.innerHTML=list.map(b=>{
    const cancelled=b.statusCode==='cancelled';
    const stepIdx=FLOW.indexOf(b.statusCode);
    const flow=`<div class="bk-flow">${FLOW_LABEL.map((lab,i)=>{
      const state=cancelled?'':(i<stepIdx?'done':(i===stepIdx?'cur':''));
      return `${i?'<span class="bk-arrow">→</span>':''}<span class="bk-step ${state}">${i+1}. ${lab}</span>`;
    }).join('')}${cancelled?'<span class="bk-step cancelled">已取消</span>':''}</div>`;
    let actions='';
    if(b.statusCode==='pending_payment'){
      actions=`<button class="btn sm" id="booking-pay-${b.bookingId}" style="margin-top:6px" onclick="payGuideBooking(${b.bookingId},${b.orderId},${Number(b.payableAmount||b.totalAmount)})">去支付 ¥${Number(b.payableAmount||b.totalAmount).toFixed(0)}</button>
               <button class="btn sm ghost" style="margin-top:6px" onclick="cancelBooking(${b.bookingId})">取消预约</button>`;
    }else if(b.statusCode==='pending'){
      actions=`<button class="btn sm ghost" style="margin-top:6px" onclick="cancelBooking(${b.bookingId})">取消并申请退款</button>`;
    }
    const canChat=['confirmed','in_service','completed'].includes(b.statusCode);
    const unreadCount=Number(GUIDE_CHAT_UNREAD[String(b.bookingId)]||0);
    if(canChat){
      actions=`<button class="btn sm ${b.statusCode==='completed'?'ghost':''}" style="margin-top:6px" onclick="openGuideChat(${b.bookingId})">联系导游${unreadCount?' ('+unreadCount+')':''}</button>`+(actions?'<div style="height:6px"></div>'+actions:'');
    }
    if(b.statusCode==='completed'){
      actions+=`<button class="btn sm" style="margin-top:6px" onclick="openReviewModal(${b.bookingId},${b.guideId},'${esc(b.guideName||'')}')">⭐ 评价导游</button>`;
    }
    return `<div class="item booking-row" id="booking-row-${b.bookingId}">
      <div class="main"><h4>${esc(b.guideName)} <span class="status-pill ${esc(b.statusCode)}">${esc(b.statusLabel)}</span></h4>
        <div class="sub">${esc(b.bookingNo)} · ${esc(b.cityName)} · ${esc(b.serviceDate)} 起 ${b.days} 天 · ${b.peopleCount} 人</div>
        ${flow}
        ${b.acceptDeadline?`<div class="sub" style="color:#b45309;margin-top:3px">⏱ 接单截止：${esc(b.acceptDeadline)}</div>`:''}
        ${b.guideReply?`<div class="sub" style="color:#4338ca;margin-top:4px">导游回复：${esc(b.guideReply)}</div>`:''}
        ${b.planSummary?`<div class="sub" style="color:#16a34a;margin-top:3px">✦ 关联行程：${esc(b.planSummary)}</div>`:''}
      </div>
      <div class="side" style="text-align:right">
        <div class="price">¥${Number(b.payableAmount||b.totalAmount).toFixed(0)}</div>
        ${actions}
      </div>
    </div>`;
  }).join('');
}
async function payGuideBooking(id,orderId,amount){
  if(!orderId){toast('预约订单尚未生成，请稍后刷新');return}
  // 沙箱已配置 → 真实支付宝收银台，付款后由异步通知触发派单
  if(await getAlipayConfig().then(c=>c.enabled)){
    await api(`/api/v1/orders/${orderId}/payments`,{method:'POST',body:{paymentMethodCode:'alipay',clientType:'web'}});
    const opened=await tryAlipayCheckout(orderId);
    if(opened){toast('付款成功后预约将自动进入导游派单，请稍后刷新');return;}
  }
  const pay=await api(`/api/v1/orders/${orderId}/payments`,{
    method:'POST',body:{paymentMethodCode:'alipay',clientType:'web'},
    headers:{'X-User-Id':currentUid()}
  });
  if(!pay.ok){toast('发起支付失败：'+(pay.data.detail||'未知错误'));return}
  const d=new Date();
  const paidAt=`${d.getFullYear()}-${String(d.getMonth()+1).padStart(2,'0')}-${String(d.getDate()).padStart(2,'0')} ${String(d.getHours()).padStart(2,'0')}:${String(d.getMinutes()).padStart(2,'0')}:${String(d.getSeconds()).padStart(2,'0')}`;
  const cb=await api('/api/v1/payments/callback',{
    method:'POST',
    body:{
      paymentNo:pay.data.paymentNo,orderId,paymentMethodCode:pay.data.paymentMethodCode,
      amount:pay.data.amount,statusCode:'success',paidAt,channelTradeNo:'GUIDE_DEMO_'+id
    },
    headers:{'X-Demo-Payment-Signature':pay.data.paymentPayload?.callbackToken||''}
  });
  if(!cb.ok){toast('支付回调失败：'+(cb.data.detail||'未知错误'));return}
  toast('支付成功，预约已进入导游接单');
  loadMyBookings();
}
function chatApiPath(bookingId,suffix=''){
  return `/api/v1/guide-chat/bookings/${bookingId}${suffix}`;
}
async function openGuideChat(bookingId){
  if(!requireLogin('联系导游'))return;
  GUIDE_CHAT_BOOKING=bookingId;
  document.getElementById('guide-chat-mask').classList.add('show');
  document.getElementById('guide-chat-title').textContent='与导游沟通';
  document.getElementById('guide-chat-log').innerHTML='<div class="chat-empty">正在加载聊天记录…</div>';
  await refreshGuideChat();
  clearInterval(GUIDE_CHAT_TIMER);
  GUIDE_CHAT_TIMER=setInterval(refreshGuideChat,5000);
}
function closeGuideChat(){
  document.getElementById('guide-chat-mask')?.classList.remove('show');
  clearInterval(GUIDE_CHAT_TIMER);GUIDE_CHAT_TIMER=null;GUIDE_CHAT_BOOKING=null;
  loadMyBookings();
}
async function refreshGuideChat(){
  if(!GUIDE_CHAT_BOOKING)return;
  const r=await api(chatApiPath(GUIDE_CHAT_BOOKING));
  const box=document.getElementById('guide-chat-log');if(!box)return;
  if(!r.ok){box.innerHTML=`<div class="chat-empty">${esc(r.data.detail||'聊天加载失败')}</div>`;return}
  document.getElementById('guide-chat-title').textContent='与 '+r.data.counterpartName+' 沟通';
  const msgs=r.data.messages||[];
  box.innerHTML=msgs.length?msgs.map(m=>{
    const cls=m.messageType==='system'?'system':(m.isMine?'mine':'');
    return `<div class="chat-msg ${cls}">${m.messageType==='system'?'':`<div class="who">${esc(m.senderName)}</div>`}<div class="bubble">${esc(m.content)}</div></div>`;
  }).join(''):'<div class="chat-empty">还没有消息<br>可以先和导游确认集合地点和行程安排</div>';
  box.scrollTop=box.scrollHeight;
  const compose=document.getElementById('guide-chat-compose');
  const readonly=document.getElementById('guide-chat-readonly');
  compose.style.display=r.data.canSend?'flex':'none';
  readonly.style.display=r.data.canSend?'none':'block';
  delete GUIDE_CHAT_UNREAD[String(GUIDE_CHAT_BOOKING)];
}
async function sendGuideChat(){
  if(GUIDE_CHAT_BUSY||!GUIDE_CHAT_BOOKING)return;
  const input=document.getElementById('guide-chat-input');
  const content=(input.value||'').trim();if(!content)return;
  GUIDE_CHAT_BUSY=true;
  const btn=document.getElementById('guide-chat-send');
  if(btn)btn.disabled=true;
  const r=await api(chatApiPath(GUIDE_CHAT_BOOKING,'/messages'),{method:'POST',body:{content}});
  GUIDE_CHAT_BUSY=false;
  if(btn)btn.disabled=false;
  if(!r.ok){toast('消息发送失败：'+(r.data.detail||'未知错误'));return}
  input.value='';
  await refreshGuideChat();
}
async function cancelBooking(id){
  const r=await api(`/api/v1/guide-bookings/${id}/cancel`,{method:'POST',body:{reason:'行程有变'},headers:{'X-User-Id':currentUid()}});
  if(r.ok){toast('预约已取消');loadMyBookings();if(CTX.bookingId===id)setCtx({bookingId:null,guideName:null});}
  else toast('取消失败：'+(r.data.detail||'未知错误'));
}

/* ==================== 服务评价：完成服务 → 游客评价 → 更新导游评分 ==================== */
let REVIEW_TARGET=null;
const REVIEW_TAGS=['讲解专业','准时守约','路线安排合理','态度亲切','摄影好看','知识渊博'];
async function openReviewModal(bookingId,guideId,guideName){
  // 先查是否已评价，已评价则只读展示
  const r=await api(`/api/v1/guide-bookings/${bookingId}/review`,{headers:{'X-User-Id':currentUid()}});
  const existing=(r.ok&&r.data&&r.data.reviewed)?r.data:null;
  REVIEW_TARGET={bookingId,guideId,guideName,reviewed:!!existing};
  window.__rvImages=[];
  const title=document.querySelector('#review-mask .modal-hd h3');if(title)title.textContent='评价导游服务';
  const body=document.getElementById('review-modal-body');
  if(existing){
    const imgs=(existing.imageUrls||[]).map(u=>`<img src="${u}" style="width:88px;height:88px;object-fit:cover;border-radius:8px;margin:6px 6px 0 0;cursor:zoom-in" onclick="window.open(this.src)">`).join('');
    body.innerHTML=`<div class="note" style="margin-bottom:12px">你已评价过 ${esc(guideName||'该导游')}，感谢你的反馈！</div>
      <div style="font-size:26px;color:#f59e0b;letter-spacing:3px;margin:8px 0">${'★'.repeat(existing.rating)}${'☆'.repeat(5-existing.rating)}</div>
      <div style="color:var(--muted);font-size:13px;line-height:1.7">${esc(existing.comment||'（未填写评语）')}</div>
      ${imgs?`<div style="margin-top:8px">${imgs}</div>`:''}`;
    document.getElementById('btn-review-submit').style.display='none';
  }else{
    body.innerHTML=`<div class="note" style="margin-bottom:14px">为 <b>${esc(guideName||'该导游')}</b> 的服务打分，你的评价会更新导游评分。</div>
      <div class="field"><label>服务评分</label>
        <div id="review-stars" style="font-size:30px;letter-spacing:5px;cursor:pointer;color:#d1d5db;line-height:1.3">
          ${[1,2,3,4,5].map(n=>`<span data-star="${n}" onclick="pickStar(${n})" style="transition:.15s">☆</span>`).join('')}
        </div>
        <input type="hidden" id="rv-rating" value="5">
      </div>
      <div class="field" style="margin-top:14px"><label>评价标签（可多选）</label>
        <div style="display:flex;flex-wrap:wrap;gap:7px;margin-top:5px">
          ${REVIEW_TAGS.map(t=>`<span class="rv-tag" onclick="this.classList.toggle('on')" style="padding:5px 11px;border:1px solid var(--line);border-radius:999px;font-size:12px;cursor:pointer;user-select:none">${esc(t)}</span>`).join('')}
        </div>
      </div>
      <div class="field" style="margin-top:14px"><label>评语</label>
        <textarea id="rv-comment" rows="3" placeholder="说说这次服务的体验…" style="width:100%;padding:10px 12px;border:1px solid var(--line);border-radius:9px;resize:vertical;font-family:inherit;font-size:13px"></textarea>
      </div>
      <div class="field" style="margin-top:14px"><label>晒图（最多 3 张，自动压缩）</label>
        <input type="file" id="rv-images" accept="image/*" multiple onchange="previewReviewImages()">
        <div id="rv-image-preview" style="display:flex;gap:6px;flex-wrap:wrap;margin-top:8px"></div>
      </div>`;
    document.getElementById('btn-review-submit').style.display='';
    pickStar(5);
  }
  document.getElementById('review-mask').classList.add('show');
}
function pickStar(n){
  const box=document.getElementById('review-stars');if(!box)return;
  box.querySelectorAll('span[data-star]').forEach(s=>{
    const i=+s.dataset.star;
    s.textContent=i<=n?'★':'☆';
    s.style.color=i<=n?'#f59e0b':'#d1d5db';
  });
  const input=document.getElementById('rv-rating');if(input)input.value=n;
}
function closeReviewModal(){document.getElementById('review-mask').classList.remove('show');}
/* 晒图压缩：最长边 720px、JPEG 0.72，最多 3 张，避免评价请求体过大 */
function compressReviewImage(file){
  return new Promise(resolve=>{
    const reader=new FileReader();
    reader.onload=()=>{
      const img=new Image();
      img.onload=()=>{
        let scale=Math.min(1,720/Math.max(img.width,img.height));
        const c=document.createElement('canvas');
        c.width=Math.max(1,Math.round(img.width*scale));c.height=Math.max(1,Math.round(img.height*scale));
        const ctx=c.getContext('2d');
        ctx.drawImage(img,0,0,c.width,c.height);
        let quality=0.72,data='';
        // 后端单张上限 400KB，提前压到 350KB 以内，避免高细节照片提交失败
        for(let i=0;i<5;i++){
          data=c.toDataURL('image/jpeg',quality);
          if(data.length<=350000)break;
          quality=Math.max(0.35,quality-0.12);
          if(quality<=0.36){
            scale*=0.8;
            c.width=Math.max(1,Math.round(img.width*scale));c.height=Math.max(1,Math.round(img.height*scale));
            ctx.drawImage(img,0,0,c.width,c.height);
          }
        }
        resolve(data);
      };
      img.onerror=()=>resolve(null);
      img.src=reader.result;
    };
    reader.onerror=()=>resolve(null);
    reader.readAsDataURL(file);
  });
}
async function previewReviewImages(){
  const inp=document.getElementById('rv-images');if(!inp)return;
  const files=[...inp.files].filter(f=>f.type.startsWith('image/')).slice(0,3);
  window.__rvImages=(await Promise.all(files.map(compressReviewImage))).filter(Boolean);
  const box=document.getElementById('rv-image-preview');if(!box)return;
  box.innerHTML=window.__rvImages.map((u,i)=>`<img src="${u}" style="width:72px;height:72px;object-fit:cover;border-radius:7px" title="第 ${i+1} 张">`).join('')
    +(files.length>3?'<span class="sub" style="align-self:center">最多 3 张，已截取前 3 张</span>':'');
}
async function openGuideReviews(guideId,guideName){
  REVIEW_TARGET={reviewed:true};
  const title=document.querySelector('#review-mask .modal-hd h3');if(title)title.textContent='游客评价 · '+guideName;
  const body=document.getElementById('review-modal-body');
  body.innerHTML='<div class="loading"><span class="spin"></span>加载评价…</div>';
  document.getElementById('btn-review-submit').style.display='none';
  const r=await api(`/api/v1/guides/${guideId}/reviews`,{params:{limit:20}});
  const items=(r.data&&r.data.items)||[];
  body.innerHTML=items.length?items.map(x=>{
    const imgs=(x.imageUrls||[]).map(u=>`<img src="${u}" style="width:80px;height:80px;object-fit:cover;border-radius:7px;margin:6px 6px 0 0;cursor:zoom-in" onclick="window.open(this.src)">`).join('');
    return `<div class="item" style="display:block;border-bottom:1px dashed var(--line);padding:10px 0"><div style="color:#f59e0b">${'★'.repeat(x.rating)}${'☆'.repeat(5-x.rating)}</div><div class="sub" style="margin-top:5px">${esc(x.nickname)} · ${esc(x.createdAt)}</div><div style="font-size:13px;margin-top:5px">${esc(x.comment||'（未填写评语）')}</div>${imgs?`<div>${imgs}</div>`:''}</div>`;
  }).join(''):'<div class="empty">这位导游还没有评价</div>';
  document.getElementById('review-mask').classList.add('show');
}
async function submitReview(){
  if(!REVIEW_TARGET||REVIEW_TARGET.reviewed)return;
  const btn=document.getElementById('btn-review-submit');
  const rating=+(document.getElementById('rv-rating')?.value||5);
  const comment=(document.getElementById('rv-comment')?.value||'').trim();
  const tags=[...document.querySelectorAll('#review-modal-body .rv-tag.on')].map(x=>x.textContent);
  btn.disabled=true;btn.textContent='提交中…';
  const r=await api(`/api/v1/guide-bookings/${REVIEW_TARGET.bookingId}/review`,{
    method:'POST',
    body:{rating,comment,tags,imageUrls:window.__rvImages||[]},
    headers:{'X-User-Id':currentUid()}
  });
  btn.disabled=false;btn.textContent='提交评价';
  if(!r.ok){toast('评价失败：'+(r.data.detail||r.data.message||'未知错误'));return}
  closeReviewModal();
  toast(`评价成功！${esc(REVIEW_TARGET.guideName||'导游')} 当前评分 ${Number(r.data.guideRating).toFixed(2)} ★`);
  loadMyBookings();  // 刷新列表显示"已评价"
  if(typeof loadGuides==='function')loadGuides();  // 刷新导游卡片上的评分
}
document.getElementById('btn-review-submit')?.addEventListener('click',submitReview);
/* 导游面板事件绑定 */
document.getElementById('btn-g-search')?.addEventListener('click',loadGuides);
document.getElementById('btn-gm-match')?.addEventListener('click',guideMatch);
document.getElementById('btn-booking-submit')?.addEventListener('click',submitBooking);
document.getElementById('g-kw')?.addEventListener('keydown',e=>{if(e.key==='Enter')loadGuides();});

/* ==================== 旅游知识库 ==================== */
async function loadKbStats(){
  const box=document.getElementById('kb-stats'); if(!box)return;
  try{
    const s=await api('/api/meta/kb/stats');
    const d=s.data||{};
    const types=Object.entries(d.byType||{}).map(([k,v])=>`<span class="tag">${esc(k)} ${v}</span>`).join('');
    box.innerHTML=`<b style="color:var(--text)">${d.chunks||0} 个知识切片</b> · ${(d.cities||[]).length} 个城市 &nbsp; ${types}`;
  }catch(e){box.textContent='知识库状态加载失败';}
}
async function doKbSearch(){
  const q=document.getElementById('kb-q').value.trim();
  if(q)pushSearchHistory('kb',q);
  const city=document.getElementById('kb-city').value;
  const type=document.getElementById('kb-type').value;
  const box=document.getElementById('kb-result');
  box.innerHTML='<div class="card"><div class="loading"><span class="spin"></span>检索中…</div></div>';
  try{
    const params={q,city,type,topK:8};
    const r=await api('/api/meta/kb/search',{params});
    const items=(r.data&&r.data.items)||[];
    if(!items.length){box.innerHTML='<div class="card"><div class="empty">没有匹配的攻略片段，换个关键词试试。</div></div>';return}
    window.__lastKbItems=items;
    box.innerHTML=`<div class="card"><h2>检索结果 <span class="api-tag">${r.data.total} 条</span></h2>`+
      items.map((it,idx)=>{
        const photo=spotPhoto(it.title||'', it.city||'', 'scenic');
        const thumb=photo?`<img class="kb-thumb" src="${photo}" alt="" loading="lazy">`:'';
        return `<div class="item" style="display:block">${thumb}<div class="main">
        <h4>${esc(it.title)} <span class="tag">${esc(it.contentType)}</span> <span class="tag">${esc(it.city)}</span>${favButton('kb',it.source||(it.title+'_'+idx),it.title,null,it.city+' · '+it.source)}</h4>
        <div class="sub" style="white-space:pre-wrap;margin:6px 0">${esc(it.text)}</div>
        <div class="sub" style="color:#16a34a">出处：${esc(it.source)}</div>
        <div class="actions" style="margin-top:8px">
          <button class="btn sm ghost" onclick="askAIAbout(${idx})">让 AI 讲讲这段攻略 →</button>
        </div>
      </div></div>`;}).join('')+'</div>';
  }catch(e){box.innerHTML=`<div class="card"><div class="empty">检索出错：${esc(e.message||e)}</div></div>`;}
}
function showKbForCity(city){
  const c=String(city||'').replace(/[市省]$/,'');
  setCityContext(c,KB_AREA[c]);
  switchPanel('kb');
  document.getElementById('kb-q').value='';
  loadKbStats(); doKbSearch();
  toast('已定位到「'+c+'」的攻略');
}
/* 知识库片段 → AI 问答：把出处内容直接写进问题并自动提问 */
function askAIAbout(i){
  const it=(window.__lastKbItems||[])[i];if(!it)return;
  const clean=String(it.city||'').replace(/[市省]$/,'');
  if(clean)setCityContext(clean,KB_AREA[clean]);
  document.getElementById('ai-question').value='请根据这段攻略，给我一个可落地的行程建议：'+String(it.title||'')+'。'+String(it.text||'').slice(0,180);
  switchPanel('ai');
  aiChat();
  toast('已把攻略「'+String(it.title||'').slice(0,14)+'」交给 AI');
}
/* ==================== 线路地图（独立交互页面） ==================== */
const MAP_SPOTS={
  '三亚':['亚龙湾','蜈支洲岛','天涯海角','南山文化旅游区','海棠湾','鹿回头','西岛'],
  '云南':['大理古城','洱海','丽江古城','玉龙雪山','石林','滇池','泸沽湖'],
  '厦门':['鼓浪屿','中山路','沙坡尾','曾厝垵','环岛路','南普陀寺'],
  '张家界':['张家界国家森林公园','天门山','武陵源','袁家界','金鞭溪'],
  '成都':['大熊猫繁育研究基地','宽窄巷子','武侯祠','锦里','春熙路','都江堰'],
  '杭州':['西湖','灵隐寺','龙井','河坊街','西溪湿地','雷峰塔']
};
function renderMapCitySpots(){
  const box=document.getElementById('map-city-spots'); if(!box)return;
  box.innerHTML=Object.entries(MAP_SPOTS).map(([c,arr])=>
    `<span class="tag" style="cursor:pointer;${CTX.city===c?'border-color:#4f46e5;background:#eef0ff;color:#4f46e5':''}" onclick="openMapCity('${c}')">${c} (${arr.length})</span>`
  ).join('');
}
function openMapCity(c){
  setCityContext(c,KB_AREA[c]);
  openMapWith(c,(MAP_SPOTS[c]||[]).join(','));
  renderMapCitySpots();
}
function openMapWith(city,spots){
  // 地图已内嵌为同源 iframe（/map，Key 由后端注入），直接把线路通过 hash 送进去绘制。
  // 重设 src 会重载 iframe 回到「自由绘制」，因此清掉待推送的 AI 行程，避免又被推回去。
  pendingPlan=null;
  const params='city='+encodeURIComponent(city||'')+'&spots='+encodeURIComponent(spots||'');
  // 版本号参数强制刷新 iframe，避免浏览器复用缓存中的旧版地图脚本（曾导致路线规划报 get is not a function）
  const mapUrl='/map?v=20261203b#'+params;
  const frame=document.getElementById('map-frame');
  if(frame){switchPanel('map');frame.dataset.ready='0';frame.src=mapUrl;}
  else window.open(mapUrl,'_blank');
}
function sendPlanToMap(spots,city){
  // 不再把未收录城市默认塞成三亚：地图页会用高德地理编码定位，并明确提示未收录
  openMapWith(city||'',(spots||[]).join(','));
}
/* ===== AI 行程 × 地图：把完整行程对象推送进 iframe ===== */
let pendingPlan=null;
function pushPlanToFrame(){
  const f=document.getElementById('map-frame');
  if(f&&f.contentWindow&&pendingPlan){
    // 只发给同源 iframe，不用 '*'
    f.contentWindow.postMessage({type:'ai-plan',plan:pendingPlan},location.origin);
  }
}
function openPlanOnMap(){
  const d=window.__lastPlan;
  if(!d||!d.days_plan){alert('请先生成一份 AI 行程');return;}
  pendingPlan=Object.assign({},d,{_uid:Date.now()+'_'+Math.random().toString(36).slice(2,7)});
  switchPanel('map');
  // iframe 已 ready 就只推一次；否则等 map-ready 回执再推，不再靠多次延迟
  const f=document.getElementById('map-frame');
  if(f&&f.dataset.ready==='1')pushPlanToFrame();
}
// 地图页 load 完成回报 map-ready；成功后回执 plan-ack，父页清掉待推送
window.addEventListener('message',e=>{
  if(e.origin!==location.origin)return;
  const f=document.getElementById('map-frame');
  if(f&&e.source!==f.contentWindow)return;
  const d=e.data||{};
  if(d.type==='map-ready'){
    if(f)f.dataset.ready='1';
    if(pendingPlan)pushPlanToFrame();
  }
  else if(d.type==='plan-ack'){
    const uid=pendingPlan&&pendingPlan._uid;
    if(!uid||d.uid===uid)pendingPlan=null;
  }
  else if(d.type==='goto-ai')switchPanel('ai');
});

/* 只绑桌面顶部导航；底部 tabBar 用各自的内联 onclick，别被这里的 data-panel 逻辑覆盖 */
document.querySelectorAll('header nav button').forEach(b=>b.onclick=()=>{
  const p=b.dataset.panel;
  switchPanel(p);
  if(p==='ai'){document.querySelectorAll('.flow-step').forEach(el=>{el.classList.remove('active','done')});}
  if(p==='trade')setFlow('trade');
  else if(p==='refund')setFlow('refund');
});
document.querySelectorAll('.flow-step').forEach(el=>el.onclick=()=>{
  const s=el.dataset.fs, panel=setFlow(s);
  switchPanel(panel);
});
document.querySelectorAll('#steps .step').forEach(s=>s.onclick=()=>{
  const n=+s.dataset.s;if(n<=trade.step){trade.step=n;renderTrade();setFlow(n>=3?'pay':'trade');}
});
document.getElementById('btn-ai-plan').onclick=aiGeneratePlan;
document.getElementById('btn-ai-chat').onclick=aiChat;
renderTravelers();   // 初始化同行者输入行（默认隐藏，勾选「多人同行」后显示）
toggleMultiMode();   // 同步初始开关状态
document.getElementById('btn-kb-search').onclick=doKbSearch;
document.getElementById('kb-q').addEventListener('keydown',e=>{if(e.key==='Enter')doKbSearch();});
const _btnOpenMap=document.getElementById('btn-open-map');
if(_btnOpenMap)_btnOpenMap.onclick=()=>openMapWith('三亚',MAP_SPOTS['三亚'].join(','));
document.getElementById('ai-question').addEventListener('keydown',e=>{if(e.key==='Enter')aiChat();});
document.getElementById('btn-refund-create').onclick=createRefund;
document.getElementById('btn-refund-list').onclick=loadRefundList;
document.getElementById('btn-refund-load').onclick=loadRefundableItems;
document.getElementById('refund-uid').addEventListener('change',()=>{
  setCtx({userId:document.getElementById('refund-uid').value||'1'});
  loadRefundableItems();loadRefundList();
});
/* 任一面板切换用户 ID，全站所有面板与接口请求头同步 */
document.addEventListener('change',e=>{
  if(!e.target.matches('input[id$="-uid"]'))return;
  const u=e.target.value||'1';
  if(String(CTX.userId)!==String(u)){
    setCtx({userId:u});
    toast('当前用户已切换为 #'+u+'，所有面板同步生效');
  }
});
/* ==================== 行程海报导出（纯 Canvas，无外部依赖） ==================== */
function wrapText(ctx,text,maxWidth){
  const chars=String(text||'').split('');let line='',lines=[];
  chars.forEach(c=>{const t=line+c;if(ctx.measureText(t).width>maxWidth&&line){lines.push(line);line=c;}else line=t;});
  if(line)lines.push(line);return lines;
}
function makePoster(){
  const d=window.__lastPlan;
  if(!d){toast('请先生成一份行程');return;}
  const W=750,H=1334,c=document.createElement('canvas');
  c.width=W;c.height=H;
  const x=c.getContext('2d');
  // 背景
  x.fillStyle='#0f172a';x.fillRect(0,0,W,H);
  x.fillStyle='#1e293b';x.fillRect(0,0,W,360);
  // 顶部装饰圆
  x.fillStyle='rgba(245,158,11,.10)';x.beginPath();x.arc(650,60,180,0,Math.PI*2);x.fill();
  x.fillStyle='rgba(99,102,241,.10)';x.beginPath();x.arc(80,300,150,0,Math.PI*2);x.fill();
  // 品牌
  x.fillStyle='#fbbf24';x.font='600 24px sans-serif';x.fillText('✦ 云游旅行 · AI 智能行程',56,80);
  // 主标题
  const title=(d.city||'旅行')+' '+(d.days||'')+' 日行程';
  x.fillStyle='#ffffff';x.font='bold 62px sans-serif';x.fillText(title,52,180);
  x.fillStyle='#94a3b8';x.font='24px sans-serif';
  wrapText(x,d.summary||'专属定制行程',W-104).slice(0,2).forEach((ln,i)=>x.fillText(ln,54,232+i*34));
  // 徽章
  x.fillStyle=d.ai_powered?'#f59e0b':'#475569';roundRect(x,54,300,200,44,22);x.fill();
  x.fillStyle='#0f172a';x.font='bold 22px sans-serif';x.fillText(d.ai_powered?'✦ 真实 AI 生成':'本地推荐',80,328);
  x.fillStyle='#fbbf24';x.font='600 22px sans-serif';x.fillText('¥'+Number(d.estimated_cost||0).toFixed(0)+' 起',300,328);
  // 每日行程卡片
  let y=410;
  (d.days_plan||[]).slice(0,5).forEach((day,idx)=>{
    const colors=['#f43f5e','#3b82f6','#10b981','#f59e0b','#8b5cf6'];
    x.fillStyle='#1e293b';roundRect(x,40,y,W-80,158,16);x.fill();
    x.fillStyle=colors[idx%5];roundRect(x,40,y,8,158,4);x.fill();
    x.fillStyle=colors[idx%5];x.font='bold 26px sans-serif';x.fillText('DAY '+(day.day||idx+1),66,y+40);
    x.fillStyle='#f1f5f9';x.font='bold 27px sans-serif';
    wrapText(x,String(day.title||'').replace(/^📅\s*/,''),W-220).slice(0,1).forEach(ln=>x.fillText(ln,150,y+40));
    x.fillStyle='#cbd5e1';x.font='22px sans-serif';
    const lines=[];
    if(day.morning)lines.push('上午 '+String(day.morning).slice(0,26));
    if(day.afternoon)lines.push('下午 '+String(day.afternoon).slice(0,26));
    if(day.evening)lines.push('晚上 '+String(day.evening).slice(0,26));
    lines.slice(0,3).forEach((ln,i)=>x.fillText(ln,66,y+80+i*28));
    y+=174;
  });
  // 底部
  x.fillStyle='#334155';x.fillRect(0,H-96,W,96);
  x.fillStyle='#fbbf24';x.font='bold 24px sans-serif';x.fillText('✦ 云游旅行',54,H-58);
  x.fillStyle='#94a3b8';x.font='20px sans-serif';x.fillText('AI 规划 · 真实数据 · 可下单',54,H-30);
  x.fillStyle='#64748b';x.font='18px sans-serif';x.textAlign='right';x.fillText('http://101.37.234.52',W-54,H-44);x.textAlign='left';
  // 预览
  const dataURL=c.toDataURL('image/png');
  const pv=document.getElementById('poster-preview');
  if(!pv){
    const wrap=document.createElement('div');wrap.id='poster-preview';wrap.className='poster-preview';
    wrap.innerHTML=`<div class="poster-wrap"><img id="poster-img" alt="行程海报"><div class="pt-actions">
      <button class="btn" onclick="downloadPoster()">⬇ 下载海报</button>
      <button class="btn sm ghost" onclick="closePoster()">关闭</button></div></div>`;
    wrap.onclick=e=>{if(e.target===wrap)closePoster();};
    document.body.appendChild(wrap);
  }
  document.getElementById('poster-img').src=dataURL;
  window.__posterData=dataURL;
  document.getElementById('poster-preview').classList.add('show');
}
function roundRect(ctx,x,y,w,h,r){
  ctx.beginPath();ctx.moveTo(x+r,y);ctx.arcTo(x+w,y,x+w,y+h,r);
  ctx.arcTo(x+w,y+h,x,y+h,r);ctx.arcTo(x,y+h,x,y,r);ctx.arcTo(x,y,x+w,y,r);ctx.closePath();
}
function closePoster(){document.getElementById('poster-preview')?.classList.remove('show');}
function downloadPoster(){
  if(!window.__posterData)return;
  const a=document.createElement('a');a.href=window.__posterData;
  a.download='云游旅行_行程海报.png';document.body.appendChild(a);a.click();a.remove();
  toast('海报已开始下载');
}

restoreCtx();          // 恢复上次演示的会话状态
restoreAuth();         // 恢复登录态
renderAuthSlot();      // 渲染登录入口/用户信息
syncUidInputs(currentUid());
renderCtxBar();
comboInit();
upgradeAllSelects();
// 动态渲染出来的 select（交易面板、旅客表单等）也要升级
new MutationObserver(()=>upgradeAllSelects()).observe(document.body,{childList:true,subtree:true});
loadCities();  // 从后端加载全部城市，完成后自动刷新已渲染的下拉

/* ==================== 收银台式交易体验（覆盖上面的调试版 renderTrade） ====================
   底层仍调用真实 API（createOrder / startPay / payCallback / getOrder 不变），
   仅把交互界面从"填 ID 调接口"换成用户视角的：商品确认 → 收银台 → 支付 → 电子凭证。 */
function renderTrade(){
  document.querySelectorAll('#steps .step').forEach(s=>{
    const n=+s.dataset.s;
    s.classList.toggle('active',n===trade.step);
    s.classList.toggle('done',n<trade.step);
  });
  const b=document.getElementById('trade-body');if(!b)return;
  const pre=trade.preset;
  const multi=pre&&Array.isArray(pre.items)&&pre.items.length>1;
  // 联程 preset 只有 items 没有 item，必须回退到第一段，否则会误判成 hotel_room
  const it=pre?(pre.item||(multi?pre.items[0]:null)):null;
  const ptype=it?it.productTypeCode:'hotel_room';
  const pid=it?it.productId:1, pname=multi?(pre.label||'联程 '+pre.items.length+' 段'):(it?it.productName:'演示商品');
  const d1=it?(it.checkInDate||(it.travelTime||'').slice(0,10)):daysFromNow(6);
  const d2=it?(it.checkOutDate||daysFromNow(8)):daysFromNow(8);
  const typeLabel=TYPE_LABEL[ptype]||'商品';
  // 隐藏字段：保持底层 createOrder 读取的 DOM 契约不变
  const hidden=`<input type="hidden" id="t-type" value="${esc(ptype)}">
    <input type="hidden" id="t-pid" value="${pid}">
    <input type="hidden" id="t-pname" value="${esc(pname)}">
    <input type="hidden" id="t-date" value="${esc(d1)}">
    <input type="hidden" id="t-date2" value="${esc(d2)}">
    <input type="hidden" id="t-uid" value="${currentUid()}">
    ${isLoggedIn()?`<div class="field" style="margin-top:12px"><label>使用优惠券（可选）</label><select id="t-coupon"><option value="">— 不使用优惠券 —</option></select></div>`:''}`;

  if(trade.step===1){
    const photo=spotPhoto(pname,CTX.city||'',ptype==='scenic_ticket'?'scenic':'hotel');
    const thumb=photo?`<img src="${photo}" alt="" loading="lazy" style="width:88px;height:88px;object-fit:cover;border-radius:12px;flex:none">`:'';
    const reuse=(!pre&&CTX.product)?`<div class="actions" style="margin-top:0"><button class="btn sm ghost" id="t-reuse">↺ 用上次选的商品：${esc(String(CTX.product.name||'').slice(0,22))}</button></div>`:'';
    const manual=(!pre)?`<details style="margin-top:14px"><summary style="cursor:pointer;font-size:12px;color:var(--muted)">手动指定商品参数</summary>
      <div class="fields" style="margin-top:12px">
        <div class="field"><label>订单类型</label><select id="t-type-m"><option value="hotel_room">酒店</option><option value="scenic_ticket">景点</option><option value="flight_cabin">机票</option><option value="train_seat">火车</option><option value="transfer_service">接送</option></select></div>
        <div class="field"><label>商品 ID</label><input id="t-pid-m" value="1" type="number"></div>
        <div class="field"><label>商品名称</label><input id="t-pname-m" value="演示商品"></div>
        <div class="field"><label>出行/入住日期</label><input id="t-date-m" type="date" value="${d1}"></div>
      </div></details>`:'';
    b.innerHTML=`<div class="card">
      <h2>① 确认订单 <span class="api-tag">POST /api/v1/orders</span></h2>
      <p class="desc">核对商品信息，确认后系统将实时校验库存并创建订单。</p>
      ${reuse}
      <div class="co-line" style="border:1px solid var(--line);border-radius:12px;padding:14px;gap:14px;display:flex;align-items:center">
        ${thumb}
        <div style="flex:1">
          <div style="font-size:15px;font-weight:700;margin-bottom:4px">${esc(pname)}</div>
          <div class="sub" style="font-size:12px;color:var(--muted)">${esc(typeLabel)} · ${pre&&CTX.plan?'来自 AI 行程':'手动填写'} · ${esc(d1)}${ptype==='hotel_room'?' 至 '+esc(d2):''}</div>
          <div style="margin-top:7px"><span class="tag">真实库存校验</span><span class="tag">价格以服务端为准</span></div>
        </div>
      </div>
      <div class="note" style="margin-top:12px">下单后订单号、应付金额会自动写入顶部状态条，供支付、退款、控制台各环节联动使用。</div>
      ${hidden}${manual}
      <div class="actions"><button class="btn" id="t-submit">确认下单 →</button></div>
      <div id="t-resp"></div></div>`;
    document.getElementById('t-submit').onclick=()=>{
      // 手动模式：把手填值同步回隐藏字段
      const pm=document.getElementById('t-pid-m');
      if(pm){document.getElementById('t-type').value=document.getElementById('t-type-m').value;
        document.getElementById('t-pid').value=pm.value;
        document.getElementById('t-pname').value=document.getElementById('t-pname-m').value;
        document.getElementById('t-date').value=document.getElementById('t-date-m').value;
        trade.preset=null;}
      createOrder();
    };
    if(reuse)document.getElementById('t-reuse').onclick=reuseCtxProduct;
    fillTradeCoupons();
  } else if(trade.step===2){
    b.innerHTML=`<div class="card">
      <h2>② 选择支付方式 <span class="api-tag">POST /api/v1/orders/${trade.orderId}/pay</span></h2>
      <div class="checkout">
        <div>
          <div class="pay-methods">
            <div class="pay-opt sel" data-pm="alipay" onclick="selectPayMethod('alipay',this)">
              <div class="pico ali">支</div><div><div class="pname">支付宝</div><div class="pdesc">推荐使用 · 安全快捷</div></div><div class="pcheck">✓</div></div>
            <div class="pay-opt" data-pm="wechat" onclick="selectPayMethod('wechat',this)">
              <div class="pico wx">微</div><div><div class="pname">微信支付</div><div class="pdesc">用微信扫码完成付款</div></div><div class="pcheck">✓</div></div>
            <div class="pay-opt" data-pm="unionpay" onclick="selectPayMethod('unionpay',this)">
              <div class="pico union">银</div><div><div class="pname">银联在线</div><div class="pdesc">支持各大银行卡</div></div><div class="pcheck">✓</div></div>
          </div>
          <input type="hidden" id="t-paymethod" value="alipay">
          <input type="hidden" id="t-client" value="web">
          <div class="note" style="margin-top:12px">演示环境不会真实扣款：确认后将生成一个支付单并模拟渠道回调，订单状态与积分会真实落库。</div>
          <div class="actions"><button class="btn" id="t-submit">确认支付 →</button></div>
        </div>
        <div style="background:#fafbff;border:1px solid var(--line);border-radius:13px;padding:18px;height:max-content">
          <div class="co-line"><span class="k">订单号</span><span class="v">#${trade.orderId}</span></div>
          <div class="co-line"><span class="k">商品</span><span class="v" style="max-width:170px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(pname)}</span></div>
          <div class="co-total"><span>应付金额</span><b>¥${Number(trade.amount||0).toFixed(2)}</b></div>
        </div>
      </div>
      <div id="t-resp"></div></div>`;
    document.getElementById('t-submit').onclick=startPay;
  } else if(trade.step===3){
    b.innerHTML=`<div class="card">
      <h2>③ 支付处理中 <span class="api-tag">POST /api/v1/payments/callback</span></h2>
      <div class="pay-progress">
        <div class="spin"></div>
        <h3>正在跳转支付平台…</h3>
        <p>支付单 ${esc(trade.paymentNo)} · 金额 ¥${Number(trade.amount||0).toFixed(2)}</p>
        <div style="margin-top:22px;display:flex;gap:10px;justify-content:center;flex-wrap:wrap">
          <button class="btn" id="t-submit">✓ 我已完成付款</button>
          <button class="btn ghost" onclick="simulatePayFail()">模拟支付失败</button>
        </div>
        <input type="hidden" id="t-cbstatus" value="success">
        <input type="hidden" id="t-cbmethod" value="${esc(trade.payMethod||'alipay')}">
        <div class="note" style="margin-top:16px">点击"我已完成付款"即模拟支付渠道回调成功（含签名校验），订单将置为已支付并同步积分。</div>
      </div>
      <div id="t-resp"></div></div>`;
    document.getElementById('t-submit').onclick=payCallback;
  } else {
    const paid=CTX.paid!==false;
    // 刷新页面或从状态条跳转时 trade 可能为空，统一用 CTX 兜底
    const oid=trade.orderId||CTX.orderId;
    const orderNo=trade.orderNo||CTX.orderNo||('#'+oid);
    const paymentNo=trade.paymentNo||CTX.paymentNo||'-';
    const payMethod=trade.payMethod||CTX.payMethod||'alipay';
    const amount=trade.amount!=null?trade.amount:CTX.amount;
    b.innerHTML=`<div class="card">
      <h2>④ 支付完成 · 电子凭证 <span class="api-tag">GET /api/v1/orders/${oid}</span></h2>
      <div class="ticket">
        <div class="ticket-top"><div class="tk-ico">🎫</div><div><h3>云游旅行 · 出行凭证</h3><p id="v-pname">${esc(pname)}</p></div></div>
        <div class="ticket-body">
          <div style="text-align:center;margin-bottom:12px"><span class="ok-badge" id="v-status">✓ ${paid?'支付成功':'订单已生成'}</span></div>
          <div class="co-line"><span class="k">订单编号</span><span class="v" id="v-orderno">${esc(orderNo)}</span></div>
          <div class="co-line"><span class="k">支付单号</span><span class="v" id="v-paymentno" style="font-size:11px">${esc(paymentNo)}</span></div>
          <div class="co-line"><span class="k">支付方式</span><span class="v" id="v-paymethod">${esc(PAY_LABEL[payMethod]||payMethod||'支付宝')}</span></div>
          <div class="co-line"><span class="k">出行日期</span><span class="v" id="v-traveldate">${esc(d1)}</span></div>
          <div class="co-line"><span class="k">实付金额</span><span class="v" id="v-amount" style="color:var(--price,#e11d48);font-size:17px">¥${Number(amount||0).toFixed(2)}</span></div>
          <div class="barcode"></div>
          <div style="text-align:center;font-size:10px;color:var(--muted)" id="v-code">${esc(orderNo)}</div>
        </div>
        <div class="ticket-foot">本凭证由云游旅行平台生成 · 可在"售后退款"中申请退订</div>
      </div>
      <div class="actions" style="justify-content:center;margin-top:18px">
        <button class="btn" id="t-goto-guide" style="background:#0d9488">🧭 给这趟行程找个真人导游</button>
        <button class="btn ghost" id="t-goto-refund">申请退款</button>
        <button class="btn ghost" id="t-goto-coupons">去领券中心</button>
        <button class="btn ghost" id="t-goto-console">接口调试</button>
        <button class="btn gray" id="t-again">再演示一次</button>
      </div>
      <div id="t-resp" style="margin-top:14px"></div></div>`;
    document.getElementById('t-submit')?.remove();
    document.getElementById('t-resp').innerHTML=`<div class="note" style="text-align:center;color:#1a7f37">订单、支付单与金额已进入全站状态条，可继续退款、找导游或在控制台调试，无需重新填参数。</div>`;
    // 从后端拉真实订单详情回填凭证，确保刷新/跳转后显示的是落库数据
    if(oid)loadVoucherDetail(oid);
    document.getElementById('t-goto-guide').onclick=()=>{switchPanel('guides');loadGuides();loadMyBookings();toast('已带入当前城市，挑一位导游吧');};
    document.getElementById('t-goto-refund').onclick=gotoRefundWithOrder;
    document.getElementById('t-goto-coupons').onclick=()=>{switchPanel('coupons');toast('已打开领券中心');};
    document.getElementById('t-goto-console').onclick=()=>openConsoleFor('/api/v1/orders/{orderId}');
    document.getElementById('t-again').onclick=()=>{trade={step:1,orderId:null,items:[],paymentNo:null,amount:null,preset:null};setCtx({orderId:null,paymentNo:null,paid:false,refundId:null});renderTrade();};
  }
}
/* 用真实订单详情刷新电子凭证，避免刷新页面后显示 null / ¥0.00 */
async function loadVoucherDetail(oid){
  const r=await api(`/api/v1/orders/${oid}`);
  if(!r.ok||!r.data)return;
  const d=r.data;
  const set=(id,v)=>{const el=document.getElementById(id);if(el&&v!=null&&v!=='')el.textContent=v;};
  const allItems=d.items||[], first=allItems[0];
  if(first){
    if(allItems.length>1)set('v-pname',allItems.map(x=>x.productName).join(' + '));
    else set('v-pname',first.productName);
    const td=(first.travelTime||first.checkInDate||'').slice(0,10);
    if(td)set('v-traveldate',td);
  }
  set('v-orderno',d.orderNo||('#'+oid));
  set('v-code',d.orderNo||('#'+oid));
  if(d.payableAmount!=null)set('v-amount','¥'+Number(d.payableAmount).toFixed(2));
  const pay=(d.payments||[]).find(p=>p.statusCode==='success')||(d.payments||[])[0];
  if(pay){
    set('v-paymentno',pay.paymentNo||'-');
    set('v-paymethod',PAY_LABEL[pay.paymentMethodCode]||pay.paymentMethodCode||'支付宝');
    if(pay.paidAt)set('v-status','✓ 支付成功');
  }
  if(d.statusCode==='paid'||d.statusCode==='success')set('v-status','✓ 支付成功');
  trade.orderNo=d.orderNo||trade.orderNo;
  trade.amount=d.payableAmount!=null?d.payableAmount:trade.amount;
  setCtx({orderId:oid,amount:trade.amount,paymentNo:pay?pay.paymentNo:CTX.paymentNo,paid:true});
}
const PAY_LABEL={alipay:'支付宝',wechat:'微信支付',unionpay:'银联在线'};
function selectPayMethod(code,el){
  document.getElementById('t-paymethod').value=code;
  document.querySelectorAll('.pay-opt').forEach(x=>x.classList.remove('sel'));
  el.classList.add('sel');
}
async function simulatePayFail(){
  const s=document.getElementById('t-cbstatus');if(s)s.value='failed';
  await payCallback();
}

/* ==================== 图片匹配修正（覆盖上方旧版）：酒店不配图，景区精确匹配 ==================== */
/* 说明：旧版 spotPhoto 存在两个问题——① 酒店/机票等借用了景点图库；
   ② skyline/temple/oldstreet 轮换组混入 forbidden,且 CITY_STRONG 会覆盖已匹配的景点名，
      导致「北京饭店」「王府井酒店」等命中故宫图。此处重定义彻底修正。 */
const SCENIC_ALIAS = [
  ['panda',   ['熊猫','panda','竹子','成都大熊猫']],
  ['greatwall',['长城','八达岭','慕田峪','居庸关','司马台']],
  ['forbidden',['故宫','紫禁','博物院','颐和园','天坛','天安门','太和殿']],
  ['peak',    ['张家界','天门山','黄山','泰山','华山','峨眉','云海','乾坤','玻璃栈道','武陵源','石峰','山峰']],
  ['beach',   ['海滩','沙滩','亚龙湾','海棠湾','大东海','三亚湾','天涯海角','蜈支洲','西岛','椰','海滨','日出']],
  ['surf',    ['冲浪','潜水','海浪','玩海','水上','漂流']],
  ['coast',   ['鼓浪屿','海岛','海岸','海湾','屿','海边','海岸线']],
  ['karst',   ['桂林','阳朔','漓江','石林','喀斯特','九乡','西双版纳','山水']],
  ['lake',    ['西湖','洱海','滇池','千岛湖','太湖','湖光','湖畔','池塘','湖']],
  ['temple',  ['寺','庙','观音','灵隐','布达拉','佛','道观','教堂']],
  ['oldstreet',['古镇','古城','古街','宽窄','锦里','丽江','大理','周庄','乌镇','民居','村落','老街']],
  ['forest',  ['森林','雨林','植物园','竹海','林海','氧吧','热带天堂','绿道','森林公园']],
  ['mountain',['山','岭','九寨','黄龙','雪山','峡谷']]
];
const SCENIC_CITY={'三亚':'beach','厦门':'coast','青岛':'coast','杭州':'lake','桂林':'karst',
  '张家界':'peak','成都':'panda','丽江':'oldstreet','大理':'lake','海南':'beach'};
const SAFE_GROUP={beach:['beach','coast'],coast:['coast','beach'],surf:['surf','beach'],
  mountain:['mountain','peak','forest'],peak:['peak','mountain'],lake:['lake','karst'],
  karst:['karst','lake','mountain'],panda:['panda','forest'],temple:['temple','oldstreet'],
  forbidden:['forbidden'],greatwall:['greatwall','mountain'],
  oldstreet:['oldstreet','temple'],forest:['forest','mountain']};
/* 城市真实地标图兜底：景点名没精确命中时，用该城市代表性真实景点图。
   彻底移除 SPOT_IMGS 的国外通用风景照（日本京都/泰国寺庙/意大利湖区），避免张冠李戴。*/
const CITY_REAL_LANDMARK={
  '三亚':'/images/scenic/map0001.jpg',       // 亚龙湾
  '云南':'/images/scenic/map0009.jpg',       // 丽江古城
  '大理':'/images/scenic/map0007.jpg', '丽江':'/images/scenic/map0009.jpg',
  '厦门':'/images/scenic/scenicreal0012.jpg',// 鼓浪屿
  '张家界':'/images/scenic/map0019.jpg',     // 张家界国家森林公园
  '成都':'/images/scenic/map0024.jpg',       // 熊猫基地
  '杭州':'/images/scenic/map0029.jpg',       // 西湖
  '武汉':'/images/scenic/scenicreal0016.jpg',// 黄鹤楼
  '北京':'/images/scenic/scenicreal0001.jpg',// 故宫
  '西安':'/images/scenic/scenicreal0029.jpg',// 大唐不夜城
  '上海':'/images/scenic/scenicreal0009.jpg',// 东方明珠
  '桂林':'/images/scenic/scenicreal0021.jpg',// 象鼻山
  '广州':'/images/scenic/scenicreal0018.jpg',// 广州塔
  '南京':'/images/scenic/scenicreal0010.jpg',// 中山陵
  '苏州':'/images/scenic/scenicreal0032.jpg',// 拙政园
  '重庆':'/images/scenic/scenicreal0024.jpg',// 武隆天生三桥
  '青岛':'/images/scenic/scenicreal0036.jpg',// 崂山
  '长沙':'/images/scenic/scenicreal0037.jpg' // 橘子洲
};
function spotPhoto(name,city,type){
  // ① 类型闸门：只有景点(scenic)才配图；酒店/机票/火车/接送一律无图
  const t=String(type||'');
  if(t && t!=='scenic' && t!=='scenic_ticket') return '';
  // ② 酒店特征词兜底拦截：即使调用方误传 scenic，酒店名也不配图
  const nm=String(name||'');
  if(/酒店|大床房|双床房|房型|客栈|民宿|迎宾馆|宾馆|度假村|套房|标间|饭店/.test(nm)) return '';
  // ③ 精确地标图优先：产品名通常是「故宫博物院-成人票」，先还原成景点名。
  const exact=window.SCENIC_PHOTO_BY_NAME||{};
  const exactNames=[
    nm,
    nm.split(/[-－—（(]/)[0].trim(),
    nm.replace(/[（(].*?[)）]/g,'').trim()
  ];
  for(const candidate of exactNames){
    if(exact[candidate])return exact[candidate];
  }
  // ③b 核心词模糊匹配：景点名含真实图库景点名（互为子串，去景区/公园等后缀）→ 用该真实图。
  //     例「青羊宫」「文殊院」「都江堰风景区」都能对上，杜绝落到国外通用图。
  const clean=String(city||'').replace(/[市省]$/,'');
  const norm=s=>String(s||'').replace(/景区|风景区|风景名胜区|旅游区|公园$|历史文化区|历史文化街区/g,'').trim();
  const core=norm(exactNames[1]||nm);
  if(core.length>=2){
    for(const k of Object.keys(exact)){
      const nk=norm(k);
      if(nk.length>=2&&(core.indexOf(nk)>=0||nk.indexOf(core)>=0))return exact[k];
    }
  }
  // ④ 城市真实图兜底：城市有真实地标就用它，保证「同城不串图、跨国不出现」。
  if(CITY_REAL_LANDMARK[clean])return CITY_REAL_LANDMARK[clean];
  // ⑤ 无精确图、无城市图 → 不配图（宁缺勿错，绝不退回日本京都/泰国寺庙/意大利湖区等国外通用图）。
  return '';
}

/* 行程卡片配图：按「当天标题/文字点名的景点」匹配真实图库，
   不再盲取第一个 scenic 商品——AI 常把凑数商品（如熊猫那天塞都江堰票）放前面，
   导致配图跟当天内容不符、多天配图重复。 */
function pickDayPhoto(day,city){
  const exact=window.SCENIC_PHOTO_BY_NAME||{};
  const bad=/酒店|大床房|双床房|房型|客栈|民宿|迎宾馆|宾馆|度假村|套房|标间/;
  const title=String(day&&day.title||'').replace(/^第?\s*\d+\s*天[\s:：·—\-]*/,'').trim();
  const slots=[day&&day.morning,day&&day.afternoon,day&&day.evening].filter(Boolean).join(' ');
  const recs=(day&&day.recommendations||[])
    .filter(x=>x&&/scenic|景点|attraction/i.test(String(x.type||'')))
    .map(x=>String(x.name||''));
  // 图库核心词索引：'都江堰景区'→'都江堰'、'成都大熊猫繁育研究基地'→'熊猫'
  const coreIndex=[];
  for(const k of Object.keys(exact)){
    const c=k.replace(/^(成都|杭州|三亚|厦门|桂林|张家界|云南|北京|上海|武汉|青岛|南京|苏州)/,'')
             .replace(/(景区|风景区|风景名胜区|公园|基地|历史文化街区|古建筑群)$/,'');
    if(c.length>=2)coreIndex.push([c,exact[k]]);
    if(/熊猫|大熊猫/.test(k))coreIndex.push(['熊猫',exact[k]]);
  }
  const matchPhoto=s=>{
    const clean=String(s||'').split(/[-－—（(·【】]/)[0].trim();
    if(!clean||bad.test(clean))return '';
    if(exact[clean])return exact[clean];
    for(const [core,url] of coreIndex){if(core.length>=2&&clean.indexOf(core)>=0)return url;}
    return '';
  };
  // 优先级：当天的主题标题 > 上午/下午/晚上文字里的景点 > 商品名
  const textSpots=[];
  const re=/[\u4e00-\u9fa5A-Za-z0-9]{2,16}(?:景区|公园|博物馆|古镇|老街|基地|寺|湖|山|塔|广场|步行街|水利工程|古街)/g;
  let m;
  while((m=re.exec(title+' '+slots))){textSpots.push(m[0]);}
  for(const c of [title,...textSpots,...recs]){
    const p=matchPhoto(c);
    if(p)return p;
  }
  // 最后退回原逻辑（别名/城市兜底）
  return spotPhoto(title||recs[0]||'',city||'','scenic');
}


/* ==================== 站内通知铃铛 ==================== */
(function initNoti(){
  if(typeof window.initNotifyBell!=='function') return;
  window.initNotifyBell({
    theme:'light',
    token:()=>authToken(),
    onOpen:(target)=>{
      const t=String(target||'');
      if(t.indexOf('#')===0){
        const panel=t.slice(1).split(':')[0];
        if(typeof switchPanel==='function') switchPanel(panel);
        if(panel==='guides'&&t.indexOf(':')>0&&typeof window.openGuideChat==='function'){
          const bid=Number(t.split(':')[1]); if(bid) window.openGuideChat(bid);
        }
      }
    }
  });
})();

/* ==================== 支付宝 return_url 回来后自动进入电子凭证 ====================
   沙箱支付成功后跳 /?voucher=<orderId>，这里恢复状态并直接渲染凭证，
   同时延迟复查订单（异步 notify 可能比 return 晚到账）。 */
(function openVoucherFromReturn(){
  try{
    const params=new URLSearchParams(location.search);
    const oid=Number(params.get('voucher')||0);
    if(!oid) return;
    // 清掉 URL 参数，避免刷新时重复触发
    try{ history.replaceState(null,'',location.pathname); }catch(e){}
    // 恢复全局交易状态，确保凭证显示落库数据
    CTX.orderId=oid; CTX.paid=true;
    trade.orderId=oid; trade.step=4;
    setCtx({orderId:oid,paid:true});
    setFlow('pay');
    switchPanel('trade');
    // 延迟复查：notify 可能稍晚入账，届时刷新凭证上的支付状态
    setTimeout(()=>{ if(typeof loadVoucherDetail==='function') loadVoucherDetail(oid); },2500);
  }catch(e){ console.warn('凭证跳转失败',e); }
})();

/* ==================== 移动端默认入口 ====================
   窄屏进入独立首页；支付宝回跳带 voucher 时让凭证页优先，不抢跳转。 */
(function mobileEntry(){
  try{
    if(window.innerWidth>820)return;
    if(new URLSearchParams(location.search).get('voucher'))return;
    switchPanel('home');
  }catch(e){ console.warn('移动端入口失败',e); }
})();
