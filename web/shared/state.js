/* Shared app state and small lookups. */
/* ============================== state ============================== */
const S={role:'customer',view:'orders',chatOrder:null,inject:false,cases:{},audit:[],notifs:[],flow:0,pending:null,typing:false,conView:'queue',conCase:null,seq:1800,tab:'orders'};
function toast(t){const e=$('#toast');e.textContent=t;e.classList.add('on');clearTimeout(toast.t);toast.t=setTimeout(()=>e.classList.remove('on'),2400)}
const ord=id=>ORDERS.find(o=>o.id===id);
const caseOf=id=>S.cases[id];
