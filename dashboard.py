"""Local Windows dashboard. Public live data; simulated orders only."""
import json, secrets, threading, time, webbrowser, os, csv, io, urllib.error, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from datetime import datetime, timezone
from pathlib import Path
import bot

ROOT=Path(__file__).resolve().parent
TOKEN=secrets.token_urlsafe(32)
LOCK=threading.RLock()
WALLET=threading.Lock()
STATE={'connected':False,'updated':None,'error':'Connecting to public feeds…','markets':[], 'spot':None, 'spots':{}, 'assets':[], 'history':{},'account':{'connected':False,'balance':None,'portfolio':None,'error':'Checking Kalshi account…'}}
ACCOUNT={'time':0,'data':None}
COMMANDS=[]
RELOAD={'adds':0,'wait':set()}
RESET={'go':False}
BANKROLL='25.00'
PUMP_CACHE={}
VOLUME_CACHE={}
CANDLE_SPANS={'1m':(60,120),'5m':(300,96),'15m':(900,96),'1h':(3600,168),'4h':(3600,300),'1d':(86400,180)}
DEFAULTS={'allocation':'0.20','estimated_fee_rate':'0.07','min_price':'0.80','max_price':'0.99','entry_seconds':300,'price_cushion':'100','stop_loss':'0.30','auto':False,'market_enabled':{}}
SETTINGS=ROOT/'dashboard_settings.json'
CFG={**DEFAULTS, **(json.loads(SETTINGS.read_text()) if SETTINGS.exists() else {})}

def candles(symbol, span):
    spec=CANDLE_SPANS.get(span)
    if spec is None:raise ValueError('Unknown chart interval')
    asset=next((item for item in bot.ASSETS if item['symbol']==symbol), None)
    if asset is None:raise ValueError('Unknown coin')
    gran,limit=spec
    url=f'https://api.exchange.coinbase.com/products/{asset["pair"]}/candles?granularity={gran}'
    try:
        rows=bot.get(url, ttl=20)
    except Exception:
        return {'symbol':symbol,'span':span,'candles':[],'error':'Coinbase has no candles for this coin'}
    parsed=[]
    if isinstance(rows, list):
        for row in rows:
            if not isinstance(row, list) or len(row)<5:continue
            try:
                parsed.append({'t':int(row[0]),'l':float(row[1]),'h':float(row[2]),'o':float(row[3]),'c':float(row[4])})
            except (TypeError, ValueError):
                continue
    parsed.sort(key=lambda item:item['t'])
    if span=='4h':
        grouped={}
        for item in parsed:
            key=item['t']-(item['t']%(4*3600))
            have=grouped.get(key)
            if have is None:
                grouped[key]={**item,'t':key}
            else:
                have['h']=max(have['h'], item['h'])
                have['l']=min(have['l'], item['l'])
                have['c']=item['c']
        parsed=[grouped[key] for key in sorted(grouped)]
    return {'symbol':symbol,'span':span,'candles':parsed[-limit:]}

def minute_volumes(symbol, fetch=True):
    """Completed 1-minute Coinbase volume, oldest first. Cached so the desk does not poll every second."""
    now=time.monotonic()
    hit=VOLUME_CACHE.get(symbol)
    if hit and now-hit[0]<20:
        return hit[1]
    if not fetch:
        return hit[1] if hit else []
    asset=next((item for item in bot.ASSETS if item['symbol']==symbol), None)
    if asset is None:
        return []
    url=f'https://api.exchange.coinbase.com/products/{asset["pair"]}/candles?granularity=60'
    try:
        rows=bot.get(url, ttl=15)
    except Exception:
        vols=hit[1] if hit else []
        VOLUME_CACHE[symbol]=(time.monotonic(), vols)
        return vols
    parsed=[]
    if isinstance(rows, list):
        for row in rows:
            if not isinstance(row, list) or len(row)<6:continue
            try:
                parsed.append((int(row[0]), float(row[5])))
            except (TypeError, ValueError):
                continue
    parsed.sort()
    closed=int(time.time())//60*60
    vols=[vol for stamp, vol in parsed if stamp+60<=closed][-40:]
    VOLUME_CACHE[symbol]=(time.monotonic(), vols)
    return vols

def refresh_volumes():
    stale=[item['symbol'] for item in bot.ASSETS if not (VOLUME_CACHE.get(item['symbol']) and time.monotonic()-VOLUME_CACHE[item['symbol']][0]<20)]
    if not stale:return
    with ThreadPoolExecutor(max_workers=len(stale)) as pool:
        list(pool.map(minute_volumes, stale))

def save():
    tmp=SETTINGS.with_suffix('.tmp');tmp.write_text(json.dumps(CFG,indent=2));tmp.replace(SETTINGS)

def config(body):
    values={}
    labels={'allocation':'Cash per trade must be from 1% to 100%','min_price':'Minimum odds must be from 1% to 99.9%','max_price':'Maximum price must be from 1¢ to 99.9¢','price_cushion':'Bitcoin cushion must be from $1 to $10,000','stop_loss':'Stop must be from 10% to 70%'}
    for key,low,high in [('allocation','.01','1'),('min_price','.01','.999'),('max_price','.01','.999'),('price_cushion','1','10000'),('stop_loss','.10','.70')]:
        value=bot.D(body.get(key,CFG[key]))
        if not value.is_finite() or not bot.D(low)<=value<=bot.D(high):raise ValueError(labels[key])
        values[key]=str(value)
    if bot.D(values['min_price'])>bot.D(values['max_price']):raise ValueError('Minimum price exceeds maximum')
    seconds=int(body.get('entry_seconds',CFG['entry_seconds']))
    if not 1<=seconds<=900:raise ValueError('Pick from half a minute up to the full 15 minute round')
    values['entry_seconds']=seconds
    CFG.update(values);save()

def named_presets():
    return [p for p in (CFG.get('custom_presets') or []) if isinstance(p, dict) and p.get('id') and p.get('name')]

def slug_name(name):
    cleaned=''.join(ch.lower() if ch.isalnum() else '-' for ch in name).strip('-')
    return 'mine-'+(cleaned or 'rule')[:24]

def remember_named(name, preset_id=None, create=False):
    name=str(name or '').strip()
    if not name or len(name)>24:raise ValueError('Name the rule in 24 letters or fewer')
    presets=named_presets()
    if create:
        if any(p['name'].lower()==name.lower() for p in presets):
            raise ValueError('You already have a rule with that name')
        target=None
    else:
        target=next((p for p in presets if p['id']==preset_id), None) if str(preset_id or '').startswith('mine-') else None
        if target is None:
            target=next((p for p in presets if p['name'].lower()==name.lower()), None)
        if target and any(p['id']!=target['id'] and p['name'].lower()==name.lower() for p in presets):
            raise ValueError('You already have a rule with that name')
    if target is None:
        new_id=slug_name(name)
        base, n = new_id, 2
        taken={p['id'] for p in presets}|{p['id'] for p in bot.PRESETS}
        while new_id in taken:
            new_id=f'{base}-{n}'; n += 1
        target={'id':new_id,'name':name}
        presets.append(target)
    else:
        target['name']=name
    for key in ('min_price','max_price','entry_seconds','price_cushion','allocation','stop_loss'):
        target[key]=CFG.get(key, DEFAULTS.get(key))
    CFG['custom_presets']=presets
    CFG['preset_id']=target['id']
    save()
    return target['name']

def _stop_candidates(db, markets):
    """Open tickets that have not already sold half, with the bid from the market we just read."""
    by={m['ticker']:m for m in markets}
    rows=db.execute('SELECT ticker,side,contracts,cost FROM trades WHERE closed IS NULL AND halved=0').fetchall()
    found=[]
    for ticker,side,n,cost in rows:
        market=by.get(ticker)
        if not market or market.get('status')!='active':continue
        bid=market.get(side+'_bid_dollars')
        if bid in (None,''):
            opp=market.get(('no' if side=='yes' else 'yes')+'_ask_dollars')
            if opp in (None,''):continue
            bid=bot.D(1)-bot.D(opp)
        found.append((ticker,side,n,cost,bid,market.get('spot'),market.get('floor_strike'),market.get('close_time')))
    return found

def rows(db):
    names=['ticker','side','contracts','price','fee','cost','opened','closed','payout','preset','review','banked','halved','doubled']
    return [dict(zip(names,r)) for r in db.execute('SELECT ticker,side,contracts,price,fee,cost,opened,closed,payout,preset,review,banked,halved,doubled FROM trades ORDER BY opened DESC').fetchall()]

def hydrate(db):
    history=rows(db)
    free=bot.cash(db)
    reserved=sum((bot.D(t['cost']) for t in history if not t['closed']),bot.D(0))
    pnl=sum((bot.D(t['payout'])-bot.D(t['cost']) for t in history if t['closed']),bot.D(0))
    closed=[t for t in history if t['closed']]
    return {'cash':str(free),'reserved':str(reserved),'equity_cost_basis':str(free+reserved),'realized':str(pnl),
            'wins':sum(bot.D(t['payout'])>bot.D(t['cost']) for t in closed),'settled':len(closed),'trades':history}

def execute(db,cmd,markets,prices,cfg):
    ticker=cmd['ticker'];m=next((m for m in markets if m['ticker']==ticker),None)
    if cmd['action']=='sell':
        trade=db.execute('SELECT side,contracts,cost,fee,banked FROM trades WHERE ticker=? AND closed IS NULL',(ticker,)).fetchone()
        if not trade:raise ValueError('Position is already closed')
        fresh=bot.get(bot.API+'/markets/'+ticker)['market']
        if fresh.get('status')!='active' or bot.stamp(fresh['close_time'])<=bot.utc():raise ValueError('Market closed; waiting for settlement')
        side,n,cost,paid,banked=trade
        book=bot.get(bot.API+'/markets/'+ticker+'/orderbook')
        sell_n=bot.half_contracts(n) if cmd.get('half') and int(n)>=2 else int(n)
        sold=bot.sell_fill(book, side, sell_n, cfg['estimated_fee_rate'])
        if not sold:raise ValueError('The book cannot take the sell')
        price,proceeds=sold
        name=(bot.asset_of(ticker) or {}).get('name') or ticker
        with db:
            if sell_n<int(n):
                remain_n,remain_cost,remain_fee,locked=bot.half_cut(cost, paid, n, sell_n, proceeds)
                db.execute('UPDATE trades SET contracts=?,cost=?,fee=?,banked=?,halved=1 WHERE ticker=?',(remain_n,str(remain_cost),str(remain_fee),str(bot.D(banked or 0)+locked),ticker))
                db.execute('UPDATE wallet SET cash=? WHERE id=1',(str(bot.cash(db)+proceeds),))
                return f'Sold half of {name}. ${proceeds} back, {remain_n} contracts stay.'
            stored=proceeds+bot.D(banked or 0)
            db.execute('UPDATE trades SET closed=?,payout=? WHERE ticker=?',(bot.utc().isoformat(),str(stored),ticker))
            db.execute('UPDATE wallet SET cash=? WHERE id=1',(str(bot.cash(db)+proceeds),))
        if cmd.get('half'):
            return f'Sold {name}. ${proceeds} back. One contract has no half to keep.'
        return 'Position sold. Estimated proceeds $'+str(proceeds)
    if not m and not cmd.get('known'):raise ValueError('Market no longer available')
    if not cmd.get('double') and bot.busy(db,ticker):raise ValueError('This coin already has an open position')
    if not cmd.get('double') and db.execute('SELECT 1 FROM trades WHERE ticker=?',(ticker,)).fetchone():raise ValueError('Already traded this round')
    fresh=cmd.get('known') or bot.get(bot.API+'/markets/'+ticker)['market']
    if fresh.get('status')!='active' or bot.stamp(fresh['close_time'])<=bot.utc():raise ValueError('Market closed')
    side=cmd['side']
    if side not in ('yes','no'):raise ValueError('Invalid side')
    meta=bot.asset_of(ticker)
    if cmd.get('automatic'):
        prices=bot.spots()
    spot=prices.get(meta['symbol']) if meta else None
    anchor=prices.get('BTC')
    if cmd.get('automatic') and not cmd.get('double'):
        live=bot.book_mid(meta['symbol'], 0.25) if meta else None
        if live is None:raise ValueError('The live price did not answer')
        spot=live
        if bot.signal(fresh,spot,bot.utc(),cfg,anchor=anchor,coin_move=cmd.get('coin_move'),btc_move=cmd.get('btc_move'))!=side:raise ValueError('Entry signal changed')
    book=None
    if 'pulled' in cmd:
        pulled=cmd['pulled'] or {}
        if pulled.get('seconds',0)>5:raise ValueError('Quote delayed')
        if pulled.get('error'):raise ValueError(pulled['error'])
        quote=pulled.get('quote')
        book=pulled.get('book')
    else:
        started=time.monotonic();book=bot.get(bot.API+'/markets/'+ticker+'/orderbook');quote=bot.quote(book,side)
        if time.monotonic()-started>5:raise ValueError('Quote delayed')
    if not quote:raise ValueError('No executable ask on the book')
    price,depth=quote
    if not 0 < price < 1:raise ValueError('Ask is not a tradable price')
    if cmd.get('automatic'):
        # Favorites print at 99.2¢–99.9¢. A hard 99¢ cap was skipping almost every armed coin.
        if price < bot.D(cfg['min_price']):raise ValueError('Ask is below your minimum odds')
    else:
        limit=bot.D(cmd.get('limit', cfg['max_price']))
        if price>limit:raise ValueError('Ask exceeds your limit')
    if bot.stamp(fresh['close_time'])<=bot.utc():raise ValueError('Round expired')
    available=bot.cash(db)
    one=price+bot.fee(1, price, cfg['estimated_fee_rate'])
    if cmd.get('automatic'):
        # Stake is already capped for the whole round. The percent is only a fallback.
        stake=bot.D(cmd.get('stake') or bot.fair_stake(available, cfg['allocation'], 1))
        spend=min(stake, available)
        if not cmd.get('fair') and spend < one <= available:
            spend=one
    else:
        asked=bot.D(cmd.get('amount', 100000))
        spend=min(available*bot.D(cfg['allocation']), asked, available)
        if spend < one <= min(asked, available):
            spend=one
    if spend < one:raise ValueError('Not enough cash left for one contract')
    if book:
        filled=bot.buy_fill(book, side, spend, cfg['estimated_fee_rate'], None if cmd.get('automatic') else limit)
        if not filled:raise ValueError('Not enough cash left for one contract')
        price,n=filled
    else:
        n=bot.quantity(available, price, depth, cfg, budget=spend)
    if not n:raise ValueError('Not enough cash left for one contract')
    if cmd.get('double'):
        if not bot.add_on(db, ticker, side, n, price, cfg):raise ValueError('This ticket was already doubled')
        return 'Doubled '+ticker+' '+('Over' if side=='yes' else 'Under')+' · +'+str(n)+' at $'+str(price)
    if not bot.enter(db, ticker, side, n, price, cfg, budget=spend):raise ValueError('Entry rejected')
    return 'Bought '+ticker+' '+('Over' if side=='yes' else 'Under')+' · '+str(n)+' at $'+str(price)

def fill_now(cmd, cfg):
    """Place a manual paper order immediately, instead of waiting for the next desk pass."""
    db=bot.database(ROOT/'paper.sqlite3')
    try:
        with WALLET:
            if cmd.get('action')=='buy':
                raw=bot.get(bot.API+'/markets/'+cmd['ticker'])['market']
                cmd={**cmd, 'known':raw}
                return execute(db, cmd, [bot.view(raw)], {}, cfg)
            return execute(db, cmd, [], {}, cfg)
    finally:
        db.close()

def pull_book(ticker, side):
    """Read the Kalshi book at the moment of the buy. A cached ask is already behind the live coin."""
    started=time.monotonic()
    try:
        book=bot.get(bot.API+'/markets/'+ticker+'/orderbook')
        found=bot.quote(book, side)
        return {'quote':found,'book':book,'seconds':time.monotonic()-started}
    except Exception as exc:
        return {'error':str(exc),'seconds':time.monotonic()-started}

def claim_unnamed(db):
    # Trades placed before a custom rule had a name were tagged "custom".
    presets=named_presets()
    if len(presets)!=1: return
    with db:
        db.execute("UPDATE trades SET preset=? WHERE preset='custom'", (presets[0]['id'],))

def pump_board(board):
    """Public Pump.fun coin list. Cached so the page does not trip their limit."""
    board='hot' if board=='hot' else 'new'
    now=time.monotonic()
    hit=PUMP_CACHE.get(board)
    if hit and now-hit[0]<12:
        return hit[1]
    sort='last_trade_timestamp' if board=='hot' else 'created_timestamp'
    query=urllib.parse.urlencode({'offset':'0','limit':'40','sort':sort,'order':'DESC','includeNsfw':'false'})
    request=urllib.request.Request('https://frontend-api-v3.pump.fun/coins?'+query, headers={'Accept':'application/json','User-Agent':'Edger-Paper/1.0'})
    try:
        with urllib.request.urlopen(request, timeout=12) as response:
            raw=json.load(response)
    except urllib.error.HTTPError as exc:
        if hit:return {**hit[1],'stale':True,'error':f'Pump.fun asked for a pause ({exc.code}). Showing the last read.'}
        return {'board':board,'coins':[],'stale':False,'error':f'Pump.fun returned {exc.code}.'}
    except Exception:
        if hit:return {**hit[1],'stale':True,'error':'Pump.fun did not answer. Showing the last read.'}
        return {'board':board,'coins':[],'stale':False,'error':'Pump.fun did not answer.'}
    coins=[]
    for coin in raw if isinstance(raw, list) else []:
        if coin.get('nsfw') or coin.get('is_banned') or coin.get('hidden'):continue
        name=str(coin.get('name') or '').strip()
        symbol=str(coin.get('symbol') or '').strip()
        mint=str(coin.get('mint') or '').strip()
        if not name or not symbol or not mint:continue
        image=coin.get('image_uri')
        image=image if isinstance(image, str) and image.startswith('https://') else ''
        text=str(coin.get('description') or '').replace('\n',' ').strip()
        if len(text)>140:text=text[:137]+'...'
        coins.append({'mint':mint,'name':name[:48],'symbol':symbol[:16],'description':text,'image':image,'usd':coin.get('usd_market_cap'),'created':coin.get('created_timestamp'),'traded':coin.get('last_trade_timestamp'),'complete':bool(coin.get('complete')),'live':bool(coin.get('is_currently_live')),'creator':str(coin.get('username') or '')[:24]})
        if len(coins)>=30:break
    payload={'board':board,'coins':coins,'fetched':bot.utc().isoformat(),'stale':False,'error':None}
    PUMP_CACHE[board]=(time.monotonic(), payload)
    return payload

def worker():
    db=bot.database(ROOT/'paper.sqlite3')
    last_settle=0.0
    last_work=0.0
    last_review=0.0
    while True:
        try:
            claim_unnamed(db)
            reloaded=False
            reload_note=''
            with LOCK:
                wipe=RESET['go']
                RESET['go']=False
                adds=0 if wipe else RELOAD['adds']
                RELOAD['adds']=0
            if wipe:
                with WALLET:
                    bot.reset_paper(db)
                RELOAD['wait']=set()
                with LOCK:
                    STATE['cash']=BANKROLL
                    STATE['reserved']='0'
                    STATE['realized']='0'
                    STATE['wins']=0
                    STATE['settled']=0
                    STATE['trades']=[]
                    STATE['message']='Cash is back to $25. Wins and losses are cleared.'
                    STATE['message_time']=time.time()
            if adds:
                bump=bot.D(BANKROLL)*adds
                with WALLET, db:
                    cash=bot.cash(db)+bump
                    db.execute('UPDATE wallet SET cash=? WHERE id=1',(str(cash),))
                    open_ids=[row[0] for row in db.execute('SELECT ticker FROM trades WHERE closed IS NULL')]
                RELOAD['wait']=set(open_ids)
                reloaded=True
                shown=format(bump,'f')
                if shown.endswith('.00'):shown=shown[:-3]
                reload_note=f'Added ${shown} to BuckMe.'
                with LOCK:
                    STATE['cash']=str(cash)
                    STATE['message']=reload_note+(' Auto will wait until the open trades finish.' if open_ids else '')
                    STATE['message_time']=time.time()
            if RELOAD['wait']:
                still={row[0] for row in db.execute('SELECT ticker FROM trades WHERE closed IS NULL')}
                RELOAD['wait']=RELOAD['wait'] & still
            with ThreadPoolExecutor(max_workers=2) as pool:
                listed_job=pool.submit(bot.rounds)
                prices_job=pool.submit(bot.spots)
                listed=listed_job.result()
                prices_job.result()
                prices=bot.spots()
            if not prices:raise ValueError('Spot prices are unavailable')
            bot.refresh_books()
            prices=bot.spots()
            anchor=prices.get('BTC')
            history=STATE.get('history') if isinstance(STATE.get('history'),dict) else {}
            def moved(symbol):
                vals=[]
                for point in history.get(symbol) or []:
                    try:vals.append(float(point['price']))
                    except (TypeError, ValueError, KeyError):continue
                if len(vals)<8:return None
                return max(vals)-min(vals)
            btc_move=moved('BTC')
            markets=[]
            for raw in listed:
                row=bot.view(raw)
                spot=prices.get(row.get('symbol'))
                reference=row.get('floor_strike') if row.get('floor_strike') not in (None,'') else (spot if spot is not None else None)
                coin_move=moved(row.get('symbol'))
                gap=bot.required_gap(CFG, reference, anchor, coin_move, btc_move, row.get('symbol')) if reference is not None else None
                row['coin_move']=coin_move
                row['btc_move']=btc_move
                row['spot']=str(spot) if spot is not None else None
                row['cushion']=str(gap) if gap is not None else None
                try:
                    left=(bot.stamp(row['close_time'])-bot.utc()).total_seconds()
                except Exception:
                    left=None
                row['over_need']=str(bot.over_need(gap, max(left, 0), CFG.get('entry_seconds', 300))) if gap is not None and left is not None else None
                vols=minute_volumes(row.get('symbol'), fetch=False) if row.get('symbol') else []
                ratio=bot.volume_ratio(vols)
                row['volume_ratio']=None if ratio is None else round(ratio, 2)
                row['volume_hot']=bool(bot.volume_surge(vols))
                markets.append(row)
            assets=[]
            for item in bot.ASSETS:
                spot=prices.get(item['symbol'])
                assets.append({'series':item['series'],'symbol':item['symbol'],'name':item['name'],'spot':str(spot) if spot is not None else None})
            with LOCK:
                cfg=json.loads(json.dumps(CFG))
            def publish(message=None, announce=False, record_prices=True):
                with LOCK:
                    history=STATE.get('history') if isinstance(STATE.get('history'),dict) else {}
                    if record_prices:
                        now_ts=time.time()
                        for symbol,price in prices.items():
                            history[symbol]=(history.get(symbol,[])+[{'time':now_ts,'price':float(price)}])[-360:]
                    btc=prices.get('BTC')
                    live=sum(row.get('status')=='active' for row in markets)
                    STATE.update(connected=True,error=None,updated=bot.utc().isoformat(),spot=str(btc) if btc is not None else None,spots={k:str(v) for k,v in prices.items()},assets=assets,markets=markets,history=history,account=ACCOUNT['data'],scan={'coins':len(bot.ASSETS),'priced':len(prices),'live':live},presets=bot.account_presets(db, named_presets()),**hydrate(db))
                    if message and (announce or message!=STATE.get('message')):
                        STATE['message']=message
                        STATE['message_time']=time.time()
            publish(record_prices=False)
            if time.monotonic()-last_work<0.8:
                time.sleep(0.2)
                continue
            refresh_volumes()
            with LOCK:
                commands=COMMANDS[:];COMMANDS.clear()
            message=None
            bought=[]
            for cmd in commands:
                try:
                    with WALLET:
                        message=execute(db,cmd,markets,prices,cfg)
                    if str(message).startswith('Bought '):bought.append(message)
                except Exception as exc:message='Skipped: '+str(exc)
            if cfg['auto'] and not RELOAD['wait']:
                notes=[]
                bankroll=bot.cash(db)
                seats=set()
                for raw in listed:
                    if raw.get('status')!='active':continue
                    if not cfg['market_enabled'].get(raw['ticker'],True):continue
                    meta=bot.asset_of(raw['ticker'])
                    if not meta or meta['symbol'] in seats:continue
                    if bot.busy(db,raw['ticker']) or db.execute('SELECT 1 FROM trades WHERE ticker=?',(raw['ticker'],)).fetchone():continue
                    seats.add(meta['symbol'])
                ready=[]
                for raw in listed:
                    if raw.get('status')!='active':continue
                    if not cfg['market_enabled'].get(raw['ticker'],True):continue
                    if bot.busy(db,raw['ticker']) or db.execute('SELECT 1 FROM trades WHERE ticker=?',(raw['ticker'],)).fetchone():continue
                    meta=bot.asset_of(raw['ticker'])
                    spot=bot.book_mid(meta['symbol'], 0.35) if meta else None
                    if spot is None:
                        notes.append('Auto skipped '+raw['ticker']+': The live price did not answer')
                        continue
                    if meta and bot.volume_surge(minute_volumes(meta['symbol'])):
                        ratio=bot.volume_ratio(minute_volumes(meta['symbol']))
                        shown=f'{ratio:.1f}×' if ratio is not None else 'twice'
                        notes.append('Auto skipped '+raw['ticker']+': The last three minutes traded '+shown+' a normal minute')
                        continue
                    side=bot.signal(raw,spot,bot.utc(),cfg,anchor=anchor,coin_move=moved(meta['symbol']) if meta else None,btc_move=btc_move)
                    if side:ready.append((raw, side, moved(meta['symbol']) if meta else None))
                if ready:
                    with ThreadPoolExecutor(max_workers=len(ready)) as pool:
                        jobs={pool.submit(pull_book, raw['ticker'], side): (raw, side, coin_move) for raw, side, coin_move in ready}
                        pulled=[(job.result(), *jobs[job]) for job in jobs]
                    priced=[]
                    for book, raw, side, coin_move in pulled:
                        quote=(book or {}).get('quote')
                        if (book or {}).get('error') or not quote:
                            notes.append('Auto skipped '+raw['ticker']+': '+((book or {}).get('error') or 'No executable ask on the book'))
                            continue
                        if quote[0] < bot.D(cfg['min_price']):
                            notes.append('Auto skipped '+raw['ticker']+': Ask is below your minimum odds')
                            continue
                        blocked=bot.skip_band(side, quote[0])
                        if blocked:
                            notes.append('Auto skipped '+raw['ticker']+': '+blocked)
                            continue
                        if bot.spread_wide((book or {}).get('book'), side):
                            width=bot.book_spread(book.get('book'), side)
                            notes.append('Auto skipped '+raw['ticker']+': The book is '+bot._cents(width)+' wide')
                            continue
                        priced.append((book, raw, side, coin_move, quote))
                    open_rows=db.execute('SELECT side,cost FROM trades WHERE closed IS NULL').fetchall()
                    held={'yes':sum((bot.D(cost) for s,cost in open_rows if s=='yes'), bot.D(0)), 'no':sum((bot.D(cost) for s,cost in open_rows if s=='no'), bot.D(0))}
                    side_cap=bot.same_side_cap(bankroll, held['yes'], held['no'])
                    fair=bot.fair_stake(bankroll, cfg['allocation'], max(len(seats), len(priced)))
                    for book, raw, side, coin_move, quote in priced:
                        room=side_cap-held[side]
                        if room <= 0:
                            notes.append('Auto skipped '+raw['ticker']+': '+('Over' if side=='yes' else 'Under')+' already holds half the bankroll')
                            continue
                        try:
                            left=(bot.stamp(raw['close_time'])-bot.utc()).total_seconds()
                        except Exception:
                            left=None
                        seats_n=max(len(seats), len(priced))
                        if bot.confident_finish(quote[0], left):
                            stake=min(bot.fair_stake(bankroll, cfg['allocation'], seats_n, '250'), room)
                        else:
                            stake=(min(fair, room)*bot.edge_scale(quote[0])).quantize(bot.D('0.01'), rounding=bot.ROUND_FLOOR)
                        if stake < bot.D('1'):
                            notes.append('Auto skipped '+raw['ticker']+': The ask leaves too little room to size a ticket')
                            continue
                        held[side]+=stake
                        try:
                            with WALLET:
                                note=execute(db,{'action':'buy','ticker':raw['ticker'],'side':side,'automatic':True,'stake':str(stake),'fair':True,'known':raw,'coin_move':coin_move,'btc_move':btc_move,'pulled':book},markets,prices,cfg)
                            notes.append(note)
                            if str(note).startswith('Bought '):bought.append(note)
                        except Exception as exc:notes.append('Auto skipped '+raw['ticker']+': '+str(exc))
                doubles=[]
                for ticker,side,cost,doubled,halved in db.execute('SELECT ticker,side,cost,doubled,halved FROM trades WHERE closed IS NULL'):
                    if int(doubled or 0) or int(halved or 0):continue
                    market=next((item for item in markets if item['ticker']==ticker), None)
                    if not market or market.get('status')!='active':continue
                    try:
                        left=(bot.stamp(market['close_time'])-bot.utc()).total_seconds()
                    except Exception:
                        continue
                    if 0<left<=120:doubles.append((ticker, side, cost, left))
                if doubles:
                    with ThreadPoolExecutor(max_workers=len(doubles)) as pool:
                        jobs={pool.submit(pull_book, ticker, side):(ticker, side, cost, left) for ticker, side, cost, left in doubles}
                        for job in jobs:
                            ticker, side, cost, left=jobs[job]
                            book=job.result()
                            quote=(book or {}).get('quote')
                            if (book or {}).get('error') or not quote or not bot.double_down(quote[0], left):
                                continue
                            if bot.spread_wide((book or {}).get('book'), side):continue
                            raw=next((item for item in markets if item['ticker']==ticker), None)
                            try:
                                with WALLET:
                                    note=execute(db,{'action':'buy','ticker':ticker,'side':side,'automatic':True,'double':True,'stake':str(cost),'fair':True,'known':raw,'pulled':book},markets,prices,cfg)
                                notes.append(note)
                                if str(note).startswith('Doubled '):bought.append(note)
                            except Exception as exc:notes.append('Double skipped '+ticker+': '+str(exc))
                if not bought and notes:message=notes[-1]
            stops=[]
            for ticker,side,n,cost,bid,spot,strike,close in _stop_candidates(db, markets):
                if not bot.underwater(n, bid, cost, cfg['estimated_fee_rate'], cfg.get('stop_loss','0.30')):continue
                if not bot.against_line(side, spot, strike):continue
                try:
                    left=(bot.stamp(close)-bot.utc()).total_seconds()
                except Exception:
                    left=None
                if bot.hold_for_print(left, bid):continue
                try:
                    with WALLET:
                        note=execute(db,{'action':'sell','ticker':ticker,'half':True},markets,prices,cfg)
                    stops.append(note)
                except Exception as exc:stops.append('Stop skipped '+ticker+': '+str(exc))
            if stops:
                bought=list(bought)+stops
            if bought:
                message=' · '.join(bought)
            if reloaded:
                note=reload_note+(' Auto will wait until the open trades finish.' if RELOAD['wait'] else '')
                message=note if not bought else note+' · '+message
                bought=bought or ['reload']
            # Show the fill before settlement and account calls, which can take several seconds.
            publish(message, announce=bool(bought))
            now_mono=time.monotonic()
            if now_mono-last_settle>=1:
                with WALLET:
                    bot.settle(db)
                last_settle=now_mono
            if now_mono-last_review>=20:
                bot.refresh_reviews(db);last_review=now_mono
            if now_mono-ACCOUNT['time']>=30:
                ACCOUNT['data']=bot.account();ACCOUNT['time']=now_mono
            publish(record_prices=False)
            last_work=time.monotonic()
        except Exception as exc:
            limited='429' in str(exc) or 'Too Many Requests' in str(exc)
            with LOCK:
                if limited:
                    note='Too many requests. Pausing the wire for a moment.'
                    STATE['error']=note
                    if STATE.get('message')!=note:
                        STATE['message']=note
                        STATE['message_time']=time.time()
                else:
                    STATE.update(connected=False,error=str(exc),**hydrate(db))
                    # Never leave queued manual orders waiting to execute after a feed outage.
                    if COMMANDS:STATE['message']='The feed blinked. Your order is still waiting.'
            if limited:time.sleep(8)
        time.sleep(0.25)

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def send(self,status,data,kind='application/json'):
        data=data if isinstance(data,bytes) else json.dumps(data).encode()
        self.send_response(status);self.send_header('Content-Type',kind);self.send_header('Content-Length',str(len(data)))
        self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff');self.send_header('X-Frame-Options','DENY');self.end_headers();self.wfile.write(data)
    def send_media(self,path,kind):
        size=path.stat().st_size
        start,end=0,size-1
        status=200
        header=self.headers.get('Range')
        if header and header.startswith('bytes='):
            spec=header.split('=',1)[1].split(',')[0].strip()
            left,_,right=spec.partition('-')
            try:
                if left=='':
                    start=max(0,size-int(right or 0))
                else:
                    start=int(left)
                    end=int(right) if right else size-1
            except ValueError:
                start,end=0,size-1
            end=min(end,size-1)
            if start>=size or start>end:
                self.send_response(416);self.send_header('Content-Range',f'bytes */{size}');self.end_headers();return
            status=206
        length=end-start+1
        self.send_response(status)
        self.send_header('Content-Type',kind)
        self.send_header('Accept-Ranges','bytes')
        self.send_header('Content-Length',str(length))
        if status==206:self.send_header('Content-Range',f'bytes {start}-{end}/{size}')
        self.send_header('Cache-Control','no-store');self.send_header('X-Content-Type-Options','nosniff')
        self.end_headers()
        with path.open('rb') as handle:
            handle.seek(start)
            left=length
            while left:
                chunk=handle.read(min(262144,left))
                if not chunk:break
                try:self.wfile.write(chunk)
                except (BrokenPipeError,ConnectionResetError):return
                left-=len(chunk)
    def valid_host(self):
        return self.headers.get('Host')==f'127.0.0.1:{self.server.server_port}'
    def do_GET(self):
        if not self.valid_host():return self.send(403,{'error':'Use the local dashboard URL'})
        target=urllib.parse.urlparse(self.path)
        if target.path=='/':return self.send(200,(ROOT/'dashboard.html').read_bytes(),'text/html; charset=utf-8')
        if target.path.startswith('/cities/'):
            name=Path(target.path).name
            folder=(ROOT/'assets'/'cities').resolve()
            file=(folder/name).resolve()
            if file.is_file() and file.parent==folder and name.endswith(('.jpg','.mp4')):
                kind='video/mp4' if name.endswith('.mp4') else 'image/jpeg'
                return self.send_media(file,kind)
            return self.send(404,{'error':'Not found'})
        if target.path.startswith('/chips/'):
            name=Path(target.path).name
            folder=(ROOT/'assets'/'chips').resolve()
            file=(folder/name).resolve()
            if file.is_file() and file.parent==folder and name.endswith('.png'):
                return self.send_media(file,'image/png')
            return self.send(404,{'error':'Not found'})
        if target.path.startswith('/radio/'):
            name=Path(target.path).name
            folder=(ROOT/'assets'/'radio').resolve()
            file=(folder/name).resolve()
            if file.is_file() and file.parent==folder and name.endswith('.mp3'):
                return self.send_media(file,'audio/mpeg')
            return self.send(404,{'error':'Not found'})
        if target.path=='/memes':return self.send(200,(ROOT/'memes.html').read_bytes(),'text/html; charset=utf-8')
        if target.path=='/api/memes':
            board=(urllib.parse.parse_qs(target.query).get('board') or ['new'])[0]
            return self.send(200,pump_board(board))
        if target.path=='/api/candles':
            query=urllib.parse.parse_qs(target.query)
            symbol=(query.get('symbol') or ['BTC'])[0]
            span=(query.get('span') or ['15m'])[0]
            try:return self.send(200,candles(symbol, span))
            except ValueError as exc:return self.send(400,{'error':str(exc)})
        if self.path=='/api/state':
            with LOCK:return self.send(200,{**STATE,'settings':CFG,'token':TOKEN,'server_time':bot.utc().isoformat()})
        if self.path=='/api/export':
            with LOCK: trades=list(STATE.get('trades',[]))
            out=io.StringIO();writer=csv.DictWriter(out,fieldnames=['ticker','side','contracts','price','fee','cost','opened','closed','payout']);writer.writeheader();writer.writerows(trades)
            return self.send(200,out.getvalue().encode(),'text/csv')
        self.send(404,{'error':'Not found'})
    def do_POST(self):
        if not self.valid_host() or self.headers.get('X-Dashboard-Token')!=TOKEN:return self.send(403,{'error':'Invalid local session'})
        if self.headers.get('Origin') not in (None,f'http://127.0.0.1:{self.server.server_port}'):return self.send(403,{'error':'Invalid origin'})
        try:
            size=int(self.headers.get('Content-Length',0))
            if not 0<size<8192:raise ValueError('Invalid request size')
            body=json.loads(self.rfile.read(size))
            order=None
            with LOCK:
                if self.path=='/api/settings':
                    config(body)
                    name=str(body.get('name') or '').strip()
                    if name:
                        remember_named(name, None if body.get('create') else body.get('id'), create=bool(body.get('create')))
                    else:
                        match=next((p['id'] for p in bot.PRESETS+named_presets() if bot.D(CFG['min_price'])==bot.D(p['min_price']) and bot.D(CFG['max_price'])==bot.D(p['max_price']) and int(CFG['entry_seconds'])==int(p['entry_seconds']) and bot.D(CFG['price_cushion'])==bot.D(p['price_cushion']) and bot.D(CFG['allocation'])==bot.D(p['allocation'])), 'custom')
                        CFG['preset_id']=match
                        save()
                elif self.path=='/api/preset':
                    preset=next((p for p in bot.PRESETS+named_presets() if p['id']==body.get('id')), None)
                    if not preset:raise ValueError('Unknown preset')
                    for key in ('min_price','max_price','entry_seconds','price_cushion','allocation','stop_loss'):
                        if key in preset:CFG[key]=preset[key]
                    CFG['preset_id']=preset['id']
                    save()
                elif self.path=='/api/auto':CFG['auto']=bool(body['enabled']);save()
                elif self.path=='/api/reload':RELOAD['adds']+=1
                elif self.path=='/api/reset':RESET['go']=True
                elif self.path=='/api/watch':CFG['market_enabled'][body['ticker']]=bool(body['enabled']);save()
                elif self.path=='/api/order':
                    if body.get('action') not in ('buy','sell'):raise ValueError('Invalid action')
                    if body['action']=='buy':
                        if not body.get('ticker'):raise ValueError('Pick a coin first')
                        for k in ('amount','limit'):
                            v=bot.D(body[k])
                            if not v.is_finite() or v<=0:raise ValueError('Invalid '+k)
                        if bot.D(body['limit'])>=1:raise ValueError('Limit must be below $1')
                    order=(dict(body), json.loads(json.dumps(CFG)))
                else:return self.send(404,{'error':'Not found'})
            if order:
                note=fill_now(*order)
                return self.send(200,{'ok':True,'message':note})
            self.send(200,{'ok':True})
        except Exception as exc:self.send(400,{'error':str(exc)})

def main():
    # Shares the CLI bot's lock so the two cannot spend the same paper wallet.
    lock=open(ROOT/'bot.lock','a+b');lock.seek(0);lock.write(b'0');lock.flush();lock.seek(0)
    try:
        if os.name=='nt':
            import msvcrt;msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
        else:
            import fcntl;fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    except OSError:raise SystemExit('A bot is already running. Close it before starting the dashboard.')
    # A saved Auto choice stays on. A new settings file still starts paused.
    server=ThreadingHTTPServer(('127.0.0.1',8765),Handler)
    threading.Thread(target=worker,daemon=True).start()
    url='http://127.0.0.1:8765'
    print('PAPER dashboard: '+url+' | Stop with Ctrl+C. No real orders are supported.',flush=True)
    if not os.environ.get('BOT_NO_BROWSER'):webbrowser.open(url)
    try:server.serve_forever()
    except KeyboardInterrupt:pass
    finally:server.server_close();lock.close()

if __name__=='__main__':main()
