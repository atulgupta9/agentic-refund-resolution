/* Render loop, event routing and start-up. Load LAST among app scripts. */
function rerenderIfOrders(){if(S.role==='customer'&&S.view==='orders')render()}
function rerenderHeader(){const h=$('#app header.hdr');if(h&&S.role==='customer'){const d=document.createElement('div');d.innerHTML=header();h.replaceWith(d.querySelector('header'));bindBell()}}

/* ============================== render + events ============================== */
function render(){
  $('#roleC').setAttribute('aria-pressed',S.role==='customer');$('#roleS').setAttribute('aria-pressed',S.role==='supervisor');
  const app=$('#app');
  if(S.role==='supervisor'){app.innerHTML=consoleView();return}
  app.innerHTML=header()+(S.view==='chat'?chatPage():ordersPage())+footer();
  bindBell();
  if(S.view==='chat'){refreshChat()}
}

document.addEventListener('click',e=>{
  const t=e.target.closest('[data-act],[data-chip]');
  if(!e.target.closest('#bellPanel')&&!e.target.closest('#bellBtn')){const bp=$('#bellPanel');bp&&bp.classList.remove('open')}
  if(!t)return;
  if(t.dataset.chip!==undefined){const p=S.pending;if(!p)return;const o=p.opts[+t.dataset.chip];
    if(p.late){const c=p.c;S.pending=null;c.awaitPhoto=false;c.photos=1;c.evidenceReceived=true;c.status='pending_risk';c.hold='risk';
      pushMsg(c,'user',`<span class="photo"><span>${ic('img',20)}</span>IMG_3310.jpg</span>`);
      c.fraud=fraud({returns90:CUST.returns90,amount:c.item.price,cat:c.item.cat,cond:c.cond,photos:1,quality:'ok',reason:c.reason,missing:true,days:c.elig.days,win:c.elig.win});
      trace(c,'ML','Fraud score re-run after evidence',`score ${c.fraud.score} · band ${c.fraud.band}`);logAudit('Assistant','Evidence received from customer','Photo uploaded; score re-run',c);
      pushMsg(c,'bot','Thank you. I\'ve sent the photo to the reviewer. You\'ll hear back within 24 hours.',{});notify(c,'Photo received for '+c.id);S.notifs[0].read=true;renderBell();rerenderHeader();return}
    S.pending=null;if(o.up){/* upload handled by caller */}else pushMsg(p.c,'user',esc(o.label));p.res({v:o.v,label:o.label});refreshChat();return}
  const a=t.dataset.act,id=t.dataset.id;
  if(a==='todo'){e.preventDefault();toast('Not part of this prototype. Try Your Orders.');return}
  if(a==='home'||a==='noop'){e.preventDefault();return}
  if(a==='orders'){e.preventDefault();S.flow++;S.pending=null;S.view='orders';render();return}
  if(a==='chat'){openChat(id);return}
  if(a==='notif'){const n=S.notifs[+t.dataset.i];openChat(n.orderId);return}
  if(a==='human'){const c=caseOf(S.chatOrder);if(c){pushMsg(c,'sys','Connecting you to a team member');pushMsg(c,'bot','I\'ve shared the full case summary with a team member, so you won\'t need to repeat anything. They\'ll join this chat shortly.',{});trace(c,'HUMAN','Agent hand-off requested','Case summary attached · customer never repeats themselves');logAudit('Customer','Asked for a person','Hand-off with case summary',c)}return}
  if(a==='cv'){S.conView=t.dataset.v;render();return}
  if(a==='case'){S.conView='case';S.conCase=id;render();return}
  if(a==='approve'||a==='reject'||a==='evid'){decide(id,a);return}
  if(a==='rejshow'){$('#rejbox').hidden=false;return}
  if(a==='rejhide'){$('#rejbox').hidden=true;return}
});

render();
