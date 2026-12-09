'use strict';
// Daily research schedule health. Mirrors scanner/schedule_heartbeat.py evaluate():
// the saved summary is re-checked with this browser's clock, so an offline computer or a
// schedule that never fired appears as 漏跑 even when no new file was written.
const SCHEDULE_LABELS={COMPLETED:'已完成',PARTIAL:'部分完成',FAILED:'執行失敗',RUNNING:'執行中',STALLED:'疑似中斷',MISSED:'漏跑',WAITING_START:'等待開始',NEVER_RAN:'未有執行紀錄',NO_CALENDAR:'缺交易日曆',SKIPPED_MARKET_CLOSED:'休市略過',NOT_SET_UP:'未設定心跳'};
const SCHEDULE_ALERT=new Set(['MISSED','FAILED','STALLED','NO_CALENDAR','NEVER_RAN','NOT_SET_UP']);
function validSchedule(s){return !!s&&s.schema==='schedule-heartbeat-v1'&&s.order_authorized===false&&Array.isArray(s.runs)&&Array.isArray(s.calendar_years)&&Array.isArray(s.closed_dates)&&typeof s.config?.run_time==='string';}
function scheduleTzParts(ms,tz){const o={};for(const p of new Intl.DateTimeFormat('en-GB',{timeZone:tz,year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',hourCycle:'h23'}).formatToParts(new Date(ms)))o[p.type]=Number(p.value);return o;}
function scheduleSlot(y,m,d,cfg){const [h,mi]=cfg.run_time.split(':').map(Number),guess=Date.UTC(y,m-1,d,h,mi),p=scheduleTzParts(guess,cfg.timezone);const local=Date.UTC(p.year,p.month-1,p.day,p.hour,p.minute);return guess-(local-guess);}
function scheduleDayKey(y,m,d){return `${y}-${String(m).padStart(2,'0')}-${String(d).padStart(2,'0')}`;}
function scheduleTrading(y,m,d,s){if(!s.calendar_years.includes(y))return null;const wd=new Date(Date.UTC(y,m-1,d)).getUTCDay();return wd!==0&&wd!==6&&!s.closed_dates.includes(scheduleDayKey(y,m,d));}
function scheduleWalk(now,s,dir){const cfg=s.config,start=scheduleTzParts(now,cfg.timezone);for(let i=0;i<14;i++){const day=new Date(Date.UTC(start.year,start.month-1,start.day+dir*i)),y=day.getUTCFullYear(),m=day.getUTCMonth()+1,d=day.getUTCDate(),slot=scheduleSlot(y,m,d,cfg);if(dir<0?slot>now:slot<=now)continue;const t=scheduleTrading(y,m,d,s);if(t===null)return {missing:scheduleDayKey(y,m,d)};if(t)return {slot};}return {};}
function scheduleIso(ms){return new Date(ms).toISOString().replace('.000Z','Z');}
function scheduleLondon(ms){return ms?new Date(ms).toLocaleString('zh-HK',{timeZone:'Europe/London',month:'numeric',day:'numeric',weekday:'short',hour:'2-digit',minute:'2-digit',hourCycle:'h23'})+' 倫敦':'未知';}
function evaluateSchedule(s,now=Date.now()){
  if(!validSchedule(s))return {state:'NOT_SET_UP',alert:true,message:'未找到排程心跳紀錄。電腦上的每日研究尚未接入心跳，無法確認排程有沒有跑。'};
  const cfg=s.config,runs=s.runs,last=scheduleWalk(now,s,-1),next=scheduleWalk(now,s,1).slot??null;
  if(last.missing)return {state:'NO_CALENDAR',alert:true,next,message:`缺少 ${last.missing.slice(0,4)} 年已核實交易日曆，無法判斷 ${last.missing} 是否應執行。`};
  if(!last.slot)return {state:runs.length?'WAITING_START':'NEVER_RAN',alert:!runs.length,next,message:'近兩週沒有需要執行的交易日。'};
  const slot=last.slot,label=scheduleLondon(slot),mine=runs.filter(r=>r.slot===scheduleIso(slot)),grace=cfg.start_grace_minutes*60000;
  if(!mine.length){if(now<slot+grace)return {state:'WAITING_START',alert:false,slot,next,message:`${label} 排程剛到時間，等待開始紀錄。`};return {state:runs.length?'MISSED':'NEVER_RAN',alert:true,slot,next,message:`${label} 應執行的研究排程沒有開始紀錄：電腦可能離線、休眠，或排程未觸發。`};}
  const run=mine[0],late=run.started_at&&Date.parse(run.started_at)>slot+grace?'（延遲開始）':'';
  if(run.status==='RUNNING'){const idle=now-Date.parse(run.last_beat_at);if(idle>cfg.stall_minutes*60000)return {state:'STALLED',alert:true,slot,next,run,message:`${label} 的執行已 ${Math.floor(idle/60000)} 分鐘沒有心跳，可能中斷或電腦離線。`};return {state:'RUNNING',alert:false,slot,next,run,message:`${label} 的研究正在執行${late}。`};}
  const text={COMPLETED:'已完成',PARTIAL:'部分完成，有角色未交齊',FAILED:'執行失敗',SKIPPED_MARKET_CLOSED:'標記為休市略過'}[run.status]??run.status;
  return {state:run.status,alert:run.status==='FAILED',slot,next,run,message:`${label} 的研究${text}${late}。`+(run.note?` 備註：${run.note}`:'')};
}
function scheduleMissed(s,now=Date.now()){if(!validSchedule(s))return [];const cfg=s.config,slots=s.runs.map(r=>r.slot).filter(Boolean),covered=new Set(slots),p=scheduleTzParts(now,cfg.timezone),out=[];if(!slots.length)return out;const first=Math.min(...slots.map(Date.parse));for(let i=0;i<10;i++){const day=new Date(Date.UTC(p.year,p.month-1,p.day-i)),y=day.getUTCFullYear(),m=day.getUTCMonth()+1,d=day.getUTCDate(),slot=scheduleSlot(y,m,d,cfg);if(first<slot&&slot+cfg.start_grace_minutes*60000<=now&&scheduleTrading(y,m,d,s)&&!covered.has(scheduleIso(slot)))out.push(scheduleDayKey(y,m,d));}return out;}
function renderScheduleStatus(){
  const host=document.querySelector('#scheduleStatus');if(!host)return;
  const s=window.OFFICE_SCHEDULE,ev=evaluateSchedule(s),missed=scheduleMissed(s),E=typeof escapeHTML==='function'?escapeHTML:x=>String(x);
  const tone=ev.alert?'alert':ev.state==='COMPLETED'?'ok':'pending',roles=Object.entries(ev.run?.roles??{});
  const roleText={OK:'完成',FAILED:'失敗',GAP:'有缺口'};
  const recent=(validSchedule(s)?s.runs:[]).slice(0,5).map(r=>`<li>${E(scheduleLondon(Date.parse(r.started_at)))} · ${E(SCHEDULE_LABELS[r.status]??r.status)}${r.host?` · ${E(r.host)}`:''}${r.note?` · ${E(r.note)}`:''}</li>`).join('');
  host.className='schedule-status '+tone;
  host.innerHTML=`<div class="schedule-main"><span class="schedule-badge">${ev.alert?'⚠ ':''}${E(SCHEDULE_LABELS[ev.state]??ev.state)}</span><div><strong>每日 13:30（倫敦）研究排程</strong><p>${E(ev.message)}</p></div></div>`
    +(missed.length?`<p class="schedule-missed">近 10 日漏跑交易日：${E(missed.join('、'))}</p>`:'')
    +`<details class="schedule-details"><summary>排程細節</summary><p>下一次排程：${E(scheduleLondon(ev.next))}${validSchedule(s)?` · 狀態檔更新：${E(scheduleLondon(Date.parse(s.generated_at)))}`:''}</p>`
    +(roles.length?`<p>本次角色心跳：${roles.map(([k,v])=>E(k)+' '+E(roleText[v.status]??v.status)).join(' · ')}</p>`:'')
    +(recent?`<ul>${recent}</ul>`:'')
    +`<p>判斷：開始後 ${validSchedule(s)?s.config.start_grace_minutes:60} 分鐘內未有紀錄即標為漏跑；執行中超過 ${validSchedule(s)?s.config.stall_minutes:180} 分鐘無心跳標為疑似中斷。此頁以瀏覽器時間重新核對，電腦離線時不會有新紀錄，因此會顯示漏跑。只反映執行狀態，不代表研究結論或交易批准。</p></details>`;
}
function reloadScheduleStatus(){
  const previous=window.OFFICE_SCHEDULE,script=document.createElement('script');script.src='schedule-status-data.js?schedule='+Date.now();
  script.onload=()=>{if(window.OFFICE_SCHEDULE!==undefined&&!validSchedule(window.OFFICE_SCHEDULE))window.OFFICE_SCHEDULE=previous;script.remove();renderScheduleStatus();};
  script.onerror=()=>{window.OFFICE_SCHEDULE=previous;script.remove();renderScheduleStatus();};document.head.appendChild(script);
}
if(typeof document!=='undefined'&&document.querySelector('#scheduleStatus')){
  renderScheduleStatus();
  document.querySelector('#officeRefreshBtn')?.addEventListener('click',reloadScheduleStatus);
  setInterval(()=>{if(!document.hidden)reloadScheduleStatus();},60000);
}
if(typeof module!=='undefined')module.exports={evaluateSchedule,scheduleMissed,validSchedule};
