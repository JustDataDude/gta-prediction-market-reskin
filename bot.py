"""Paper desk with a live Kalshi order path that stays off until it is armed."""
import argparse
import base64
import json
import math
import os
import re
import socket
import sqlite3
import ssl
import statistics
import struct
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal, ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
API = 'https://external-api.kalshi.com/trade-api/v2'
ET = ZoneInfo('America/New_York')
MONTHS = ['JAN','FEB','MAR','APR','MAY','JUN','JUL','AUG','SEP','OCT','NOV','DEC']
D = lambda x: Decimal(str(x))
_CREDS = None
_MISSING = {}
_CACHE = {}
_NET = threading.Lock()
_PAUSE_UNTIL = 0.0
_KALSHI_GAP = 0.15
_KALSHI_NEXT = 0.0
_SPOT_LOCK = threading.Lock()
_STREAM_LOCK = threading.Lock()
_STREAM_ON = False
_SPOTS = {'live': 0.0, 'prices': {}, 'seen': {}, 'book_at': {}, 'book_mono': {}}
_BOOK_CACHE = {}
# Up-or-down 15-minute crypto books. Comparison and date markets are a different contract.
ASSETS = [
    {'series': 'KXBTC15M', 'symbol': 'BTC', 'name': 'Bitcoin', 'pair': 'BTC-USD'},
    {'series': 'KXETH15M', 'symbol': 'ETH', 'name': 'Ethereum', 'pair': 'ETH-USD'},
    {'series': 'KXSOL15M', 'symbol': 'SOL', 'name': 'Solana', 'pair': 'SOL-USD'},
    {'series': 'KXXRP15M', 'symbol': 'XRP', 'name': 'XRP', 'pair': 'XRP-USD'},
    {'series': 'KXDOGE15M', 'symbol': 'DOGE', 'name': 'Dogecoin', 'pair': 'DOGE-USD'},
    {'series': 'KXBNB15M', 'symbol': 'BNB', 'name': 'BNB', 'pair': 'BNB-USD'},
    {'series': 'KXZEC15M', 'symbol': 'ZEC', 'name': 'Zcash', 'pair': 'ZEC-USD'},
    {'series': 'KXHYPE15M', 'symbol': 'HYPE', 'name': 'Hyperliquid', 'pair': 'HYPE-USD'},
    {'series': 'KXNEAR15M', 'symbol': 'NEAR', 'name': 'NEAR', 'pair': 'NEAR-USD'},
]
BY_SERIES = {item['series']: item for item in ASSETS}
PRESETS = [
    {'id': 'conservative', 'name': 'Conservative', 'min_price': '0.90', 'max_price': '0.999', 'entry_seconds': 120, 'price_cushion': '150', 'allocation': '0.10'},
    {'id': 'standard', 'name': 'Standard', 'min_price': '0.80', 'max_price': '0.999', 'entry_seconds': 300, 'price_cushion': '100', 'allocation': '0.20'},
    {'id': 'favorites', 'name': 'Favorites', 'min_price': '0.80', 'max_price': '0.999', 'entry_seconds': 300, 'price_cushion': '60', 'allocation': '0.20'},
    {'id': 'aggressive', 'name': 'Aggressive', 'min_price': '0.60', 'max_price': '0.999', 'entry_seconds': 300, 'price_cushion': '25', 'allocation': '0.35'},
    {'id': 'sniper', 'name': 'Sniper', 'min_price': '0.95', 'max_price': '0.999', 'entry_seconds': 90, 'price_cushion': '200', 'allocation': '0.15'},
]

def credentials():
    global _CREDS
    if _CREDS is not None:
        return _CREDS or None
    key_id = ROOT/'secrets'/'kalshi_key_id.txt'
    pem = ROOT/'secrets'/'kalshi_private_key.pem'
    if not key_id.exists() or not pem.exists():
        _CREDS = False
        return None
    from cryptography.hazmat.primitives.serialization import load_pem_private_key
    _CREDS = (key_id.read_text(encoding='utf-8').strip(), load_pem_private_key(pem.read_bytes(), password=None))
    return _CREDS

def auth_headers(method, path):
    creds = credentials()
    if not creds:
        raise RuntimeError('Kalshi API key is not saved')
    key_id, private_key = creds
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    timestamp = str(int(time.time()*1000))
    signed = f"{timestamp}{method}{path.split('?')[0]}".encode()
    if isinstance(private_key, Ed25519PrivateKey):
        raw = private_key.sign(signed)
    else:
        raw = private_key.sign(signed, padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=padding.PSS.DIGEST_LENGTH), hashes.SHA256())
    return {
        'KALSHI-ACCESS-KEY': key_id,
        'KALSHI-ACCESS-TIMESTAMP': timestamp,
        'KALSHI-ACCESS-SIGNATURE': base64.b64encode(raw).decode(),
    }

def order_body(ticker, outcome, limit_price, count, client_order_id):
    """One immediate-or-cancel order. The price is what that side pays.

    Kalshi quotes the YES price. Buying Under is an ask at one minus the Under price.
    """
    if outcome not in ('yes', 'no'):
        raise ValueError('Side must be Over or Under')
    px, n = D(limit_price), D(count)
    if not px.is_finite() or not n.is_finite() or not D('0.01') <= px <= D('0.99') or n < 1 or n != int(n):
        raise ValueError('Live price or size is not valid')
    yes_price = px if outcome == 'yes' else D(1)-px
    yes_price = yes_price.quantize(D('0.0001'))
    if not D('0.01') <= yes_price <= D('0.99'):
        raise ValueError('Live price or size is not valid')
    return {
        'ticker': market_of(ticker),
        'client_order_id': client_order_id,
        'side': 'bid' if outcome == 'yes' else 'ask',
        'count': f'{int(n)}.00',
        'price': f'{yes_price:.4f}',
        'time_in_force': 'immediate_or_cancel',
        'self_trade_prevention_type': 'taker_at_cross',
        'cancel_order_on_pause': True,
    }

def post(path, payload):
    """Signed Kalshi write. Callers have to pass the armed check first."""
    if not path.startswith('/trade-api/v2/'):
        raise ValueError('Bad Kalshi path')
    body = json.dumps(payload).encode()
    headers = {'User-Agent': 'BTC-Paper-Bot/0.1', 'Accept': 'application/json', 'Content-Type': 'application/json'}
    headers.update(auth_headers('POST', path))
    request = urllib.request.Request('https://external-api.kalshi.com'+path, data=body, headers=headers, method='POST')
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        detail = ''
        try:
            parsed = json.loads(exc.read().decode('utf-8', 'replace')[:500])
            detail = str(parsed.get('message') or parsed.get('code') or '')[:160]
        except Exception:
            detail = ''
        raise RuntimeError('Kalshi refused the order ('+str(exc.code)+('): '+detail if detail else ')')) from None

def submit_live(ticker, outcome, limit_price, count, armed=False):
    """Send one real order. Refuses unless the caller has already armed live trading."""
    if not armed:
        raise RuntimeError('Live trading is off')
    import uuid
    payload = order_body(ticker, outcome, limit_price, count, uuid.uuid4().hex)
    return post('/trade-api/v2/portfolio/events/orders', payload)

def _kalshi_slot(url):
    """One Kalshi read at a time, with a gap, so a burst is not answered with 429."""
    global _KALSHI_NEXT
    if 'kalshi.com' not in url:
        return
    with _NET:
        now = time.monotonic()
        if now < _PAUSE_UNTIL:
            raise RuntimeError('HTTP Error 429: Too Many Requests')
        slot = _KALSHI_NEXT if _KALSHI_NEXT > now else now
        _KALSHI_NEXT = slot+_KALSHI_GAP
    delay = slot-time.monotonic()
    if delay > 0:
        time.sleep(delay)

def get(url, auth=False, ttl=0):
    """HTTP GET. ttl reuses a recent response. A 429 pauses every Kalshi call."""
    global _PAUSE_UNTIL
    now = time.monotonic()
    key = (url, bool(auth))
    with _NET:
        if ttl > 0:
            hit = _CACHE.get(key)
            if hit and now-hit[0] < ttl:
                return hit[1]
        paused = 'kalshi.com' in url and now < _PAUSE_UNTIL
    if paused:
        raise RuntimeError('HTTP Error 429: Too Many Requests')
    _kalshi_slot(url)
    headers = {'User-Agent': 'BTC-Paper-Bot/0.1', 'Accept': 'application/json'}
    if auth:
        headers.update(auth_headers('GET', urllib.parse.urlparse(url).path))
    request = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=10) as r:
            data = json.load(r)
    except urllib.error.HTTPError as exc:
        if exc.code == 429 and 'kalshi.com' in url:
            wait = 10
            try:
                wait = max(5, min(30, float(exc.headers.get('Retry-After', 10))))
            except (TypeError, ValueError):
                wait = 10
            with _NET:
                _PAUSE_UNTIL = time.monotonic()+wait
        raise
    if ttl > 0:
        with _NET:
            _CACHE[key] = (time.monotonic(), data)
            if len(_CACHE) > 200:
                for old in sorted(_CACHE, key=lambda item: _CACHE[item][0])[:50]:
                    _CACHE.pop(old, None)
    return data

def account():
    """Read-only Kalshi balance. This build never submits live orders."""
    try:
        if not credentials():
            return {'connected': False, 'balance': None, 'portfolio': None, 'error': 'API key file not found'}
        data = get(API+'/portfolio/balance', auth=True)
        balance = D(data.get('balance_dollars') or 0).quantize(D('0.01'))
        portfolio = (D(data.get('portfolio_value') or 0)/D(100)).quantize(D('0.01'))
        result = {'connected': True, 'balance': str(balance), 'portfolio': str(portfolio), 'error': None}
        account.last = result
        return result
    except Exception as exc:
        last = getattr(account, 'last', None)
        if last and last.get('connected'):
            return last
        text = 'Kalshi is busy' if '429' in str(exc) or 'Too Many' in str(exc) else 'Kalshi did not answer'
        return {'connected': False, 'balance': None, 'portfolio': None, 'error': text}

def market_of(ticker, market=''):
    """Kalshi id for a paper row. A repeat buy keeps that id and adds a suffix on the row."""
    if market:
        return str(market)
    return str(ticker or '').split('#', 1)[0]

def series_of(ticker):
    return market_of(ticker).split('-', 1)[0]

def asset_of(ticker):
    return BY_SERIES.get(series_of(ticker))

def ticker_for_close(close_et, series='KXBTC15M'):
    month = MONTHS[close_et.month-1]
    return f"{series}-{close_et:%y}{month}{close_et:%d%H%M}-{close_et:%M}"

def required_gap(cfg, reference, anchor, coin_move=None, btc_move=None, symbol=None):
    """Bitcoin's dollar cushion, then fitted to how much this coin has actually been moving."""
    base = D((cfg or {}).get('price_cushion', 100))
    if reference is None or anchor is None:
        price_scaled = base
    else:
        reference, anchor = D(reference), D(anchor)
        if reference <= 0 or anchor <= 0 or not reference.is_finite() or not anchor.is_finite():
            price_scaled = base
        else:
            price_scaled = base * reference / anchor
    if coin_move is None or btc_move is None:
        return price_scaled
    coin_move, btc_move = D(coin_move), D(btc_move)
    if coin_move <= 0 or btc_move <= 0 or not coin_move.is_finite() or not btc_move.is_finite():
        return price_scaled
    fitted = base * coin_move / btc_move
    low, high = price_scaled * D('0.2'), price_scaled * D('2')
    if fitted < low:
        fitted = low
    elif fitted > high:
        fitted = high
    # NEAR whipsaws. A shrunk cushion was buying 80¢ favorites that then went to zero.
    if symbol == 'NEAR' and fitted < price_scaled:
        return price_scaled
    return fitted

def candidate_closes(now):
    et = now.astimezone(ET).replace(second=0, microsecond=0)
    slot = et.replace(minute=(et.minute//15)*15)
    return [slot+timedelta(minutes=15*i) for i in range(0, 5)]

def market_by_ticker(ticker):
    expiry = _MISSING.get(ticker)
    if expiry and time.monotonic() < expiry:
        return None
    try:
        market = get(API+'/markets/'+urllib.parse.quote(ticker, safe=''))['market']
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            _MISSING[ticker] = time.monotonic()+30
        return None
    except Exception:
        return None
    _MISSING.pop(ticker, None)
    return market

_HELD = {}

def fetch_markets(tickers):
    """One Kalshi request for the whole list. Unknown tickers come back absent."""
    if not tickers:
        return []
    found = []
    for start in range(0, len(tickers), 50):
        chunk = tickers[start:start+50]
        query = urllib.parse.urlencode({'limit': str(len(chunk)), 'tickers': ','.join(chunk)})
        payload = get(API+'/markets?'+query, ttl=0)
        found.extend(payload.get('markets') or [])
    return found

def rounds(now=None):
    """Live 15-minute round and the next one, for every crypto series."""
    now = now or utc()
    upcoming = [close for close in candidate_closes(now) if close > now.astimezone(ET)][:2]
    tickers = [ticker_for_close(close, item['series']) for item in ASSETS for close in upcoming]
    wanted = set(tickers)
    found = {}
    batch = fetch_markets(tickers)
    for market in batch:
        ticker = market.get('ticker')
        if ticker in wanted:
            found[ticker] = market
            _HELD[ticker] = (time.monotonic(), market)
    # A single missed response was wiping one coin's card until the next poll.
    for ticker in tickers:
        if ticker in found:
            continue
        held = _HELD.get(ticker)
        if not held or time.monotonic()-held[0] > 20:
            continue
        market = held[1]
        try:
            if stamp(market['close_time']) <= now:
                continue
        except Exception:
            continue
        if market.get('status') not in ('active', 'initialized', 'inactive'):
            continue
        found[ticker] = market
    listed = []
    for market in found.values():
        if market.get('status') not in ('active', 'initialized', 'inactive'):
            continue
        if series_of(market.get('ticker', '')) not in BY_SERIES:
            continue
        try:
            if stamp(market['close_time']) <= now:
                continue
        except Exception:
            continue
        listed.append(market)
    listed.sort(key=lambda market: (market['close_time'], market['ticker']))
    return listed

def _note_spot(symbol, price):
    value = D(price)
    if value <= 0 or not value.is_finite():
        return
    now = time.monotonic()
    with _SPOT_LOCK:
        _SPOTS['prices'][symbol] = value
        _SPOTS['seen'][symbol] = now
        _SPOTS['live'] = now

def apply_ticker(message):
    """Record one Coinbase ticker. False when the message is not a price.
    A last trade from before the live book is the late price, so it does not replace that book."""
    if not isinstance(message, dict) or message.get('type') != 'ticker':
        return False
    symbol = next((item['symbol'] for item in ASSETS if item['pair'] == message.get('product_id')), None)
    if symbol is None or message.get('price') in (None, ''):
        return False
    when = None
    raw_time = message.get('time')
    if raw_time:
        try:
            when = stamp(str(raw_time))
        except Exception:
            when = None
    bid, ask = message.get('best_bid'), message.get('best_ask')
    try:
        if bid not in (None, '') and ask not in (None, ''):
            price = (D(bid)+D(ask))/2
        else:
            price = D(message['price'])
    except Exception:
        return False
    with _SPOT_LOCK:
        book_at = _SPOTS['book_at'].get(symbol)
        book_mono = _SPOTS['book_mono'].get(symbol, 0)
    if book_at is not None and (when is None or when <= book_at) and (when is not None or time.monotonic()-book_mono < 2):
        return True
    try:
        _note_spot(symbol, price)
    except Exception:
        return False
    return True

def book_mid(symbol, max_age=0):
    """Live bid/ask midpoint. The last trade on a quiet coin can be many seconds behind this."""
    now = time.monotonic()
    hit = _BOOK_CACHE.get(symbol)
    if hit and max_age and now-hit[0] <= float(max_age):
        return hit[1]
    asset = next((item for item in ASSETS if item['symbol'] == symbol), None)
    if asset is None:
        return None
    try:
        payload = get('https://api.exchange.coinbase.com/products/'+asset['pair']+'/book?level=1', ttl=0)
        bid = D(payload['bids'][0][0])
        ask = D(payload['asks'][0][0])
    except Exception:
        return None
    if bid <= 0 or ask < bid or not bid.is_finite() or not ask.is_finite():
        return None
    mid = (bid+ask)/2
    _note_spot(symbol, mid)
    with _SPOT_LOCK:
        _SPOTS['book_at'][symbol] = utc()
        _SPOTS['book_mono'][symbol] = time.monotonic()
    _BOOK_CACHE[symbol] = (time.monotonic(), mid)
    return mid

def refresh_books(max_age=1):
    """Refresh every coin's live midpoint, at most once per max_age window."""
    now = time.monotonic()
    stale = [item['symbol'] for item in ASSETS if now-_BOOK_CACHE.get(item['symbol'], (0, None))[0] > float(max_age)]
    if not stale:
        return
    with ThreadPoolExecutor(max_workers=min(6, len(stale))) as pool:
        list(pool.map(lambda symbol: book_mid(symbol, 0), stale))

def _ws_connect(host, path='/'):
    raw = socket.create_connection((host, 443), timeout=10)
    sock = ssl.create_default_context().wrap_socket(raw, server_hostname=host)
    key = base64.b64encode(os.urandom(16)).decode()
    request = (
        f'GET {path} HTTP/1.1\r\nHost: {host}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n'
        f'Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n'
    )
    sock.sendall(request.encode())
    buf = b''
    while b'\r\n\r\n' not in buf:
        chunk = sock.recv(4096)
        if not chunk:
            raise ConnectionError('Price stream closed during handshake')
        buf += chunk
    head, rest = buf.split(b'\r\n\r\n', 1)
    if b' 101 ' not in head.split(b'\r\n', 1)[0]:
        raise ConnectionError('Price stream refused the connection')
    return sock, rest

def _ws_send(sock, opcode, payload):
    mask = os.urandom(4)
    n = len(payload)
    header = bytearray([0x80 | opcode])
    if n < 126:
        header.append(0x80 | n)
    elif n < 65536:
        header.append(0x80 | 126)
        header.extend(struct.pack('!H', n))
    else:
        header.append(0x80 | 127)
        header.extend(struct.pack('!Q', n))
    header.extend(mask)
    sock.sendall(bytes(header) + bytes(byte ^ mask[i % 4] for i, byte in enumerate(payload)))

def _ws_frame(sock, buf):
    while len(buf) < 2:
        chunk = sock.recv(65536)
        if not chunk:
            return None
        buf += chunk
    first, second = buf[0], buf[1]
    buf = buf[2:]
    opcode, fin, masked = first & 0x0F, bool(first & 0x80), bool(second & 0x80)
    n = second & 0x7F
    if n == 126:
        while len(buf) < 2:
            buf += sock.recv(65536)
        n = struct.unpack('!H', buf[:2])[0]
        buf = buf[2:]
    elif n == 127:
        while len(buf) < 8:
            buf += sock.recv(65536)
        n = struct.unpack('!Q', buf[:8])[0]
        buf = buf[8:]
    if masked:
        while len(buf) < n + 4:
            buf += sock.recv(65536)
        key, buf = buf[:4], buf[4:]
    while len(buf) < n:
        chunk = sock.recv(65536)
        if not chunk:
            return None
        buf += chunk
    payload, buf = buf[:n], buf[n:]
    if masked:
        payload = bytes(byte ^ key[i % 4] for i, byte in enumerate(payload))
    return opcode, payload, fin, buf

def _read_prices(sock, buf):
    parts, kind = [], None
    while True:
        frame = _ws_frame(sock, buf)
        if frame is None:
            return None
        opcode, payload, fin, buf = frame
        if opcode == 0 and kind is not None:
            parts.append(payload)
        elif opcode in (1, 8, 9, 10):
            kind, parts = opcode, [payload]
        else:
            continue
        if fin:
            return kind, b''.join(parts), buf

def _read_coinbase():
    sock, buf = _ws_connect('ws-feed.exchange.coinbase.com')
    try:
        sock.settimeout(25)
        _ws_send(sock, 1, json.dumps({
            'type': 'subscribe',
            'product_ids': [item['pair'] for item in ASSETS],
            'channels': ['ticker'],
        }).encode())
        while True:
            nxt = _read_prices(sock, buf)
            if nxt is None:
                return
            opcode, payload, buf = nxt
            if opcode == 9:
                _ws_send(sock, 0xA, payload)
            elif opcode == 8:
                return
            elif opcode == 1:
                try:
                    apply_ticker(json.loads(payload))
                except (json.JSONDecodeError, ValueError, ArithmeticError):
                    continue
    finally:
        try:
            sock.close()
        except Exception:
            pass

def _stream_spots():
    while True:
        try:
            _read_coinbase()
        except Exception:
            pass
        time.sleep(2)

def ensure_spots():
    """Start the Coinbase ticker thread once. Prices then update as trades print."""
    global _STREAM_ON
    with _STREAM_LOCK:
        if _STREAM_ON:
            return
        _STREAM_ON = True
        threading.Thread(target=_stream_spots, name='spot-stream', daemon=True).start()

def peek_spots():
    """Prices already in memory. This does not wait on the network."""
    ensure_spots()
    with _SPOT_LOCK:
        return dict(_SPOTS['prices'])

def spots():
    """Latest coin prices. The live stream wins; a quiet coin falls back to one REST read."""
    ensure_spots()
    now = time.monotonic()
    with _SPOT_LOCK:
        prices = dict(_SPOTS['prices'])
        seen = dict(_SPOTS['seen'])
    missing = [item for item in ASSETS if item['symbol'] not in prices or now - seen.get(item['symbol'], 0) > 8]
    if not missing:
        return prices
    def fetch(item):
        try:
            payload = get('https://api.coinbase.com/v2/prices/'+item['pair']+'/spot', ttl=0)
            return item['symbol'], D(payload['data']['amount'])
        except Exception:
            return item['symbol'], None
    with ThreadPoolExecutor(max_workers=min(4, len(missing))) as pool:
        fetched = list(pool.map(fetch, missing))
    for symbol, price in fetched:
        if price is not None and price > 0 and price.is_finite():
            _note_spot(symbol, price)
    with _SPOT_LOCK:
        return dict(_SPOTS['prices'])

def account_presets(db, extra=None):
    """Win rate from this paper account only, split by the rule that placed the trade."""
    counts = {}
    nets = {}
    for preset, wins, losses, net in db.execute('''
        SELECT preset,
               SUM(CASE WHEN CAST(payout AS REAL) > CAST(cost AS REAL) THEN 1 ELSE 0 END),
               SUM(CASE WHEN CAST(payout AS REAL) < CAST(cost AS REAL) THEN 1 ELSE 0 END),
               SUM(CAST(payout AS REAL) - CAST(cost AS REAL))
        FROM trades WHERE closed IS NOT NULL GROUP BY preset
    '''):
        counts[preset] = (int(wins or 0), int(losses or 0))
        nets[preset] = float(net or 0)
    rows = []
    for preset in list(PRESETS) + list(extra or []):
        wins, losses = counts.get(preset['id'], (0, 0))
        signals = wins + losses
        rows.append({**preset, 'wins': wins, 'losses': losses, 'signals': signals, 'rate': (wins / signals) if signals else None, 'net': round(nets.get(preset['id'], 0.0), 2)})
    return rows

def view(market):
    fields = ('ticker','status','close_time','open_time','floor_strike','strike_type','yes_ask_dollars','no_ask_dollars','yes_bid_dollars','no_bid_dollars','yes_bid_size_fp','no_bid_size_fp','volume_fp')
    row = {field: market.get(field) for field in fields}
    meta = asset_of(market.get('ticker', ''))
    if meta:
        row['series'] = meta['series']
        row['symbol'] = meta['symbol']
        row['name'] = meta['name']
    return row

def utc():
    return datetime.now(timezone.utc)

def stamp(value):
    return datetime.fromisoformat(value.replace('Z', '+00:00'))

def fee(n, price, rate):
    # Configurable estimate, not a guaranteed exchange fee quote.
    return (D(rate)*n*price*(1-price)).quantize(D('.01'), rounding=ROUND_CEILING)

def edge_scale(price):
    """Full size when a win still pays about 20¢. A 95¢ ticket, which pays a nickel, gets a quarter."""
    room = D(1)-D(price)
    if not room.is_finite() or room <= 0:
        return D('0.25')
    scale = room/D('0.20')
    if scale > 1:
        return D(1)
    if scale < D('0.25'):
        return D('0.25')
    return scale

def against_line(side, spot, strike):
    """True when the coin is on the wrong side of the line, or the line cannot be read."""
    if spot in (None, '') or strike in (None, ''):
        return True
    try:
        gap = D(spot)-D(strike)
    except Exception:
        return True
    if not gap.is_finite():
        return True
    return gap < 0 if side == 'yes' else gap > 0

def hold_for_print(seconds_left, bid):
    """The last minute and a half belongs to the official print. A crushed bid has nothing left to save."""
    try:
        left = float(seconds_left)
    except (TypeError, ValueError):
        left = None
    if left is not None and left <= 90:
        return True
    try:
        price = D(bid)
    except Exception:
        return False
    return price.is_finite() and price < D('0.15')

def far_enough(spot, strike, minimum_percent):
    """True when spot is at least minimum_percent away from the line. 0.20 means 0.20%."""
    try:
        spot, strike, pct = D(spot), D(strike), D(minimum_percent or 0)
    except (TypeError, ValueError, ArithmeticError):
        return False
    if not spot.is_finite() or not strike.is_finite() or strike <= 0:
        return False
    if pct <= 0:
        return True
    return abs(spot-strike) >= strike*pct/D(100)

def past_full_cushion(side, spot, strike, cushion):
    """True when the coin is the full cushion past the line, not the smaller late distance."""
    try:
        gap = D(spot)-D(strike)
        need = D(cushion)
    except (TypeError, ValueError, ArithmeticError):
        return False
    if not gap.is_finite() or not need.is_finite() or need <= 0:
        return False
    return gap >= need if side == 'yes' else gap <= -need

def confident_finish(price, seconds_left, min_price='0.85', max_seconds=180):
    """True when the ask is high enough and little time remains. Defaults are 85¢ and three minutes."""
    try:
        left = float(seconds_left)
        px = D(price)
        floor = D(min_price)
        window = float(max_seconds)
    except (TypeError, ValueError):
        return False
    return px.is_finite() and floor.is_finite() and px >= floor and 0 < left <= window

def ripping(prices, side):
    """True when the recent prints ran one way. A choppy minute is not a rip."""
    try:
        vals = [float(p) for p in prices]
    except (TypeError, ValueError):
        return False
    if len(vals) < 5 or side not in ('yes', 'no'):
        return False
    steps = len(vals)-1
    rising = sum(1 for a, b in zip(vals, vals[1:]) if b >= a)
    change = vals[-1]-vals[0]
    if side == 'yes':
        return change > 0 and rising >= steps*0.7
    return change < 0 and (steps-rising) >= steps*0.7

def swing_move(points, seconds=30):
    """Signed percent change over the last window. None until the prints cover most of that window."""
    ordered = []
    for point in points or []:
        try:
            ordered.append((float(point['time']), float(point['price'])))
        except (TypeError, ValueError, KeyError):
            continue
    ordered.sort()
    if len(ordered) < 8:
        return None
    end_t, end_p = ordered[-1]
    start = None
    for stamp, price in ordered:
        if price > 0 and end_t-stamp <= float(seconds):
            start = (stamp, price)
            break
    if start is None or end_p <= 0 or end_t-start[0] < float(seconds)*0.5:
        return None
    return (end_p-start[1])/start[1]

def swing_side(points, spot, strike, seconds=30, minimum='0.004'):
    """Over only if the coin ran up and is already above the line. Under is the mirror."""
    move = swing_move(points, seconds)
    if move is None:
        return None, None
    try:
        need = float(minimum)
        spot, strike = float(spot), float(strike)
    except (TypeError, ValueError):
        return None, None
    if spot <= 0 or strike <= 0 or need <= 0:
        return None, None
    if move >= need and spot > strike:
        return 'yes', move
    if move <= -need and spot < strike:
        return 'no', move
    return None, move

def pop_exit(entry, bid, seconds_left, age_seconds, gain='0.25', flatten_seconds=300, min_age=45, wrong_side=False, underwater=False, late_entry=False, halved=False):
    """Sell half of a swing when the bid is up. The other half stays for the print.

    A swing that never reaches that bid, and was bought inside the last 5 minutes,
    is sold before the last 45 seconds. Once half is banked, that clock no longer sells the rest.
    """
    try:
        entry, bid = D(entry), D(bid)
        left, age = float(seconds_left), float(age_seconds)
        gain = D(gain)
        flatten, wait = float(flatten_seconds), float(min_age)
    except (TypeError, ValueError, ArithmeticError):
        return None
    if entry <= 0 or not entry.is_finite() or not bid.is_finite() or not 0 < bid < 1 or gain < 0:
        return None
    if not halved and bid >= entry*(D(1)+gain):
        return 'gain'
    if underwater and wrong_side:
        return 'stop'
    if not halved and late_entry and left <= 45 and age >= 15:
        return 'flat'
    if left <= flatten and age >= wait and wrong_side:
        return 'flat'
    return None

def momentum_band(price, low='0.40', high='0.70'):
    """A cheap enough ask that a win still pays, and not a long shot."""
    try:
        px = D(price)
    except (TypeError, ValueError):
        return False
    return px.is_finite() and D(low) <= px <= D(high)

def second_returns(points):
    """One log return per pair of consecutive UTC seconds. A burst in one second is one price."""
    buckets = {}
    ordered = []
    for point in points or []:
        try:
            ordered.append((float(point['time']), float(point['price'])))
        except (TypeError, ValueError, KeyError):
            continue
    ordered.sort()
    for stamp_s, price in ordered:
        if price <= 0 or price != price or price == float('inf'):
            continue
        buckets[int(stamp_s)] = price
    seconds = sorted(buckets)
    returns = []
    for prev, nxt in zip(seconds, seconds[1:]):
        if nxt == prev+1 and buckets[prev] > 0:
            returns.append(math.log(buckets[nxt]/buckets[prev]))
    return returns

def kalman_drift(returns, q='1e-8', r='1e-6', mu0='0', p0='1e-8'):
    """Scalar drift update. Returns the per-second drift and the filter's variance on it."""
    try:
        mu, cov, process, noise = float(mu0), float(p0), float(q), float(r)
    except (TypeError, ValueError):
        return None
    if process <= 0 or noise <= 0 or cov <= 0:
        return None
    for value in returns:
        if value != value or value in (float('inf'), float('-inf')):
            return None
        predicted = cov+process
        gain = predicted/(predicted+noise)
        mu = mu+gain*(value-mu)
        cov = (1-gain)*predicted
    if mu != mu or cov != cov or cov <= 0 or mu in (float('inf'), float('-inf')):
        return None
    return mu, cov

def kalman_mu(returns, q='1e-8', r='1e-6', mu0='0', p0='1e-8'):
    """Expected log return per second. The variance stays on kalman_drift."""
    found = kalman_drift(returns, q, r, mu0, p0)
    return None if found is None else found[0]

def usable_drift(mu, variance):
    """A drift inside the filter's own doubt is zero.

    The doubt is about one second. Multiplying a wiggle by the minutes left
    was pricing coins as sure things, including coins still on the other side of the line.
    """
    try:
        mu, variance = float(mu), float(variance)
    except (TypeError, ValueError):
        return None
    if mu != mu or variance != variance or variance <= 0 or mu in (float('inf'), float('-inf')):
        return None
    if abs(mu) < math.sqrt(variance):
        return 0.0
    return mu

def fair_up_probability(spot, strike, mu, sigma, tau):
    """Gaussian chance the coin finishes above the strike. No -0.5*sigma^2 term."""
    try:
        spot, strike, mu, sigma, tau = float(spot), float(strike), float(mu), float(sigma), float(tau)
    except (TypeError, ValueError):
        return None
    if spot <= 0 or strike <= 0 or sigma <= 0 or tau <= 0:
        return None
    if any(value != value or value in (float('inf'), float('-inf')) for value in (spot, strike, mu, sigma, tau)):
        return None
    z = (math.log(spot/strike)+mu*tau)/(sigma*math.sqrt(tau))
    if z != z or z in (float('inf'), float('-inf')):
        return None
    probability = 0.5*(1+math.erf(z/math.sqrt(2)))
    if probability != probability:
        return None
    return min(1.0, max(0.0, probability))

def kelly_outlay(cash, probability, ask, rate, fraction='0.25', minimum_edge='0.02'):
    """f = fraction*(p-c)/(1-c). That fraction of cash includes the estimated fee."""
    try:
        cash, probability, ask = D(cash), D(str(probability)), D(ask)
        fraction, minimum_edge = D(fraction), D(minimum_edge)
    except (TypeError, ValueError, ArithmeticError):
        return None
    if not all(item.is_finite() for item in (cash, probability, ask, fraction, minimum_edge)):
        return None
    if cash <= 0 or not 0 < ask < 1 or not 0 <= probability <= 1 or fraction <= 0:
        return None
    cost = ask+fee(1, ask, rate)
    if not 0 < cost < 1:
        return None
    edge = probability-cost
    if edge < minimum_edge:
        return None
    share = fraction*edge/(1-cost)
    if share <= 0:
        return None
    outlay = (cash*share).quantize(D('.01'), rounding=ROUND_FLOOR)
    return outlay if outlay >= 1 else None

def kalman_offer(points, spot, strike, tau, book, cash, rate, cfg=None):
    """Pick Over or Under when its fair chance beats the ask by the minimum edge. One side only."""
    cfg = cfg or {}
    returns = second_returns(points)
    try:
        warmup = int(cfg.get('warmup_returns') or 20)
        lookback = int(cfg.get('vol_lookback') or 60)
    except (TypeError, ValueError):
        return None, 'the Kalman settings are not numbers'
    if len(returns) < max(warmup, 2):
        return None, 'Kalman is waiting for one-second prices'
    window = returns[-max(lookback, 2):]
    if len(window) < 2:
        return None, 'Kalman is waiting for one-second prices'
    sigma = max(statistics.stdev(window), float(cfg.get('vol_floor') or '0.0000001'))
    found = kalman_drift(returns, cfg.get('kalman_q') or '1e-8', cfg.get('kalman_r') or '1e-6', cfg.get('kalman_mu0') or '0', cfg.get('kalman_p0') or '1e-8')
    mu = None if found is None else usable_drift(*found)
    probability = None if mu is None else fair_up_probability(spot, strike, mu, sigma, tau)
    if probability is None:
        return None, 'the fair chance is not available'
    best = None
    under_blocked = False
    low = D(cfg.get('under_min_price') or '0.50')
    high = D(cfg.get('under_max_price') or '0.80')
    for side, chance in (('yes', probability), ('no', 1-probability)):
        found = quote(book, side)
        if not found or spread_wide(book, side):
            continue
        if side == 'no' and not low <= found[0] <= high:
            under_blocked = True
            continue
        outlay = kelly_outlay(cash, chance, found[0], rate, cfg.get('kelly_fraction') or '0.25', cfg.get('minimum_edge') or '0.02')
        if outlay is None:
            continue
        edge = D(str(chance))-(found[0]+fee(1, found[0], rate))
        if best is None or edge > best['edge'] or (edge == best['edge'] and side == 'yes'):
            best = {'side':side, 'stake':outlay, 'edge':edge}
    if best is None:
        if under_blocked:
            return None, 'Under is only bought from 50¢ to 80¢'
        return None, 'neither side clears the minimum edge'
    return best, None

def fair_stake(bankroll, allocation, seats, ceiling='40'):
    """One auto buy. The percent is a cap. Cash is split across every coin that can still enter this round.
    The ceiling is whatever this rule allows. $40 is the normal roof."""
    bankroll = D(bankroll)
    cap = (bankroll*D(allocation)).quantize(D('.01'), rounding=ROUND_FLOOR)
    share = (bankroll/max(1, int(seats))).quantize(D('.01'), rounding=ROUND_FLOOR)
    roof = D(ceiling)
    return min(cap, share, roof)

def quantity(cash, price, depth, cfg, budget=None):
    if budget is None:
        budget = (cash*D(cfg['allocation'])).quantize(D('.01'), rounding=ROUND_FLOOR)
    else:
        budget = min(D(budget), D(cash)).quantize(D('.01'), rounding=ROUND_FLOOR)
    n = min(int(budget/price), int(depth))
    while n and n*price+fee(n, price, cfg['estimated_fee_rate']) > budget:
        n -= 1
    return n

def signal(market, spot, now, cfg=None, anchor=None, allow_settled=False, coin_move=None, btc_move=None):
    cfg = cfg or {}
    status = market.get('status')
    tradable = status == 'active' or (allow_settled and status in ('finalized', 'closed', 'determined', 'amended'))
    if asset_of(market.get('ticker', '')) is None or not tradable:
        return None
    close = stamp(market['close_time'])
    opened = stamp(market['open_time'])
    if not 890 <= (close-opened).total_seconds() <= 910:
        return None
    if not 0 < (close-now).total_seconds() <= int(cfg.get('entry_seconds', 300)) or now < opened:
        return None
    if market.get('strike_type') not in ('greater', 'greater_or_equal'):
        return None
    raw_target = market.get('floor_strike')
    if raw_target is None or raw_target == '':
        return None
    target = D(raw_target)
    if target <= 0 or not target.is_finite() or not spot.is_finite():
        return None
    gap = spot-target
    if not far_enough(spot, target, (cfg or {}).get('min_line_percent') or 0):
        return None
    meta = asset_of(market.get('ticker', ''))
    cushion = required_gap(cfg, target if anchor is not None else None, anchor, coin_move, btc_move, meta['symbol'] if meta else None)
    seconds_left = (close-now).total_seconds()
    # Over needs the full cushion when the buy window opens, and about a quarter of it in the last minute.
    if gap >= over_need(cushion, seconds_left, cfg.get('entry_seconds', 300)):
        return 'yes'
    if gap <= -cushion:
        return 'no'
    return None

def over_scale(seconds_left, entry_seconds):
    """1 at the start of the buy window, 0.25 once a minute or less remains."""
    left = D(seconds_left)
    window = D(int(entry_seconds or 300))
    if left <= 60 or window <= 60:
        return D('0.25')
    span = window-60
    scale = D('0.25')+D('0.75')*(left-60)/span
    if scale > 1:
        return D(1)
    if scale < D('0.25'):
        return D('0.25')
    return scale

def over_need(cushion, seconds_left, entry_seconds):
    return D(cushion)*over_scale(seconds_left, entry_seconds)

def book_spread(book, side):
    """Ask minus bid for the side being bought. None when the book has no two-sided quote."""
    try:
        ask_levels = book['orderbook_fp']['no_dollars' if side == 'yes' else 'yes_dollars']
        bid_levels = book['orderbook_fp']['yes_dollars' if side == 'yes' else 'no_dollars']
    except (KeyError, TypeError):
        return None
    asks = [1-D(p) for p, n in ask_levels if 0 < D(p) < 1 and D(n) >= 1]
    bids = [D(p) for p, n in bid_levels if 0 < D(p) < 1 and D(n) >= 1]
    if not asks or not bids:
        return None
    width = min(asks)-max(bids)
    return D(0) if width < 0 else width

def spread_wide(book, side, limit='0.08'):
    width = book_spread(book, side)
    return width is not None and width > D(limit)

def same_side_cap(cash, yes_cost, no_cost, cap='0.50'):
    """Half of cash plus open tickets. One side cannot be bought past this amount."""
    equity = D(cash)+D(yes_cost)+D(no_cost)
    return (equity*D(cap)).quantize(D('0.01'), rounding=ROUND_FLOOR)

def side_depth(book):
    """Resting contracts on each side. Yes bids want Over. No bids want Under."""
    try:
        board = book['orderbook_fp']
    except (KeyError, TypeError):
        return None
    found = {}
    for name, key in (('over', 'yes_dollars'), ('under', 'no_dollars')):
        total = 0.0
        seen = False
        for row in board.get(key) or []:
            try:
                total += float(row[1])
            except (TypeError, ValueError, IndexError):
                continue
            seen = True
        found[name] = round(total, 2) if seen else 0.0
    return found

def quote(book, side):
    # Buying YES crosses NO bids at 1 - NO bid, and vice versa.
    levels = book['orderbook_fp']['no_dollars' if side == 'yes' else 'yes_dollars']
    valid = [(D(p), D(n)) for p,n in levels if 0 < D(p) < 1 and D(n) >= 1]
    if not valid:
        return None
    bid, size = max(valid)
    return 1-bid, size

def buy_fill(book, side, budget, rate, limit=None):
    """Walk the book from the best ask until the dollar budget is used."""
    levels = book['orderbook_fp']['no_dollars' if side == 'yes' else 'yes_dollars']
    asks = sorted(((1-D(p), D(n)) for p,n in levels if 0 < D(p) < 1 and D(n) > 0), key=lambda row: row[0])
    budget = D(budget)
    if not asks or budget <= 0:
        return None
    if limit is not None and asks[0][0] > D(limit):
        return None
    contracts, notional = D(0), D(0)
    for ask, size in asks:
        if limit is not None and ask > D(limit):
            break
        lo, hi, best = 0, int(size), 0
        while lo <= hi:
            mid = (lo+hi)//2
            if mid == 0:
                lo = 1
                continue
            trial_n = contracts+mid
            trial_notional = notional+D(mid)*ask
            if trial_notional+fee(trial_n, trial_notional/trial_n, rate) <= budget:
                best = mid
                lo = mid+1
            else:
                hi = mid-1
        if best <= 0:
            break
        contracts += best
        notional += D(best)*ask
        if best < int(size):
            break
    if contracts <= 0:
        return None
    return notional/contracts, int(contracts)

def half_contracts(n):
    """Contracts to sell when a ticket turns down. One contract has no half, so that ticket sells whole."""
    n = int(n)
    if n <= 1:
        return n
    return n//2

def underwater(contracts, bid, cost, rate, line='0.30'):
    """True when the live bid is at least `line` under what the ticket cost, after the exit fee."""
    bid, cost, n = D(bid), D(cost), D(int(contracts))
    if cost <= 0 or n <= 0 or not (0 < bid < 1):
        return False
    value = n*bid-fee(n, bid, rate)
    return value <= cost*(1-D(line))

def half_cut(cost, fee_paid, n, sell_n, proceeds):
    """Split cost and the entry fee. Banked is the sold slice's proceeds minus its share of the cost."""
    n, sell_n = D(int(n)), D(int(sell_n))
    cost, fee_paid, proceeds = D(cost), D(fee_paid), D(proceeds)
    sold_cost = (cost*sell_n/n).quantize(D('0.01'), rounding=ROUND_HALF_UP)
    sold_fee = (fee_paid*sell_n/n).quantize(D('0.01'), rounding=ROUND_HALF_UP)
    return int(n-sell_n), cost-sold_cost, fee_paid-sold_fee, proceeds-sold_cost

def sell_fill(book, side, n, rate):
    """Sell across bids, best price first. None when the book cannot take the whole position."""
    levels = book['orderbook_fp'][side+'_dollars']
    bids = sorted(((D(p), D(q)) for p,q in levels if 0 < D(p) < 1 and D(q) > 0), reverse=True)
    left, notional = D(n), D(0)
    for price, size in bids:
        take = min(left, size)
        notional += take*price
        left -= take
        if left <= 0:
            break
    if left > 0:
        return None
    filled = D(n)
    avg = notional/filled
    payout = notional-fee(filled, avg, rate)
    if payout < 0:
        return None
    return avg, payout

def database(path):
    db = sqlite3.connect(path)
    db.execute('CREATE TABLE IF NOT EXISTS wallet (id INTEGER PRIMARY KEY CHECK(id=1), cash TEXT NOT NULL)')
    db.execute("INSERT OR IGNORE INTO wallet VALUES (1, '25.00')")
    db.execute('CREATE TABLE IF NOT EXISTS trades (ticker TEXT PRIMARY KEY, side TEXT, contracts INTEGER, price TEXT, fee TEXT, cost TEXT, opened TEXT, closed TEXT, payout TEXT)')
    columns = {row[1] for row in db.execute('PRAGMA table_info(trades)')}
    if 'preset' not in columns:
        db.execute('ALTER TABLE trades ADD COLUMN preset TEXT')
    columns = {row[1] for row in db.execute('PRAGMA table_info(trades)')}
    if 'review' not in columns:
        db.execute('ALTER TABLE trades ADD COLUMN review TEXT')
    columns = {row[1] for row in db.execute('PRAGMA table_info(trades)')}
    if 'banked' not in columns:
        db.execute("ALTER TABLE trades ADD COLUMN banked TEXT NOT NULL DEFAULT '0'")
    columns = {row[1] for row in db.execute('PRAGMA table_info(trades)')}
    if 'halved' not in columns:
        db.execute('ALTER TABLE trades ADD COLUMN halved INTEGER NOT NULL DEFAULT 0')
    columns = {row[1] for row in db.execute('PRAGMA table_info(trades)')}
    if 'doubled' not in columns:
        db.execute('ALTER TABLE trades ADD COLUMN doubled INTEGER NOT NULL DEFAULT 0')
    columns = {row[1] for row in db.execute('PRAGMA table_info(trades)')}
    if 'play' not in columns:
        db.execute("ALTER TABLE trades ADD COLUMN play TEXT NOT NULL DEFAULT ''")
    columns = {row[1] for row in db.execute('PRAGMA table_info(trades)')}
    if 'market' not in columns:
        db.execute("ALTER TABLE trades ADD COLUMN market TEXT NOT NULL DEFAULT ''")
    db.commit()
    return db

def cash(db):
    return D(db.execute('SELECT cash FROM wallet WHERE id=1').fetchone()[0])

def reset_paper(db):
    """Paper ledger only. Cash returns to the starting $25 and the ticket history is cleared."""
    with db:
        db.execute('DELETE FROM trades')
        db.execute("UPDATE wallet SET cash='25.00' WHERE id=1")
    return cash(db)

def skip_band(side, price):
    """Price bands that won often and still lost money. None when the ask is fine."""
    px = D(price)
    if not px.is_finite():
        return None
    if D('0.85') <= px < D('0.90'):
        return '85¢ to 90¢ lost money on both sides'
    if side == 'no' and D('0.80') <= px < D('0.85'):
        return 'Under from 80¢ to 85¢ has been a losing band'
    if side == 'no' and D('0.90') <= px < D('0.99'):
        return 'Under from 90¢ to 99¢ does not pay enough when it misses'
    return None

def volume_ratio(volumes):
    """Last three completed minutes divided by a normal minute from the half hour before them.
    None until there are 33 completed prints."""
    try:
        vals = [float(v) for v in volumes]
    except (TypeError, ValueError):
        return None
    if len(vals) < 33 or any(v < 0 or v != v or v == float('inf') for v in vals):
        return None
    typical = statistics.median(vals[-33:-3])
    if typical <= 0:
        return None
    return (vals[-3] + vals[-2] + vals[-1]) / 3 / typical

def volume_surge(volumes, multiple='2'):
    """True when the last three completed minutes averaged at least twice a normal minute."""
    ratio = volume_ratio(volumes)
    try:
        cut = float(multiple)
    except (TypeError, ValueError):
        return False
    return ratio is not None and ratio >= cut

def double_down(price, seconds_left):
    """True when the ask is at least 95¢ and two minutes or less remain."""
    try:
        left = float(seconds_left)
        px = D(price)
    except (TypeError, ValueError):
        return False
    return px.is_finite() and px >= D('0.95') and 0 < left <= 120

def add_on(db, ticker, side, n, price, cfg):
    """Add contracts to the open ticket. One double per round."""
    charge = fee(n, price, cfg['estimated_fee_rate'])
    extra = n*price+charge
    with db:
        row = db.execute('SELECT side,contracts,price,fee,cost,doubled,halved FROM trades WHERE ticker=? AND closed IS NULL', (ticker,)).fetchone()
        if not row or row[0] != side or int(row[5] or 0) or int(row[6] or 0):
            return False
        balance = cash(db)
        if extra > balance or n <= 0:
            return False
        old_n, old_price, old_fee, old_cost = D(row[1]), D(row[2]), D(row[3]), D(row[4])
        new_n = int(old_n)+int(n)
        blended = (old_n*old_price+D(n)*D(price))/D(new_n)
        db.execute('UPDATE trades SET contracts=?,price=?,fee=?,cost=?,doubled=1 WHERE ticker=?',
                   (new_n, str(blended), str(old_fee+charge), str(old_cost+extra), ticker))
        db.execute('UPDATE wallet SET cash=? WHERE id=1', (str(balance-extra),))
    print(f'PAPER DOUBLE {ticker} {side.upper()} +{n} @ ${price}; added ${extra}', flush=True)
    return True

def busy(db, ticker):
    """One open paper position per coin. Other cryptos can still enter."""
    series = series_of(ticker)
    for (existing,) in db.execute('SELECT ticker FROM trades WHERE closed IS NULL'):
        if series_of(existing) == series:
            return True
    return False

def traded_market(db, ticker):
    """True when this round's contract already has a paper row, open or closed."""
    root = market_of(ticker)
    return db.execute(
        'SELECT 1 FROM trades WHERE ticker=? OR market=? OR ticker LIKE ? LIMIT 1',
        (root, root, root+'#%'),
    ).fetchone() is not None

def trade_id(db, ticker):
    """Row id for a manual buy. The first ticket keeps the contract id. The next ones get a suffix."""
    root = market_of(ticker)
    if not db.execute('SELECT 1 FROM trades WHERE ticker=?', (root,)).fetchone():
        return root
    stamp = re.sub(r'[^0-9]', '', utc().isoformat())
    candidate = f'{root}#{stamp}'
    extra = 2
    while db.execute('SELECT 1 FROM trades WHERE ticker=?', (candidate,)).fetchone():
        candidate = f'{root}#{stamp}{extra}'
        extra += 1
    return candidate

def enter(db, ticker, side, n, price, cfg, budget=None, play='', market=None):
    charge = fee(n, price, cfg['estimated_fee_rate'])
    cost = n*price+charge
    with db:
        if db.execute('SELECT 1 FROM trades WHERE ticker=?', (ticker,)).fetchone():
            return False
        balance = cash(db)
        cap = balance*D(cfg['allocation']) if budget is None else min(balance, D(budget))
        if cost > cap or n <= 0:
            return False
        db.execute('INSERT INTO trades (ticker,side,contracts,price,fee,cost,opened,closed,payout,preset,play,market) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)',
                   (ticker, side, n, str(price), str(charge), str(cost), utc().isoformat(), None, None, cfg.get('preset_id'), play or '', market_of(ticker, market or '')))
        db.execute('UPDATE wallet SET cash=? WHERE id=1', (str(balance-cost),))
    print(f'PAPER BUY {ticker} {side.upper()} x{n} @ ${price}; cost including estimated fee ${cost}', flush=True)
    return True

def _money_s(value):
    text = format(D(value), 'f').rstrip('0').rstrip('.')
    if '.' not in text:
        text += '.00'
    elif len(text.split('.')[1]) == 1 and abs(D(value)) >= D('0.01'):
        text += '0'
    return '$' + text

def _cents(price):
    return format((D(price) * 100).quantize(D('0.1')), 'f') + '¢'

def explain_loss(side, contracts, price, cost, payout, market=None):
    """Plain-language reason a closed paper trade lost money. Empty when it did not."""
    spent, paid, count, entry = D(cost), D(payout), D(contracts), D(price)
    if paid >= spent:
        return ''
    loss = _money_s(spent - paid)
    bought = 'Over' if side == 'yes' else 'Under'
    opposite = 'Under' if side == 'yes' else 'Over'
    early = paid != 0 and paid != count
    result = market.get('result') if market and market.get('status') == 'finalized' and market.get('result') in ('yes', 'no') else None
    finish = ''
    target, final = (market or {}).get('floor_strike'), (market or {}).get('expiration_value')
    if target not in (None, '') and final not in (None, ''):
        gap = D(str(final)) - D(str(target))
        if gap == 0:
            finish = f' The official finish was exactly the target {_money_s(target)}. A tie settles Over.'
        else:
            finish = f' Target {_money_s(target)}, official finish {_money_s(final)}, {_money_s(abs(gap))} {"above" if gap > 0 else "below"} the target.'
    if early and result:
        if result == side:
            return f'Sold too early. Bought {bought} at {_cents(entry)} and closed for {_money_s(paid)} after fees, {loss} under the {_money_s(spent)} cost. The round later settled {bought}. Holding would have paid {_money_s(count)}.' + finish
        return f'Sold before settlement and locked in a {loss} loss. The round later settled {opposite}, so the side was wrong too.' + finish
    if early:
        return f'Sold before the round finished. Bought {bought} at {_cents(entry)} for {_money_s(spent)} and got {_money_s(paid)} back. The {loss} loss is the exit price and fees, not the official result.'
    if paid == 0 and result:
        return f'Wrong side. Bought {bought}, and the round settled {opposite}.' + finish
    if paid == count:
        return f'Right side, no profit. {bought} won and paid {_money_s(paid)}, but buying at {_cents(entry)} plus fees cost {_money_s(spent)}. The fee was larger than the gap between the buy price and $1.'
    return f'Closed {loss} below the {_money_s(spent)} cost.'

def explain_win(side, contracts, price, cost, payout, market=None):
    """Plain-language reason a closed paper trade made money. Empty when it did not."""
    spent, paid, count, entry = D(cost), D(payout), D(contracts), D(price)
    if paid < spent:
        return ''
    profit = _money_s(paid - spent)
    bought = 'Over' if side == 'yes' else 'Under'
    opposite = 'Under' if side == 'yes' else 'Over'
    early = paid != 0 and paid != count
    result = market.get('result') if market and market.get('status') == 'finalized' and market.get('result') in ('yes', 'no') else None
    finish = ''
    target, final = (market or {}).get('floor_strike'), (market or {}).get('expiration_value')
    if target not in (None, '') and final not in (None, ''):
        gap = D(str(final)) - D(str(target))
        if gap == 0:
            finish = f' The official finish was exactly the target {_money_s(target)}. A tie settles Over.'
        else:
            finish = f' Target {_money_s(target)}, official finish {_money_s(final)}, {_money_s(abs(gap))} {"above" if gap > 0 else "below"} the target.'
    if early and result == side:
        return f'Sold early and still made {profit}. Bought {bought} at {_cents(entry)} and closed for {_money_s(paid)} against a {_money_s(spent)} cost. The round later settled {bought}. Holding would have paid {_money_s(count)}.' + finish
    if early and result:
        return f'The early sale locked in the win. Bought {bought} at {_cents(entry)} and closed for {_money_s(paid)}, {profit} over the {_money_s(spent)} cost. The round later settled {opposite}, so holding would have paid nothing.' + finish
    if early:
        return f'Sold before the round finished for a {profit} profit. Bought {bought} at {_cents(entry)} for {_money_s(spent)} and got {_money_s(paid)} back.'
    edge = ''
    if entry >= D('0.90'):
        edge = f' The buy was {_cents(entry)}, so only {_money_s(1 - entry)} was left under $1, and that still covered the fee.'
    return f'Right side. Bought {bought} at {_cents(entry)} and held to settlement. The round settled {bought} and paid {_money_s(paid)} against a {_money_s(spent)} cost, a {profit} profit.' + finish + edge

def wanted_marks(trades):
    """Stars that stay until reset. A ticket of $40 or less that pays double is one. Four times the cost is two. A coin up $20 adds one more."""
    heist = {}
    nets = {}
    for trade in trades or []:
        if not trade.get('closed'):
            continue
        meta = asset_of(trade.get('ticker') or '')
        if not meta:
            continue
        symbol = meta['symbol']
        try:
            cost = float(trade['cost'])
            payout = float(trade['payout'])
        except (TypeError, ValueError):
            continue
        nets[symbol] = nets.get(symbol, 0.0)+(payout-cost)
        if cost <= 0 or cost > 40 or payout < cost*2:
            continue
        mark = 2 if payout >= cost*4 else 1
        if mark > heist.get(symbol, 0):
            heist[symbol] = mark
    found = {}
    for symbol in set(heist)|set(nets):
        row = {'heist': heist.get(symbol, 0), 'paid': 1 if nets.get(symbol, 0.0) >= 20 else 0}
        if row['heist'] or row['paid']:
            found[symbol] = row
    return found

_REVIEW_CURSOR = {'i': 0}

def refresh_reviews(db, limit=6):
    pending = db.execute('SELECT ticker,side,contracts,price,cost,payout,review,market FROM trades WHERE closed IS NOT NULL').fetchall()
    waiting = [row for row in pending if not row[6] or str(row[6]).startswith('Sold before the round finished')]
    if not waiting:
        return
    if len(waiting) <= limit:
        chosen = waiting
    else:
        start = _REVIEW_CURSOR['i'] % len(waiting)
        chosen = (waiting+waiting)[start:start+limit]
        _REVIEW_CURSOR['i'] = start+limit
    for ticker, side, contracts, price, cost, payout, review, stored in chosen:
        try:
            market = get(API + '/markets/' + urllib.parse.quote(market_of(ticker, stored), safe=''), ttl=15)['market']
        except Exception:
            market = None
        spent, paid = D(cost), D(payout)
        text = explain_loss(side, contracts, price, cost, payout, market) if paid < spent else explain_win(side, contracts, price, cost, payout, market)
        if text and text != review:
            db.execute('UPDATE trades SET review=? WHERE ticker=?', (text, ticker))
    db.commit()

def close_of(ticker):
    """Close time stamped in the ticker, in Eastern time. None when the ticker has no round."""
    match = re.search(r'(\d{2})([A-Z]{3})(\d{2})(\d{2})(\d{2})', str(ticker))
    if not match or match.group(2) not in MONTHS:
        return None
    year, mon, day, hour, minute = match.groups()
    try:
        return datetime(2000+int(year), MONTHS.index(mon)+1, int(day), int(hour), int(minute), tzinfo=ET)
    except ValueError:
        return None

def settle(db):
    open_rows = db.execute('SELECT ticker,side,contracts,market FROM trades WHERE closed IS NULL').fetchall()
    now = utc()
    due = [row for row in open_rows if (close := close_of(market_of(row[0], row[3]))) is None or now >= close]
    def fetch(row):
        ticker, side, n, stored = row
        try:
            return ticker, side, n, get(API+'/markets/'+urllib.parse.quote(market_of(ticker, stored), safe=''), ttl=0)['market'], None
        except Exception as exc:
            return ticker, side, n, None, exc
    if not due:
        return
    with ThreadPoolExecutor(max_workers=len(due)) as pool:
        fetched = list(pool.map(fetch, due))
    for ticker, side, n, m, err in fetched:
        if err or m is None:
            print(f'Settlement delayed {ticker}: {err}', flush=True)
            continue
        # Credit the official result. Determined is posted before finalized. Never guess from spot.
        if m.get('status') not in ('finalized', 'determined', 'settled', 'amended'):
            continue
        result = m.get('result')
        if result not in ('yes','no'):
            print('Settlement needs review: '+ticker, flush=True)
            continue
        payout = D(n if result == side else 0)
        banked = D(db.execute('SELECT banked FROM trades WHERE ticker=?', (ticker,)).fetchone()[0] or 0)
        with db:
            db.execute('UPDATE wallet SET cash=? WHERE id=1', (str(cash(db)+payout),))
            db.execute('UPDATE trades SET closed=?,payout=? WHERE ticker=?', (utc().isoformat(), str(payout+banked), ticker))
        print(f'PAPER SETTLED {ticker}: payout ${payout}; available ${cash(db)}', flush=True)

def cycle(db, cfg):
    settle(db)
    spots()
    listed = rounds()
    prices = spots()
    anchor = prices.get('BTC')
    markets = [m for m in listed if m.get('status') == 'active']
    nxt = next((m for m in listed if m.get('status') != 'active'), None)
    entered = False
    for m in markets:
        if busy(db, m['ticker']) or traded_market(db, m['ticker']):
            continue
        meta = asset_of(m['ticker'])
        spot = prices.get(meta['symbol']) if meta else None
        if spot is None or (meta['symbol'] != 'BTC' and anchor is None):
            continue
        side = signal(m, spot, utc(), cfg, anchor=anchor)
        if not side:
            continue
        started = time.monotonic()
        book = get(API+'/markets/'+m['ticker']+'/orderbook')
        q = quote(book, side)
        if spread_wide(book, side) or time.monotonic()-started > 5 or not signal(m, spot, utc(), cfg, anchor=anchor):
            continue
        if not q:
            continue
        price, depth = q
        # Executable ask is the paper proxy for the displayed probability.
        low = D(cfg.get('min_price', '.80'))
        high = D(cfg.get('max_price', '.99'))
        if not low <= price <= high:
            continue
        n = quantity(cash(db), price, depth, cfg)
        if n and enter(db, m['ticker'], side, n, price, cfg):
            entered = True
    if entered:
        return
    btc = prices.get('BTC')
    upcoming = f"; next {nxt['ticker']} opens {nxt['open_time']}" if nxt else ''
    print(f'{utc().strftime("%H:%M:%S UTC")} No new entry; paper cash ${cash(db)}; {len(prices)} spot feeds{"; BTC $"+str(btc) if btc is not None else ""}{upcoming}', flush=True)

def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--once', action='store_true', help='Run one public-data polling cycle')
    args = parser.parse_args()
    cfg = json.loads((ROOT/'config.json').read_text())
    if not 0 < D(cfg['allocation']) <= 1:
        raise ValueError('Allocation must be between 0 and 1')
    if not 0 <= D(cfg['estimated_fee_rate']) <= 1:
        raise ValueError('Invalid estimated fee rate')
    # OS lock is automatically released after a crash. Never use two processes.
    lock = open(ROOT/'bot.lock', 'a+b')
    lock.seek(0); lock.write(b'0'); lock.flush(); lock.seek(0)
    try:
        if __import__('os').name == 'nt':
            import msvcrt
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        raise SystemExit('Another bot is already running in this folder.')
    db = database(ROOT/'paper.sqlite3')
    print('PAPER ONLY | $25 initial balance | Coinbase spot PROXY | estimated fees | Ctrl+C to stop', flush=True)
    try:
        while True:
            try:
                cycle(db, cfg)
            except Exception as exc:
                print(f'Skipping cycle: {type(exc).__name__}: {exc}', flush=True)
                if args.once:
                    raise
            if args.once:
                break
            time.sleep(5)
    except KeyboardInterrupt:
        print('Stopped. Paper positions remain saved for settlement next time.')
    finally:
        db.close()
        lock.close()

if __name__ == '__main__':
    main()
