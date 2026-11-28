(function(root){
  const ids=['chart','metrics','markets','rules','wire','map','receipts','radio','playground'];
  const clamp=(v,min,max,fallback)=>Number.isFinite(Number(v))?Math.max(min,Math.min(max,Number(v))):fallback;
  function prefs(input){const p=input&&typeof input==='object'?input:{};return {theme:['sunset','midnight','sunrise'].includes(p.theme)?p.theme:'midnight',height:clamp(p.height??290,220,520,290),volume:clamp(p.volume??.18,0,1,.18),effect:['reels','coins','neon'].includes(p.effect)?p.effect:'reels',order:[...new Set([...(Array.isArray(p.order)?p.order:[]).filter(id=>ids.includes(id)),...ids])]};}
  const finite=v=>v!==null&&v!==undefined&&v!==''&&Number.isFinite(Number(v));
  const round=v=>Math.round(v*100)/100;
  function receipt(t){if(!t?.closed||!finite(t.cost)||!finite(t.payout))return null;const cost=Number(t.cost),payout=Number(t.payout),net=round(payout-cost);return {entry:finite(t.price)&&finite(t.contracts)?round(Number(t.price)*Number(t.contracts)):null,fee:finite(t.fee)?Number(t.fee):null,cost,payout,net,exit:Number(t.contracts)>0?payout/Number(t.contracts):null,kind:net>0?'win':net<0?'loss':'even'};}
  function points(rows){return (Array.isArray(rows)?rows:[]).map(p=>({t:typeof p.t==='number'?p.t:typeof p.time==='number'?p.time*1000:Date.parse(p.t||p.time||p.timestamp),price:Number(p.price)})).filter(p=>Number.isFinite(p.t)&&p.price>0).sort((a,b)=>a.t-b.t);}
  function nearest(rows,time){if(!rows.length)return null;return rows.reduce((a,b)=>Math.abs(b.t-time)<Math.abs(a.t-time)?b:a);}
  function compare(ar,br){const a=points(ar),b=points(br);if(a.length<2||b.length<2)return null;const start=Math.max(a[0].t,b[0].t),end=Math.min(a.at(-1).t,b.at(-1).t);if(end<=start)return null;const norm=rows=>{const base=nearest(rows,start).price;return rows.filter(p=>p.t>=start&&p.t<=end).map(p=>({t:p.t,value:round((p.price/base-1)*100)}));};return {a:norm(a),b:norm(b),start,end};}
  const api={prefs,receipt,points,nearest,compare};root.ViceCore=api;if(typeof module!=='undefined')module.exports=api;
})(globalThis);
