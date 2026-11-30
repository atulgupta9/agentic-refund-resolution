/* ============================== customer: returns centre + chat ============================== */
function chatPage(){
  const o=ord(S.chatOrder),it=o.items[0],c=caseOf(o.id);
  const win=BASE_WIN[it.cat],close=addDays(o.delivered,win);
  return `<main class="wrap"><div class="crumbs"><a href="#" data-act="orders">Your Orders</a> › <b>Return or claim refund</b></div>
  <div class="rc"><aside class="side"><div class="card"><div class="thumb">${art(it.kind)}</div><h4>${it.name}</h4>
   <dl class="kv"><dt>Order</dt><dd>${o.id}</dd><dt>Delivered</dt><dd>${fd(o.delivered)}</dd><dt>Price</dt><dd>${inr(it.price)}</dd><dt>Paid via</dt><dd>${CUST.pay}</dd><dt>Seller</dt><dd>${it.seller}</dd></dl></div>
   <div class="card"><h4>How returns work</h4><ul class="ul"><li>Standard return window: ${win} days (until ${fds(close)})</li><li>Defective, damaged or wrong items: 30 days</li><li>Free pickup or drop at any of 140 stores</li><li>Refunds above ₹5,000 are checked by a person</li></ul></div>
   <button class="btn" data-act="orders">${ic('left',16)}Back to your orders</button></aside>
  <section class="chat" aria-label="Returns assistant"><div class="chat-h"><div class="av">${ic('bot',20)}</div><div class="t"><b>CartNova Returns Assistant<span class="ai">AI</span></b><span>Replies in seconds · a person can join any time</span></div><button class="btn" data-act="human">${ic('user',16)}Talk to a person</button></div>
   <div class="disc">${ic('info',16)}You are chatting with an AI assistant. It explains our policy, but money decisions follow fixed rules and, above ₹5,000, a person approves.</div>
   <div class="steps" id="steps"></div><div class="msgs" id="msgs" aria-live="polite"></div><div class="chips" id="chips"></div>
   <form class="inp" id="inpf"><input id="txt" autocomplete="off" aria-label="Type a message" placeholder="Type a message"><button class="send" aria-label="Send" type="submit">${ic('send',18)}</button></form></section>
</div></main>`;
}

const STEPS=['Tell us what happened','Check eligibility','Choose resolution','Confirm'];
function refreshChat(){
  const c=caseOf(S.chatOrder);if(!c||!$('#msgs'))return;
  $('#steps').innerHTML=STEPS.map((s,i)=>`<span class="s ${i+1<c.step?'done':i+1===c.step?'on':''}"><span class="n">${i+1<c.step?ic('check',12):i+1}</span>${s}</span>${i<3?'<span class="bar"></span>':''}`).join('');
  const m=$('#msgs');
  m.innerHTML=c.tr.map(x=>{
    if(x.k==='sys')return `<div class="m sys">${x.html}</div>`;
    const body=x.fn?x.fn(c):x.html;
    if(x.k==='user')return `<div class="m user"><div class="bub">${body}</div></div>`;
    return `<div class="m bot ${x.wide?'wide':''}"><div class="av">${ic('bot',16)}</div><div class="bub">${body}</div></div>`;
  }).join('')+(S.typing?`<div class="m bot"><div class="av">${ic('bot',16)}</div><div class="typing"><i></i><i></i><i></i></div></div>`:'');
  m.scrollTop=m.scrollHeight;
  const ch=$('#chips');
  if(S.pending&&S.pending.c===c){ch.innerHTML=S.pending.opts.map((o,i)=>`<button class="chip ${o.up?'up':''} ${o.pri?'pri':''}" data-chip="${i}">${o.up?ic('clip',14):''}${o.label}</button>`).join('')}else ch.innerHTML='';
}

function pushMsg(c,k,html,opt){c.tr.push({k,html,...(opt||{})});if(S.chatOrder===c.orderId&&S.role==='customer')refreshChat()}
async function bot(c,html,opt){const o=opt||{};if(o.d!==0){S.typing=true;refreshChat();await sleep(o.d||650);S.typing=false}pushMsg(c,'bot',html,o)}
function askUser(c,opts,mode){return new Promise(res=>{S.pending={c,opts,mode,res};refreshChat();$('#txt')&&$('#txt').focus()})}
function setStep(c,n){c.step=n;if(S.chatOrder===c.orderId)refreshChat()}
function say(c,html,o){return bot(c,html,o)}

function chipsFor(it){
  const r=[];if(['Fashion','Footwear'].includes(it.cat))r.push(['size_fit',REASONS.size_fit]);
  r.push(['defective_damaged',REASONS.defective_damaged],['not_as_described',REASONS.not_as_described],['wrong_item',REASONS.wrong_item],['item_missing',REASONS.item_missing],['changed_mind',REASONS.changed_mind],['other',REASONS.other]);
  return r.map(([v,l])=>({v,label:l}));
}
function mapReason(t){t=t.toLowerCase();
  if(/size|fit|tight|loose|small|big/.test(t))return 'size_fit';
  if(/defect|broken|damag|not work|stopped|flicker|crack|faulty/.test(t))return 'defective_damaged';
  if(/describ|photo|colou?r|different from/.test(t))return 'not_as_described';
  if(/wrong/.test(t))return 'wrong_item';
  if(/missing|empty|not inside|nothing/.test(t))return 'item_missing';
  if(/mind|don.t need|dont need|no longer|suit/.test(t))return 'changed_mind';return null}
const SYMPTOMS={Electronics:['Screen or display problem','Won\'t switch on','Battery or charging issue','Physical damage'],Home:['Broken or cracked','Not working as expected','Coating peeling'],Fashion:['Torn or stitching came apart','Stained or faded'],Footwear:['Sole or stitching came apart','Damaged on arrival'],Beauty:['Leaked or damaged','Skin reaction','Expired']};


function newCase(o,it){S.seq++;return {id:'RET-'+S.seq,orderId:o.id,order:o,item:it,reason:null,cond:null,photos:0,quality:'ok',symptom:'',status:'open',route:null,elig:null,fraud:null,resolution:null,slot:null,amount:it.price,trace:[],tr:[],step:1,pickup:'pending',refundState:null,createdAt:nowT(),notes:[],evidenceReq:false,decision:null}}

async function runFlow(o){
  const tok=++S.flow,it=o.items[0];const c=newCase(o,it);S.cases[o.id]=c;S.pending=null;
  const L=()=>{if(tok!==S.flow)throw 'abort'};
  const sayL=async(h,x)=>{L();await bot(c,h,x);L()};
  const ask=async(opts,mode)=>{L();const r=await askUser(c,opts,mode);L();return r};
  const userSays=t=>pushMsg(c,'user',esc(t));
  try{
    setStep(c,1);refreshChat();
    await sayL(`Hi ${CUST.first}, I'm CartNova's virtual assistant. I can help you return <b>${esc(it.name)}</b> from order <b>${o.id}</b>, delivered ${fd(o.delivered)}.<br>What went wrong?`,{d:500});
    trace(c,'API','Order lookup',`GET /oms/orders/${o.id} · 200 · 46 ms · payment token only`);
    let r=await ask(chipsFor(it),'reason');
    if(r.text){const m=mapReason(r.text);if(m){r={v:m}}else{await sayL('Thanks. Which of these is closest?',{d:400});r=await ask(chipsFor(it),'reason2');if(r.text)r={v:'other'}}}
    c.reason=r.v;
    trace(c,'LLM','Understood the reason',`reason_code = ${c.reason} · confidence 0.94 · prompt v1.4`);
    // follow-ups
    if(c.reason==='defective_damaged'){
      await sayL('Sorry to hear that. What is happening with it?',{d:450});
      const s=await ask((SYMPTOMS[it.cat]||['Not working']).map(x=>({v:x,label:x})),'symptom');c.symptom=s.label||s.text||'';c.cond='opened';
    }else if(c.reason==='item_missing'){
      await sayL('I\'m sorry about that. Was the parcel sealed when it arrived?',{d:450});
      const s=await ask([{v:'sealed',label:'Yes, it was sealed'},{v:'open',label:'It was already open'},{v:'unsure',label:'Not sure'}],'sealed');c.symptom='Parcel '+(s.label||'').toLowerCase();c.cond='unopened';
    }else if(c.reason==='wrong_item'){
      c.cond='unopened';
    }else{
      await sayL(['Fashion','Footwear'].includes(it.cat)?'Thanks. What is the condition of the item?':'Thanks. Has the item been opened or used?',{d:450});
      const opts=['Fashion','Footwear'].includes(it.cat)?[{v:'tags_intact',label:'Unused, tags attached'},{v:'tags_removed',label:'Tags removed'},{v:'worn',label:'Worn or washed'}]:[{v:'unopened',label:'Unopened and sealed'},{v:'opened',label:'Opened'},{v:'worn',label:'Used'}];
      const s=await ask(opts,'cond');c.cond=s.v||'opened';
    }
    // evidence
    if(['defective_damaged','item_missing','wrong_item','not_as_described'].includes(c.reason)){
      await sayL(c.reason==='item_missing'?'If you have a photo of the parcel and the shipping label, please add it. It helps us decide faster.':'A photo helps us verify this quickly. Please add one if you can.',{d:450});
      const p=await ask([{v:'photo',label:'Upload photo',up:true},{v:'skip',label:c.reason==='item_missing'?'I don\'t have a photo':'Skip for now'}],'photo');
      if(p.v==='photo'){c.photos=c.reason==='defective_damaged'?2:1;pushMsg(c,'user',`<span class="photo"><span>${ic('img',20)}</span>IMG_2841.jpg${c.photos>1?' · IMG_2842.jpg':''}</span>`);
        trace(c,'API','Photos stored',`${c.photos} file(s) · metadata ok · exif present`)}
      else trace(c,'CODE','No photo supplied',`photo_count = 0 · evidence flag set for the risk check`);
    }
    // checking
    setStep(c,2);
    const steps=['Looking up your order','Checking the return policy in force on your order date','Running a quick verification'];
    pushMsg(c,'bot','',{wide:true,id:'chk',fn:cc=>`<div class="rcard info"><div class="rb"><ul class="chk">${steps.map((s,i)=>`<li>${(cc.chk||0)>i?`<svg class="tick" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4">${IC.check}</svg>`:'<span class="spin"></span>'}${s}</li>`).join('')}</ul></div></div>`});
    c.chk=0;refreshChat();
    for(let i=1;i<=3;i++){await sleep(650);L();c.chk=i;refreshChat()}
    const e=evaluate(o,it,c.reason,c.cond,TODAY);c.elig=e;
    trace(c,'RULES','Eligibility',`${e.clause} · window ${e.win} d · day ${e.days} · ${e.result==='yes'?'eligible':'not eligible'}`);
    trace(c,'API','Policy index',`policy ${e.version} chosen by order date ${o.placed} · clause ${e.clause}`);
    const fr=fraud({returns90:CUST.returns90,amount:it.price,cat:it.cat,cond:c.cond,photos:c.photos,quality:c.quality,reason:c.reason,missing:c.reason==='item_missing',days:e.days,win:e.win});c.fraud=fr;
    if(e.result==='no'){
      c.status='ineligible';setStep(c,4);
      await sayL(`<div class="rcard bad"><div class="rh">${ic('x',18)}This item can't be returned for a refund</div><div class="rb"><p>${e.why==='window'?`It was delivered ${fd(e.deliveredOn)}. The return window ended on ${fd(e.closes)}.`:'The condition you described is not covered by our return policy.'}</p><div class="quote">“${e.text}”<code>${e.clause} · policy ${e.version}</code></div><p style="margin-top:10px">If you think this is wrong, a person can take a look. I'll share everything you told me so you don't have to repeat it.</p></div></div>`,{wide:true,d:500});
      trace(c,'RULES','Decision','Not eligible. Customer offered a person. No fraud score needed.');
      const x=await ask([{v:'human',label:'Ask a person to review',pri:true},{v:'back',label:'Back to my orders'}],'end');
      if(x.v==='human'){await sayL('Done. I\'ve passed your case with a full summary to our team. You\'ll hear back within 24 hours.',{d:400});logAudit('Assistant','Customer asked for review of a refusal','Not eligible: '+e.clause,c)}
      else toast('Back to orders');
      return;
    }
    trace(c,'ML','Fraud score',`score ${fr.score} · band ${fr.band} · thresholds low <0.35, high ≥0.65`);
    if(fr.band==='high'||CUST.returns90>=5){
      c.status='pending_risk';c.route='risk';setStep(c,4);c.hold='risk';
      trace(c,'RULES','Routing','High-risk band: never auto-decided. Sent to human review with case summary.');
      logAudit('Assistant','Case routed to human review','Risk band high ('+fr.score+')',c);
      await sayL(`<div class="rcard info"><div class="rh">${ic('clock',18)}Thanks, ${CUST.first}. Your request is with our team</div><div class="rb"><p>Because of the type of claim, a specialist needs to review it before we can confirm an outcome. I've shared everything you told me, so you won't need to repeat it.</p><dl><dt>Case ID</dt><dd>${c.id}</dd><dt>Next update</dt><dd>Within 24 hours, here and by email</dd></dl><p style="margin:0;color:var(--muted)">You can leave this chat. We'll notify you.</p></div></div>`,{wide:true,d:600});
      notify(c,'Your return request '+c.id+' is being reviewed');S.notifs[0].read=true;renderBell();rerenderHeader();
      return;
    }
    await sayL(`<div class="rcard ok"><div class="rh">${ic('check',18)}Good news: this item is eligible for return</div><div class="rb"><p>${e.clause==='RP-v3-DEF-01'?`Defective or damaged items can be returned within 30 days of delivery. You're on day ${e.days}.`:`You can return it within ${e.win} days of delivery. You're on day ${e.days}, and the window closes on ${fd(e.closes)}.`}</p><details><summary>Why this decision</summary><div class="quote">“${e.text}”<code>${e.clause} · return policy ${e.version} · applies to orders placed from 1 Jul 2026</code></div></details></div></div>`,{wide:true,d:600});
    setStep(c,3);
    await sayL(`How would you like to resolve this?`,{d:350});
    const rs=await ask([{v:'refund',label:`Refund ${inr(it.price)} to ${CUST.pay}`},{v:'exchange',label:'Exchange for the same item'},{v:'credit',label:`Store credit ${inr(it.price)}`}],'res');
    c.resolution=rs.v||'refund';if(c.resolution==='exchange')c.amount=0;
    trace(c,'CODE','Resolution chosen',`${c.resolution} · amount ${inr(c.amount)} (amount comes from OMS, not the customer)`);
    await sayL('How should we collect it?',{d:400});
    const pk=await ask([{v:'p1',label:'Pickup: Tue, 1 Dec, 10 am to 12 pm'},{v:'p2',label:'Pickup: Tue, 1 Dec, 2 pm to 6 pm'},{v:'store',label:'Drop at Indiranagar store (2.1 km)'}],'slot');
    c.slot=pk.v==='store'?'Drop at CartNova Indiranagar store (within 7 days)':pk.label.replace('Pickup: ','');c.mode=pk.v==='store'?'store':'pickup';
    const gate=c.resolution!=='exchange'&&c.amount>AUTH_LIMIT;
    setStep(c,4);
    await sayL(`<div class="rcard info"><div class="rh">${ic('list',18)}Please confirm</div><div class="rb"><dl><dt>Item</dt><dd>${esc(it.name)}</dd><dt>Reason</dt><dd>${REASONS[c.reason]}${c.symptom?': '+esc(c.symptom):''}</dd><dt>Resolution</dt><dd>${c.resolution==='refund'?'Refund '+inr(c.amount)+' to '+CUST.pay:c.resolution==='credit'?'Store credit '+inr(c.amount):'Exchange'}</dd><dt>Collection</dt><dd>${c.slot}</dd></dl>${gate?`<p style="margin:6px 0 0;color:var(--warn)"><b>Note:</b> refunds above ₹5,000 need a supervisor's approval. I'll send this to them now.</p>`:''}</div></div>`,{wide:true,d:500});
    const cf=await ask([{v:'yes',label:gate?'Submit for approval':'Confirm return',pri:true},{v:'no',label:'Change something'}],'confirm');
    if(cf.v==='no'){await sayL('No problem. Closing this request. You can start again from your orders.',{d:300});delete S.cases[o.id];return}
    if(gate){
      c.status='pending_approval';c.route='approval';c.hold='approval';
      trace(c,'RULES','Routing',`Amount ${inr(c.amount)} > ${inr(AUTH_LIMIT)} authority limit → human approval gate (enforced in code)`);
      logAudit('Assistant','Case sent for supervisor approval',`Refund ${inr(c.amount)} above ${inr(AUTH_LIMIT)} limit`,c);
      await sayL(`<div class="rcard warn"><div class="rh">${ic('clock',18)}Sent to a supervisor for approval</div><div class="rb"><p>Your return is valid. Because this refund is above ₹5,000, a supervisor has to approve it. I've sent the full case, so nobody will ask you to repeat yourself.</p><dl><dt>Case ID</dt><dd>${c.id}</dd><dt>Refund</dt><dd>${inr(c.amount)} to ${CUST.pay}</dd><dt>Expected</dt><dd>Decision within 4 working hours</dd></dl><p style="margin:0;color:var(--muted)">We'll update you in this chat and by email.</p></div></div>`,{wide:true,d:700});
      c.pickup='held';notify(c,'Your refund request '+c.id+' is awaiting approval');S.notifs[0].read=true;renderBell();rerenderHeader();
      return;
    }
    await finalize(c,false);
  }catch(err){if(err!=='abort')console.error(err)}
}

function openChat(id){
  S.chatOrder=id;S.view='chat';S.pending=null;S.typing=false;
  const c=caseOf(id);
  if(c&&c.status==='open'){delete S.cases[id]}
  if(caseOf(id)){S.flow++;render();const cc=caseOf(id);if(cc.awaitPhoto){S.pending={c:cc,opts:[{v:'photo',label:'Upload photo',up:true}],mode:'evid',res:null,late:true};refreshChat()}return}
  render();runFlow(ord(id));
}

document.addEventListener('submit',e=>{
  if(e.target.id!=='inpf')return;e.preventDefault();
  const v=$('#txt').value.trim();if(!v)return;$('#txt').value='';
  const p=S.pending,c=caseOf(S.chatOrder);if(!c)return;
  pushMsg(c,'user',esc(v));
  if(p&&['reason','reason2','symptom'].includes(p.mode)){S.pending=null;p.res({text:v,label:v});refreshChat()}
  else{setTimeout(()=>pushMsg(c,'bot','Thanks, I\'ve added that to your case notes.',{}),500)}
});
