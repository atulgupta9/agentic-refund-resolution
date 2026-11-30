/* ============================== customer: header + orders ============================== */
function header(){
  const unread=S.notifs.filter(n=>!n.read).length;
  return `<header class="hdr"><div class="wrap"><div class="row">
   <a class="logo" href="#" data-act="home"><span class="mark">${ic('store',18)}</span><span>cartnova<small>fashion · electronics · 140 stores</small></span></a>
   <div class="deliver">${ic('pin',20)}<div>Deliver to ${CUST.first}<b>Bengaluru 560038</b></div></div>
   <div class="search" role="search"><select aria-label="Category"><option>All</option><option>Fashion</option><option>Electronics</option><option>Home</option></select><input aria-label="Search CartNova" placeholder="Search for shirts, phones, cookware and more"><button aria-label="Search" data-act="todo">${ic('search',20)}</button></div>
   <button class="hlink" data-act="todo"><span>EN ▾</span><b>India</b></button>
   <button class="hlink" data-act="todo"><span>Hello, ${CUST.first}</span><b>Account &amp; Lists ▾</b></button>
   <button class="hlink" data-act="orders"><span>Returns</span><b>&amp; Orders</b></button>
   <span style="position:relative"><button class="hlink" id="bellBtn" aria-label="Notifications">${ic('bell',22)}${unread?`<span class="badge" id="bellBadge">${unread}</span>`:''}</button><div id="bellPanel"></div></span>
   <button class="hlink cart" data-act="todo">${ic('cart',26)}<b>Cart</b></button>
  </div></div>
  <div class="nav"><div class="wrap"><div class="row"><a href="#" data-act="todo">All</a><a href="#" data-act="todo">Fashion</a><a href="#" data-act="todo">Footwear</a><a href="#" data-act="todo">Electronics</a><a href="#" data-act="todo">Home</a><a href="#" data-act="todo">Beauty</a><a class="sale" href="#" data-act="todo">Winter Sale</a><a href="#" data-act="todo">Store locator</a><a href="#" data-act="todo">Customer service</a></div></div></div></header>
  <div class="promo">Free returns at any of our <b>140 CartNova stores</b> or doorstep pickup · Refund decisions in minutes</div>`;
}
function footer(){return `<footer class="ft"><div class="wrap"><div class="cols">
  <div><b>Get to know us</b><a href="#" data-act="todo">About CartNova</a><a href="#" data-act="todo">Careers</a><a href="#" data-act="todo">Store locator</a></div>
  <div><b>Shop with us</b><a href="#" data-act="todo">Your account</a><a href="#" data-act="todo">Your orders</a><a href="#" data-act="todo">CartNova app</a></div>
  <div><b>Returns &amp; refunds</b><a href="#" data-act="todo">Return policy</a><a href="#" data-act="todo">Refund timelines</a><a href="#" data-act="todo">Warranty terms</a></div>
  <div><b>Help</b><a href="#" data-act="todo">Contact us</a><a href="#" data-act="todo">Report a problem</a><a href="#" data-act="todo">Privacy &amp; DPDP notice</a></div>
 </div></div><div class="base">© 2026 CartNova Retail · Prototype built on synthetic data for the FDE capstone</div></footer>`}

function orderCard(o){
  const it=o.items[0],c=caseOf(o.id),has=c&&c.status!=='open';
  let st,acts;
  if(o.status==='transit'){st=`<p class="stat">Arriving ${o.arrive}</p>`;acts=`<button class="btn brand" data-act="todo">${ic('truck',16)}Track package</button><button class="btn" data-act="todo">Cancel items</button><button class="btn" data-act="todo">Get product support</button>`}
  else{
    const win=BASE_WIN[it.cat],close=addDays(o.delivered,win),left=diffDays(TODAY,close);
    st=`<p class="stat ok">Delivered ${fdw(o.delivered)}</p>`;
    acts=(has?`<button class="btn brand" data-act="chat" data-id="${o.id}">View return status</button>`:`<button class="btn cta" data-act="chat" data-id="${o.id}">Return / Claim refund</button>`)+
      `<button class="btn" data-act="todo">Track package</button><button class="btn" data-act="todo">Get product support</button><button class="btn" data-act="todo">Write a product review</button><button class="btn" data-act="todo">Buy it again</button>`;
    var rw=`<div class="rw ${left>=0?(left<=4?'soon':'open'):''}">${ic('clock',14)}${left>=0?`Return window open until ${fd(close)}`:`Return window closed on ${fd(close)}`}</div>`;
  }
  return `<article class="ord"><div class="ord-h"><div>ORDER PLACED<b>${fd(o.placed)}</b></div><div>TOTAL<b>${inr(o.total)}</b></div><div>SHIP TO<b>${CUST.first} Sharma</b></div><div></div><div class="r">ORDER # ${o.id}<b><a href="#" data-act="todo">View order details</a> · <a href="#" data-act="todo">Invoice</a></b></div></div>
   <div class="ord-b"><div>${st}<div class="item"><div class="thumb">${art(it.kind)}</div><div><h3><a href="#" data-act="todo" style="color:var(--ink)">${it.name}</a></h3><div class="m">Sold by ${it.seller}</div><div class="m">Qty 1 · Paid via ${CUST.pay}</div><div class="price">${inr(it.price)}</div>${rw||''}${statusTag(has?c:null)}</div></div></div><div class="acts">${acts}</div></div></article>`;
}
function ordersPage(){
  return `<main class="wrap"><div class="crumbs"><a href="#" data-act="todo">Your Account</a> › <b>Your Orders</b></div><h1 class="pg">Your Orders</h1>
   <div class="otabs" role="tablist"><button role="tab" aria-selected="true">Orders</button><button role="tab" aria-selected="false" data-act="todo">Buy Again</button><button role="tab" aria-selected="false" data-act="todo">Not Yet Shipped</button><button role="tab" aria-selected="false" data-act="todo">Cancelled Orders</button><span class="sp"></span>
   <div class="f"><label for="orp">${ORDERS.length} orders placed in</label><select id="orp"><option>past 3 months</option><option>2026</option><option>2025</option></select></div></div>
   ${ORDERS.map(orderCard).join('')}</main>`;
}
