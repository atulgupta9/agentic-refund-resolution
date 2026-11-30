function fraud(f){
  let z=-3.0;const parts=[];const add=(l,v)=>{if(v){z+=v;parts.push({l,v})}};
  add(`Returns in last 90 days (${f.returns90})`,0.33*Math.min(f.returns90,12));
  add(`Item value ${inr(f.amount)}`,0.00007*Math.min(f.amount,40000));
  const late=f.days>=f.win-1;
  if(['Fashion','Footwear'].includes(f.cat)&&f.cond==='tags_removed'){add('Tags removed',0.5);if(late&&f.amount>=1400)add('Last-minute, higher-value, tags removed',2.3)}
  if(f.cond==='worn')add('Used or worn item',0.4);
  if(f.missing)add('Claims item missing from parcel',2.6);
  if(['defective_damaged','item_missing'].includes(f.reason)&&f.photos===0)add('No photo evidence',0.6);
  if(f.photos>0&&f.quality!=='ok')add('Photo quality weak',0.35);
  if(late)add('Request near end of return window',0.3);
  const s=1/(1+Math.exp(-z));
  return {score:Math.round(s*100)/100,band:s>=.65?'high':s>=.35?'medium':'low',parts,base:-3.0};
}
