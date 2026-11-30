function notify(c,text){S.notifs.unshift({text,orderId:c.orderId,t:nowT(),read:false});const b=$('#bellBadge');renderBell()}

function statusTag(c){
  if(!c)return '';
  const m={pending_approval:['warn','Return under review. Waiting for supervisor approval (refund above ₹5,000).'],pending_risk:['warn','Return under review. A specialist will get back to you within 24 hours.'],
   evidence:['info','Action needed: the reviewer asked for one more photo.'],approved:['ok',`Return approved. ${c.resolution==='credit'?'Store credit':c.resolution==='exchange'?'Exchange':'Refund of '+inr(c.amount)} ${c.resolution==='exchange'?'booked':'initiated'}.`],
   refund_pending:['warn','Return approved. Refund is pending with our payments partner; we are retrying automatically.'],rejected:['bad','Return not approved after review. You can ask for a second review.']};
  const x=m[c.status];if(!x)return '';return `<div class="retstat ${x[0]}">${ic(x[0]==='ok'?'check':x[0]==='bad'?'x':'clock',16)}<span>${x[1]}</span></div>`;
}

function renderBell(){
  const bp=$('#bellPanel');if(!bp)return;
  bp.innerHTML=S.notifs.length?S.notifs.map((n,i)=>`<button data-act="notif" data-i="${i}"><b>${n.text}</b><div class="t">${n.t} · ${n.orderId}</div></button>`).join(''):'<div style="padding:12px;color:var(--muted)">No notifications yet.</div>';
}

function bindBell(){renderBell();const b=$('#bellBtn');if(b)b.onclick=e=>{e.stopPropagation();$('#bellPanel').classList.toggle('open');S.notifs.forEach(n=>n.read=true);}}
