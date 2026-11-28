
let state=null, selected=null, side='yes', tab='open', filter='ALL', loaded=false, lastMessage=0, toastTimer, lastPx={}, focus='BTC';
let tradeSnap=null, moodSnap=null, radarStep=0, radarBoot=false, pinnedUntil=0;
const effects=new Map();
const $=id=>document.getElementById(id);
const esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function money(v){
  const n=Number(v);
  if(!Number.isFinite(n)) return '—';
  const abs=Math.abs(n);
  const digits=abs>=100?2:abs>=1?2:abs>=0.01?4:6;
  return n.toLocaleString('en-US',{style:'currency',currency:'USD',minimumFractionDigits:Math.min(digits,2),maximumFractionDigits:digits});
}
const STATIONS=['Flash FM','Cocoteo FM','Dirty South Classics','Back Country Radio','AfroBank FM','The Chamber 106.6'];
const PRESET_NAMES={conservative:'Tourist',standard:'Local',favorites:'Regular',aggressive:'Reckless',sniper:'One shot'};
let stationStep=0;
function toast(text){const el=$('toast');const raw=String(text??'');const line=raw.startsWith('WhatUp')?raw:'WhatUp · '+raw;el.innerHTML=humanize(line);el.classList.remove('show');void el.offsetWidth;el.classList.add('show');clearTimeout(toastTimer);toastTimer=setTimeout(()=>el.classList.remove('show'),4200)}
async function post(path,body){try{const r=await fetch('/api/'+path,{method:'POST',headers:{'Content-Type':'application/json','X-Dashboard-Token':state.token},body:JSON.stringify(body)});const d=await r.json();if(!r.ok)throw Error(d.error);return true}catch(e){toast(e.message);return false}}
function chosen(){return (state?.markets||[]).find(m=>m.ticker===selected)}
function seriesOpen(series){return (state?.trades||[]).some(t=>!t.closed&&String(t.ticker).startsWith(series+'-'))}
function clockLeft(iso){const n=Math.max(0,Math.floor((Date.parse(iso)-Date.now())/1000));return `${Math.floor(n/60)}:${String(n%60).padStart(2,'0')}`}
function cents(v,status){if(status!=='active')return '—';const n=Number(v);if(!Number.isFinite(n)||n<=0||n>=1)return '—';return (n*100).toFixed(1)+'¢'}
function meterWidth(v,status){const n=Number(v);if(status!=='active'||!Number.isFinite(n)||n<=0||n>=1)return '0%';return Math.max(0,Math.min(100,n*100))+'%'}
function groups(){
  const map=new Map();
  for(const asset of state?.assets||[]) map.set(asset.symbol,{asset,rounds:[]});
  for(const market of state?.markets||[]){
    if(!map.has(market.symbol)) map.set(market.symbol,{asset:{symbol:market.symbol,name:market.name,series:market.series,spot:market.spot},rounds:[]});
    map.get(market.symbol).rounds.push(market);
    if(market.spot) map.get(market.symbol).asset.spot=market.spot;
  }
  return [...map.values()].filter(g=>filter==='ALL'||g.asset.symbol===filter);
}
function flash(sym,price){const prev=lastPx[sym];lastPx[sym]=price;if(prev==null||prev===price)return '';return Number(price)>Number(prev)?'up':'down'}
function ruleLamp(m){
  if(!m||m.status!=='active'||m.floor_strike==null||m.spot==null||m.cushion==null) return '<span class="lamp">Arming</span>';
  const left=(Date.parse(m.close_time)-Date.now())/1000;
  const gap=Number(m.spot)-Number(m.floor_strike);
  const need=Number(m.cushion);
  if(!(left>0&&left<=Number(state.settings.entry_seconds))) return `<span class="lamp">${clockLeft(m.close_time)} left</span>`;
  if(Math.abs(gap)>=need) return `<span class="lamp go">${gap>=0?'Over armed':'Under armed'}</span>`;
  return '<span class="lamp">Inside window</span>';
}
function roundProgress(m){
  const open=Date.parse(m.open_time), close=Date.parse(m.close_time), now=Date.now();
  if(m.status==='active') return Math.max(0,Math.min(100,(close-now)/(close-open)*100));
  if(now<open) return Math.max(0,Math.min(100,(open-now)/900000*100));
  return 0;
}
function renderTape(){
  const assets=(state?.assets||[]).filter(a=>a.spot);
  const track=$('marquee');
  const key=assets.map(a=>a.symbol).join(',');
  if(track.dataset.key!==key){
    track.dataset.key=key;
    const bits=assets.map(a=>`<span data-sym="${esc(a.symbol)}"><b>${esc(a.symbol)}</b> <em></em></span>`).join('');
    track.innerHTML=bits?bits+bits:'<span>Waiting for spots</span>';
  }
  for(const asset of assets) track.querySelectorAll(`[data-sym="${asset.symbol}"] em`).forEach(el=>{el.textContent=money(asset.spot)});
}
function renderChips(){
  const box=$('chips'); if(!box) return;
  const symbols=(state?.assets||[]).map(a=>a.symbol);
  box.innerHTML=['ALL',...symbols].map(sym=>`<button class="${filter===sym?'on':''}" data-filter="${esc(sym)}">${esc(sym)}</button>`).join('');
  box.querySelectorAll('[data-filter]').forEach(el=>el.onclick=()=>{filter=el.dataset.filter;if(filter==='ALL'){pinnedUntil=0;renderPits();ticket()}else chooseSymbol(filter)});
}
function roundBlock(m){
  return `<div class="round ${m.ticker===selected?'selected':''}" data-ticker="${esc(m.ticker)}">
      <div class="roundtop">
        <div><strong>${m.status==='active'?'Live':'Next'}</strong><div class="small">${esc(new Date(m.close_time).toLocaleTimeString([],{hour:'2-digit',minute:'2-digit'}))} close</div></div>
        <div class="ring" style="--p:${roundProgress(m)}"><span class="count" data-close="${esc(m.close_time)}" data-open="${esc(m.open_time)}" data-status="${esc(m.status)}">${m.status==='active'?clockLeft(m.close_time):'in '+clockLeft(m.open_time)}</span></div>
      </div>
      <div class="small targetline">${m.floor_strike==null||m.floor_strike===''?'Target prints at the open':`Target ${money(m.floor_strike)} · cushion ${money(m.cushion)}`}</div>
      <div class="meters">
        <div class="meter yes"><i style="width:${meterWidth(m.yes_ask_dollars,m.status)}"></i><b><em>Over</em><span>${cents(m.yes_ask_dollars,m.status)}</span></b></div>
        <div class="meter no"><i style="width:${meterWidth(m.no_ask_dollars,m.status)}"></i><b><em>Under</em><span>${cents(m.no_ask_dollars,m.status)}</span></b></div>
      </div>
      <div class="roundtop" style="margin-top:8px"><span class="rulelamp">${ruleLamp(m)}</span><label class="small"><input type="checkbox" data-watch="${esc(m.ticker)}" ${state.settings.market_enabled[m.ticker]!==false?'checked':''}> Watch</label></div>
    </div>`;
}
function pitHTML(group,index){
  const asset=group.asset;
  const live=group.rounds.find(m=>m.status==='active')||group.rounds[0];
  const later=group.rounds.filter(m=>m!==live);
  const rows=live?roundBlock(live)+later.map(m=>`<div class="nextline" data-ticker="${esc(m.ticker)}">Next ${esc(new Date(m.close_time).toLocaleTimeString([],{hour:'2-digit',minute:'2-digit'}))}</div>`).join(''):'<div class="empty">Kalshi has not listed a 15-minute round. The spot chart is live.</div>';
  return `<article class="${pitClass(asset.symbol)}" data-symbol="${esc(asset.symbol)}" style="--i:${index};animation-delay:${index*0.04}s"><div class="sweep" aria-hidden="true"></div><div class="pitbody"><header class="pithead"><div><div class="waink">WAiNK</div><div class="sym">${logo(asset.symbol)} ${esc(asset.symbol)}</div><div class="small checked">${esc(asset.name||'')} · ${moodText(asset.symbol)}</div></div><div class="px ${flash(asset.symbol,asset.spot)}">${money(asset.spot)}</div></header>${spark(asset.symbol)}${rows}</div></article>`;
}
function chooseSymbol(sym){
  if(!sym)return;
  pinnedUntil=Date.now()+90000;
  focus=sym;
  const live=(state?.markets||[]).find(m=>m.symbol===sym&&m.status==='active')||(state?.markets||[]).find(m=>m.symbol===sym);
  selected=live?live.ticker:null;
  renderPits();
  ticket();
}
function chooseRound(ticker){
  const market=(state?.markets||[]).find(m=>m.ticker===ticker);
  if(market) focus=market.symbol;
  pinnedUntil=Date.now()+90000;
  selected=ticker;
  renderPits();
  ticket();
}
function stepCoin(dir){
  const symbols=(state?.assets||[]).map(a=>a.symbol);
  if(!symbols.length)return;
  let index=symbols.indexOf(focus);
  if(index<0) index=0;
  focus=symbols[(index+dir+symbols.length)%symbols.length];
  filter='ALL';
  chooseSymbol(focus);
  renderChips();
}
function bindBoard(){
  const box=$('markets');
  if(box.dataset.bound)return;
  box.dataset.bound='1';
  box.addEventListener('click',event=>{
    if(event.target.closest('label,button,a,input'))return;
    const round=event.target.closest('[data-ticker]');
    if(round){chooseRound(round.dataset.ticker);return}
    const pit=event.target.closest('[data-symbol]');
    if(!pit)return;
    chooseSymbol(pit.dataset.symbol);
  });
}
function pitMood(symbol){
  const fx=effects.get(symbol);
  if(fx&&fx.until>Date.now()) return fx.kind==='hit'?'good':'bad';
  const open=(state?.trades||[]).filter(t=>!t.closed&&coinOf(t.ticker).symbol===symbol);
  if(!open.length) return 'idle';
  for(const trade of open){
    const mark=liveMark(trade);
    if(!mark.waiting&&mark.pnl<0) return 'bad';
    if(mark.waiting&&mark.withYou===false) return 'bad';
  }
  return 'good';
}
function moodText(symbol){const mood=pitMood(symbol);return mood==='good'?'riding':mood==='bad'?'cooked':'clean'}
function pitClass(symbol){
  const symbols=(state?.assets||[]).map(a=>a.symbol);
  const radar=symbols.length?symbols[((radarStep%symbols.length)+symbols.length)%symbols.length]:'';
  const fx=effects.get(symbol);
  const alive=fx&&fx.until>Date.now()?fx.kind:'';
  return ['pit',pitMood(symbol),symbol===focus?'picked':'',symbol===radar?'radar':'',alive].filter(Boolean).join(' ');
}
function confettiHTML(){
  return `<div class="fx confetti" aria-hidden="true">${Array.from({length:26},(_,i)=>{
    const x=(Math.random()*160-80).toFixed(0), y=(-30-Math.random()*110).toFixed(0), r=(Math.random()*240-120).toFixed(0);
    const color=['#ff2f86','#ffb020','#3dffe0','#fff4ea','#ffffff'][i%5];
    return `<i style="--x:${x}px;--y:${y}px;--r:${r}deg;background:${color};animation-delay:${(Math.random()*.12).toFixed(2)}s"></i>`;
  }).join('')}</div>`;
}
function bustHTML(){
  return `<div class="fx bust" aria-hidden="true"><div class="crosshair"><i></i><i></i><b></b></div><div class="flash"></div><div class="hole"></div><div class="busted">BUSTED</div></div>`;
}
function paintFx(el,symbol){
  const fx=effects.get(symbol);
  if(!fx||fx.until<=Date.now()){el.querySelector('.fx')?.remove();return}
  if(el.querySelector('.fx')) return;
  if(matchMedia('(prefers-reduced-motion: reduce)').matches && fx.kind==='hit') return;
  el.insertAdjacentHTML('beforeend',fx.kind==='hit'?confettiHTML():bustHTML());
}
function bindWatches(root){
  root.querySelectorAll('[data-watch]').forEach(el=>{
    if(el.dataset.wired) return;
    el.dataset.wired='1';
    el.onchange=async()=>{if(await post('watch',{ticker:el.dataset.watch,enabled:el.checked}))state.settings.market_enabled[el.dataset.watch]=el.checked};
  });
}
function renderPits(){
  const list=groups();
  const box=$('markets');
  const key=list.map(g=>g.asset.symbol+':'+g.rounds.map(m=>m.ticker+'/'+m.status).join(',')).join('|')+'|'+filter;
  if(box.dataset.key!==key){
    box.dataset.key=key;
    box.innerHTML=list.length?list.map(pitHTML).join(''):'<div class="empty">No 15-minute crypto rounds are listed yet.</div>';
    bindWatches(box);
  }
  for(const group of list){
    const el=box.querySelector(`[data-symbol="${group.asset.symbol}"]`);
    if(!el) continue;
    const next=new Set(pitClass(group.asset.symbol).split(' '));
    for(const name of ['idle','good','bad','picked','radar','hit','broke']) el.classList.toggle(name,next.has(name));
    const px=el.querySelector('.px');
    if(px){
      const cls=flash(group.asset.symbol,group.asset.spot);
      px.className='px'+(cls?' '+cls:'');
      px.textContent=money(group.asset.spot);
    }
    const checked=el.querySelector('.checked');
    if(checked) checked.textContent=`${group.asset.name||''} · ${moodText(group.asset.symbol)}`;
    const svg=spark(group.asset.symbol);
    const old=el.querySelector('svg.spark');
    if(svg){if(old)old.outerHTML=svg;else el.querySelector('.pithead')?.insertAdjacentHTML('afterend',svg)}
    else old?.remove();
    for(const market of group.rounds){
      const round=el.querySelector(`[data-ticker="${market.ticker}"]`);
      if(!round) continue;
      round.classList.toggle('selected',market.ticker===selected);
      const line=round.querySelector('.targetline');
      if(line) line.textContent=market.floor_strike==null||market.floor_strike===''?'Target prints at the open':`Target ${money(market.floor_strike)} · cushion ${money(market.cushion)}`;
      const yesI=round.querySelector('.meter.yes i'), noI=round.querySelector('.meter.no i');
      const yesS=round.querySelector('.meter.yes span'), noS=round.querySelector('.meter.no span');
      if(yesI) yesI.style.width=meterWidth(market.yes_ask_dollars,market.status);
      if(noI) noI.style.width=meterWidth(market.no_ask_dollars,market.status);
      if(yesS) yesS.textContent=cents(market.yes_ask_dollars,market.status);
      if(noS) noS.textContent=cents(market.no_ask_dollars,market.status);
      const lamp=round.querySelector('.rulelamp');
      if(lamp) lamp.innerHTML=ruleLamp(market);
      const ring=round.querySelector('.ring');
      if(ring) ring.style.setProperty('--p',roundProgress(market));
      const watch=round.querySelector('[data-watch]');
      if(watch&&document.activeElement!==watch) watch.checked=state.settings.market_enabled[market.ticker]!==false;
    }
    paintFx(el,group.asset.symbol);
  }
}
function noteSettles(){
  const now={}, moods={};
  for(const trade of state?.trades||[]){
    now[trade.ticker]={closed:!!trade.closed,payout:Number(trade.payout),cost:Number(trade.cost)};
    if(trade.closed) continue;
    const mark=liveMark(trade);
    moods[trade.ticker]=(!mark.waiting&&mark.pnl<0)||(mark.waiting&&mark.withYou===false)?'bad':'good';
  }
  if(!tradeSnap){tradeSnap=now;moodSnap=moods;return}
  for(const [ticker,row] of Object.entries(now)){
    const prev=tradeSnap[ticker];
    const symbol=coinOf(ticker).symbol;
    if(row.closed&&(!prev||!prev.closed)) effects.set(symbol,{kind:row.payout>=row.cost?'hit':'broke',until:Date.now()+(row.payout>=row.cost?2800:4200)});
    else if(!row.closed&&moods[ticker]==='good'&&moodSnap&&moodSnap[ticker]==='bad') effects.set(symbol,{kind:'hit',until:Date.now()+2800});
  }
  tradeSnap=now; moodSnap=moods;
}
function syncRadar(advance){
  const symbols=(state?.assets||[]).map(a=>a.symbol);
  if(!symbols.length) return;
  let moved=false;
  if(!radarBoot){radarBoot=true;radarStep=symbols.length>1?1:0;moved=true}
  else if(advance){radarStep=(radarStep+1)%symbols.length;moved=true}
  if(!(moved&&Date.now()>pinnedUntil&&filter==='ALL')) return;
  focus=symbols[radarStep];
  const live=(state.markets||[]).find(m=>m.symbol===focus&&m.status==='active')||(state.markets||[]).find(m=>m.symbol===focus);
  selected=live?live.ticker:null;
}
function tradable(m){return !!(m&&m.status==='active'&&Date.parse(m.close_time)>Date.now()&&!seriesOpen(m.series))}
function spark(symbol){
  const pts=((state?.history&&state.history[symbol])||[]).map(p=>Number(p.price)).filter(Number.isFinite);
  const spot=Number((state?.spots||{})[symbol]);
  if(Number.isFinite(spot)) pts.push(spot);
  if(pts.length<2) return '';
  const min=Math.min(...pts), max=Math.max(...pts), span=(max-min)||Math.abs(max)*0.002||1;
  const w=300,h=52;
  const d=pts.map((p,i)=>`${i?'L':'M'}${(i/(pts.length-1)*w).toFixed(1)},${(h-((p-min)/span)*(h-4)-2).toFixed(1)}`).join(' ');
  return `<svg class="spark" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" aria-label="${esc(symbol)} spot chart"><path d="${d}"/></svg>`;
}
function ticket(){
  const m=chosen();
  const asset=(state?.assets||[]).find(a=>a.symbol===focus)||{symbol:focus,name:focus};
  const px=m?.spot||asset.spot||(state?.spots||{})[focus];
  $('selectedName').innerHTML=m?`${coinTag(m.ticker)} <span class="small">closes ${esc(new Date(m.close_time).toLocaleTimeString([],{hour:'2-digit',minute:'2-digit'}))}</span>`:`${logo(asset.symbol)} ${esc(asset.name||asset.symbol||'Coin')} <span class="small">no round listed</span>`;
  const ask=Number(m?.[side+'_ask_dollars']);
  $('estimate').textContent=!m?'No round listed.':tradable(m)?(Number.isFinite(ask)&&ask>0&&ask<1?`Ask ${(ask*100).toFixed(1)}¢`:'No ask'):(seriesOpen(m?.series)?'Already in this coin.':'Round not open.');
  $('buy').disabled=!tradable(m)||!state.connected;
  $('chartName').innerHTML=`${logo(asset.symbol||focus)} ${esc(asset.name||m?.name||focus)}`;
  const node=$('spot');
  const cls=flash(focus,px);
  node.className='price'+(cls?' '+cls:'');
  node.textContent=px?money(px):'—';
  if(m&&px&&m.floor_strike!=null&&m.floor_strike!==''){
    const gap=Number(px)-Number(m.floor_strike);
    $('gap').textContent=`Target ${money(m.floor_strike)} · spot ${money(Math.abs(gap))} ${gap>=0?'above':'below'} · need ${money(m.cushion)}`;
    const p=roundProgress(m);
    $('ring').style.setProperty('--p',p);
    $('ringText').textContent=m.status==='active'?clockLeft(m.close_time):'soon';
  }else{
    $('gap').textContent=m?'Target prints when the round opens.':(px?`Spot ${money(px)} · Kalshi has not listed this round`:'Waiting for a spot price');
    $('ringText').textContent='--';
  }
}
const LOGO={BTC:'btc',ETH:'eth',SOL:'sol',XRP:'xrp',DOGE:'doge',BNB:'bnb',ZEC:'zec',NEAR:'near'};
function coinOf(ticker){
  const series=String(ticker||'').split('-')[0];
  const asset=(state?.assets||[]).find(a=>a.series===series);
  const symbol=asset?.symbol||series.replace(/^KX/,'').replace(/15M$/,'');
  return {symbol, name:asset?.name||symbol, series};
}
function logo(symbol){
  const letter=esc(String(symbol||'?').slice(0,1));
  const slug=LOGO[symbol];
  if(!slug) return `<span class="mark" aria-hidden="true">${letter}</span>`;
  return `<span class="mark" aria-hidden="true">${letter}<img alt="" src="https://cdn.jsdelivr.net/gh/spothq/cryptocurrency-icons@0.18.1/svg/color/${slug}.svg" onerror="this.remove()"></span>`;
}
function coinTag(ticker){const coin=coinOf(ticker);return `<span class="coin">${logo(coin.symbol)}<span>${esc(coin.name)}</span></span>`}
function humanize(text){
  const re=/KX[A-Z0-9]+15M-[A-Z0-9-]+/g;
  const source=String(text??'');
  let html='', last=0, match;
  while((match=re.exec(source))){html+=esc(source.slice(last, match.index))+coinTag(match[0]); last=match.index+match[0].length}
  return html+esc(source.slice(last));
}
function symbolFromTicker(ticker){return coinOf(ticker).symbol}
function winProfit(trade){return Number(trade.contracts)-Number(trade.cost)}
function renderFills(){
  const open=(state?.trades||[]).filter(t=>!t.closed);
  const upside=open.reduce((sum,trade)=>sum+winProfit(trade),0);
  $('upside').textContent=money(upside);
  $('upside').className=upside>0?'green':upside<0?'red':'';
  $('upsideHint').textContent=open.length?`${open.length} open trade${open.length===1?'':'s'} · profit if they win`:'Shows the moment a trade fills';
}
function liveMark(trade){
  const market=(state?.markets||[]).find(m=>m.ticker===trade.ticker);
  const spot=Number(market?.spot), target=Number(market?.floor_strike);
  const gap=Number.isFinite(spot)&&Number.isFinite(target)?spot-target:null;
  const withYou=gap==null?null:(trade.side==='yes'?gap>=0:gap<0);
  if(!market) return {waiting:true,withYou};
  const oppAsk=Number(trade.side==='yes'?market.no_ask_dollars:market.yes_ask_dollars);
  let bid=Number(trade.side==='yes'?market.yes_bid_dollars:market.no_bid_dollars);
  if(!(bid>0&&bid<1)&&oppAsk>0&&oppAsk<1) bid=1-oppAsk;
  if(!(bid>0&&bid<1)) return {waiting:true,withYou,gap};
  const fee=Math.ceil((0.07*trade.contracts*bid*(1-bid))*100-1e-8)/100;
  const pnl=trade.contracts*bid-fee-Number(trade.cost);
  return {bid,pnl,withYou,gap,waiting:false,side:trade.side};
}
function renderLive(){
  const box=$('liveBoard'); if(!box) return;
  const open=(state?.trades||[]).filter(t=>!t.closed).map(t=>({trade:t,mark:liveMark(t)}));
  const good=open.filter(x=>!x.mark.waiting&&x.mark.pnl>=0).sort((a,b)=>b.mark.pnl-a.mark.pnl);
  const bad=open.filter(x=>!x.mark.waiting&&x.mark.pnl<0).sort((a,b)=>a.mark.pnl-b.mark.pnl);
  const waiting=open.filter(x=>x.mark.waiting);
  const row=x=>{
    const side=x.trade.side==='yes'?'Over':'Under';
    const where=x.mark.gap==null?'':`Price is ${money(Math.abs(x.mark.gap))} ${x.mark.withYou?'on your side':'against you'}. `;
    return `<div class="live-row">${coinTag(x.trade.ticker)}<div style="text-align:right"><b class="${x.mark.pnl>=0?'green':'red'}">${money(x.mark.pnl)}</b><div class="small">${side} · bid ${(x.mark.bid*100).toFixed(1)}¢<br>${where}</div></div></div>`;
  };
  box.innerHTML=`<div class="live-col good"><h2 style="margin:0">Doing good</h2>${good.length?good.map(row).join(''):'<div class="empty">None right now.</div>'}</div><div class="live-col bad"><h2 style="margin:0">Doing bad</h2>${bad.length?bad.map(row).join(''):'<div class="empty">None right now.</div>'}${waiting.length?`<div class="small">${waiting.length} waiting for a bid.</div>`:''}</div>`;
}
function renderTrades(){
  const all=state.trades||[];
  const openAll=all.filter(t=>!t.closed);
  const winAll=all.filter(t=>t.closed&&Number(t.payout)>Number(t.cost));
  const lossAll=all.filter(t=>t.closed&&Number(t.payout)<=Number(t.cost));
  const liveSum=openAll.reduce((sum,t)=>{const mark=liveMark(t);return sum+(mark&&!mark.waiting?mark.pnl:0)},0);
  const closedSum=list=>list.reduce((sum,t)=>sum+Number(t.payout)-Number(t.cost),0);
  const totals=$('wireTotals');
  if(totals) totals.innerHTML=`<span>Open ${openAll.length} <b class="${liveSum>=0?'green':'red'}">${money(liveSum)}</b></span><span>Wins ${winAll.length} <b class="green">${money(closedSum(winAll))}</b></span><span>Got got ${lossAll.length} <b class="red">${money(closedSum(lossAll))}</b></span>`;
  const rows=(tab==='open'?all.filter(t=>!t.closed):tab==='away'?all.filter(t=>t.closed&&Number(t.payout)>Number(t.cost)):all.filter(t=>t.closed&&Number(t.payout)<=Number(t.cost)))
    .slice().sort((a,b)=>Date.parse(b.closed||b.opened)-Date.parse(a.closed||a.opened));
  const box=$('trades');
  const kept=new Set([...box.querySelectorAll('details[open]')].map(el=>el.dataset.trade));
  const line=t=>{
    const won=t.closed&&Number(t.payout)>Number(t.cost);
    const mark=!t.closed?liveMark(t):null;
    const pnl=t.closed?Number(t.payout)-Number(t.cost):(mark&&!mark.waiting?mark.pnl:null);
    const tone=pnl==null?'':pnl>=0?'green':'red';
    const label=t.closed?(won?'Got away':'Got got'):(mark&&!mark.waiting?(mark.pnl>=0?'Riding':'Cooked'):'Open');
    const moneyBit=pnl==null?'':`<b class="${tone}">${money(pnl)}</b>`;
    const story=t.closed?`<div class="review ${won?'good':''}">${esc(t.review||'Reading the settlement…')}</div>`:`<p class="small">${t.contracts} contracts at ${(Number(t.price)*100).toFixed(1)}¢ · cost ${money(t.cost)}</p>`;
    const dump=!t.closed?`<button class="danger" data-sell="${esc(t.ticker)}">Dump it</button>`:'';
    return `<div class="sliprow"><details data-trade="${esc(t.ticker+'|'+t.opened)}" data-jump="${esc(coinOf(t.ticker).symbol)}" ${kept.has(t.ticker+'|'+t.opened)?'open':''}><summary><span>${coinTag(t.ticker)} <span class="small">${t.side==='yes'?'Over':'Under'} · ${label}</span></span>${moneyBit}</summary><div class="story">${story}</div></details>${dump}</div>`;
  };
  box.innerHTML=rows.length?rows.map(line).join(''):`<div class="empty">${tab==='open'?'Nothing open.':tab==='away'?'No wins yet.':'No losses yet.'}</div>`;
  box.querySelectorAll('[data-sell]').forEach(el=>el.onclick=async event=>{event.preventDefault();event.stopPropagation();if(await post('order',{action:'sell',ticker:el.dataset.sell}))toast('Exit queued')});
  box.querySelectorAll('details').forEach(el=>el.ontoggle=()=>{if(el.open)chooseSymbol(el.dataset.jump)});
}
function setTab(next){tab=next;['open','away','got'].forEach(name=>$('tab'+name).classList.toggle('active',next===name));renderTrades()}
function chooseSide(s){side=s;$('yesSide').classList.toggle('chosen',s==='yes');$('noSide').classList.toggle('chosen',s==='no');ticket()}
async function buy(){const amount=Number($('amount').value),limit=Number($('limit').value)/100;if(!Number.isFinite(amount)||amount<=0||!Number.isFinite(limit)||limit<=0||limit>=1)return toast('Enter a budget and a price below 100¢.');if(await post('order',{action:'buy',ticker:selected,side,amount:String(amount),limit:String(limit)}))toast('Paper entry queued')}
async function toggleAuto(){if(await post('auto',{enabled:!state.settings.auto}))toast(state.settings.auto?'The street is quiet':'The street is running')}
let lastSettings='';
function fillRules(c){if(!c)return;$('allocation').value=Number(c.allocation)*100;$('minPrice').value=Number(c.min_price)*100;$('maxPrice').value=Number(c.max_price)*100;$('window').value=String(Math.round(Number(c.entry_seconds)/6)/10);$('cushion').value=c.price_cushion;const named=(state?.presets||[]).find(p=>p.id===c.preset_id);if($('ruleName')&&document.activeElement?.id!=='ruleName')$('ruleName').value=named&&String(named.id).startsWith('mine-')?named.name:'';explainRules()}
function explainRules(){
  const mins=Number($('window').value);
  const label=Number.isFinite(mins)?(Number.isInteger(mins)?String(mins):mins.toFixed(1)):'5';
  document.querySelectorAll('#minutePicks button').forEach(btn=>btn.classList.toggle('on',Number(btn.dataset.minutes)===mins));
  const pct=Number($('allocation').value), cushion=Number($('cushion').value), odds=Number($('minPrice').value), max=Number($('maxPrice').value);
  const cash=Number(state?.cash||0), btc=Number((state?.spots||{}).BTC||state?.spot), eth=Number((state?.spots||{}).ETH), sol=Number((state?.spots||{}).SOL);
  const budget=Number.isFinite(cash)&&Number.isFinite(pct)?cash*pct/100:NaN;
  const parts=[];
  if(btc>0&&cushion>0&&eth>0) parts.push(`Ethereum needs about ${money(cushion*eth/btc)}.`);
  if(btc>0&&cushion>0&&sol>0) parts.push(`Solana needs about ${money(cushion*sol/btc)}.`);
  if(Number.isFinite(budget)) parts.push(budget<1?`Each buy aims for ${money(budget)}. If that is less than one contract, it still buys one whenever the cash can cover it.`:`Each buy is about ${money(budget)}.`);
  $('ruleHint').textContent=parts.join(' ');
  const when=Number(label)===15?'any time in the round':`in the last ${label} minute${Number(label)===1?'':'s'}`;
  if($('ruleSummary')) $('ruleSummary').textContent=`Buy ${when}, paying ${Number.isFinite(odds)?odds:'—'}¢ to ${Number.isFinite(max)?max:'—'}¢, if Bitcoin is $${Number.isFinite(cushion)?cushion:'—'} past the target, using ${Number.isFinite(pct)?pct:'—'}% of your cash.`;
  saveButtonLabel();
}
function saveButtonLabel(){
  const btn=$('saveRule'); if(!btn) return;
  const selected=(state?.presets||[]).find(p=>p.id===state?.settings?.preset_id);
  btn.textContent=selected&&String(selected.id).startsWith('mine-')?`Update ${selected.name}`:'Save this rule';
}
function renderPresets(){
  const rows=state?.presets||[];
  const board=$('presetBoard');
  const key=rows.map(p=>`${p.id}|${p.name}|${p.rate}|${p.signals}|${p.min_price}|${p.max_price}|${p.entry_seconds}|${p.price_cushion}|${p.allocation}|${p.id===state.settings.preset_id?'1':'0'}`).join(',');
  if(board.dataset.key===key) return;
  board.dataset.key=key;
  if(!rows.length){board.innerHTML='<div class="empty">No rules yet.</div>';return}
  board.innerHTML=rows.map(p=>{
    const rate=p.signals?Math.round(Number(p.rate)*100):null;
    const tone=rate==null?'':rate>=60?'good':rate>=45?'mid':'bad';
    const name=PRESET_NAMES[p.id]||p.name;
    const mine=String(p.id).startsWith('mine-');
    const mins=Math.round(Number(p.entry_seconds)/6)/10;
    const minuteLabel=Number.isInteger(mins)?String(mins):mins.toFixed(1);
    const blurb=mine?`<span class="small">${minuteLabel} min · ${Math.round(Number(p.min_price)*100)}–${Math.round(Number(p.max_price)*1000)/10}¢ · $${esc(p.price_cushion)} · ${Math.round(Number(p.allocation)*100)}%</span>`:'';
    return `<button type="button" class="preset ${mine?'mine':''} ${p.id===state.settings.preset_id?'on':''}" data-preset="${esc(p.id)}"><span>${esc(name)} <b class="rate ${tone}">${rate==null?'—':rate+'%'}</b></span>${blurb}</button>`;
  }).join('');
  board.querySelectorAll('[data-preset]').forEach(el=>el.onclick=async()=>{
    const id=el.dataset.preset;
    const preset=(state.presets||[]).find(p=>p.id===id);
    const name=preset?(PRESET_NAMES[preset.id]||preset.name):el.querySelector('span').textContent;
    if(!(await post('preset',{id}))) return;
    if(preset&&String(id).startsWith('mine-')){
      $('ruleName').value=preset.name;
      $('minPrice').value=Number(preset.min_price)*100;
      $('maxPrice').value=Number(preset.max_price)*100;
      $('window').value=String(Math.round(Number(preset.entry_seconds)/6)/10);
      $('cushion').value=preset.price_cushion;
      $('allocation').value=Number(preset.allocation)*100;
      $('ruleDrawer').open=true;
      explainRules();
    }
    toast(name+' is the live rule');
  });
  saveButtonLabel();
}
async function saveRules(){
  const name=$('ruleName').value.trim();
  const pct=Number(String($('allocation').value).replace('%',''));
  const minutes=Number($('window').value);
  if(!name)return toast('Give this rule a name.');
  if(name.length>24)return toast('Use 24 letters or fewer.');
  if(!Number.isFinite(pct)||pct<1||pct>100)return toast('Cash per trade must be from 1% to 100%.');
  if(!Number.isFinite(minutes)||minutes<0.5||minutes>15)return toast('Pick from half a minute up to the full 15 minute round.');
  const selected=state?.settings?.preset_id;
  const body={name,allocation:(pct/100).toFixed(4),min_price:(Number($('minPrice').value)/100).toFixed(3),max_price:(Number($('maxPrice').value)/100).toFixed(3),entry_seconds:Math.min(900,Math.max(1,Math.round(minutes*60))),price_cushion:$('cushion').value};
  if(String(selected||'').startsWith('mine-')) body.id=selected;
  if(await post('settings',body))toast(name+' saved');
}
let chartView=[], chartSym='', chartReveal=1, chartSweep=0;
function paintChart(){
  const canvas=$('chart'); if(!canvas) return;
  const ctx=canvas.getContext('2d'), rect=canvas.getBoundingClientRect(), dpr=devicePixelRatio||1;
  const pw=Math.max(1,Math.round(rect.width*dpr)), ph=Math.max(1,Math.round(rect.height*dpr));
  if(canvas.width!==pw||canvas.height!==ph){canvas.width=pw;canvas.height=ph}
  ctx.setTransform(dpr,0,0,dpr,0,0);
  const w=rect.width,h=rect.height,m=chosen(),sym=focus||m?.symbol||'BTC';
  let raw=((state?.history&&!Array.isArray(state.history)?state.history[sym]:[])||[]).map(p=>({price:Number(p.price)})).filter(p=>Number.isFinite(p.price));
  const spotNow=Number((state?.spots||{})[sym]);
  if(!raw.length&&Number.isFinite(spotNow)) raw=[{price:spotNow},{price:spotNow}];
  if(sym!==chartSym){chartSym=sym;chartView=raw.map(p=>({price:p.price}));chartReveal=0}
  if(chartView.length>raw.length) chartView=chartView.slice(chartView.length-raw.length);
  for(let i=0;i<raw.length;i++){
    if(!chartView[i]) chartView[i]={price:raw[Math.max(0,i-1)]?.price??raw[i].price};
    chartView[i].price+=(raw[i].price-chartView[i].price)*0.018;
  }
  if(chartReveal<1) chartReveal=Math.min(1,chartReveal+0.005);
  chartSweep=(chartSweep+0.0004)%1;
  const shown=chartView.slice(0,Math.max(1,Math.ceil(chartView.length*chartReveal)));
  ctx.clearRect(0,0,w,h);
  const breathe=0.5+Math.sin(chartSweep*Math.PI*2)*0.5;
  if(!shown.length){
    ctx.strokeStyle=`rgba(61,255,224,${0.15+breathe*0.15})`; ctx.beginPath();
    const scan=18+(w-36)*chartSweep; ctx.moveTo(scan,16); ctx.lineTo(scan,h-20); ctx.stroke();
    return;
  }
  const target=Number(m?.symbol===sym?m.floor_strike:NaN);
  const values=shown.map(p=>p.price); if(target) values.push(target);
  let low=Math.min(...values), high=Math.max(...values);
  const pad=Math.max((high-low)*.28, high*0.0008||1); low-=pad; high+=pad;
  const left=8,right=w-86,top=28,bottom=h-22;
  const y=p=>bottom-(p-low)/(high-low||1)*(bottom-top);
  const x=i=>left+(right-left)*i/Math.max(shown.length-1,1);
  const last=shown.length-1, hx=x(last), hy=y(shown[last].price);
  const above=target&&shown[last].price>=target;
  ctx.font='12px Outfit, sans-serif';
  for(let i=0;i<4;i++){
    const p=low+(high-low)*i/3;
    ctx.strokeStyle='rgba(61,255,224,.1)';
    ctx.beginPath(); ctx.moveTo(left,y(p)); ctx.lineTo(right,y(p)); ctx.stroke();
    ctx.fillStyle='#e7b7c8'; ctx.fillText(money(p),right+8,y(p)+4);
  }
  if(target){
    ctx.fillStyle=above?`rgba(61,255,224,${0.05+breathe*0.05})`:`rgba(255,47,134,${0.06+breathe*0.05})`;
    ctx.fillRect(left, above?y(shown[last].price):y(target), right-left, Math.abs(y(target)-y(shown[last].price)));
    ctx.save(); ctx.strokeStyle='#ffb020'; ctx.setLineDash([6,8]); ctx.lineDashOffset=-chartSweep*14; ctx.lineWidth=1.25;
    ctx.beginPath(); ctx.moveTo(left,y(target)); ctx.lineTo(right,y(target)); ctx.stroke(); ctx.restore();
    ctx.fillStyle='#ffb020'; ctx.fillText('target', left, y(target)-6);
  }
  ctx.beginPath(); shown.forEach((p,i)=>i?ctx.lineTo(x(i),y(p.price)):ctx.moveTo(x(i),y(p.price)));
  ctx.strokeStyle='#3dffe0'; ctx.lineWidth=2.4; ctx.shadowColor=`rgba(61,255,224,${0.28+breathe*0.22})`; ctx.shadowBlur=10+breathe*8; ctx.stroke();
  ctx.shadowBlur=0;
  ctx.beginPath(); shown.forEach((p,i)=>i?ctx.lineTo(x(i),y(p.price)):ctx.moveTo(x(i),y(p.price)));
  ctx.lineTo(hx,bottom); ctx.lineTo(x(0),bottom); ctx.closePath();
  const gradient=ctx.createLinearGradient(0,top,0,bottom);
  gradient.addColorStop(0,`rgba(61,255,224,${0.06+breathe*0.08})`); gradient.addColorStop(1,'rgba(61,255,224,0)');
  ctx.fillStyle=gradient; ctx.fill();
  const ripple=(chartSweep*2)%1;
  ctx.beginPath(); ctx.strokeStyle=`rgba(255,244,234,${0.35*(1-ripple)})`; ctx.lineWidth=1.5; ctx.arc(hx,hy,6+ripple*16,0,Math.PI*2); ctx.stroke();
  ctx.beginPath(); ctx.arc(hx,hy,4.5,0,Math.PI*2); ctx.fillStyle='#fff4ea'; ctx.fill();
  const yes=Number(m?.yes_ask_dollars)||0, no=Number(m?.no_ask_dollars)||0;
  if(yes+no>0){
    const over=yes>=no;
    ctx.fillStyle=over?'#3dffe0':'#ff2f86';
    ctx.fillText(over?'leaning over':'leaning under', left, 16);
  }
}
function renderLeans(){
  const track=$('leans'); if(!track) return;
  const live=(state?.markets||[]).filter(m=>m.status==='active'&&m.floor_strike!=null&&m.spot!=null);
  const open=state?.trades||[];
  const items=live.map(m=>{
    const up=Number(m.spot)-Number(m.floor_strike)>=0;
    const yes=Number(m.yes_ask_dollars)||0, no=Number(m.no_ask_dollars)||0;
    const book=yes+no>0?(yes>=no?'Over bids':'Under bids'):'';
    const trade=open.find(t=>!t.closed&&t.ticker===m.ticker);
    return {symbol:m.symbol,up,book,yours:trade?(trade.side==='yes'?'Your Over':'Your Under'):''};
  });
  const key=items.map(i=>i.symbol+(i.up?'1':'0')+i.book+i.yours).join('|');
  if(track.dataset.key!==key){
    track.dataset.key=key;
    const bits=items.map(i=>`<button type="button" class="lean ${i.up?'up':'down'}" data-lean="${esc(i.symbol)}">${logo(i.symbol)}<b>${esc(i.symbol)}</b><span class="dir">${i.up?'▲ Over':'▼ Under'}</span>${i.book?`<em class="small">${i.book}</em>`:''}${i.yours?`<i>${i.yours}</i>`:''}</button>`).join('');
    track.innerHTML=bits?bits+bits:'';
    track.querySelectorAll('[data-lean]').forEach(el=>el.onclick=()=>chooseSymbol(el.dataset.lean));
  }
  track.querySelectorAll('[data-lean]').forEach(el=>el.classList.toggle('on',el.dataset.lean===focus));
}
function frameChart(){paintChart();requestAnimationFrame(frameChart)}
async function refresh(){
  try{
    const r=await fetch('/api/state');if(!r.ok)throw Error('Dashboard unavailable');
    state=await r.json();
    const fresh=state.updated&&Date.now()-Date.parse(state.updated)<20000;
    const connected=state.connected&&fresh;
    $('connection').classList.toggle('off',!connected);
    $('connection').lastChild.textContent=connected?' On the wire':' Delayed';
    const cashText=money(state.cash??25);
    $('cash').textContent=cashText;
    if($('bankroll')) $('bankroll').textContent=cashText;
    $('pnl').textContent=money(state.realized);
    $('pnl').className=Number(state.realized)<0?'red':'green';
    $('auto').textContent=state.settings.auto?'Pull it':'Run the street';
    $('auto').className='auto-toggle '+(state.settings.auto?'danger':'primary');
    const acct=state.account||{};
    $('acct').textContent=acct.connected?`Kalshi ${money(acct.balance)}`:(acct.error||'Kalshi offline');
    const count=(state.markets||[]).filter(m=>m.status==='active').length;
    const scan=state.scan||{};
    $('banner').innerHTML=connected?`<span>Vice City Horn</span> · ${state.settings.auto?'The street is running':'The street is quiet'} · ${scan.live??count} live rounds`:`<span>Vice City Horn</span> · Entries paused: ${esc(state.error||'waiting for data')}`;
    const settingsKey=JSON.stringify(state.settings||{});
    const typing=['allocation','minPrice','maxPrice','window','cushion','ruleName'].includes(document.activeElement?.id);
    if(settingsKey!==lastSettings&&!typing){lastSettings=settingsKey;fillRules(state.settings);loaded=true;setTimeout(()=>document.body.classList.add('settled'),800)}
    noteSettles();
    syncRadar(false);
    if(filter!=='ALL') focus=filter;
    const mine=(state.markets||[]).filter(m=>m.symbol===focus);
    if(mine.length&&!mine.some(m=>m.ticker===selected)) selected=(mine.find(m=>m.status==='active')||mine[0]).ticker;
    if(!mine.length) selected=null;
    if(state.message_time>lastMessage){lastMessage=state.message_time;toast(state.message)}
    renderTape();renderChips();renderPits();renderLive();renderTrades();renderFills();renderPresets();renderLeans();explainRules();ticket();
  }catch(e){
    $('connection').classList.add('off');
    $('banner').innerHTML='<span>Vice City Horn</span> · The wire dropped. Keep this phone on.';
    $('buy').disabled=true;
  }finally{setTimeout(refresh,2000)}
}
setInterval(()=>{$('clock').textContent=new Date().toLocaleTimeString();document.querySelectorAll('.count').forEach(el=>{el.textContent=el.dataset.status==='active'?clockLeft(el.dataset.close):'in '+clockLeft(el.dataset.open)})},1000);
bindBoard();
$('minutePicks').addEventListener('click',event=>{const btn=event.target.closest('[data-minutes]');if(!btn)return;$('window').value=btn.dataset.minutes;explainRules()});
['window','cushion','allocation','minPrice','maxPrice','ruleName'].forEach(id=>$(id).addEventListener('input',explainRules));
frameChart();
refresh();
setInterval(()=>{if(!state)return;stationStep=(stationStep+1)%STATIONS.length;if($('station'))$('station').textContent='Headphones · '+STATIONS[stationStep];syncRadar(true);renderPits();renderLeans();ticket()},12000);
