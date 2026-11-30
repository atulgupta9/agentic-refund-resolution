/* ============================== helpers ============================== */
const MON=['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'],DAY=['Sun','Mon','Tue','Wed','Thu','Fri','Sat'];
const ud=s=>{const [y,m,d]=s.split('-').map(Number);return new Date(Date.UTC(y,m-1,d))};
const addDays=(s,n)=>{const d=ud(s);d.setUTCDate(d.getUTCDate()+n);return d.toISOString().slice(0,10)};
const diffDays=(a,b)=>Math.round((ud(b)-ud(a))/864e5);
const fd=s=>{const d=ud(s);return d.getUTCDate()+' '+MON[d.getUTCMonth()]+' '+d.getUTCFullYear()};
const fds=s=>{const d=ud(s);return d.getUTCDate()+' '+MON[d.getUTCMonth()]};
const fdw=s=>{const d=ud(s);return DAY[d.getUTCDay()]+', '+d.getUTCDate()+' '+MON[d.getUTCMonth()]};
const inr=n=>'₹'+Number(n).toLocaleString('en-IN');
const esc=t=>String(t).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
const $=s=>document.querySelector(s);
let clock=10*60+42;
const tick=n=>{clock+=n||1;return String(Math.floor(clock/60)).padStart(2,'0')+':'+String(clock%60).padStart(2,'0')};
const nowT=()=>String(Math.floor(clock/60)).padStart(2,'0')+':'+String(clock%60).padStart(2,'0');
