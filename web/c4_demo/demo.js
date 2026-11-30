/* C4 demo controls: reset, payment timeout toggle, role switch. No presenter mode (ADR-7). */
function resetAll(){Object.keys(S.cases).forEach(k=>delete S.cases[k]);S.audit=[];S.notifs=[];S.flow++;S.pending=null;S.typing=false;S.chatOrder=null;S.view='orders';S.conView='queue';S.conCase=null;S.inject=false;S.seq=1800;clock=10*60+42;$('#inject').value='normal';render()}

$('#roleC').onclick=()=>{S.role='customer';render()};
$('#roleS').onclick=()=>{S.role='supervisor';render()};

$('#inject').onchange=e=>{S.inject=e.target.value==='timeout';toast(S.inject?'The next refund call will time out':'Payments API normal')};
$('#reset').onclick=()=>{resetAll();toast('Demo reset')};
