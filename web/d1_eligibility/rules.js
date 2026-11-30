/* ============================== rules (port of reference_rules.py, policy v3) ============================== */
function evaluate(o,it,reason,cond,req){
  const days=diffDays(o.delivered,req),isDef=['defective_damaged','wrong_item','item_missing'].includes(reason),c=CODE[it.cat];
  const win=isDef?30:BASE_WIN[it.cat];
  const base={days,win,version:'v3',deliveredOn:o.delivered,closes:addDays(o.delivered,win)};
  if(it.cat==='Beauty'&&['opened','worn'].includes(cond)&&!isDef) return {...base,result:'no',why:'condition',clause:'RP-v3-BEA-01',text:'Opened or used Beauty items are not accepted unless RP-v3-DEF-01 applies.'};
  if(cond==='worn'&&!isDef) return {...base,result:'no',why:'condition',clause:'RP-v3-CON-01',text:'Items that have been worn, washed or used are not accepted for return unless RP-v3-DEF-01 applies. Tags should be intact for Fashion and Footwear.'};
  const clause=isDef?'RP-v3-DEF-01':`RP-v3-WIN-${c}-FP`;
  const text=isDef?DEF_TEXT:`${it.cat} items sold by CartNova may be returned within ${win} days of delivery.`;
  if(days<=win) return {...base,result:'yes',clause,text};
  return {...base,result:'no',why:'window',clause,text};
}
