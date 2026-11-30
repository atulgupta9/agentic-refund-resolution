/* ============================== supervisor console ============================== */
function queueCases(){return Object.values(S.cases).filter(c=>['pending_approval','pending_risk'].includes(c.status))}
function allHandled(){return Object.values(S.cases).filter(c=>c.decision)}
function consoleView(){
  const q=queueCases(),ap=q.filter(c=>c.hold==='approval').length,rk=q.filter(c=>c.hold==='risk').length;
  const nav=(id,label,icn,cnt)=>`<button data-act="cv" data-v="${id}" ${S.conView===id||(id==='queue'&&S.conView==='case')?'aria-current="true"':''}>${ic(icn,18)}${label}${cnt?`<span class="cnt">${cnt}</span>`:''}</button>`;
  let main='';
  if(S.conView==='case')main=caseView(S.cases[S.conCase]);
  else if(S.conView==='audit')main=auditView();
  else main=queueView(q,ap,rk);
  return `<div class="con"><aside class="cside"><a class="logo" href="#" data-act="noop"><span class="mark">${ic('store',16)}</span><span>cartnova<small>Operations</small></span></a><div class="lbl">Returns</div>${nav('queue','Approvals and reviews','list',q.length)}${nav('audit','Audit log','book',0)}<div class="lbl">Other</div><button data-act="todo">${ic('shield',18)}Fraud thresholds</button><button data-act="todo">${ic('store',18)}Policy versions</button>
   <div class="me"><b>${SUP.name}</b>${SUP.role}<br><span class="pill info" style="margin-top:6px">Admin permission</span></div></aside>
   <div class="cmain">${main}</div></div>`;
}
function queueView(q,ap,rk){
  const done=allHandled();
  return `<div class="ctop"><h1>Approvals and reviews</h1><span class="pill mute">${SUP.name} · ${SUP.role}</span></div>
  <div class="kpis"><div class="kpi"><span>Refunds above ₹5,000 waiting</span><b>${ap}</b></div><div class="kpi"><span>High-risk reviews waiting</span><b>${rk}</b></div><div class="kpi"><span>Oldest wait</span><b>${q.length?'6 min':'0 min'}</b></div><div class="kpi"><span>Decided this session</span><b>${done.length}</b></div></div>
  <div class="tblwrap"><table class="tbl"><thead><tr><th>Case</th><th>Item</th><th>Why a person is needed</th><th class="num">Amount</th><th>Risk</th><th>Target</th><th></th></tr></thead><tbody>
  ${q.length?q.map(c=>`<tr class="row" data-act="case" data-id="${c.orderId}"><td><b>${c.id}</b><br><span style="color:var(--muted)">${c.orderId}</span></td><td>${esc(c.item.name)}</td><td>${c.hold==='approval'?'<span class="pill warn">Refund above ₹5,000</span>':'<span class="pill bad">High-risk review</span>'}${c.evidenceReceived?' <span class="pill info">Evidence received</span>':''}</td><td class="num">${inr(c.amount)}</td><td><span class="pill ${c.fraud.band==='low'?'ok':c.fraud.band==='medium'?'warn':'bad'}">${c.fraud.band} · ${c.fraud.score}</span></td><td>${c.hold==='approval'?'4 working hours':'24 hours'}</td><td>${ic('chev',16)}</td></tr>`).join(''):`<tr><td colspan="7" style="padding:36px;text-align:center;color:var(--muted)">Nothing waiting. Switch to <b>Customer</b>, start a return on the ₹18,999 phone or the ₹6,499 cookware set, and it will appear here.</td></tr>`}
  </tbody></table></div>
  ${done.length?`<h3 style="margin:22px 0 8px;font-size:14px">Decided this session</h3><div class="tblwrap"><table class="tbl"><tbody>${done.map(c=>`<tr class="row" data-act="case" data-id="${c.orderId}"><td><b>${c.id}</b></td><td>${esc(c.item.name)}</td><td>${c.decision.label}</td><td class="num">${inr(c.amount)}</td><td>${ic('chev',16)}</td></tr>`).join('')}</tbody></table></div>`:''}`;
}
function caseView(c){
  const fr=c.fraud,it=c.item,e=c.elig,pend=['pending_approval','pending_risk'].includes(c.status);
  const bandCls=fr.band==='low'?'ok':fr.band==='medium'?'warn':'bad';
  const summary=`${CUST.first} (${CUST.id}) wants to return <b>${esc(it.name)}</b>, ${e.days} day${e.days===1?'':'s'} after delivery. Reason: <b>${REASONS[c.reason]}</b>${c.symptom?` (${esc(c.symptom.toLowerCase())})`:''}. ${c.photos?`${c.photos} photo${c.photos>1?'s':''} attached.`:'No photo supplied.'} Under policy ${e.version} (${e.clause}) the item ${e.result==='yes'?'is within the return window':'is outside it'}. Requested: <b>${c.resolution==='credit'?'store credit':c.resolution} ${inr(c.amount)}</b>. ${c.hold==='approval'?`This is above the ${inr(AUTH_LIMIT)} limit the agent may issue alone.`:`The risk check returned <b>${fr.band}</b> (${fr.score}), and high-risk cases are never auto-decided.`} Customer has ${CUST.returns90} return in the last 90 days.`;
  const dec=pend?`<div class="dec"><h3>Your decision</h3><p class="note" style="margin-top:0">${c.hold==='approval'?`Approving issues a ${inr(c.amount)} refund. The agent cannot do this alone. Your name is logged.`:`High-risk routing is overridden only by a named person. Your decision and reason are logged.`}</p>
    <div class="actions"><button class="btn brand" data-act="approve" data-id="${c.orderId}">${ic('check',16)}Approve ${c.resolution==='credit'?'store credit':'refund'} ${inr(c.amount)}</button>${c.hold==='risk'&&!c.evidenceReceived&&!c.evidenceReq?`<button class="btn" data-act="evid" data-id="${c.orderId}">Request more evidence</button>`:''}<button class="btn danger" data-act="rejshow" data-id="${c.orderId}">Reject</button></div>
    <div id="rejbox" hidden><label class="note" for="rrs">Reason (shown to the customer in plain words)</label><select id="rrs"><option value="">Choose a reason</option><option>We could not verify the problem from the information provided.</option><option>The item does not meet the condition required by our return policy.</option><option>This request is outside the return window for this item.</option></select><label class="note" for="rnote">Internal note</label><textarea id="rnote" rows="2" placeholder="Visible to supervisors only"></textarea><div class="actions"><button class="btn danger" data-act="reject" data-id="${c.orderId}">Confirm rejection</button><button class="btn ghost" data-act="rejhide">Cancel</button></div></div></div>`
   :`<div class="dec" style="border-color:var(--line)"><h3>Decision recorded</h3><p>${c.decision?`<span class="pill ${c.decision.cls}">${c.decision.label}</span> by ${SUP.name} at ${c.decision.t}`:'Closed'}</p>${c.decision&&c.decision.note?`<p class="note">${esc(c.decision.note)}</p>`:''}</div>`;
  return `<button class="back" data-act="cv" data-v="queue">${ic('left',16)}Back to queue</button>
  <div class="ctop"><h1>${c.id} · ${esc(it.name)}</h1><span class="pill ${c.hold==='approval'?'warn':'bad'}">${c.hold==='approval'?'Refund above ₹5,000':'High-risk review'}</span>${c.evidenceReceived?'<span class="pill info">Evidence received</span>':''}</div>
  <div class="cgrid"><div>
   <section class="csec"><h3>${ic('bot',16)}Case summary <span class="pill mute">written by the assistant</span></h3><div class="sum">${summary}</div></section>
   <section class="csec"><h3>Facts</h3><dl class="facts"><div><dt>Customer</dt><dd>${CUST.name} · ${CUST.id}</dd></div><div><dt>Order</dt><dd>${c.orderId}</dd></div><div><dt>Delivered</dt><dd>${fd(c.order.delivered)} (day ${e.days})</dd></div><div><dt>Amount</dt><dd>${inr(c.amount)} · ${CUST.pay}</dd></div><div><dt>Reason</dt><dd>${REASONS[c.reason]}</dd></div><div><dt>Condition declared</dt><dd>${c.cond||'-'}</dd></div><div><dt>Evidence</dt><dd>${c.photos?c.photos+' photo(s)':'None'}</dd></div><div><dt>Collection</dt><dd>${c.slot||'Not chosen'}</dd></div></dl></section>
   <section class="csec"><h3>Conversation</h3><div class="tx">${c.tr.filter(x=>x.k!=='sys'&&(x.html||x.fn)).map(x=>`<div class="${x.k==='user'?'u':''}"><b>${x.k==='user'?'Customer':'Assistant'}</b>${(x.fn?x.fn(c):x.html).replace(/<(?!\/?b>|br>)[^>]*>/g,' ').replace(/\s+/g,' ').slice(0,260)}</div>`).join('')}</div></section>
  </div><div>${dec}
   <section class="csec"><h3>${ic('shield',16)}Policy basis</h3><div class="quote" style="margin:0">“${e.text}”<code>${e.clause} · policy ${e.version} (order placed ${fd(c.order.placed)})</code></div></section>
   <section class="csec"><h3>${ic('alert',16)}Risk check <span class="pill ${bandCls}">${fr.band} · ${fr.score}</span></h3><div class="meter"><i style="left:${Math.round(fr.score*100)}%"></i></div><div class="scale"><span>0 low</span><span>0.35</span><span>0.65 high</span><span>1</span></div>
    <div style="margin-top:10px">${fr.parts.map(p=>`<div class="sig"><span>${p.l}</span><em>+${p.v.toFixed(2)}</em></div>`).join('')||'<p class="empty">No risk signals.</p>'}<div class="sig"><span>Base</span><em>${fr.base.toFixed(2)}</em></div></div><p class="note">Only the score and signals are visible to supervisors. Customers never see them.</p></section>
   <section class="csec"><h3>${ic('list',16)}Decision trace</h3>${c.trace.map(x=>`<div class="tr-i"><span class="act ${x.actor}">${x.actor}</span><div><b>${x.title}</b><span>${x.detail}</span></div></div>`).join('')}</section>
  </div></div>`;
}
function auditView(){
  return `<div class="ctop"><h1>Audit log</h1><span class="pill mute">who or what did each step</span></div><div class="tblwrap"><table class="tbl"><thead><tr><th>Time (IST)</th><th>Actor</th><th>Action</th><th>Detail</th><th>Case</th><th>Versions</th></tr></thead><tbody>${S.audit.length?S.audit.map(a=>`<tr><td>${a.t}</td><td><b>${a.actor}</b></td><td>${a.action}</td><td>${a.detail}</td><td>${a.case}</td><td style="color:var(--muted)">policy v3 · prompt v1.4 · model azure-openai</td></tr>`).join(''):'<tr><td colspan="6" style="padding:30px;text-align:center;color:var(--muted)">No events yet. Actions from both users appear here.</td></tr>'}</tbody></table></div>`;
}
async function decide(oid,kind){
  const c=S.cases[oid];if(!c)return;
  if(kind==='approve'){
    c.decision={label:'Approved',cls:'ok',t:tick(1),note:''};
    logAudit(SUP.name,c.hold==='risk'?'Overrode high-risk routing: approved':'Approved above-limit refund',`${inr(c.amount)} · policy ${c.elig.clause}`,c);
    trace(c,'HUMAN','Supervisor decision',`${SUP.name} approved ${inr(c.amount)} at ${nowT()}`);
    c.status='approved';c.hold=null;toast('Approved. The customer was notified.');
    pushMsg(c,'sys','Update from the CartNova returns team');
    await finalize(c,true);notify(c,'Return '+c.id+' approved. '+(c.resolution==='credit'?'Store credit':'Refund of '+inr(c.amount))+' on its way');
  }else if(kind==='reject'){
    const rs=$('#rrs').value;if(!rs){toast('Choose a reason first');return}
    c.decision={label:'Rejected',cls:'bad',t:tick(1),note:$('#rnote').value};
    logAudit(SUP.name,'Rejected return',rs,c);trace(c,'HUMAN','Supervisor decision',`${SUP.name} rejected: ${rs}`);
    c.status='rejected';c.hold=null;toast('Rejected. The customer was notified.');
    pushMsg(c,'sys','Update from the CartNova returns team');
    pushMsg(c,'bot',`<div class="rcard bad"><div class="rh">${ic('x',18)}We couldn't approve this return</div><div class="rb"><p>After reviewing your request, we are unable to approve a refund for this item.</p><p><b>Reason:</b> ${rs}</p><p style="margin:0;color:var(--muted)">If you think we've got this wrong, you can ask for a second review by a different team member.</p></div></div>`,{wide:true});
    notify(c,'Update on your return '+c.id);
  }else if(kind==='evid'){
    c.evidenceReq=true;c.status='evidence';c.hold=null;
    logAudit(SUP.name,'Requested more evidence','Clear photo of parcel and shipping label',c);trace(c,'HUMAN','Supervisor decision',`${SUP.name} requested more evidence`);
    pushMsg(c,'sys','Update from the CartNova returns team');
    pushMsg(c,'bot','To move this forward we need one more thing: a clear photo of the parcel and the shipping label as it arrived. You can add it here.',{});
    c.awaitPhoto=true;toast('Customer asked for a photo. Switch to Customer to upload it.');
    notify(c,'Action needed for return '+c.id+': add a photo');
  }
  S.conView='case';S.conCase=oid;render();
}
