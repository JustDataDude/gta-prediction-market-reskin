/* Vice After Dark: presentation only; never sends trading requests. */
(function(root){
  'use strict';
  class SettlementTracker {
    constructor(){this.ready=false;this.closed=new Set();}
    update(trades){
      if(!Array.isArray(trades))return [];
      const rows=trades;
      if(!this.ready){for(const t of rows)if(t.closed)this.closed.add(t.ticker);this.ready=true;return [];}
      const events=[];
      for(const t of rows){
        if(!t.closed||!t.ticker||this.closed.has(t.ticker))continue;
        const valid=v=>v!==null&&v!==undefined&&String(v).trim()!==''&&Number.isFinite(Number(v));
        if(!valid(t.payout)||!valid(t.cost))continue;
        const net=Math.round((Number(t.payout)-Number(t.cost))*100)/100;
        this.closed.add(t.ticker);
        events.push({ticker:t.ticker,kind:net>0?'win':net<0?'loss':'even',net});
      }
      return events;
    }
  }
  if(typeof module!=='undefined'&&module.exports)module.exports={SettlementTracker};
  root.ViceTracker=new SettlementTracker();
  if(typeof document==='undefined')return;
  let sound=false,motion=true,ctx=null,timer=null,raf=null,active=false,queue=[];
  const reduced=matchMedia('(prefers-reduced-motion: reduce)');
  const read=(key,fallback)=>{try{return localStorage.getItem(key)??fallback}catch{return fallback}};
  const save=(key,value)=>{try{localStorage.setItem(key,value)}catch{}};
  motion=read('vice-motion','on')==='on';
  // Sound requires an explicit click in each browser session.
  function moving(){return motion&&!reduced.matches;}
  function tune(kind){
    if(!sound||!ctx||ctx.state!=='running')return;
    const notes=kind==='win'?[523.25,659.25,783.99,1046.5,1318.5]:kind==='loss'?[261.63,220,164.81]:[440,523.25];
    notes.forEach((hz,i)=>{const osc=ctx.createOscillator(),gain=ctx.createGain(),at=ctx.currentTime+i*.13;osc.type='sine';osc.frequency.value=hz;gain.gain.setValueAtTime(0,at);gain.gain.linearRampToValueAtTime(.055,at+.02);gain.gain.exponentialRampToValueAtTime(.001,at+.32);osc.connect(gain);gain.connect(ctx.destination);osc.start(at);osc.stop(at+.34);});
  }
  function sync(){
    document.documentElement.dataset.viceMotion=moving()?'on':'off';
    const btn=document.getElementById('viceMotion');
    if(btn){btn.textContent=reduced.matches?'Motion · reduced':`Motion · ${motion?'on':'off'}`;btn.setAttribute('aria-pressed',String(moving()));}
    if(!moving()){
      document.querySelectorAll('.result-art').forEach(img=>img.remove());
      if(raf){cancelAnimationFrame(raf);raf=null;}
      const amount=document.querySelector('.result-amount');if(amount)amount.textContent=amount.dataset.final;
    }
  }
  function close(){clearTimeout(timer);cancelAnimationFrame(raf);const panel=document.getElementById('viceResult');if(panel)panel.hidden=true;active=false;next();}
  function next(){
    if(active||!queue.length||document.hidden)return;
    const event=queue.shift();active=true;
    const panel=document.getElementById('viceResult');
    if(!panel){active=false;return;}
    const kind=event.kind;
    panel.className='vice-result '+kind;
    panel.replaceChildren();
    const add=(tag,cls,text)=>{const e=document.createElement(tag);e.className=cls;if(text!==undefined)e.textContent=text;panel.append(e);return e};
    const art=window.VICE_MEDIA?.[kind];
    if(art&&moving()){const img=add('img','result-art');img.src=art;img.alt='';}
    add('div','result-shade');
    add('div','result-eyebrow',event.preview?'EFFECT PREVIEW · SAMPLE AMOUNT':event.replay?'REPLAY · HISTORICAL PAPER TRADE':'PAPER TRADE · SETTLED');
    add('h2','result-title',kind==='win'?'VICE PAYDAY':kind==='loss'?'BUSTED':'EVEN STEVEN');
    if(kind==='win'){
      const reels=add('div','result-reels');reels.setAttribute('aria-hidden','true');
      for(let i=0;i<3;i++){const reel=document.createElement('span');reel.style.setProperty('--reel',i);reel.innerHTML='<i>★<br>◆<br>₿<br>★<br>◆<br>₿<br>★</i>';reels.append(reel);}
      const coins=add('div','result-coins');coins.setAttribute('aria-hidden','true');
      for(let i=0;i<16;i++){const coin=document.createElement('b');coin.textContent=i%2?'✦':'₿';coin.style.cssText=`--n:${i};--x:${(i*67)%440-220}px;--r:${i*71}deg`;coins.append(coin);}
    }
    const formatted=(event.net>0?'+':event.net<0?'−':'')+new Intl.NumberFormat('en-US',{style:'currency',currency:'USD'}).format(Math.abs(event.net));
    const amount=add('div','result-amount',formatted);amount.dataset.final=formatted;amount.setAttribute('aria-hidden','true');
    add('p','result-caption',kind==='win'?'Net profit · after trade cost':kind==='loss'?'Net loss · settled result':'No net profit or loss');
    add('div','result-market',event.ticker);
    const dismiss=add('button','result-dismiss','Dismiss ×');dismiss.type='button';dismiss.onclick=close;
    add('div','result-timer');
    panel.hidden=false;
    document.getElementById('viceAnnouncement').textContent=`${event.preview?'Preview. ':event.replay?'Historical replay. ':''}${kind==='win'?'Win':kind==='loss'?'Loss':'Break-even'}. Net ${formatted}. ${event.ticker}`;
    if(kind==='win'&&moving()){
      const start=performance.now();
      const tick=now=>{const p=Math.min(1,(now-start)/1600);amount.textContent='+'+new Intl.NumberFormat('en-US',{style:'currency',currency:'USD'}).format(Math.abs(event.net)*(1-Math.pow(1-p,3)));if(p<1)raf=requestAnimationFrame(tick);else amount.textContent=formatted};
      raf=requestAnimationFrame(tick);
    }
    tune(kind);timer=setTimeout(close,moving()?6500:4500);
  }
  root.ViceResult=event=>{queue.push(event);next();};
  document.addEventListener('DOMContentLoaded',()=>{
    const bar=document.createElement('section');bar.className='vice-controls';bar.setAttribute('aria-label','Appearance and effect previews');
    bar.innerHTML='<div class="vice-edition"><span class="edition-star">✦</span><div>VICE AFTER DARK<small>LIVE MARKETS / PAPER MONEY</small></div></div><div class="vice-control-buttons"><button type="button" id="viceMotion" aria-pressed="true">Motion · on</button><button type="button" id="viceSound" aria-pressed="false">Sound · off</button><button type="button" id="previewWin">Preview win ↗</button><button type="button" id="previewLoss">Preview loss ↘</button></div>';
    document.querySelector('.marquee').after(bar);
    const panel=document.createElement('section');panel.id='viceResult';panel.hidden=true;panel.setAttribute('aria-label','Trade result');document.body.append(panel);
    const announce=document.createElement('div');announce.id='viceAnnouncement';announce.className='sr-only';announce.setAttribute('role','status');announce.setAttribute('aria-live','polite');document.body.append(announce);
    document.getElementById('viceMotion').onclick=()=>{motion=!motion;save('vice-motion',motion?'on':'off');sync();};
    document.getElementById('viceSound').onclick=async()=>{
      sound=!sound;
      if(sound){try{ctx=ctx||new(window.AudioContext||window.webkitAudioContext)();await ctx.resume()}catch{sound=false}}
      const btn=document.getElementById('viceSound');btn.textContent=`Sound · ${sound?'on':'off'}`;btn.setAttribute('aria-pressed',String(sound));
      if(sound)tune('even');else if(ctx)await ctx.suspend();
    };
    for(const kind of ['win','loss'])document.getElementById(kind==='win'?'previewWin':'previewLoss').onclick=()=>{
      if(active||queue.length)return;
      root.ViceResult({kind,net:kind==='win'?12.5:-4.25,ticker:'PREVIEW ONLY · DOES NOT PLACE A TRADE',preview:true});
    };
    reduced.addEventListener('change',sync);sync();
    document.addEventListener('keydown',e=>{if(e.key==='Escape'&&active)close();});
    document.addEventListener('visibilitychange',()=>{if(!document.hidden)next();});
  });
})(globalThis);
