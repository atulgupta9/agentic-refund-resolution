/* ============================== data ============================== */
const TODAY='2026-11-30';
const CUST={name:'Riya Sharma',first:'Riya',id:'CUST-01284',city:'Indiranagar, Bengaluru 560038',returns90:1,pay:'UPI'};
const ORDERS=[
 {id:'ORD-004998',placed:'2026-11-27',status:'transit',arrive:'Tue, 1 Dec',total:2199,tier:'Tier1',
  items:[{name:'Zenix Buds Air 2 Wireless Earbuds, Charcoal',cat:'Electronics',kind:'buds',price:2199,sellerType:'first_party',seller:'CartNova Retail'}]},
 {id:'ORD-004912',placed:'2026-11-22',delivered:'2026-11-26',status:'delivered',total:18999,tier:'Tier1',
  items:[{name:'Zenix Nova 5G Smartphone, 128 GB, Midnight Black',cat:'Electronics',kind:'phone',price:18999,sellerType:'first_party',seller:'CartNova Retail'}]},
 {id:'ORD-004871',placed:'2026-11-14',delivered:'2026-11-18',status:'delivered',total:1299,tier:'Tier1',
  items:[{name:"Men's Cotton Oxford Shirt, Light Blue (M)",cat:'Fashion',kind:'shirt',price:1299,sellerType:'first_party',seller:'CartNova Retail'}]},
 {id:'ORD-004655',placed:'2026-11-08',delivered:'2026-11-20',status:'delivered',total:6499,tier:'Tier1',
  items:[{name:'Ironwood Non-stick Cookware Set, 5 pieces',cat:'Home',kind:'pot',price:6499,sellerType:'first_party',seller:'CartNova Retail'}]},
 {id:'ORD-004390',placed:'2026-11-21',delivered:'2026-11-25',status:'delivered',total:650,tier:'Tier1',
  items:[{name:'Glow Lab Vitamin C Face Serum, 30 ml',cat:'Beauty',kind:'serum',price:650,sellerType:'first_party',seller:'CartNova Retail'}]}
];
const BASE_WIN={Fashion:30,Footwear:30,Electronics:7,Home:15,Beauty:7};
const CODE={Fashion:'FASH',Footwear:'FOOT',Electronics:'ELEC',Home:'HOME',Beauty:'BEAU'};
const DEF_TEXT='An item that is defective, damaged in transit, missing from the parcel or not the item ordered may be returned within 30 days of delivery, in every category and for every seller type. Photo evidence is requested.';
const REASONS={size_fit:'Size or fit issue',defective_damaged:'Defective or damaged',not_as_described:'Not as described',wrong_item:'Wrong item delivered',item_missing:'Item missing from the box',changed_mind:'Changed my mind',other:'Something else'};
const AUTH_LIMIT=5000;
const SUP={name:'Meera Nair',role:'Returns Supervisor'};
