/* ---- finalize: money + pickup + restock, after auto path or after supervisor approval ---- */
function resultCard(c,how){
  const it=c.item,pend=c.refundState==='pending';
  const money=c.resolution==='exchange'?'Replacement ships after pickup':c.resolution==='credit'?`${inr(c.amount)} store credit added to your account`:`${inr(c.amount)} to your ${CUST.pay} account`;
  const when=c.resolution==='refund'?(pend?'Pending. Our payments partner is slow to respond. We are retrying automatically and you do not need to do anything.':'Confirmed now. Usually reaches your bank in 2 to 5 business days.'):c.resolution==='credit'?'Available immediately':'Within 3 working days of pickup';
  return `<div class="rcard ${pend?'warn':'ok'}"><div class="rh">${ic(pend?'clock':'check',18)}${pend?'Return approved. Refund is pending':how==='sup'?'Approved by our team':'Return approved'}</div><div class="rb"><p>${pend?`Your return is valid. We could not reach the payments partner just now. Your request is saved and we will retry; you won't be charged or refunded twice.`:how==='sup'?`A supervisor reviewed and approved your return, ${CUST.first}.`:`All set, ${CUST.first}. Your return is valid and your ${c.resolution==='refund'?'refund is on its way':'request is confirmed'}.`}</p>
   <dl><dt>${c.resolution==='refund'?'Refund':c.resolution==='credit'?'Store credit':'Exchange'}</dt><dd>${money}</dd><dt>When</dt><dd>${when}</dd><dt>${c.mode==='store'?'Drop-off':'Pickup'}</dt><dd>${c.pickup==='pending'?'<span class="spin" style="display:inline-block;vertical-align:middle;margin-right:6px"></span>Booking…':c.slot+(c.mode==='store'?'':' · booked')}</dd><dt>Return ID</dt><dd>${c.id}</dd><dt>Policy</dt><dd>${c.elig.clause}</dd></dl>
   <p style="margin:6px 0 0;color:var(--muted)">${['Fashion','Footwear'].includes(it.cat)?'Keep the tags attached and pack it in the original bag or box.':'Pack it with all accessories in the original box.'}</p></div></div>`;
}
async function finalize(c,viaSup){
  const how=viaSup?'sup':'auto';
  c.pickup='pending';
  if(c.resolution==='refund'||c.resolution==='credit'){
    if(S.inject&&c.resolution==='refund'){
      S.inject=false;$('#inject').value='normal';
      trace(c,'API','Payments · refund attempt 1',`POST /payments/refunds · Idempotency-Key ${c.id.toLowerCase()}-1 · timeout after 8 s`);
      trace(c,'CODE','Retry with backoff','attempt 2 in 2 s · same idempotency key, so no duplicate refund');
      c.status='refund_pending';c.refundState='pending';
      logAudit('System','Payments API timed out','Refund held as pending; retrying with idempotency key',c);
      pushMsg(c,'bot','',{wide:true,id:'res',fn:cc=>resultCard(cc,how)});
      notify(c,'Return '+c.id+' approved. Refund pending');
      setTimeout(async()=>{
        trace(c,'API','Payments · refund attempt 3','200 · refund RFD-'+c.id.slice(4)+' · status processing');
        c.refundState='ok';c.status='approved';logAudit('System','Refund issued after retry','Single refund, idempotent',c);
        pushMsg(c,'bot','Good news: the refund went through on retry. '+inr(c.amount)+' is on its way to your '+CUST.pay+' account.',{});
        notify(c,'Refund of '+inr(c.amount)+' confirmed for '+c.id);
        if(S.chatOrder===c.orderId)refreshChat();rerenderIfOrders();
      },4500);
    }else{
      trace(c,'API',c.resolution==='credit'?'Store credit issued':'Payments · refund',c.resolution==='credit'?'POST /payments/credits · 201':`POST /payments/refunds · 201 · Idempotency-Key ${c.id.toLowerCase()}-1 · ${inr(c.amount)}`);
      c.refundState='ok';c.status='approved';
      pushMsg(c,'bot','',{wide:true,id:'res',fn:cc=>resultCard(cc,how)});
    }
  }else{
    c.status='approved';trace(c,'API','Exchange order created','POST /oms/exchanges · 201');pushMsg(c,'bot','',{wide:true,id:'res',fn:cc=>resultCard(cc,how)});
  }
  logAudit(viaSup?SUP.name:'Assistant',viaSup?'Approved and executed':'Auto-resolved within authority',`${c.resolution} ${inr(c.amount)}`,c);
  const grade=c.reason==='defective_damaged'?'refurbish':'resell';
  trace(c,'API','Pickup booking (async)',c.mode==='store'?'Store drop code generated':'POST /logistics/pickups · 202 pending → booked');
  trace(c,'API','Restock grade to warehouse',`POST /wms/restock-grade · ${grade}`);
  rerenderIfOrders();rerenderHeader();
  await sleep(1800);c.pickup='booked';if(S.chatOrder===c.orderId)refreshChat();
}
