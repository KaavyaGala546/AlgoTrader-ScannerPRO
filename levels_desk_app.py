# Decompiled with PyLingual (https://pylingual.io)
# Internal filename: 'levels_desk_app.py'
# Bytecode version: 3.12.0rc2 (3531)
# Source timestamp: 1970-01-01 00:00:00 UTC (0)

"""\nScan Trigger — NIFTY 500 scanner plus FR (Full Range) / CR (Compulsory Range) triggers on Yearly / Half-yearly / Quarterly / Monthly / Weekly / Daily level tables for ANY instrument:\nNSE/BSE indices, NSE stocks, MCX commodity futures. Live price highlight, BDP/WDP, ADR zone.\n\nRun:   python levels_desk_app.py            → http://localhost:8765\n       python levels_desk_app.py --native   → own desktop window (pip install pywebview)\n       python levels_desk_app.py --check    → prints instrument counts + a test fetch, no UI\nInstall once:  pip install nicegui pandas requests yfinance\n\nData\n  Primary : Dhan API v2 (history + live price, all three segments incl. MCX). Needs config.json:\n            {\"client_id\": \"...\", \"access_token\": \"...\"}   — created by the app on first run if missing.\n  Fallback: Yahoo Finance for index / stocks when Dhan is not configured (no MCX on Yahoo).\n  Instrument lists: Dhan scrip master CSV (public), cached locally for 1 day.\n"""
from __future__ import annotations
import sys
import json
import time
import datetime as dt
from dataclasses import dataclass, field
from pathlib import Path
import asyncio
import pandas as pd
import requests
GATE_CODE = 'ST26'
FROZEN = getattr(sys, 'frozen', False)
def _data_dir() -> Path:
    """config/cache live next to the exe (or the .py); if that folder is missing or not writable, use LOCALAPPDATA/LevelsDesk"""
    here = Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parent
    try:
        here.mkdir(parents=True, exist_ok=True)
        probe = here / '.write_test'
        probe.write_text('ok')
        probe.unlink()
        return here
    except Exception:
        import os
        alt = Path(os.environ.get('LOCALAPPDATA', str(Path.home()))) / 'LevelsDesk'
        alt.mkdir(parents=True, exist_ok=True)
        return alt
HERE = _data_dir()
CONFIG_FILE = HERE / 'config.json'
CACHE_FILE = HERE / 'scrip_master_cache.csv'
PORT = 8765
LTP_EVERY_SEC = 30
REFRESH_OPTS = {'Auto · Live 5 s': 5, 'Auto · 30 sec': 30, 'Auto · 1 min': 60, 'Auto · 5 min': 300, 'Auto · 15 min': 900, 'Auto · 30 min': 1800, 'Auto · 1 hour': 3600, 'Auto · Off': 0}
HIST_EVERY_MIN = 15
HOLIDAYS = set()
TICK_DEFAULT = 0.05
KCOEF = 0.00073
BW_PCT = 0.382
BW_KEEP = 2
TFS = [('daily', 'Daily'), ('weekly', 'Weekly'), ('monthly', 'Monthly'), ('quarterly', 'Quarterly'), ('halfyearly', 'Half-yearly'), ('yearly', 'Yearly')]
SB_TFS = [('daily', 'Daily'), ('weekly', 'Weekly'), ('monthly', 'Monthly')]
RATIOS = [0.618, 1.0, 1.272, 1.618, 2.618]
SCRIP_MASTER_URL = 'https://images.dhan.co/api-data/api-scrip-master.csv'
DHAN = 'https://api.dhan.co/v2'
YAHOO_INDEX = {'NIFTY': '^NSEI', 'NIFTY 50': '^NSEI', 'BANKNIFTY': '^NSEBANK', 'NIFTY BANK': '^NSEBANK', 'FINNIFTY': 'NIFTY_FIN_SERVICE.NS', 'MIDCPNIFTY': 'NIFTY_MID_SELECT.NS', 'SENSEX': '^BSESN', 'BANKEX': 'BSE-BANK.BO', 'NIFTY IT': '^CNXIT', 'NIFTY AUTO': '^CNXAUTO', 'NIFTY FMCG': '^CNXFMCG', 'NIFTY PHARMA': '^CNXPHARMA', 'NIFTY METAL': '^CNXMETAL', 'NIFTY REALTY': '^CNXREALTY', 'NIFTY ENERGY': '^CNXENERGY', 'NIFTY INFRA': '^CNXINFRA', 'NIFTY MEDIA': '^CNXMEDIA', 'NIFTY PSU BANK': '^CNXPSUBANK', 'NIFTY NEXT 50': '^NSMIDCP', 'NIFTY 100': '^CNX100', 'NIFTY 500': '^CRSLDX', 'NIFTY MIDCAP 100': 'NIFTY_MIDCAP_100.NS', 'INDIA VIX': '^INDIAVIX'}
def r05(x: float, tick: float) -> float:
    return round(round(x / tick) * tick, 2)
def compute(A, R, f, daily, sign, tick):
    """8 columns of (outer, main, inner). Grey cells sit 38.2% of the way from the coloured level toward the neighbouring\n    coloured level (+K away from the anchor, −K toward it). Coloured levels that fall below zero are reflected through\n    zero, exactly as the site does — the grey cells then follow from the reflected values."""
    lad = [0, f, 0.236, 0.382, 0.618, 1.0, 1.272, 1.618, 2.618, 4.236]
    K = A * KCOEF
    mains = [abs(A + sign * R * r) for r in lad]
    out = []
    for i in range(1, 9):
        m = mains[i]
        k = K if not daily or i == 2 else 0.0
        if i == 2:
            o = m + sign * k
            n = m - sign * k
        else:
            o = m + 0.382 * (mains[i + 1] - m) + sign * k
            if i == 1:
                n = m + 0.764 * (mains[0] - m) - sign * k
            else:
                n = m + 0.382 * (mains[i - 1] - m) - sign * k
        out.append((r05(o, tick), r05(m, tick), r05(n, tick)))
    return out
@dataclass
class TFLevels:
    key: str
    name: str
    anchor: float
    rng: float
    high: float
    low: float
    f: float
    period_start: str
    period_end: str
    up: list = field(default_factory=list)
    dn: list = field(default_factory=list)
    bdp: float | None = None
    wdp: float | None = None
@dataclass
class Instrument:
    group: str
    label: str
    security_id: str
    exchange_segment: str
    instrument: str
    symbol: str
    tick: float = TICK_DEFAULT
    expiry: str = ''
    yahoo: str = ''
def period_key(d: pd.Timestamp, tf: str):
    if tf == 'daily':
        return d.date()
    else:
        if tf == 'weekly':
            return (d.isocalendar().year, d.isocalendar().week)
        else:
            if tf == 'monthly':
                return (d.year, d.month)
            else:
                if tf == 'quarterly':
                    return (d.year, (d.month - 1) // 3)
                else:
                    if tf == 'halfyearly':
                        return (d.year, (d.month - 1) // 6)
                    else:
                        return d.year
def is_trading_day(d: dt.date) -> bool:
    return d.weekday() < 5 and d.isoformat() not in HOLIDAYS
def sheet_date_for(today: dt.date) -> dt.date:
    d = today
    while not is_trading_day(d):
        d -= dt.timedelta(days=1)
    return d
def opening_week(anchor: dt.date) -> tuple[dt.date, dt.date, bool]:
    """First trading week that starts on or after `anchor`.

    Counts trading days from that first session through its Friday. Fewer than two
    means the opening week is only a stub, so the window runs through the next Friday."""
    d = anchor
    for _ in range(12):
        if is_trading_day(d):
            break
        d += dt.timedelta(days=1)
    friday = d + dt.timedelta(days=4 - d.weekday())
    left = 0
    cur = d
    while cur <= friday:
        if is_trading_day(cur):
            left += 1
        cur += dt.timedelta(days=1)
    wide = left < 2
    return (d, friday + dt.timedelta(days=7) if wide else friday, wide)
def first_week_session(sheet: dt.date) -> dt.date | None:
    """First trading day of the week that contains `sheet`."""
    monday = sheet - dt.timedelta(days=sheet.weekday())
    d = monday
    while d <= monday + dt.timedelta(days=4):
        if is_trading_day(d):
            return d
        d += dt.timedelta(days=1)
    return None
def opening_anchor(sheet: dt.date, tf: str) -> dt.date | None:
    """First calendar day of the slice this timeframe judges."""
    y, m = (sheet.year, sheet.month)
    if tf == 'monthly':
        return dt.date(y, m, 1)
    if tf == 'quarterly':
        return dt.date(y, ((m - 1) // 3) * 3 + 1, 1)
    if tf == 'halfyearly':
        return dt.date(y, 1 if m <= 6 else 7, 1)
    if tf == 'yearly':
        return dt.date(y, 1, 1)
    return None
AUTH_URL = 'https://auth.dhan.co/app/generateAccessToken'
class Dhan:
    """Dhan API v2 with TOTP auto-login.\n    Safety rule: after ONE failed login the app never retries by itself (Dhan rate-limits failed TOTP logins);\n    a new attempt happens only when the user clicks Connect or re-saves the login details."""
    def __init__(self, cfg: dict):
        self.cfg = cfg
        self.h = {'Content-Type': 'application/json', 'Accept': 'application/json'}
        self.connected = False
        self.client_name = ''
        self.expiry = None
        self.last_error = ''
        self.auth_failed = False
        self.log = []
        self._apply(cfg.get('access_token', ''), cfg.get('token_expiry', ''))
    def _log(self, msg: str):
        self.log.append(f'{dt.datetime.now():%H:%M:%S}  {msg}')
        self.log = self.log[(-12):]
    def _apply(self, token: str, expiry: str):
        self.h['access-token'] = token or ''
        self.h['client-id'] = str(self.cfg.get('client_id', ''))
        try:
            self.expiry = dt.datetime.fromisoformat(expiry) if expiry else None
        except Exception:
            self.expiry = None
    def has_creds(self) -> bool:
        c = self.cfg
        return bool(c.get('client_id')) and bool(c.get('pin')) and bool(c.get('totp_secret'))
    def ok(self) -> bool:
        return self.connected and bool(self.h.get('access-token'))
    @staticmethod
    def _json(r):
        try:
            return r.json() if r.content else {}
        except Exception:
            return {'errorMessage': (r.text or '')[:200]}
    def verify(self) -> bool:
        """is the current token accepted? (no login here)"""
        if not self.h.get('access-token'):
            self.connected = False
            return False
        try:
            r = requests.get(f'{DHAN}/profile', headers=self.h, timeout=10)
            if r.status_code == 200:
                j = self._json(r)
                self.client_name = j.get('dhanClientName') or str(j.get('dhanClientId', ''))
                self.connected = True
                exp = j.get('tokenValidity')
                if exp:
                    try:
                        self.expiry = dt.datetime.strptime(exp, '%d/%m/%Y %H:%M')
                    except Exception:
                        pass
                self._log(f'token verified for {self.client_name}')
                return True
            self._log(f'token rejected (HTTP {r.status_code})')
            self.connected = False
            return False
        except Exception as e:
            self.last_error = str(e)
            self._log(f'verify error: {e}')
            self.connected = False
            return False
    def login(self) -> bool:
        """Client ID + PIN + TOTP → new 24 h token. Called ONLY on user action."""
        if not self.has_creds():
            self.last_error = 'Client ID, PIN and TOTP secret are required'
            return False
        try:
            import pyotp
            secret = self.cfg['totp_secret'].replace(' ', '').upper()
            code = pyotp.TOTP(secret).now()
            r = requests.post(AUTH_URL, params={'dhanClientId': str(self.cfg['client_id']).strip(), 'pin': str(self.cfg['pin']).strip(), 'totp': code}, timeout=15)
            j = self._json(r)
            tok = j.get('accessToken')
            if r.status_code != 200 or not tok:
                self.last_error = str(j.get('errorMessage') or j.get('message') or j.get('errorCode') or f'HTTP {r.status_code}')
                self.connected = False
                self.auth_failed = True
                self._log(f'login FAILED: {self.last_error}')
                return False
            exp = j.get('expiryTime') or ''
            try:
                expiry = dt.datetime.fromisoformat(str(exp).replace('Z', '').replace(' ', 'T'))
            except Exception:
                expiry = dt.datetime.now() + dt.timedelta(hours=24)
            self.cfg['access_token'] = tok
            self.cfg['token_expiry'] = expiry.isoformat()
            save_config(self.cfg)
            self._apply(tok, expiry.isoformat())
            self.client_name = j.get('dhanClientName', '') or self.client_name
            self.connected = True
            self.last_error = ''
            self.auth_failed = False
            self._log(f'login OK, token valid till {expiry:%d %b %H:%M}')
            return True
        except Exception as e:
            self.last_error = f'{type(e).__name__}: {e}'
            self.connected = False
            self.auth_failed = True
            self._log(f'login error: {self.last_error}')
            return False
    def ensure(self, allow_login: bool) -> bool:
        """keep a valid token. allow_login=True only on user action or a scheduled renewal when the last login succeeded."""
        near_expiry = self.expiry is not None and self.expiry - dt.datetime.now() < dt.timedelta(minutes=30)
        if not near_expiry and self.verify():
            return True
        else:
            if allow_login and self.has_creds() and (not self.auth_failed):
                return self.login()
            else:
                return False
    def disconnect(self):
        self.connected = False
        self.h['access-token'] = ''
        self.expiry = None
        self.cfg['access_token'] = ''
        self.cfg['token_expiry'] = ''
        save_config(self.cfg)
        self._log('disconnected')
    def _post(self, path, body, timeout):
        r = requests.post(f'{DHAN}{path}', headers=self.h, json=body, timeout=timeout)
        if r.status_code in [401, 403]:
            self.connected = False
            self._log(f'API {path} → HTTP {r.status_code}: token no longer valid')
            raise RuntimeError('Dhan session expired — click Connect')
        else:
            r.raise_for_status()
            return self._json(r)
    def history(self, ins: Instrument, years: int=3) -> pd.DataFrame:
        to = dt.date.today()
        frm = to - dt.timedelta(days=365 * years)
        body = {'securityId': ins.security_id, 'exchangeSegment': ins.exchange_segment, 'instrument': ins.instrument, 'expiryCode': 0, 'oi': False, 'fromDate': frm.isoformat(), 'toDate': to.isoformat()}
        j = self._post('/charts/historical', body, 30)
        if not j.get('close'):
            raise RuntimeError(f"Dhan returned no history for {ins.label}: {j.get('errorMessage') or j}")
        else:
            idx = pd.to_datetime(pd.Series(j['timestamp']), unit='s', utc=True).dt.tz_convert('Asia/Kolkata').dt.tz_localize(None).dt.normalize()
            df = pd.DataFrame({'Open': j['open'], 'High': j['high'], 'Low': j['low'], 'Close': j['close']}, index=idx)
            return df[~df.index.duplicated(keep='last')].sort_index()
    def quote(self, ins: Instrument) -> dict:
        j = self._post('/marketfeed/ohlc', {ins.exchange_segment: [int(ins.security_id)]}, 15)
        d = j.get('data', {}).get(ins.exchange_segment, {}).get(str(ins.security_id)) or {}
        if 'last_price' not in d:
            raise RuntimeError(f'Dhan quote empty for {ins.label}')
        else:
            o = d.get('ohlc') or {}
            return {'ltp': float(d['last_price']), 'open': float(o.get('open') or 0) or None, 'high': float(o.get('high') or 0) or None, 'low': float(o.get('low') or 0) or None}
def load_config() -> dict:
    default = {'client_id': '', 'pin': '', 'totp_secret': '', 'access_token': '', 'token_expiry': '', 'auto_connect': True}
    if CONFIG_FILE.exists():
        try:
            return {**default, **json.loads(CONFIG_FILE.read_text())}
        except Exception:
            return default
    try:
        save_config(default)
    except Exception:
        pass
    return default
def save_config(cfg: dict):
    CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    CONFIG_FILE.write_text(json.dumps(cfg, indent=2))
def load_scrip_master() -> pd.DataFrame:
    if CACHE_FILE.exists() and time.time() - CACHE_FILE.stat().st_mtime < 86400:
        return pd.read_csv(CACHE_FILE, low_memory=False)
    else:
        df = pd.read_csv(SCRIP_MASTER_URL, low_memory=False)
        df.to_csv(CACHE_FILE, index=False)
        return df
def col(df, *names):
    for n in names:
        if n in df.columns:
            return n
    raise KeyError(names)
def build_instruments(df: pd.DataFrame, all_expiries: bool=False) -> dict[str, list[Instrument]]:
    exch = col(df, 'SEM_EXM_EXCH_ID', 'EXCH_ID')
    seg = col(df, 'SEM_SEGMENT', 'SEGMENT')
    sid = col(df, 'SEM_SMST_SECURITY_ID', 'SECURITY_ID')
    iname = col(df, 'SEM_INSTRUMENT_NAME', 'INSTRUMENT')
    tsym = col(df, 'SEM_TRADING_SYMBOL', 'SYMBOL_NAME')
    csym = col(df, 'SEM_CUSTOM_SYMBOL', 'DISPLAY_NAME')
    tick = col(df, 'SEM_TICK_SIZE', 'TICK_SIZE')
    series = col(df, 'SEM_SERIES', 'SERIES')
    expc = col(df, 'SEM_EXPIRY_DATE', 'SM_EXPIRY_DATE')
    out = {'INDEX': [], 'STOCKS': [], 'FUTURES': [], 'COMMODITY': []}
    def tk(v):
        try:
            t = float(v)
            if t <= 0:
                return TICK_DEFAULT
            else:
                if t >= 1:
                    t = t / 100.0
                return t
        except Exception:
            return TICK_DEFAULT
    idx = df[(df[iname].astype(str).str.upper() == 'INDEX') & df[exch].astype(str).str.upper().isin(['NSE', 'BSE'])]
    for _, r in idx.iterrows():
        name = str(r[csym] if pd.notna(r[csym]) else r[tsym]).strip()
        ex = str(r[exch]).upper()
        out['INDEX'].append(Instrument('INDEX', f'{name}  ·  {ex}', str(r[sid]), 'IDX_I', 'INDEX', name, tk(r[tick]), yahoo=YAHOO_INDEX.get(name.upper(), '')))
    eq = df[(df[exch].astype(str).str.upper() == 'NSE') & (df[iname].astype(str).str.upper() == 'EQUITY') & (df[series].astype(str).str.upper() == 'EQ')]
    for _, r in eq.iterrows():
        sym = str(r[tsym]).strip()
        name = str(r[csym] if pd.notna(r[csym]) else sym).strip()
        out['STOCKS'].append(Instrument('STOCKS', f'{sym}  ·  {name}', str(r[sid]), 'NSE_EQ', 'EQUITY', sym, tk(r[tick]), yahoo=f'{sym}.NS'))
    under_f = col(df, 'SM_SYMBOL_NAME', 'UNDERLYING_SYMBOL', 'SEM_TRADING_SYMBOL')
    def underlying(r):
        u = r[under_f]
        if pd.notna(u) and str(u).strip():
            return str(u).strip().upper()
        else:
            return str(r[tsym]).split('-')[0].split(' ')[0].strip().upper()
    fut = df[df[exch].astype(str).str.upper().isin(['NSE', 'BSE']) & df[iname].astype(str).str.upper().isin(['FUTIDX', 'FUTSTK'])].copy()
    if not fut.empty:
        fut['_exp'] = pd.to_datetime(fut[expc], errors='coerce')
        fut = fut[fut['_exp'] >= pd.Timestamp(dt.date.today())].sort_values('_exp')
        fut['_und'] = fut.apply(underlying, axis=1)
        if not all_expiries:
            fut = fut.drop_duplicates(subset=[exch, '_und'], keep='first')
        for _, r in fut.iterrows():
            name = str(r[csym] if pd.notna(r[csym]) else r[tsym]).strip()
            ex = str(r[exch]).upper()
            out['FUTURES'].append(Instrument('FUTURES', f'{name}  ·  {ex}', str(r[sid]), 'NSE_FNO' if ex == 'NSE' else 'BSE_FNO', str(r[iname]).upper(), r['_und'], tk(r[tick]), expiry=str(r['_exp'].date())))
    mcx = df[(df[exch].astype(str).str.upper() == 'MCX') & (df[iname].astype(str).str.upper() == 'FUTCOM')].copy()
    if not mcx.empty:
        mcx['_exp'] = pd.to_datetime(mcx[expc], errors='coerce')
        mcx = mcx[mcx['_exp'] >= pd.Timestamp(dt.date.today())].sort_values('_exp')
        mcx['_und'] = mcx.apply(underlying, axis=1)
        if not all_expiries:
            mcx = mcx.drop_duplicates(subset=['_und'], keep='first')
        for _, r in mcx.iterrows():
            name = str(r[csym] if pd.notna(r[csym]) else r[tsym]).strip()
            out['COMMODITY'].append(Instrument('COMMODITY', name, str(r[sid]), 'MCX_COMM', 'FUTCOM', r['_und'], tk(r[tick]), expiry=str(r['_exp'].date())))
    for k in out:
        out[k].sort(key=lambda i: i.label)
    return out
class DataSource:
    def __init__(self, dhan: Dhan | None):
        self.dhan = dhan
        self.ins = None
        self.df = None
        self.ltp = None
        self.today_open = None
        self.today_high = None
        self.today_low = None
        self.low_915 = None
        self.close_930 = None
        self.prev_close = None
        self.today_date = None
        self.sheet_date = None
        self.hist_at = None
        self.ltp_at = None
        self.error = ''
        self.source = ''
    def use_dhan(self) -> bool:
        return self.dhan is not None and self.dhan.ok()
    def load_history(self):
        ins = self.ins
        if self.use_dhan():
            self.df = self.dhan.history(ins)
            self.source = 'Dhan'
        else:
            if not ins.yahoo:
                raise RuntimeError('Dhan not configured and no Yahoo ticker for this instrument (MCX needs Dhan).')
            else:
                import yfinance as yf
                df = yf.download(ins.yahoo, period='3y', interval='1d', progress=False, auto_adjust=False)
                if df.empty:
                    raise RuntimeError(f'no Yahoo history for {ins.yahoo}')
                else:
                    df.columns = [c[0] if isinstance(c, tuple) else c for c in df.columns]
                    df = df[['Open', 'High', 'Low', 'Close']].dropna()
                    df.index = pd.to_datetime(df.index).tz_localize(None).normalize()
                    self.df = df
                    self.source = 'Yahoo'
        self.hist_at = dt.datetime.now()
    def load_ltp(self):
        ins = self.ins
        # new session → drop yesterday's open/high/low so the day low (and FR) restart from today's prints
        today = dt.date.today()
        if self.today_date != today:
            self.today_open = None
            self.today_high = self.today_low = None
            self.low_915 = self.close_930 = None
            self.today_date = today
        if self.use_dhan():
            q = self.dhan.quote(ins)
            self.ltp = q['ltp']
            if q['open']:
                self.today_open = q['open']
            if q['high'] and q['low']:
                    self.today_high, self.today_low = (q['high'], q['low'])
        else:
            import yfinance as yf
            t = yf.Ticker(ins.yahoo)
            px = None
            try:
                px = float(t.fast_info['last_price'])
            except Exception:
                pass
            try:
                fi = t.fast_info
                lo, hi, op = (float(fi['day_low']), float(fi['day_high']), float(fi['open']))
                if lo == lo and hi == hi and lo > 0:
                    self.today_high, self.today_low = (hi, lo)
                if op == op and op > 0:
                    self.today_open = op
            except Exception:
                pass
            if px is None or px != px:
                m = t.history(period='1d', interval='1m')
                if not m.empty:
                    px = float(m['Close'].iloc[(-1)])
                    self.today_open = float(m['Open'].iloc[0])
                    self.today_high, self.today_low = (float(m['High'].max()), float(m['Low'].min()))
            if px is None:
                raise RuntimeError('no live price')
            else:
                self.ltp = px
        # the feed's session low can lag the last trade; a fresh low must move FR immediately
        if self.ltp is not None and self.today_low is not None:
            self.today_low = min(self.today_low, self.ltp)
            self.today_high = max(self.today_high or self.ltp, self.ltp)
        if ins.yahoo:
            lo, cl = minute_open_close_for(ins.yahoo)
            self.low_915 = lo
            self.close_930 = cl
        self.ltp_at = dt.datetime.now()
    def prev_period(self, sheet_date: dt.date, tf: str, back: int=1):
        df = self.df
        keys = df.index.map(lambda x: period_key(x, tf))
        cur = period_key(pd.Timestamp(sheet_date), tf)
        past = df[[k < cur for k in keys]]
        for _ in range(back - 1):
            if past.empty:
                return
            else:
                drop = period_key(past.index[(-1)], tf)
                past = past[[period_key(x, tf) != drop for x in past.index]]
        if past.empty:
            return
        else:
            last = period_key(past.index[(-1)], tf)
            blk = past[[period_key(x, tf) == last for x in past.index]]
            return dict(close=float(blk['Close'].iloc[(-1)]), high=float(blk['High'].max()), low=float(blk['Low'].min()), start=blk.index[0].date().isoformat(), end=blk.index[(-1)].date().isoformat())
    def levels(self, sheet_date: dt.date) -> dict[str, TFLevels]:
        self.sheet_date = sheet_date
        out = {}
        tick = self.ins.tick
        for key, name in TFS:
            p = self.prev_period(sheet_date, key)
            if p:
                f = 0.118 if key == 'daily' else 0.146
                A, R = (round(p['close'], 2), round(p['high'] - p['low'], 2))
                L = TFLevels(key, name, A, R, p['high'], p['low'], f, p['start'], p['end'])
                L.up = compute(A, R, f, key == 'daily', 1, tick)
                L.dn = compute(A, R, f, key == 'daily', (-1), tick)
                bs, ws = ([], [])
                for back in range(1, BW_KEEP + 1):
                    q = self.prev_period(sheet_date, key, back)
                    if q:
                        rr = q['high'] - q['low']
                        bs.append(r05(q['high'] - BW_PCT * rr, tick))
                        ws.append(r05(q['low'] + BW_PCT * rr, tick))
                L.bdp = max(bs) if bs else None
                L.wdp = min(ws) if ws else None
                out[key] = L
        return out
    def adr(self, sheet_date: dt.date):
        df = self.df
        tick = self.ins.tick
        sdt = pd.Timestamp(sheet_date)
        done = df[df.index < sdt]
        rng = done['High'] - done['Low']
        a5, a10 = (float(rng.tail(5).mean()), float(rng.tail(10).mean()))
        if self.today_open:
            op, src_ = (self.today_open, 'today\'s open')
        else:
            if sdt in df.index:
                op, src_ = (float(df.loc[sdt, 'Open']), 'today\'s open')
            else:
                op, src_ = (float(done['Close'].iloc[(-1)]), 'proxy: last close (before open)')
        self.prev_close = float(done['Close'].iloc[(-1)])
        return dict(open=op, src=src_, adr5=a5, adr10=a10, h5=r05(op + a5 / 2, tick), l5=r05(op - a5 / 2, tick), h10=r05(op + a10 / 2, tick), l10=r05(op - a10 / 2, tick))
    def period_low(self, tf: str) -> float | None:
        """Lowest price so far in the CURRENT period of `tf` (day / week / month / quarter / half-year / year):
        min of the period's daily bars in history, combined with today's live session low."""
        if self.df is None or self.sheet_date is None:
            return None
        cur = period_key(pd.Timestamp(self.sheet_date), tf)
        bars = self.df[[period_key(x, tf) == cur for x in self.df.index]]
        lows = [float(bars['Low'].min())] if not bars.empty else []
        # the live quote is always the latest session, i.e. the sheet date, so it belongs to every current period
        if self.today_low is not None:
            lows.append(self.today_low)
        return min(lows) if lows else None
    def period_high(self, tf: str) -> float | None:
        """Highest price so far in the CURRENT period, including today's live high and the last trade."""
        if self.df is None or self.sheet_date is None:
            return None
        cur = period_key(pd.Timestamp(self.sheet_date), tf)
        bars = self.df[[period_key(x, tf) == cur for x in self.df.index]]
        highs = [float(bars['High'].max())] if not bars.empty else []
        if self.today_high is not None:
            highs.append(float(self.today_high))
        if self.ltp is not None:
            highs.append(float(self.ltp))
        return max(highs) if highs else None
    def full_range(self, L: TFLevels | None) -> float | None:
        """FR (Full Range) = current period's low so far + previous period's range (`range` of that table).
        Daily → day low, Weekly → week low, Monthly → month low, and so on.
        Recomputed on every render, i.e. on every live-price tick, so it follows new period lows."""
        if L is None:
            return None
        low = self.period_low(L.key)
        if low is None:
            return None
        return r05(low + L.rng, self.ins.tick)
    def fr_bracket(self, L: TFLevels | None):
        """(i, UP[i], CB[i], UP[i+1]) for the two UP levels FR sits between; UP[i+1] is None above the last UP."""
        fr = self.full_range(L)
        if fr is None:
            return None
        ups = [u[1] for u in L.up]
        for i, lo in enumerate(ups):
            hi = ups[i + 1] if i + 1 < len(ups) else None
            if lo <= fr and (hi is None or fr < hi):
                return (i, lo, L.up[i][0], hi)
        return None
    def compulsory_range(self, L: TFLevels | None) -> float | None:
        """CR (Compulsory Range) = FR + 50% of the table's range."""
        fr = self.full_range(L)
        if fr is None:
            return None
        return r05(fr + 0.5 * L.rng, self.ins.tick)
    def cr_trigger(self, L: TFLevels | None) -> float | None:
        """CB above the higher of the two UP levels FR sits between (above the last UP: that UP's own CB)."""
        b = self.fr_bracket(L)
        if b is None:
            return None
        i = b[0]
        return L.up[i + 1][0] if b[3] is not None else L.up[i][0]
    def _cb_for_low(self, L: TFLevels, low: float) -> float | None:
        """Higher CB in force when the period low so far is `low`. Same bracket rule as cr_trigger."""
        tick = self.ins.tick if self.ins is not None else TICK_DEFAULT
        fr = r05(low + L.rng, tick)
        ups = [u[1] for u in L.up]
        for i, lo in enumerate(ups):
            hi = ups[i + 1] if i + 1 < len(ups) else None
            if lo <= fr and (hi is None or fr < hi):
                return L.up[i + 1][0] if hi is not None else L.up[i][0]
        return None
    def _purple_cb(self, L: TFLevels, trigger: float | None) -> bool:
        """The trigger CB counts for purple only when it is above the 3rd CB cell (the 0.382 column)."""
        if trigger is None or len(L.up) < 3:
            return False
        return trigger > L.up[2][0]
    def _period_hl(self, L: TFLevels) -> list[tuple[float, float]]:
        """(low, high) of each bar in this period, oldest first. Today's live range is folded into the sheet-date bar."""
        if self.df is None or self.sheet_date is None:
            return []
        cur = period_key(pd.Timestamp(self.sheet_date), L.key)
        bars = self.df[[period_key(x, L.key) == cur for x in self.df.index]].sort_index()
        seq = [(float(lo), float(hi)) for lo, hi in zip(bars['Low'], bars['High'])] if not bars.empty else []
        live_lo, live_hi = (self.today_low, self.today_high)
        if self.ltp is not None:
            live_lo = self.ltp if live_lo is None else min(live_lo, self.ltp)
            live_hi = self.ltp if live_hi is None else max(live_hi, self.ltp)
        if live_lo is not None and live_hi is not None:
            sd = pd.Timestamp(self.sheet_date).normalize()
            if seq and not bars.empty and pd.Timestamp(bars.index[-1]).normalize() == sd:
                seq[-1] = (min(seq[-1][0], float(live_lo)), max(seq[-1][1], float(live_hi)))
            else:
                seq.append((float(live_lo), float(live_hi)))
        return seq
    def cr_crossed(self, L: TFLevels | None) -> bool:
        """True once price has traded above a higher CB that sits above the 3rd CB cell (CR turns purple).

        Each bar is judged against the CB from the period low including that bar.
        That CB has to be above the 3rd CB cell. A cross of the 1st, 2nd, or 3rd CB cell stays white.
        Once a qualifying cross happens, purple stays for the rest of the period: a pullback below
        the CB, a fall back under FR, or a later shift in the formula does not clear it."""
        if L is None:
            return False
        running = None
        for lo, hi in self._period_hl(L):
            end_low = lo if running is None else min(running, lo)
            trigger = self._cb_for_low(L, end_low)
            if self._purple_cb(L, trigger) and hi > trigger:
                return True
            running = end_low
        return False
    def tp_live(self, L: TFLevels | None) -> float | None:
        """TP shown on the table: the CB that turned CR purple once crossed, otherwise the live higher CB.
        When FR is still below the first UP level, the first UP's CB is the next one above FR.
        If that lands on the 1st or 2nd CB cell, the 3rd CB cell (0.382 column) is used instead. Mirror of tp_dn_live."""
        if L is None or not L.up:
            return None
        if self.cr_crossed(L):
            return self.cr_trigger_price(L)
        if self.full_range(L) is None:
            return None
        b = self.fr_bracket(L)
        if b is None:
            col = 0
        else:
            col = b[0] + 1 if b[3] is not None else b[0]
        if col < 2 and len(L.up) > 2:
            col = 2
        return L.up[col][0]
    def cr_trigger_price(self, L: TFLevels | None) -> float | None:
        """The higher CB whose cross first turned CR purple. None until that cross."""
        if L is None:
            return None
        running = None
        for lo, hi in self._period_hl(L):
            end_low = lo if running is None else min(running, lo)
            trigger = self._cb_for_low(L, end_low)
            if self._purple_cb(L, trigger) and hi > trigger:
                return trigger
            running = end_low
        return None
    def _red_column(self, L: TFLevels, low: float) -> int | None:
        """Column of the red ratio: the UP that FR sits on when the period low so far is `low`."""
        tick = self.ins.tick if self.ins is not None else TICK_DEFAULT
        fr = r05(low + L.rng, tick)
        ups = [u[1] for u in L.up]
        for i, lo in enumerate(ups):
            hi = ups[i + 1] if i + 1 < len(ups) else None
            if lo <= fr and (hi is None or fr < hi):
                return i
        return None
    def cr_failed(self, L: TFLevels | None) -> bool:
        """True only when Support under the red ratio is traded after the higher CB was already reached.

        The red column is the one FR sits in. Its Support is the grey cell directly under the red ratio.
        Purple itself only arms when the higher CB is above the 3rd CB cell.
        The bar that first reaches that CB does not fail the card: its low can be the approach into the CB.
        A later bar that trades below that Support marks CR failed, and it stays for the rest of the period."""
        if L is None or not L.up:
            return False
        running = None
        armed = False
        for lo, hi in self._period_hl(L):
            end_low = lo if running is None else min(running, lo)
            col = self._red_column(L, end_low)
            trigger = None
            if col is not None:
                trigger = L.up[col + 1][0] if col + 1 < len(L.up) else L.up[col][0]
            if armed and col is not None and lo < L.up[col][2]:
                return True
            if self._purple_cb(L, trigger) and hi > trigger:
                armed = True
            running = end_low
        return False
    def cr_reached(self, L: TFLevels | None) -> bool:
        """True once price has traded at or above the CR that was in force at that moment.

        Bars are walked in order. Each bar is judged against the CR from the period low
        including that bar, so a low-then-rally on the same day counts. A high from an
        earlier day is not re-tested against a CR that only fell later. Once true, a
        pullback does not clear it for the rest of this period."""
        if L is None:
            return False
        running = None
        tick = self.ins.tick if self.ins is not None else TICK_DEFAULT
        for lo, hi in self._period_hl(L):
            end_low = lo if running is None else min(running, lo)
            cr = r05(end_low + 1.5 * L.rng, tick)
            if hi >= cr - 1e-6:
                return True
            running = end_low
        return False
    # ---- downside mirror of FR / CR ----
    def full_range_dn(self, L: TFLevels | None) -> float | None:
        """FRdwn = current period's high so far - previous period's range (mirror of FR)."""
        if L is None:
            return None
        high = self.period_high(L.key)
        if high is None:
            return None
        return r05(high - L.rng, self.ins.tick)
    def compulsory_range_dn(self, L: TFLevels | None) -> float | None:
        """CRdwn = FRdwn - 50% of the table's range (mirror of CR)."""
        frd = self.full_range_dn(L)
        if frd is None:
            return None
        return r05(frd - 0.5 * L.rng, self.ins.tick)
    def _ds_for_high(self, L: TFLevels, high: float) -> float | None:
        """DS below FRdwn when the period high so far is `high`.
        FRdwn sits between two Down levels (Down[i] >= FRdwn > Down[i+1]); the DS is the one of the lower Down
        (below the last Down: that Down's own DS). Mirror of the higher CB above FR."""
        tick = self.ins.tick if self.ins is not None else TICK_DEFAULT
        frd = r05(high - L.rng, tick)
        dns = [d[1] for d in L.dn]
        for i, hi in enumerate(dns):
            lo = dns[i + 1] if i + 1 < len(dns) else None
            if frd <= hi and (lo is None or frd > lo):
                return L.dn[i + 1][0] if lo is not None else L.dn[i][0]
        return None
    def cr_dn_crossed(self, L: TFLevels | None) -> bool:
        """True once price has traded below the DS under FRdwn, when that DS is lower than the DS cell
        of the 0.382 column (CRdwn turns purple). Each bar is judged against the DS from the period high
        including that bar; once true it stays for the rest of the period. Mirror of cr_crossed."""
        if L is None or len(L.dn) < 3:
            return False
        running = None
        for lo, hi in self._period_hl(L):
            end_high = hi if running is None else max(running, hi)
            trigger = self._ds_for_high(L, end_high)
            if trigger is not None and trigger < L.dn[2][0] and lo < trigger:
                return True
            running = end_high
        return False
    def cr_dn_trigger_price(self, L: TFLevels | None) -> float | None:
        """The DS whose cross first turned CRdwn purple. None until that cross. Mirror of cr_trigger_price."""
        if L is None or len(L.dn) < 3:
            return None
        running = None
        for lo, hi in self._period_hl(L):
            end_high = hi if running is None else max(running, hi)
            trigger = self._ds_for_high(L, end_high)
            if trigger is not None and trigger < L.dn[2][0] and lo < trigger:
                return trigger
            running = end_high
        return None
    def _ds_col_for_high(self, L: TFLevels, high: float) -> int | None:
        """Column of the DS under FRdwn when the period high so far is `high` (same rule as _ds_for_high)."""
        tick = self.ins.tick if self.ins is not None else TICK_DEFAULT
        frd = r05(high - L.rng, tick)
        dns = [d[1] for d in L.dn]
        for i, hi in enumerate(dns):
            lo = dns[i + 1] if i + 1 < len(dns) else None
            if frd <= hi and (lo is None or frd > lo):
                return i + 1 if lo is not None else i
        return None
    def tp_dn_live(self, L: TFLevels | None) -> float | None:
        """TPdwn: the DS that turned CRdwn purple once crossed, otherwise the live DS under FRdwn
        (the DS below the next Down level past FRdwn). When FRdwn is still above the first Down level,
        the first column's DS. If that lands on the 1st or 2nd DS cell, the 3rd DS cell (0.382 column)
        is used instead. Mirror of tp_live."""
        if L is None or not L.dn:
            return None
        if self.cr_dn_crossed(L):
            return self.cr_dn_trigger_price(L)
        if self.full_range_dn(L) is None:
            return None
        high = self.period_high(L.key)
        col = self._ds_col_for_high(L, high) if high is not None else None
        if col is None:
            col = 0
        if col < 2 and len(L.dn) > 2:
            col = 2
        return L.dn[col][0]
    def fr_bracket_dn(self, L: TFLevels | None):
        """(i, Down[i], Down[i+1]) for the two Down levels FRdwn sits between (Down[i] >= FRdwn > Down[i+1]);
        Down[i+1] is None below the last Down. None when FRdwn is above the first Down. Mirror of fr_bracket."""
        frd = self.full_range_dn(L)
        if frd is None:
            return None
        dns = [d[1] for d in L.dn]
        for i, hi in enumerate(dns):
            lo = dns[i + 1] if i + 1 < len(dns) else None
            if frd <= hi and (lo is None or frd > lo):
                return (i, hi, lo)
        return None
    def sl_dn(self, L: TFLevels | None) -> float | None:
        """Stop loss dwn: the Resis cell (grey cell above the Down row) in the column FRdwn sits in,
        i.e. of the Down level just above FRdwn. Mirror of SL (Support in the column FR sits in)."""
        b = self.fr_bracket_dn(L)
        return None if b is None else L.dn[b[0]][2]
    def cr_dn_reached(self, L: TFLevels | None) -> bool:
        """True once price has traded at or below the CRdwn in force at that moment. Mirror of cr_reached."""
        if L is None:
            return False
        running = None
        tick = self.ins.tick if self.ins is not None else TICK_DEFAULT
        for lo, hi in self._period_hl(L):
            end_high = hi if running is None else max(running, hi)
            if lo <= r05(end_high - 1.5 * L.rng, tick) + 1e-6:
                return True
            running = end_high
        return False
    def bar_on(self, day: dt.date):
        if self.df is None or self.df.empty:
            return None
        want = pd.Timestamp(day).normalize()
        idx = pd.to_datetime(self.df.index).tz_localize(None).normalize()
        rows = self.df[idx == want]
        return None if rows.empty else rows.iloc[-1]
    def prints_between(self, start: dt.date, end: dt.date) -> tuple[float, float] | None:
        """Low and close inside the dates, up to the sheet date. The close of today is the live price."""
        if self.df is None or self.df.empty or self.sheet_date is None:
            return None
        idx = pd.to_datetime(self.df.index).tz_localize(None).normalize()
        mask = (idx >= pd.Timestamp(start)) & (idx <= pd.Timestamp(min(end, self.sheet_date)))
        bars = self.df[mask]
        if bars.empty:
            return None
        lo = float(bars['Low'].min())
        last = bars.iloc[-1]
        cl = float(last['Close'])
        if pd.Timestamp(last.name).normalize() == pd.Timestamp(self.sheet_date).normalize() and self.ltp is not None:
            cl = float(self.ltp)
            if self.today_low is not None:
                lo = min(lo, float(self.today_low))
        return (lo, cl)
    def sb_prints(self, tf: str) -> tuple[str, str, float | None, float | None]:
        """Low and close of this timeframe's opening window, plus the two labels."""
        if tf == 'daily':
            return ('9:15 to 9:30 low', '9:30', self.low_915, self.close_930)
        if tf == 'weekly':
            day = None if self.sheet_date is None else first_week_session(self.sheet_date)
            got = None if day is None else self.prints_between(day, day)
            lo, cl = (None, None) if got is None else got
            return ('First day low', 'First day close', lo, cl)
        anchor = None if self.sheet_date is None else opening_anchor(self.sheet_date, tf)
        if anchor is None:
            return ('Low', 'Close', None, None)
        start, end, wide = opening_week(anchor)
        name = {'monthly': 'Month', 'quarterly': 'Quarter', 'halfyearly': 'Half-year', 'yearly': 'Year'}.get(tf, tf)
        span = 'first two weeks' if wide else 'first week'
        got = self.prints_between(start, end)
        lo, cl = (None, None) if got is None else got
        return (f'{name} {span} low', f'{name} {span} close', lo, cl)
    def sb_signal(self, L: TFLevels | None) -> tuple[bool, bool, str]:
        """(is_sb, activated, detail).

        SB: BDP between Down 1 and Down 3, and WDP outside Down 4 and Down 5.
        Monthly also needs the first week's low and close between DS 1 and DS 3.
        That week widens to two weeks when it has fewer than two trading days.
        Activated: that SB stock, with the window low and the window close both between
        DS 1 and DS 3, and the live price above Resis 1."""
        if L is None or L.bdp is None or L.wdp is None or len(L.dn) < 5:
            return (False, False, 'SB needs BDP, WDP, and Down levels through cell 5.')
        def band(val, a, b):
            lo, hi = (min(a, b), max(a, b))
            return val is not None and lo - 1e-6 <= val <= hi + 1e-6
        dn1, dn3 = (L.dn[0][1], L.dn[2][1])
        dn4, dn5 = (L.dn[3][1], L.dn[4][1])
        ds1, ds3 = (L.dn[0][0], L.dn[2][0])
        resis1 = L.dn[0][2]
        bdp_ok = band(L.bdp, dn1, dn3)
        wdp_out = not band(L.wdp, dn4, dn5)
        lo_name, cl_name, lo, cl = self.sb_prints(L.key)
        low_ok = band(lo, ds1, ds3)
        close_ok = band(cl, ds1, ds3)
        is_sb = bdp_ok and wdp_out
        if L.key == 'monthly':
            is_sb = is_sb and low_ok and close_ok
        crossed = self.ltp is not None and self.ltp > resis1
        green = is_sb and low_ok and close_ok and crossed
        def side(flag, yes, no):
            return yes if flag else no
        def num(v):
            return '—' if v is None else f'{v:,.2f}'
        detail = (f"{L.name} BDP {L.bdp:,.2f} is {side(bdp_ok, 'between', 'outside')} Down 1 {dn1:,.2f} and Down 3 {dn3:,.2f}. "
                  f"WDP {L.wdp:,.2f} is {side(wdp_out, 'outside', 'between')} Down 4 {dn4:,.2f} and Down 5 {dn5:,.2f}. "
                  f"{lo_name} {num(lo)} is {side(low_ok, 'between', 'outside')} DS 1 {ds1:,.2f} and DS 3 {ds3:,.2f}. "
                  f"{cl_name} {num(cl)} is {side(close_ok, 'between', 'outside')} DS 1 {ds1:,.2f} and DS 3 {ds3:,.2f}. "
                  f"Price {num(self.ltp)} is {side(crossed, 'above', 'not above')} Resis 1 {resis1:,.2f}.")
        return (is_sb, green, detail)
CSS = '@import url(\'https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=JetBrains+Mono:wght@500;600&family=Bebas+Neue&family=Cinzel:wght@500;700&display=swap\');\n:root{--bg:#f4f6f8;--panel:#ffffff;--panel2:#f8fafc;--line:#e7e9ee;--ink:#101828;--mute:#667085;--gold:#b54708;\n      --up:#17803d;--dn:#d92d20;--grey:#eef2f6;--greyink:#344054;--anchor:#6941c6;--bdp:#1570ef;--wdp:#dc6803;--hl:#f5c451;--hl2:#ffffff;--blue:#1570ef}\nhtml,body{background:var(--bg)!important;color:var(--ink);font-family:Inter,Segoe UI,Roboto,sans-serif}\n.q-page,.nicegui-content,.q-page-container{background:var(--bg);padding:0!important}\n.num{font-family:\'JetBrains Mono\',Consolas,monospace;font-variant-numeric:tabular-nums}\n.shell{display:flex;flex-direction:column;min-height:100vh;width:100%;max-width:100%;min-width:0;background:var(--bg)}\n.menubar{position:sticky;top:0;z-index:60;display:flex;flex-wrap:wrap;align-items:center;gap:6px 12px;min-height:48px;padding:6px 14px;background:rgba(255,255,255,.92);backdrop-filter:saturate(1.2) blur(12px);border-bottom:1px solid var(--line);box-sizing:border-box}\n.menubar .brand{display:flex;align-items:center;gap:0;padding:0;font-size:15px;font-weight:600;letter-spacing:-.03em;white-space:nowrap}\n.menubar .brand:before{content:"";width:7px;height:7px;margin-right:8px;border-radius:2px;background:#6941c6;box-shadow:0 0 0 3px rgba(105,65,198,.16)}\n.menubar .brand small{display:inline;margin:0;font-size:11px;font-weight:500;color:#98a2b3}\n.menubar .brand small:before{content:"·";margin:0 7px;color:#d0d5dd}\n.menunav{display:flex;align-items:center;gap:1px;padding:2px;background:#f2f4f7;border:1px solid #e7e9ee;border-radius:999px;flex:0 0 auto}\n.navitem{margin:0;border-radius:999px;padding:5px 11px;font-size:12.5px;font-weight:600;color:#475467;background:transparent;white-space:nowrap;cursor:pointer}\n.navitem.on{background:#fff;color:#101828;box-shadow:0 1px 2px rgba(16,24,40,.08)}\n.menunav .navbtn{width:auto;min-height:28px;border-radius:999px;color:#475467!important;font-weight:600;font-size:12.5px;text-transform:none;padding:0 11px}\n.menunav .navbtn:hover{background:rgba(255,255,255,.7)}\n.menunav .navbtn.scan{color:#6941c6!important;background:rgba(105,65,198,.14)}\n.menunav .navbtn.bdp{color:#1570ef!important;background:rgba(21,112,239,.14)}\n.menunav .navbtn.sb{color:#b54708!important;background:rgba(181,71,8,.14)}\n.menunav .navbtn.scan:hover{background:rgba(105,65,198,.24)}\n.menunav .navbtn.bdp:hover{background:rgba(21,112,239,.24)}\n.menunav .navbtn.sb:hover{background:rgba(181,71,8,.24)}\n.menunav .navbtn.on{box-shadow:inset 0 0 0 1.5px currentColor}\n@layer theme{.menunav .navbtn.scan{color:#6941c6!important}.menunav .navbtn.bdp{color:#1570ef!important}.menunav .navbtn.sb{color:#b54708!important}body.body--dark .menunav .navbtn.scan{color:#d6bbfb!important}body.body--dark .menunav .navbtn.bdp{color:#7dd3fc!important}body.body--dark .menunav .navbtn.sb{color:#f5c451!important}}\n.menusub{flex:1 1 120px;order:0;min-width:0;font-size:12px;font-weight:500;color:#98a2b3;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;line-height:1}\n.menuend{margin-left:auto;display:flex;align-items:center;gap:6px;flex:0 0 auto;padding-left:10px;position:relative}\n.menuend:before{content:"";position:absolute;left:0;top:4px;bottom:4px;width:1px;background:var(--line)}\n.menuend .q-btn{width:auto;flex:0 0 auto;min-height:28px;padding:0 10px;font-size:12px;text-transform:none;font-weight:600;border-radius:999px}\n.menuend .themebtn{width:28px;min-width:28px;height:28px;padding:0}\n.menuend .themebtn .block{display:none!important}\n.menuend .themebtn .q-icon{margin:0!important}\n.menuend .q-select{min-width:148px;flex:0 0 auto;align-self:center}\n.menuend .q-field__control{height:28px!important;min-height:28px!important;border-radius:999px;align-items:center}\n.menuend .q-field__marginal{height:28px!important;min-height:28px!important}\n.menuend .q-field__native,.menuend .q-field__input{min-height:28px!important;height:28px!important;padding:0!important;font-size:12px;font-weight:600;line-height:28px;align-items:center}\n.menuend .q-field__append{height:28px!important;min-height:28px!important;padding:0}\n.menuend .q-select .q-icon{font-size:16px}\n.menuend .conn{padding:3px 8px;font-size:11px;background:#f8fafc}\n.maincol{width:100%;padding:12px 0 28px;display:flex;flex-direction:column;gap:12px;overflow-x:clip}\n.band{width:calc(100% - 32px)!important;margin-left:16px;margin-right:16px;box-sizing:border-box}\n.bleed{border-radius:0;border-left:0;border-right:0;box-shadow:none;width:100%}\n.card{background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:14px 16px;box-shadow:0 1px 2px rgba(16,24,40,.04)}\n.card h3{margin:0;font-size:15px;font-weight:600;color:var(--ink);white-space:nowrap;line-height:1.2}\n.cardhead{display:flex;align-items:baseline;justify-content:space-between;gap:12px;margin:0 0 8px;flex-wrap:wrap}\n.cardhead>*:last-child{flex:1 0 100%}\n.meta{font-size:12px;color:var(--mute)} .meta b{color:var(--ink);font-weight:600}\n.sumrow{display:flex;flex-wrap:wrap;gap:8px;width:100%;margin-top:10px}\n.sumrow>div{flex:1 1 0;display:flex;flex-direction:column;justify-content:center;gap:4px;min-width:0;background:#eef2f6;border:1px solid var(--line);border-radius:10px;padding:9px 12px;overflow:hidden}\n.sumrow span{font-size:10px;font-weight:600;letter-spacing:.08em;text-transform:uppercase;color:#667085}\n.sumrow b{font-size:15px;font-weight:700;line-height:1.15;color:var(--ink);white-space:nowrap;overflow:hidden;text-overflow:ellipsis}\n.sumrow b.fr{color:#067647}\n.sumrow b.cr{color:#6941c6}\ntable.lv{border-collapse:separate;border-spacing:2px;width:100%;table-layout:fixed;margin:0}\ntable.lv td{padding:4px 2px;text-align:center;border-radius:4px;font-size:11.5px;white-space:nowrap;letter-spacing:-.01em}\ntable.lv td.rl{text-align:right;padding-right:6px;color:var(--mute);font-size:11px;font-weight:500;width:58px;background:transparent}\ntable.lv td.ratio{color:var(--gold);font-weight:700;font-size:10.5px;background:transparent}\ntable.lv td.ratio.rr{background:var(--dn);color:#fff}\ntable.lv td.g{background:var(--grey);color:var(--greyink)}\ntable.lv td.up{background:var(--up);color:#fff;font-weight:700}\ntable.lv td.dn{background:var(--dn);color:#fff;font-weight:700}\ntable.lv td.an{background:var(--anchor);color:#fff;font-weight:700}\ntable.lv td.bd{background:var(--bdp);color:#fff;font-weight:700}\ntable.lv td.wd{background:var(--wdp);color:#fff;font-weight:700}\ntable.lv td.hl{background:var(--hl)!important;color:#1a1d26!important;box-shadow:inset 0 0 0 2px #101828}\ntable.lv td.hb,table.lv td.hw{background:#fff!important;color:#101828!important;box-shadow:inset 0 0 0 2px #101828}\n.topbar{display:flex;align-items:center;justify-content:space-between;gap:12px}\n.crumb{font-size:12px;color:#98a2b3;font-weight:600}\n.topbar .sub{color:var(--ink);font-size:20px;font-weight:700;letter-spacing:-.02em}\n.brand{font-size:18px;font-weight:700;letter-spacing:-.03em;color:#101828;padding:0 8px 4px}\n.brand small{display:block;margin-top:2px;font-size:12px;font-weight:500;letter-spacing:0;color:var(--mute)}\n.conn{display:inline-flex;align-items:center;gap:6px;border-radius:999px;padding:6px 10px;font-size:12px;font-weight:600;border:1px solid var(--line);background:#fff;color:#344054}\n.conn .dot{width:8px;height:8px;border-radius:50%;background:#f04438}\n.conn.on .dot{background:#12b76a}\n.hero{display:flex;flex-direction:column;gap:12px}\n.hero .top{display:flex;align-items:flex-start;justify-content:space-between;gap:12px;flex-wrap:wrap}\n.hero .name{font-size:22px;font-weight:700;color:#101828;letter-spacing:-.02em}\n.hero .sub{font-size:13px;color:var(--mute)}\n.hero .lv{font-size:28px;font-weight:700;color:#101828}\n.hero .lc{font-size:14px;font-weight:600}\n.kv{display:grid;grid-template-columns:repeat(8,1fr);gap:10px}\n.kv div{padding:10px 12px;background:#fff;border:1px solid var(--line);border-radius:12px;min-width:0;box-shadow:0 1px 2px rgba(16,24,40,.04)}\n.kv .k{display:block;font-size:11px;font-weight:600;letter-spacing:.04em;text-transform:uppercase;color:#98a2b3}\n.kv .v{font-size:16px;font-weight:700;color:#101828}\n.kv .bd .v{color:var(--bdp)} .kv .wd .v{color:var(--wdp)} .kv .fr .v,.meta b.fr{color:#067647} .kv .frd .v,.meta b.frd{color:#d92d20} .kv .cr .v,.meta b.cr{color:#6941c6} .kv .crw .v,.meta b.crw{color:#101828}\n@media (max-width:1400px){.kv{grid-template-columns:repeat(3,1fr)}}\n.legend{display:flex;flex-wrap:wrap;gap:14px;padding:0 4px}\n.legend span{display:inline-flex;align-items:center;gap:7px;font-size:12px;color:#475467}\n.legend i{width:12px;height:12px;border-radius:4px;display:inline-block}\n.tsel{display:flex;flex-wrap:wrap;gap:6px;align-items:center}\n.tsel .lbl{font-size:12px;font-weight:600;color:#667085;margin-right:2px}\n.tsel .q-btn{font-size:12px;min-height:30px;padding:0 12px;text-transform:none;font-weight:600;border-radius:999px}\n.selrow{display:grid;grid-template-columns:1fr 1fr 1fr 1fr;gap:12px}\n@media (max-width:1100px){.selrow{grid-template-columns:1fr 1fr}}\n.scanwrap{background:var(--bg);padding:18px 28px 48px;color:var(--ink);min-height:calc(100vh - 48px)}\n.scanbar{display:flex;align-items:flex-end;justify-content:space-between;gap:16px;flex-wrap:wrap;margin-bottom:14px}\n.scanbar h2{margin:0;font-size:26px;letter-spacing:-.03em;color:#101828}\n.scanbar h2 span{color:#6941c6}\n.scanbar .sub{color:#667085;font-size:13px;margin-top:4px;max-width:820px}\n.pills{display:flex;gap:6px;flex-wrap:wrap;margin-bottom:8px}\n.pills.live .q-btn{opacity:.38}\n.pills.live .q-btn.scanning{opacity:1!important;box-shadow:inset 0 0 0 2px #fff,0 0 0 3px #f5c451!important}\n.scanbody.shifting{opacity:.42;transition:opacity .16s ease}\n.scanbody.rise .sgrid,.scanbody.rise .sbgrid,.scanbody.rise .empty{animation:shiftin .22s ease}\n@keyframes shiftin{from{opacity:.25}to{opacity:1}}\n.empty.needscan{border:1px dashed #f5c451;border-radius:12px;padding:28px 22px;background:rgba(245,196,81,.08)}\n.empty.needscan b{display:block;font-size:22px;letter-spacing:-.02em;color:#b54708;margin-bottom:8px}\n.empty.needscan .hint{margin-top:10px;font-size:12px;color:#98a2b3}\n.stats{display:flex;gap:10px;margin:8px 0 16px;flex-wrap:wrap}\n.stat{background:#fff;border:1px solid var(--line);border-radius:12px;padding:12px 14px;min-width:120px;box-shadow:0 1px 2px rgba(16,24,40,.04)}\n.stat b{display:block;font-size:22px;color:#101828} .stat em{font-style:normal;font-size:11px;letter-spacing:.06em;text-transform:uppercase;color:#98a2b3}\n.stat.hot{border-color:#d6bbfb} .stat.hot b{color:#6941c6}\n.stat.done{border-color:#99f6e4} .stat.done b{color:#0f766e}\n.stat.fail{border-color:#fda29b} .stat.fail b{color:#d92d20}\n.stat.ok b{color:#067647}\n.stat.bx{border-color:#b2ddff} .stat.bx b{color:#1570ef}\n.stat.sb{border-color:#f9dbaf} .stat.sb b{color:#b54708}\n.stat.onb{border-color:#abefc6} .stat.onb b{color:#067647}\n.stat.offb{border-color:#fda29b} .stat.offb b{color:#d92d20}\n.sgrid{display:grid;grid-template-columns:repeat(auto-fill,minmax(440px,1fr));gap:12px}\n.scard{background:#fff;border:1px solid var(--line);border-radius:14px;padding:14px;cursor:pointer;box-shadow:0 1px 2px rgba(16,24,40,.04)}\n.scard:hover{border-color:#d0d5dd;box-shadow:0 8px 20px rgba(16,24,40,.06)}\n.scard.hot{border-color:#d6bbfb;background:#faf5ff}\n.scard.done{border-color:#99f6e4;background:#f0fdfa}\n.scard.fail{border-color:#fda29b;background:#fff6f5}\n.scard.bx{border-color:#b2ddff;background:#f5f9ff}\n.badge{font-size:10px;font-weight:700;letter-spacing:.06em;text-transform:uppercase;border-radius:999px;padding:4px 8px;background:#f2f4f7;color:#344054}\n.badge.hot{background:#6941c6;color:#fff}\n.badge.done{background:#0f766e;color:#fff}\n.badge.fail{background:#d92d20;color:#fff}\n.badge.bx{background:#1570ef;color:#fff}\n.sec{margin:18px 0 8px;font-size:12px;font-weight:700;letter-spacing:.08em;text-transform:uppercase;color:#667085}\n.sec.hot{color:#6941c6}.sec.done{color:#0f766e}.sec.fail{color:#d92d20}.sec.bx{color:#1570ef}.sec.on{color:#067647}.sec.off{color:#d92d20}\n.stop{display:flex;align-items:center;justify-content:space-between;gap:8px}\n.stop b{font-size:16px;color:#101828}\n.sname{color:#667085;font-size:12px;margin:2px 0 8px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}\n.snums{display:grid;grid-template-columns:1.2fr 1.2fr .9fr 1.2fr .8fr;gap:6px}\n.snums.with-sb{grid-template-columns:1.05fr 1.05fr .75fr 1fr .7fr .55fr}\n.snums div{background:#f8fafc;border:1px solid #eef2f6;border-radius:8px;padding:6px 8px;min-width:0}\n.snums span{display:block;font-size:9px;letter-spacing:.06em;text-transform:uppercase;color:#98a2b3}\n.snums b{font-size:13px;font-weight:700;color:#101828}\n.snums .fr{color:#067647}.snums .cr{color:#6941c6}.snums .crw{color:#101828}.snums .ab{color:#067647}.snums .left{color:#b54708}.snums .hit,.snums .reached{color:#0f766e}.snums .fail{color:#d92d20}.snums .sb{color:#b54708}.snums .off{color:#98a2b3}\n.sfoot{margin-top:8px;font-size:12px;color:#667085}\n.brail{position:relative;height:36px;margin:12px 0 6px;background:#eef2f6;border:1px solid #e7e9ee;border-radius:999px}\n.brail .mk{position:absolute;top:8px;bottom:8px;width:3px;border-radius:2px}\n.brail .mk.b{background:#1570ef}.brail .mk.g{background:#dc6803}.brail .mk.a{background:#36bffa}\n.brail .px{position:absolute;top:50%;width:14px;height:14px;border-radius:50%;background:#fff;border:3px solid #1570ef;box-shadow:0 0 0 4px rgba(21,112,239,.18);transform:translate(-50%,-50%)}\n.bkey{display:flex;gap:14px;flex-wrap:wrap;font-size:11px;color:#667085}\n.bkey i{display:inline-block;width:8px;height:8px;border-radius:2px;margin-right:5px;vertical-align:middle}\n.bkey i.b{background:#1570ef}.bkey i.g{background:#dc6803}.bkey i.a{background:#36bffa}.bkey i.p{background:#fff;border:2px solid #1570ef;border-radius:50%;width:7px;height:7px}\n.sbgrid{display:grid;grid-template-columns:repeat(auto-fill,minmax(340px,1fr));gap:10px}\n.sbcard{display:flex;flex-direction:column;gap:2px;background:#fff;border:1px solid var(--line);border-radius:14px;padding:14px;cursor:pointer}\n.sbcard.on{border-color:#75e0a7;background:#f6fef9}\n.sbcard .snums{grid-template-columns:1fr 1fr .9fr;margin-top:8px}\n.sbdot{display:inline-block;width:12px;height:12px;border-radius:50%;background:#d92d20;vertical-align:middle}\n.sbdot.on{background:#12b76a}\n.snums .sbdot{display:block;margin:5px auto 1px}\n.sbcard .sbdot{width:16px;height:16px}\n.empty{padding:48px 10px;text-align:center;color:#667085}\n.gate{position:fixed;inset:0;z-index:100000;display:flex;flex-direction:column;align-items:center;justify-content:center;color:#d8d8d8;background:#000;background-image:radial-gradient(ellipse at 50% 42%,rgba(255,255,255,.07),transparent 42%),radial-gradient(ellipse at 50% 120%,rgba(0,0,0,0),#000 58%);overflow:hidden}\n.gate:before{content:"";position:absolute;inset:0;pointer-events:none;opacity:.18;background-image:radial-gradient(rgba(255,255,255,.35) .6px,transparent .7px);background-size:3px 3px}\n.gclock{position:absolute;top:34px;display:flex;flex-direction:column;gap:2px;min-width:92px;font-family:Inter,sans-serif;color:#c8c8c8;z-index:2}\n.gclock.l{left:36px;align-items:flex-start}.gclock.c{left:50%;transform:translateX(-50%);align-items:center}.gclock.r{right:36px;align-items:flex-end}\n.gclock i{width:7px;height:7px;border:1px solid #9a9a9a;display:block;margin-bottom:6px}\n.gclock em{font-style:normal;font-size:10px;letter-spacing:.22em}\n.gclock strong{font-weight:500;font-size:13px;letter-spacing:.28em}\n.gclock span{font-size:10px;letter-spacing:.16em;color:#8d8d8d}.gclock.credit{min-width:0}.gclock.credit em{letter-spacing:.34em}.gclock.credit strong{font-size:11px;letter-spacing:.16em;white-space:nowrap}\n.stage{position:relative;z-index:1;display:flex;flex-direction:column;align-items:center}\n.plate{position:relative;width:min(760px,92vw);padding:34px 36px 22px;text-align:center;border:1px solid #9a9a9a;background:linear-gradient(180deg,#5a5a5a 0%,#2a2a2a 18%,#141414 46%,#3a3a3a 78%,#1a1a1a 100%);box-shadow:0 0 0 6px #050505,0 0 0 7px #2a2a2a,inset 0 1px 0 rgba(255,255,255,.55),inset 0 -18px 30px rgba(0,0,0,.45),0 30px 80px rgba(0,0,0,.65);overflow:hidden}\n.plate:after{content:"";position:absolute;inset:0;pointer-events:none;background:linear-gradient(115deg,transparent 30%,rgba(255,255,255,.16) 46%,transparent 58%);mix-blend-mode:screen}\n.corners{position:absolute;inset:10px;pointer-events:none}\n.corners span{position:absolute;width:14px;height:14px;border:1px solid rgba(255,255,255,.55)}\n.corners span:nth-child(1){top:0;left:0;border-right:0;border-bottom:0}\n.corners span:nth-child(2){top:0;right:0;border-left:0;border-bottom:0}\n.corners span:nth-child(3){bottom:0;left:0;border-right:0;border-top:0}\n.corners span:nth-child(4){bottom:0;right:0;border-left:0;border-top:0}\n.eyebrow{position:relative;font-family:\'Cinzel\',serif;font-size:11px;letter-spacing:.46em;color:#e4e4e4}\n.plate h1{position:relative;margin:10px 0 0;display:flex;justify-content:center;gap:.08em;font-family:\'Bebas Neue\',Inter,sans-serif;font-size:clamp(64px,11vw,118px);font-weight:400;line-height:.82;letter-spacing:.02em;background:linear-gradient(180deg,#fff 0%,#d9d9d9 28%,#6e6e6e 52%,#f5f5f5 74%,#8a8a8a 100%);-webkit-background-clip:text;background-clip:text;color:transparent;filter:drop-shadow(0 2px 0 #111) drop-shadow(0 14px 10px rgba(0,0,0,.45))}\n.plate .rule{position:relative;height:1px;margin:16px 8px 12px;background:linear-gradient(90deg,transparent,#f2f2f2 20%,#f2f2f2 80%,transparent);box-shadow:0 1px 0 #000}\n.plate .meta{position:relative;display:flex;justify-content:center;gap:22px;font-family:\'Cinzel\',serif;font-size:11px;letter-spacing:.34em;color:#ececec}\n.gprompt{position:relative;z-index:1;margin:34px 0 8px;font-family:\'Cinzel\',serif;font-size:18px;letter-spacing:.62em;color:#8f8f8f}\n.gate .q-field{position:relative;z-index:1;width:min(240px,64vw);margin-top:6px}\n.gate .q-field__control,.gate .q-field__control:before,.gate .q-field__control:after{background:transparent!important;border:0!important;box-shadow:none!important}\n.gate .q-field__bottom,.gate .q-field__label,.gate .q-field__append{display:none}\n.gate input{text-align:center;letter-spacing:.55em;font-size:18px;color:#f3f3f3!important;caret-color:#fff;border-bottom:1px solid #5c5c5c!important;padding-bottom:6px}\n.gate input:focus{border-bottom-color:#d0d0d0!important}\n.gdeny{position:relative;z-index:1;min-height:16px;margin-top:14px;font-family:\'Cinzel\',serif;font-size:11px;letter-spacing:.42em;color:#bdbdbd}\n.gfoot{position:absolute;left:0;right:0;bottom:28px;z-index:1;text-align:center;font-size:10px;letter-spacing:.34em;color:#6a6a6a}\n.chartcard{padding:10px 0 0}\n.charthead,.chartlegend{padding-left:16px;padding-right:16px}\n.charthead{display:flex;align-items:flex-start;justify-content:space-between;gap:12px;flex-wrap:wrap;margin-bottom:2px}\n.chartnote{font-size:12px;color:#667085;margin-top:2px}\n.chartlegend{display:flex;flex-wrap:wrap;gap:8px 14px;margin:8px 0 2px}\n.chartlegend span{display:inline-flex;align-items:center;gap:6px;font-size:12px;color:#667085}\n.chartlegend i{width:16px;border-top-width:2px;display:inline-block}\n.chartlegend b{color:#101828;font-weight:600}\n.chartlegend em{font-style:normal;font-size:10px;letter-spacing:.06em;text-transform:uppercase;color:#b54708}\n.pricechart{height:min(62vh,720px);min-height:480px;width:100%}\n.grid2>.bleed{padding:14px 16px}\n.legend.foot{padding:2px 16px 0}\n.maincol.multi{gap:6px;padding-top:6px;padding-bottom:6px}\n.maincol.multi>.band{padding:8px 12px}\n.maincol.multi .hero{gap:6px}\n.maincol.multi .hero .name{font-size:16px;line-height:1.1}\n.maincol.multi .hero .lv{font-size:20px;line-height:1.05}\n.maincol.multi .hero .top{align-items:center}\n.maincol.multi .tsel .q-btn{min-height:26px;padding:0 8px;font-size:11px}\n.maincol.multi .kv{grid-template-columns:repeat(8,1fr);gap:4px}\n.maincol.multi .kv div{padding:4px 8px}\n.maincol.multi .kv .k{font-size:10px;line-height:1.1}\n.maincol.multi .kv .v{font-size:13px;line-height:1.1}\n.tcard{padding:9px 12px 10px;border-radius:12px;min-width:0}\n.tcard h3{font-size:13.5px;line-height:1.2}\n.tcard .cardhead{flex-direction:column;align-items:stretch;gap:6px;margin:0 0 6px}\n.tcard .cardhead>*:last-child{flex:none;width:100%;min-width:0}\n.tcard .meta{display:flex;flex-wrap:wrap;align-items:flex-end;gap:4px 8px;width:100%;font-size:11px;white-space:normal;overflow:visible;text-overflow:clip}\n.tcard .meta>span{display:flex;flex-direction:column;gap:1px;min-width:0;flex:1 1 0}\n.tcard .meta>span.wide{flex:1 0 100%}\n.tcard .meta i{font-style:normal;font-size:9px;font-weight:600;letter-spacing:.04em;text-transform:uppercase;color:var(--mute);line-height:1.1}\n.tcard .meta b{font-size:11px;font-weight:600;line-height:1.2;white-space:nowrap}\n.grid2{display:grid;grid-template-columns:1fr 1fr;gap:10px;width:100%;max-width:100%;min-width:0;padding:0 12px 12px;box-sizing:border-box}\n@media (max-width:1100px){.grid2{grid-template-columns:1fr}}\n.mag{cursor:zoom-in}\n.mag.hot{outline:2px solid #6941c6;outline-offset:1px;border-radius:4px}\n.loupe{position:fixed;z-index:80;display:flex;flex-direction:column;align-items:flex-start;gap:2px;min-width:88px;padding:8px 14px 10px;border-radius:12px;background:#101828;color:#fff;box-shadow:0 14px 36px rgba(16,24,40,.28);pointer-events:none;opacity:0;visibility:hidden;transform:translateY(6px)}\n.loupe.show{opacity:1;visibility:visible;transform:none;transition:opacity .12s ease,transform .12s ease}\n.loupe em{font-style:normal;font-size:11px;font-weight:600;letter-spacing:.08em;text-transform:uppercase;color:#d0d5dd}\n.loupe strong{font-family:\'JetBrains Mono\',Consolas,monospace;font-size:28px;font-weight:700;letter-spacing:-.03em;line-height:1.05;font-variant-numeric:tabular-nums}\n.loupe small{display:block;max-width:280px;margin-top:4px;font-size:12px;font-weight:500;line-height:1.35;letter-spacing:0;color:#d0d5dd;white-space:normal}\n.loupe small:empty{display:none}\n.chartempty{height:168px;display:flex;align-items:center;justify-content:center;color:#667085;font-size:13px}\n'
DARK_CSS = 'body.body--dark{--bg:#0b1220;--panel:#111a2e;--panel2:#16213a;--line:#223052;--ink:#e6ebf5;--mute:#8b96b3;--gold:#c9a227;--up:#2e8b3d;--dn:#d0342c;--grey:#2a3553;--greyink:#c7cfe2;--anchor:#5b4bd6;--bdp:#1e88e5;--wdp:#fb8c00;--hl:#c9a227;--hl2:#ffffff;--blue:#1e88e5;background:#0b1220!important;color:#e6ebf5}\nbody.body--dark .q-page,body.body--dark .nicegui-content{background:#0b1220!important}\nbody.body--dark .menubar{background:rgba(14,23,40,.92);border-bottom-color:#1c2944}\nbody.body--dark .menubar .brand:before{background:#c084fc;box-shadow:0 0 0 3px rgba(192,132,252,.16)}\nbody.body--dark .menubar .brand small,body.body--dark .menusub{color:#8b96b3}\nbody.body--dark .tablebar .lbl{color:#8b96b3}\nbody.body--dark .loupe{background:#f8fafc;color:#101828;box-shadow:0 14px 36px rgba(0,0,0,.5)}\nbody.body--dark .loupe em{color:#667085}\nbody.body--dark .loupe small{color:#667085}\nbody.body--dark .mag.hot{outline-color:#c084fc}\nbody.body--dark .menubar .brand small:before{color:#344054}\nbody.body--dark .menunav{background:#0b1220;border-color:#223052}\nbody.body--dark .crumb{color:#8b96b3}\nbody.body--dark .navitem{color:#c7cfe2;background:transparent}\nbody.body--dark .navitem.on{color:#fff;background:#1a2744;box-shadow:none}\nbody.body--dark .menunav .navbtn{color:#c7cfe2!important}\nbody.body--dark .menunav .navbtn:hover{background:#162033}\nbody.body--dark .menunav .navbtn.scan{color:#d6bbfb!important;background:rgba(192,132,252,.18)}\nbody.body--dark .menunav .navbtn.bdp{color:#7dd3fc!important;background:rgba(79,195,247,.18)}\nbody.body--dark .menunav .navbtn.sb{color:#f5c451!important;background:rgba(201,162,39,.2)}\nbody.body--dark .menunav .navbtn.scan:hover{background:rgba(192,132,252,.3)}\nbody.body--dark .menunav .navbtn.bdp:hover{background:rgba(79,195,247,.3)}\nbody.body--dark .menunav .navbtn.sb:hover{background:rgba(201,162,39,.32)}\nbody.body--dark .menuend:before{background:#223052}\nbody.body--dark .menuend .q-btn.flat,body.body--dark .tsel .q-btn--flat,body.body--dark .themebtn{color:#e6ebf5!important}\nbody.body--dark .menuend .q-field__control{background:#0b1220}\nbody.body--dark .brand,body.body--dark .hero .name,body.body--dark .hero .lv,body.body--dark .topbar .sub,body.body--dark .kv .v,body.body--dark .kv .crw .v,body.body--dark .meta b.crw{color:#e6ebf5}\nbody.body--dark .conn{background:#16213a;color:#e6ebf5}\nbody.body--dark .kv div{background:#16213a;box-shadow:0 1px 2px rgba(0,0,0,.35)}\nbody.body--dark .kv .k,body.body--dark .legend span,body.body--dark .tsel .lbl,body.body--dark .chartnote,body.body--dark .chartlegend span,body.body--dark .chartempty{color:#8b96b3}\nbody.body--dark .chartlegend b{color:#e6ebf5}\nbody.body--dark .chartlegend em{color:#c9a227}\nbody.body--dark .kv .fr .v,body.body--dark .meta b.fr{color:#4ade80}\nbody.body--dark .kv .frd .v,body.body--dark .meta b.frd{color:#ff4d43}\nbody.body--dark .kv .cr .v,body.body--dark .meta b.cr{color:#c084fc}\nbody.body--dark .card,body.body--dark .stat,body.body--dark .scard,body.body--dark .sbcard{box-shadow:0 1px 2px rgba(0,0,0,.35)}\nbody.body--dark table.lv td.hl{color:#111!important;box-shadow:inset 0 0 0 2px #fff}\nbody.body--dark table.lv td.hb,body.body--dark table.lv td.hw{background:#fff!important;color:#111!important;box-shadow:inset 0 0 0 2px #e6ebf5}\nbody.body--dark .scanwrap{background:#0b1220;color:#e6ebf5}\nbody.body--dark .scanbar h2,body.body--dark .stat b,body.body--dark .stop b,body.body--dark .snums b,body.body--dark .snums .crw{color:#e6ebf5}\nbody.body--dark .scanbar h2 span,body.body--dark .stat.hot b,body.body--dark .sec.hot,body.body--dark .snums .cr{color:#c084fc}\nbody.body--dark .scanbar .sub,body.body--dark .stat em,body.body--dark .sname,body.body--dark .snums span,body.body--dark .sfoot,body.body--dark .empty,body.body--dark .sec,body.body--dark .bkey{color:#8b96b3}\nbody.body--dark .stat,body.body--dark .scard,body.body--dark .sbcard{background:#111a2e}\nbody.body--dark .snums div{background:#0d1526;border-color:#223052}\nbody.body--dark .badge{background:#16213a;color:#c7cfe2}\nbody.body--dark .scard:hover{border-color:#344054}\nbody.body--dark .scard.hot{background:#1a1430;border-color:#c084fc}\nbody.body--dark .scard.done{background:#0c2422;border-color:#2dd4bf}\nbody.body--dark .scard.fail{background:#2a1214;border-color:#ff4d43}\nbody.body--dark .scard.bx{background:#10243d;border-color:#1e88e5}\nbody.body--dark .sbcard.on{background:#0c2420;border-color:#3ddc84}\nbody.body--dark .stat.hot{border-color:#c084fc}\nbody.body--dark .stat.done{border-color:#2dd4bf}\nbody.body--dark .stat.done b,body.body--dark .snums .hit,body.body--dark .snums .reached,body.body--dark .sec.done{color:#2dd4bf}\nbody.body--dark .stat.fail{border-color:#ff4d43}\nbody.body--dark .stat.fail b,body.body--dark .snums .fail,body.body--dark .sec.fail,body.body--dark .sec.off{color:#ff4d43}\nbody.body--dark .stat.ok b,body.body--dark .snums .fr,body.body--dark .snums .ab,body.body--dark .sec.on{color:#4ade80}\nbody.body--dark .stat.bx{border-color:#1e88e5}\nbody.body--dark .stat.bx b,body.body--dark .sec.bx{color:#4fc3f7}\nbody.body--dark .snums .left,body.body--dark .snums .sb,body.body--dark .stat.sb b{color:#c9a227}\nbody.body--dark .stat.sb{border-color:#c9a227}\nbody.body--dark .stat.onb{border-color:#3ddc84}\nbody.body--dark .stat.onb b{color:#3ddc84}\nbody.body--dark .stat.offb{border-color:#ff4d43}\nbody.body--dark .stat.offb b{color:#ff4d43}\nbody.body--dark .brail{background:#16213a;border-color:#223052}\nbody.body--dark .badge.hot{background:#c084fc;color:#1a1030}\nbody.body--dark .badge.done{background:#2dd4bf;color:#04221f}\nbody.body--dark .badge.fail{background:#ff4d43;color:#2a0c0c}\nbody.body--dark .badge.bx{background:#1e88e5;color:#041018}\nbody.body--dark .sumrow>div{background:#16213a;border-color:#223052}\nbody.body--dark .sumrow span{color:#8b96b3}\nbody.body--dark .sumrow b{color:#e6ebf5}\nbody.body--dark .sumrow b.fr{color:#4ade80}\nbody.body--dark .sumrow b.cr{color:#c084fc}\nbody.body--dark .sumrow b.crw{color:#e6ebf5}\n'
CSS += '@keyframes crpop{0%{transform:scale(1);box-shadow:0 0 0 0 rgba(255,214,10,.9)}50%{transform:scale(1.12);box-shadow:0 0 14px 4px rgba(255,214,10,.75)}100%{transform:scale(1);box-shadow:0 0 0 0 rgba(255,214,10,0)}}.meta b.crhit,.kv .crhit .v,body.body--dark .meta b.crhit,body.body--dark .kv .crhit .v{color:#111 !important;background:#ffd60a;font-weight:800 !important;padding:1px 6px;border-radius:5px;display:inline-block;animation:crpop 1.4s ease-in-out infinite}'
CSS += '.sortsw{gap:8px;padding:3px 14px;min-height:32px;border-radius:999px;background:#6941c6;box-shadow:0 1px 3px rgba(16,24,40,.25)}.sortsw .sortlbl{color:#fff;font-weight:700;font-size:13px}.sortsw .q-toggle__inner--truthy,.sortsw .q-toggle__inner--falsy{color:#fff!important}.sortsw .q-toggle__track{opacity:.55!important}body.body--dark .sortsw{background:#c084fc}body.body--dark .sortsw .sortlbl{color:#1a1030}body.body--dark .sortsw .q-toggle__inner--truthy,body.body--dark .sortsw .q-toggle__inner--falsy{color:#1a1030!important}'
CSS += 'table.lv td.g.rsp{background:#fda29b!important;color:#7a271a!important;font-weight:800;box-shadow:inset 0 0 0 2px #d92d20}body.body--dark table.lv td.g.rsp{background:#7a271a!important;color:#fee4e2!important;box-shadow:inset 0 0 0 2px #ff4d43}'
CSS += '.meta>span.slrow{flex-direction:row;align-items:flex-end;gap:18px}.meta>span.slrow>span{display:flex;flex-direction:column;gap:1px;min-width:0}.meta .sl.slhit b{color:#d92d20!important}body.body--dark .meta .sl.slhit b{color:#ff4d43!important}'
CSS += '.menunav .navbtn.ath{color:#067647!important;background:rgba(6,118,71,.14)}.menunav .navbtn.ath:hover{background:rgba(6,118,71,.24)}@layer theme{.menunav .navbtn.ath{color:#067647!important}}.scard.ath{border-color:#75e0a7;background:#f6fef9}.badge.ath{background:#067647;color:#fff}.stat.athb{border-color:#75e0a7}.stat.athb b,.sec.athsec,.scanbar h2 span.athh{color:#067647}body.body--dark .menunav .navbtn.ath{color:#4ade80!important;background:rgba(74,222,128,.18)}body.body--dark .menunav .navbtn.ath:hover{background:rgba(74,222,128,.3)}body.body--dark .scard.ath{background:#0c2420;border-color:#3ddc84}body.body--dark .badge.ath{background:#4ade80;color:#052e16}body.body--dark .stat.athb{border-color:#3ddc84}body.body--dark .stat.athb b,body.body--dark .sec.athsec,body.body--dark .scanbar h2 span.athh{color:#4ade80}.scard.ath .mag.hot{outline-color:#067647}body.body--dark .scard.ath .mag.hot{outline-color:#4ade80}'
CSS += '.menunav .navbtn.hs{color:#c11574!important;background:rgba(193,21,116,.14)}.menunav .navbtn.hs:hover{background:rgba(193,21,116,.24)}@layer theme{.menunav .navbtn.hs{color:#c11574!important}}.scard.hs{border-color:#fcceee;background:#fdf2fa}.scard.hs.sel{outline:2px solid #c11574;outline-offset:-2px}@keyframes hsglow{0%,100%{box-shadow:0 0 0 2px rgba(193,21,116,.7),0 0 12px 3px rgba(193,21,116,.35)}50%{box-shadow:0 0 0 2px rgba(193,21,116,1),0 0 26px 8px rgba(193,21,116,.55)}}.scard.hs .snums{grid-template-columns:repeat(3,minmax(0,1fr))}.scard.hs.brk{border-color:#c11574;animation:hsglow 1.8s ease-in-out infinite}.badge.hs{background:#c11574;color:#fff}.badge.hsw{background:#fce7f6;color:#c11574}.stat.hsb{border-color:#fcceee}.stat.hsb b,.sec.hssec,.scanbar h2 span.hsh,.snums b.hsn{color:#c11574}.scard.hs .mag.hot{outline-color:#c11574}.hschartbox{background:var(--panel);border:1px solid #fcceee;border-radius:14px;padding:10px 12px;margin:6px 0 12px}.hschart{height:min(52vh,560px);min-height:380px;width:100%}.hstitle{display:flex;align-items:baseline;gap:10px}.hstitle b{font-size:16px;color:var(--ink)}.hstitle span{font-size:12px;color:#c11574;font-weight:600}body.body--dark .menunav .navbtn.hs{color:#faa7e0!important;background:rgba(238,70,188,.2)}body.body--dark .menunav .navbtn.hs:hover{background:rgba(238,70,188,.32)}body.body--dark .scard.hs{background:#2a0f22;border-color:#ee46bc}body.body--dark .scard.hs.sel{outline-color:#f670c7}@keyframes hsglowd{0%,100%{box-shadow:0 0 0 2px rgba(246,112,199,.75),0 0 14px 4px rgba(246,112,199,.4)}50%{box-shadow:0 0 0 2px rgba(246,112,199,1),0 0 28px 9px rgba(246,112,199,.6)}}body.body--dark .scard.hs.brk{border-color:#f670c7;animation:hsglowd 1.8s ease-in-out infinite}body.body--dark .badge.hs{background:#ee46bc;color:#2a0a1f}body.body--dark .badge.hsw{background:#3d1230;color:#faa7e0}body.body--dark .stat.hsb{border-color:#ee46bc}body.body--dark .stat.hsb b,body.body--dark .sec.hssec,body.body--dark .scanbar h2 span.hsh,body.body--dark .snums b.hsn,body.body--dark .hstitle span{color:#f670c7}body.body--dark .scard.hs .mag.hot{outline-color:#f670c7}body.body--dark .hschartbox{border-color:#ee46bc}'
CSS += '.sumdlg{width:min(980px,96vw);max-width:96vw;padding:14px 16px}.sumdlg-t{font-weight:700;font-size:15px}.sumframe{width:100%;height:70vh;border:1px solid var(--line);border-radius:10px;background:#fff}'
def fmt(x):
    return '—' if x is None else f'{x:,.2f}'
def candle_rows(src) -> list[tuple]:
    """Daily candles as (date, open, close, low, high), with today's bar following the live price."""
    df = getattr(src, 'df', None)
    if df is None or len(df) == 0:
        return []
    out = []
    for ts, row in df.iterrows():
        d = pd.Timestamp(ts).date()
        o, h, l, c = (float(row['Open']), float(row['High']), float(row['Low']), float(row['Close']))
        out.append((d, o, c, min(l, o, c), max(h, o, c)))
    live = getattr(src, 'sheet_date', None) or getattr(src, 'today_date', None)
    px = getattr(src, 'ltp', None)
    if live and px:
        o = getattr(src, 'today_open', None) or px
        h = getattr(src, 'today_high', None) or px
        l = getattr(src, 'today_low', None) or px
        h, l = (max(h, o, px), min(l, o, px))
        bar = (live, float(o), float(px), float(l), float(h))
        if out and out[-1][0] == live:
            prev = out[-1]
            out[-1] = (live, bar[1], bar[2], min(bar[3], prev[3]), max(bar[4], prev[4]))
        elif not out or out[-1][0] < live:
            out.append(bar)
    return out
def chart_level_specs(src, L):
    """Name, price, colour, dash. Price line first, then the levels for the chosen timeframe."""
    specs = []
    if getattr(src, 'ltp', None):
        specs.append(('Price', float(src.ltp), '#e6ebf5', 'solid'))
    if L is None:
        return specs
    resis = L.dn[0][2] if L.dn else None
    target = L.up[1][1] if len(L.up) > 1 else None
    specs.extend([
        ('Resis 1', resis, '#f0d48a', 'solid'),
        ('Target', target, '#3ddc84', 'dashed'),
        ('FR', src.full_range(L), '#4ade80', 'solid'),
        ('CR', src.compulsory_range(L), '#c084fc', 'solid'),
        ('BDP', L.bdp, '#1e88e5', 'dashed'),
        ('WDP', L.wdp, '#fb8c00', 'dashed'),
    ])
    return [(n, float(v), c, d) for n, v, c, d in specs if v is not None]
def chart_window(rows, zoom):
    n = len(rows)
    if n == 0:
        return rows
    if zoom and zoom[0] is not None and zoom[1] is not None:
        start, end = zoom
        a = max(0, min(n - 1, int(start / 100 * n)))
        b = n if end >= 99.9 else max(a + 1, min(n, int(round(end / 100 * n))))
        return rows[a:b] or rows
    return rows[-min(120, n):]
def chart_options(rows, levels, y0, y1, zoom_window, dark=False):
    dates = [d.strftime('%d %b %y') for d, *_ in rows]
    data = [[round(o, 2), round(c, 2), round(lo, 2), round(h, 2)] for _, o, c, lo, h in rows]
    marks = []
    for name, val, color, dash in levels:
        if y0 <= val <= y1:
            marks.append({'yAxis': round(val, 2), 'lineStyle': {'color': color, 'type': dash, 'width': 1.25}, 'label': {'show': False}})
    tip = 'function (ps) { var p = Array.isArray(ps) ? ps[0] : ps; var v = p.data || [0,0,0,0]; function n(x){ return Number(x).toLocaleString("en-IN", {minimumFractionDigits:2, maximumFractionDigits:2}); } return [p.axisValue, "Open " + n(v[0]), "High " + n(v[3]), "Low " + n(v[2]), "Close " + n(v[1])].join("<br/>"); }'
    axis_fmt = 'function (v) { return Number(v).toLocaleString("en-IN", {maximumFractionDigits:2}); }'
    if dark:
        cross, label_bg, label_fg = '#8b96b3', '#16213a', '#e6ebf5'
        tip_bg, tip_bd, tip_fg = '#111a2e', '#223052', '#e6ebf5'
        axis, axis_line, split = '#8b96b3', '#223052', 'rgba(34,48,82,0.7)'
    else:
        cross, label_bg, label_fg = '#98a2b3', '#101828', '#fff'
        tip_bg, tip_bd, tip_fg = '#ffffff', '#e7e9ee', '#101828'
        axis, axis_line, split = '#667085', '#e7e9ee', '#eef2f6'
    opt = {
        'backgroundColor': 'transparent',
        'animation': False,
        'grid': {'left': 8, 'right': 68, 'top': 18, 'bottom': 58},
        'tooltip': {
            'trigger': 'axis',
            'axisPointer': {'type': 'cross', 'crossStyle': {'color': cross}, 'lineStyle': {'color': cross, 'type': 'dashed'}, 'label': {'backgroundColor': label_bg, 'color': label_fg}},
            'backgroundColor': tip_bg,
            'borderColor': tip_bd,
            'textStyle': {'color': tip_fg, 'fontSize': 12},
            ':formatter': tip,
        },
        'xAxis': {
            'type': 'category', 'data': dates, 'boundaryGap': True,
            'axisLine': {'lineStyle': {'color': axis_line}}, 'axisTick': {'show': False},
            'axisLabel': {'color': axis, 'fontSize': 10}, 'splitLine': {'show': False},
        },
        'yAxis': {
            'scale': True, 'position': 'right', 'min': round(y0, 2), 'max': round(y1, 2),
            'axisLine': {'show': False}, 'axisTick': {'show': False},
            'axisLabel': {'color': axis, 'fontSize': 10, ':formatter': axis_fmt},
            'splitLine': {'lineStyle': {'color': split}},
        },
        'series': [{
            'type': 'candlestick', 'name': 'Price', 'data': data,
            'itemStyle': {'color': '#2e8b3d', 'color0': '#d0342c', 'borderColor': '#3ddc84', 'borderColor0': '#f07167'},
            'markLine': {'symbol': ['none', 'none'], 'silent': True, 'animation': False, 'data': marks},
        }],
    }
    if zoom_window is not None:
        start, end = zoom_window
        if dark:
            bar = {'start': start, 'end': end, 'borderColor': '#223052', 'backgroundColor': '#0d1526', 'fillerColor': 'rgba(201,162,39,0.18)', 'handleStyle': {'color': '#c9a227', 'borderColor': '#c9a227'}, 'moveHandleStyle': {'color': '#223052'}, 'textStyle': {'color': '#8b96b3', 'fontSize': 10}, 'dataBackground': {'lineStyle': {'color': '#5b4bd6', 'width': 1}, 'areaStyle': {'color': 'rgba(91,75,214,0.28)'}}, 'selectedDataBackground': {'lineStyle': {'color': '#c9a227'}, 'areaStyle': {'color': 'rgba(201,162,39,0.18)'}}}
        else:
            bar = {'start': start, 'end': end, 'borderColor': '#e7e9ee', 'backgroundColor': '#f8fafc', 'fillerColor': 'rgba(21,112,239,0.16)', 'handleStyle': {'color': '#1570ef', 'borderColor': '#1570ef'}, 'moveHandleStyle': {'color': '#d0d5dd'}, 'textStyle': {'color': '#667085', 'fontSize': 10}, 'dataBackground': {'lineStyle': {'color': '#98a2b3', 'width': 1}, 'areaStyle': {'color': 'rgba(152,162,179,0.25)'}}, 'selectedDataBackground': {'lineStyle': {'color': '#1570ef'}, 'areaStyle': {'color': 'rgba(21,112,239,0.12)'}}}
        opt['dataZoom'] = [
            {'type': 'inside', 'start': start, 'end': end, 'minValueSpan': 20, 'zoomOnMouseWheel': True, 'moveOnMouseWheel': False, 'moveOnMouseMove': True},
            {'type': 'slider', 'height': 18, 'bottom': 8, **bar},
        ]
    return opt
def table_html(L: TFLevels, ltp, red_ratio: int | None = None, red_ratio_dn: int | None = None) -> str:
    cells = [('an', 0, L.anchor)]
    for i in range(8):
        uo, um, ui_ = L.up[i]
        do, dm, di = L.dn[i]
        cells += [('cb', i, uo), ('up', i, um), ('sp', i, ui_), ('rs', i, di), ('dn', i, dm), ('ds', i, do)]
    hl = set()
    if ltp:
        below = max((c for c in cells if c[2] <= ltp), key=lambda c: c[2], default=None)
        above = min((c for c in cells if c[2] >= ltp), key=lambda c: c[2], default=None)
        for c in [below, above]:
            if c:
                hl.add(c[:2])
        lo_b = below[2] if below else (-1000000000000.0)
        hi_a = above[2] if above else 1000000000000.0
        if L.bdp is not None and (L.bdp <= ltp and L.bdp > lo_b or (L.bdp >= ltp and L.bdp < hi_a)):
                hl.add(('bdp', 0))
        if L.wdp is not None and (L.wdp <= ltp and L.wdp > lo_b or (L.wdp >= ltp and L.wdp < hi_a)):
                hl.add(('wdp', 0))
    nb = min(cells, key=lambda c: abs(c[2] - L.bdp))[:2] if L.bdp is not None else None
    nw = min(cells, key=lambda c: abs(c[2] - L.wdp))[:2] if L.wdp is not None else None
    def td(kind, i, val, cls):
        extra = ' hl' if (kind, i) in hl else ' hb' if (kind, i) == nb else ' hw' if (kind, i) == nw else ''
        return f'<td class=\"num {cls}{extra} mag\">{fmt(val)}</td>'
    ratios = [L.f, 0.236, 0.382] + RATIOS
    h = '<table class=\"lv\"><tr><td class=\"rl\">ratio</td>' + ''.join((f"<td class=\"ratio mag{(' rr' if j == red_ratio or j == red_ratio_dn else '')}\">{r:.3f}</td>" for j, r in enumerate(ratios))) + '</tr>'
    h += '<tr><td class=\"rl\">CB</td>' + ''.join((td('cb', i, L.up[i][0], 'g') for i in range(8))) + '</tr>'
    h += '<tr><td class=\"rl\">UP</td>' + ''.join((td('up', i, L.up[i][1], 'up') for i in range(8))) + '</tr>'
    h += '<tr><td class=\"rl\">Support</td>' + ''.join((td('sp', i, L.up[i][2], 'g rsp' if i == red_ratio else 'g') for i in range(8))) + '</tr>'
    h += f"<tr><td class=\"rl\">anchor</td><td colspan=\"8\" class=\"num an mag{(' hl' if ('an', 0) in hl else '')}\">{fmt(L.anchor)}</td></tr>"
    h += '<tr><td class=\"rl\">Resis</td>' + ''.join((td('rs', i, L.dn[i][2], 'g rsp' if i == red_ratio_dn else 'g') for i in range(8))) + '</tr>'
    h += '<tr><td class=\"rl\">Down</td>' + ''.join((td('dn', i, L.dn[i][1], 'dn') for i in range(8))) + '</tr>'
    h += '<tr><td class=\"rl\">DS</td>' + ''.join((td('ds', i, L.dn[i][0], 'g') for i in range(8))) + '</tr>'
    hb = ' hb' if ('bdp', 0) in hl else ''
    hw = ' hw' if ('wdp', 0) in hl else ''
    h += f'<tr><td class=\"rl\">BDP / WDP</td><td class=\"bd\">BDP</td><td colspan=\"3\" class=\"num bd mag{hb}\" data-formula=\"Highest of the last 2 periods: high − 38.2% of that range\">{fmt(L.bdp)}</td><td class=\"wd\">WDP</td><td colspan=\"3\" class=\"num wd mag{hw}\" data-formula=\"Lowest of the last 2 periods: low + 38.2% of that range\">{fmt(L.wdp)}</td></tr></table>'
    return h
NIFTY500_URL = 'https://www.niftyindices.com/IndexConstituent/ind_nifty500list.csv'
def load_nifty500() -> list[tuple[str, str]]:
    """(symbol, company name) for the current NIFTY 500 constituents."""
    import io
    r = requests.get(NIFTY500_URL, headers={'User-Agent': 'Mozilla/5.0'}, timeout=30)
    r.raise_for_status()
    df = pd.read_csv(io.StringIO(r.text))
    out = []
    for _, x in df.iterrows():
        sym = str(x.get('Symbol', '')).strip()
        if sym and sym.lower() != 'nan':
            out.append((sym, str(x.get('Company Name', sym)).strip()))
    return out
def fetch_histories(symbols: list[str]) -> dict[str, pd.DataFrame]:
    """3 years of daily bars per symbol, from Yahoo (SYMBOL.NS). Missing symbols are skipped."""
    import yfinance as yf
    if not symbols:
        return {}
    data = yf.download([s + '.NS' for s in symbols], period='3y', interval='1d', auto_adjust=False, progress=False, group_by='ticker', threads=True)
    out = {}
    for s in symbols:
        try:
            sub = data if len(symbols) == 1 else data[s + '.NS']
            sub = sub[['Open', 'High', 'Low', 'Close']].dropna(how='any')
            if sub.empty:
                continue
            idx = pd.to_datetime(sub.index)
            if getattr(idx, 'tz', None) is not None:
                idx = idx.tz_convert('Asia/Kolkata').tz_localize(None)
            sub.index = idx.normalize()
            out[s] = sub[~sub.index.duplicated(keep='last')].sort_index()
        except Exception:
            continue
    return out
def minute_open_close(resp: dict) -> tuple[float | None, float | None]:
    """Low from 9:15 through 9:30 IST, and the 9:30 print. The 9:29 bar stands in when 9:30 is missing."""
    ts = resp.get('timestamp') or []
    quote = ((resp.get('indicators') or {}).get('quote') or [{}])[0]
    closes = quote.get('close') or []
    lows = quote.get('low') or []
    ist = dt.timezone(dt.timedelta(hours=5, minutes=30))
    window = []
    at = {}
    for i, t in enumerate(ts):
        d = dt.datetime.fromtimestamp(t, ist)
        if d.hour != 9 or not 15 <= d.minute <= 30:
            continue
        px = closes[i] if i < len(closes) and closes[i] is not None else None
        lo = lows[i] if i < len(lows) and lows[i] is not None else px
        if lo is not None:
            window.append(float(lo))
        if px is not None and d.minute in (29, 30):
            at[d.minute] = float(px)
    return (min(window) if window else None, at.get(30, at.get(29)))
def minute_open_close_for(yahoo: str) -> tuple[float | None, float | None]:
    from urllib.parse import quote
    try:
        r = requests.get(f'https://query1.finance.yahoo.com/v7/finance/spark?symbols={quote(yahoo, safe="")}&range=1d&interval=1m', headers={'User-Agent': 'Mozilla/5.0'}, timeout=20)
        if r.status_code != 200:
            return (None, None)
        resp = ((((r.json().get('spark') or {}).get('result') or [{}])[0].get('response') or [{}])[0])
        return minute_open_close(resp)
    except Exception:
        return (None, None)
def fetch_live_quotes(symbols: list[str]) -> dict[str, dict]:
    """Latest price and today's low/high. Yahoo allows 20 symbols per call; the batches run together."""
    import concurrent.futures
    from urllib.parse import quote
    def one(chunk):
        q = ','.join(quote(s + '.NS', safe='') for s in chunk)
        try:
            r = requests.get(f'https://query1.finance.yahoo.com/v7/finance/spark?symbols={q}&range=1d&interval=1m', headers={'User-Agent': 'Mozilla/5.0'}, timeout=20)
            if r.status_code != 200:
                return {}
            out = {}
            for item in (r.json().get('spark') or {}).get('result') or []:
                resp = (item.get('response') or [{}])[0]
                meta = resp.get('meta') or {}
                px = meta.get('regularMarketPrice')
                if not px:
                    continue
                sym = str(meta.get('symbol') or '')
                if sym.endswith('.NS'):
                    sym = sym[:-3]
                lo, hi = (meta.get('regularMarketDayLow') or px, meta.get('regularMarketDayHigh') or px)
                low915, cl930 = minute_open_close(resp)
                out[sym] = {'ltp': float(px), 'low': float(lo), 'high': float(hi), 'low_915': low915, 'close_930': cl930}
            return out
        except Exception:
            return {}
    merged = {}
    chunks = [symbols[i:i + 20] for i in range(0, len(symbols), 20)]
    with concurrent.futures.ThreadPoolExecutor(8) as pool:
        for part in pool.map(one, chunks):
            merged.update(part)
    return merged
def apply_live_quotes(frames: dict, quotes: dict):
    """Write the fresh price and day low onto each stock's last bar, so FR/CR follow the same tick as the main screen."""
    sd = sheet_date_for(dt.date.today())
    ts = pd.Timestamp(sd)
    for sym, q in quotes.items():
        df = frames.get(sym)
        if df is None or df.empty:
            continue
        px, lo, hi = (q['ltp'], min(q['low'], q['ltp']), max(q['high'], q['ltp']))
        last = df.index[-1]
        if last.date() == sd:
            df.loc[last, 'Close'] = px
            df.loc[last, 'Low'] = min(float(df.loc[last, 'Low']), lo)
            df.loc[last, 'High'] = max(float(df.loc[last, 'High']), hi)
            held = df
        elif last.date() < sd:
            held = pd.concat([df, pd.DataFrame({'Open': [px], 'High': [hi], 'Low': [lo], 'Close': [px]}, index=[ts])])
            frames[sym] = held
        else:
            held = df
        held.attrs['low_915'] = q.get('low_915')
        held.attrs['close_930'] = q.get('close_930')
def cb_above_bdp(L: TFLevels | None):
    """(column, price, ratio) of the first CB strictly above BDP."""
    if L is None or L.bdp is None or not L.up:
        return None
    ratios = [L.f, 0.236, 0.382] + RATIOS
    best = None
    for i, cell in enumerate(L.up):
        cb = cell[0]
        if cb > L.bdp and (best is None or cb < best[1]):
            best = (i, cb, ratios[i])
    return best
def cb_618(L: TFLevels | None) -> float | None:
    """CB in the 0.618 ratio column."""
    if L is None or len(L.up) < 4:
        return None
    return L.up[3][0]
def _prepare_stock(sym: str, df: pd.DataFrame):
    """One stock, with every timeframe's levels computed together."""
    sd = sheet_date_for(dt.date.today())
    last = df.index[-1]
    if last.date() > sd:
        return None
    s = DataSource(None)
    s.ins = Instrument('STOCKS', sym, '', 'NSE_EQ', 'EQUITY', sym, TICK_DEFAULT, yahoo=sym + '.NS')
    s.df = df
    s.ltp = float(df['Close'].iloc[-1])
    if last.date() == sd:
        s.today_open = float(df['Open'].iloc[-1])
        s.today_low = float(df['Low'].iloc[-1])
        s.today_high = float(df['High'].iloc[-1])
    s.low_915 = df.attrs.get('low_915')
    s.close_930 = df.attrs.get('close_930')
    return (s, s.levels(sd), last, sd)
def _tf_open(last, sd, tf: str) -> bool:
    if tf == 'daily':
        return last.date() == sd
    return period_key(pd.Timestamp(last), tf) == period_key(pd.Timestamp(sd), tf)
def bdp_scan_frame(sym: str, name: str, df: pd.DataFrame, tf: str, prepared=None) -> dict | None:
    """Listed when the period high has traded above the first CB above BDP and the live price is above the 0.618 CB."""
    if prepared is None:
        prepared = _prepare_stock(sym, df)
    if prepared is None:
        return None
    s, levels, last, sd = prepared
    if not _tf_open(last, sd, tf):
        return None
    L = levels.get(tf)
    above = cb_above_bdp(L)
    gate = cb_618(L)
    high = s.period_high(tf) if L is not None else None
    if above is None or gate is None or high is None or s.ltp is None:
        return None
    if not (high > above[1] and s.ltp > gate):
        return None
    return {'symbol': sym, 'name': name, 'ltp': s.ltp, 'bdp': L.bdp, 'above': above[1], 'ratio': above[2], 'gate': gate, 'high': high, 'over': (s.ltp - gate) / gate * 100, 'clear': (high - above[1]) / above[1] * 100}
def collect_bdp(frames: dict, names: dict, tf: str) -> list[dict]:
    rows = []
    for sym, df in frames.items():
        hit = bdp_scan_frame(sym, names.get(sym, sym), df, tf)
        if hit:
            rows.append(hit)
    rows.sort(key=lambda r: -r['over'])
    return rows
def bdp_scanner_html(rows: list[dict], tf_name: str, scanned: int) -> str:
    import html as _html
    rows = sorted(rows, key=lambda r: str(r['symbol']).casefold())
    def spot(vals, v):
        lo, hi = (min(vals), max(vals))
        span = hi - lo or 1.0
        return max(3.0, min(97.0, (v - lo) / span * 100))
    def card(r):
        marks = [r['bdp'], r['gate'], r['above'], r['ltp']]
        b, g, a, p = (spot(marks, r['bdp']), spot(marks, r['gate']), spot(marks, r['above']), spot(marks, r['ltp']))
        return (f'<div class="scard bx" data-sym="{_html.escape(r["symbol"], quote=True)}">'
                f'<div class="stop"><b>{_html.escape(r["symbol"])}</b><span class="badge bx">BDP crossed</span></div>'
                f'<div class="sname">{_html.escape(r["name"])}</div><div class="snums">'
                f'<div><span>Price</span><b class="num">{fmt(r["ltp"])}</b></div>'
                f'<div><span>BDP</span><b class="num" style="color:#64b5f6">{fmt(r["bdp"])}</b></div>'
                f'<div><span>CB above · {r["ratio"]:.3f}</span><b class="num" style="color:#4fc3f7">{fmt(r["above"])}</b></div>'
                f'<div><span>0.618 CB</span><b class="num" style="color:#c9a227">{fmt(r["gate"])}</b></div>'
                f'<div><span>Above 0.618</span><b class="num ab">+{r["over"]:.2f}%</b></div></div>'
                f'<div class="brail" title="Blue BDP, gold 0.618 CB, cyan the CB above BDP, white dot the live price">'
                f'<i class="mk b" style="left:{b:.1f}%"></i><i class="mk g" style="left:{g:.1f}%"></i><i class="mk a" style="left:{a:.1f}%"></i>'
                f'<b class="px" style="left:{p:.1f}%"></b></div>'
                f'<div class="bkey"><span><i class="b"></i>BDP</span><span><i class="g"></i>0.618 CB</span><span><i class="a"></i>CB above</span><span><i class="p"></i>Price</span></div>'
                f'<div class="sfoot">period high {fmt(r["high"])} cleared the {r["ratio"]:.3f} CB · {tf_name}</div></div>')
    head = (f'<div class="stats"><div class="stat bx"><em>BDP crossed</em><b>{len(rows)}</b></div>'
            f'<div class="stat"><em>Scanned</em><b>{scanned}</b></div>'
            f'<div class="stat"><em>Timeframe</em><b style="font-size:15px">{tf_name}</b></div></div>')
    if not rows:
        return head + '<div class="empty">No stock has crossed the CB above its BDP with the live price still above the 0.618 CB.</div>'
    return head + f'<div class="sec bx">Crossed · price above the 0.618 CB · {len(rows)}</div><div class="sgrid">' + ''.join(card(r) for r in rows) + '</div>'
def scan_frame(sym: str, name: str, df: pd.DataFrame, tf: str, prepared=None) -> dict | None:
    """One NIFTY 500 stock against one timeframe.
    Shown when the live price is above FR, or when purple or sea-green has already triggered this period.
    Sea green (`reached`) sticks for the whole period once price trades at or above CR.
    Purple sticks for the whole period once price trades above a higher CB that is above the 3rd CB cell,
    even if price falls back or the FR bracket later moves. A cross of the 1st, 2nd, or 3rd CB cell stays white.
    Sea green replaces purple once CR itself has been reached.
    CR failed sticks once the higher CB has already been reached and a later bar trades below the Support in that red-ratio column.
    Sea green stays sea green. Failed cards are listed under it."""
    if prepared is None:
        prepared = _prepare_stock(sym, df)
    if prepared is None:
        return None
    # Daily needs today's bar. A higher timeframe keeps the stock when the last bar
    # is already inside this week / month / quarter, even if today's quote has not landed.
    s, levels, last, sd = prepared
    if not _tf_open(last, sd, tf):
        return None
    L = levels.get(tf)
    fr = s.full_range(L)
    reached = s.cr_reached(L)
    failed = s.cr_failed(L) and not reached
    purple = s.cr_crossed(L) and not reached and not failed
    if L is None or fr is None or not (s.ltp > fr or reached or purple or failed):
        return None
    cr = s.compulsory_range(L)
    to_cr = None if cr is None or s.ltp == 0 else (cr - s.ltp) / s.ltp * 100
    br = s.fr_bracket(L)
    hit = {'symbol': sym, 'name': name, 'ltp': s.ltp, 'fr': fr, 'pct': (s.ltp - fr) / fr * 100, 'cr': cr, 'to_cr': to_cr, 'cb': s.cr_trigger(L), 'purple': purple, 'reached': reached, 'failed': failed,
           'tp': s.tp_live(L), 'sl': L.up[br[0]][2] if br is not None else None}
    return hit
def collect_hits(frames: dict, names: dict, tf: str) -> list[dict]:
    rows = []
    for sym, df in frames.items():
        hit = scan_frame(sym, names.get(sym, sym), df, tf)
        if hit:
            rows.append(hit)
    def _group(r):
        if r.get('failed'):
            return 3
        if r.get('reached'):
            return 2
        if r['purple']:
            return 0
        return 1
    rows.sort(key=lambda r: (_group(r), r.get('to_cr') is None, -(r.get('to_cr') or 0)))
    return rows
def scanner_html(rows: list[dict], tf_name: str, scanned: int, order: str='az') -> str:
    import html as _html
    if order == 'az':
        rows = sorted(rows, key=lambda r: str(r['symbol']).casefold())
    def reached(r):
        return bool(r.get('reached'))
    done = [r for r in rows if reached(r)]
    failed = [r for r in rows if r.get('failed') and not reached(r)]
    hot = [r for r in rows if r['purple'] and not reached(r) and not r.get('failed')]
    rest = [r for r in rows if not r['purple'] and not reached(r) and not r.get('failed')]
    def card(r):
        if r.get('failed') and not reached(r):
            badge = '<span class="badge fail">CR failed</span>'
            tone = ' fail'
            cr_cls = 'fail'
        elif reached(r):
            badge = '<span class="badge done">CR reached</span>'
            tone = ' done'
            cr_cls = 'reached'
        elif r['purple']:
            badge = '<span class="badge hot">CR triggered</span>'
            tone = ' hot'
            cr_cls = 'cr'
        else:
            badge = '<span class="badge">above FR</span>'
            tone = ''
            cr_cls = 'crw'
        left = r.get('to_cr')
        if reached(r):
            left_cell = '<div><span title="Price has already traded at or above CR in this period">To CR</span><b class="num hit">0%</b></div>'
        elif left is None:
            left_cell = '<div><span title="Percent the price still has to rise to reach CR">To CR</span><b class="num">—</b></div>'
        elif left > 0:
            left_cell = f'<div><span title="Percent the price still has to rise to reach CR">To CR</span><b class="num left">{left:.2f}%</b></div>'
        else:
            left_cell = '<div><span title="Price is already at or above CR">To CR</span><b class="num hit">0%</b></div>'
        above = f'{r["pct"]:+.2f}%'
        ab_cls = 'ab' if r['pct'] >= 0 else ''
        return (f'<div class="scard{tone}" data-sym="{_html.escape(r["symbol"], quote=True)}"><div class="stop"><b>{_html.escape(r["symbol"])}</b>{badge}</div>'
                f'<div class="sname">{_html.escape(r["name"])}</div><div class="snums">'
                f'<div><span>Price</span><b class="num">{fmt(r["ltp"])}</b></div>'
                f'<div><span>FR</span><b class="num fr">{fmt(r["fr"])}</b></div>'
                f'<div><span>Above</span><b class="num {ab_cls}">{above}</b></div>'
                f'<div><span>CR</span><b class="num {cr_cls}">{fmt(r["cr"])}</b></div>'
                f'{left_cell}</div>'
                f'<div class="sfoot">higher CB {_html.escape(fmt(r["cb"]))} · {tf_name}</div></div>')
    head = (f'<div class="stats"><div class="stat hot"><em>CR triggered</em><b>{len(hot)}</b></div>'
            f'<div class="stat ok"><em>Above FR</em><b>{len(rows)}</b></div>'
            f'<div class="stat done"><em>CR reached</em><b>{len(done)}</b></div>'
            f'<div class="stat fail"><em>CR failed</em><b>{len(failed)}</b></div>'
            f'<div class="stat"><em>Scanned</em><b>{scanned}</b></div>'
            f'<div class="stat"><em>Timeframe</em><b style="font-size:15px">{tf_name}</b></div></div>')
    if not rows:
        return head + '<div class="empty">No NIFTY 500 stock is trading above its FR on this timeframe.</div>'
    body = ''
    if hot:
        body += f'<div class="sec hot">Purple · CR triggered · {len(hot)}</div><div class="sgrid">' + ''.join(card(r) for r in hot) + '</div>'
    if rest:
        body += f'<div class="sec">Above FR · CR still white · {len(rest)}</div><div class="sgrid">' + ''.join(card(r) for r in rest) + '</div>'
    if done:
        body += f'<div class="sec done">CR reached · {len(done)}</div><div class="sgrid">' + ''.join(card(r) for r in done) + '</div>'
    if failed:
        body += f'<div class="sec fail">CR failed · {len(failed)}</div><div class="sgrid">' + ''.join(card(r) for r in failed) + '</div>'
    return head + body
def sb_scan_frame(sym: str, name: str, df: pd.DataFrame, tf: str, prepared=None) -> dict | None:
    """One SB stock. Returned only when BDP is between Down 1 and 3 and WDP is outside Down 4 and 5. Monthly also needs the first week's low and close between DS 1 and DS 3, or two weeks when that week has fewer than two trading days. `on` means activated."""
    if prepared is None:
        prepared = _prepare_stock(sym, df)
    if prepared is None:
        return None
    s, levels, last, sd = prepared
    if not _tf_open(last, sd, tf):
        return None
    L = levels.get(tf)
    if L is None:
        return None
    is_sb, green, detail = s.sb_signal(L)
    if not is_sb:
        return None
    target = L.up[1][1] if green and len(L.up) > 1 else None
    to_tgt = None if target is None or not s.ltp else (target - s.ltp) / s.ltp * 100
    if target is not None:
        detail += f" Target UP cell 2 {target:,.2f}."
    return {'symbol': sym, 'name': name, 'ltp': s.ltp, 'on': green, 'detail': detail, 'target': target, 'to_tgt': to_tgt}
def collect_sb(frames: dict, names: dict, tf: str) -> list[dict]:
    rows = []
    for sym, df in frames.items():
        hit = sb_scan_frame(sym, names.get(sym, sym), df, tf)
        if hit:
            rows.append(hit)
    rows.sort(key=lambda r: (0 if r['on'] else 1, r.get('to_tgt') is None, -(r.get('to_tgt') or 0), r['symbol']))
    return rows
def _sort_scan(rows: list[dict]) -> list[dict]:
    def _group(r):
        if r.get('failed'):
            return 3
        if r.get('reached'):
            return 2
        if r['purple']:
            return 0
        return 1
    rows.sort(key=lambda r: (_group(r), r.get('to_cr') is None, -(r.get('to_cr') or 0)))
    return rows
def _sort_bdp(rows: list[dict]) -> list[dict]:
    rows.sort(key=lambda r: -r['over'])
    return rows
def _sort_sb(rows: list[dict]) -> list[dict]:
    rows.sort(key=lambda r: (0 if r['on'] else 1, r.get('to_tgt') is None, -(r.get('to_tgt') or 0), r['symbol']))
    return rows
def shelf_frames(frames: dict, names: dict) -> dict:
    """Every scanner, every timeframe, from one pass over the scan already in memory."""
    scan = {tf: [] for tf, _ in TFS}
    bdp = {tf: [] for tf, _ in TFS}
    sb = {tf: [] for tf, _ in SB_TFS}
    sb_tfs = {tf for tf, _ in SB_TFS}
    for sym, df in frames.items():
        prepared = _prepare_stock(sym, df)
        if prepared is None:
            continue
        name = names.get(sym, sym)
        for tf, _ in TFS:
            hit = scan_frame(sym, name, df, tf, prepared)
            if hit:
                scan[tf].append(hit)
            bhit = bdp_scan_frame(sym, name, df, tf, prepared)
            if bhit:
                bdp[tf].append(bhit)
            if tf in sb_tfs:
                shit = sb_scan_frame(sym, name, df, tf, prepared)
                if shit:
                    sb[tf].append(shit)
    return {'scan': {tf: _sort_scan(rows) for tf, rows in scan.items()}, 'bdp': {tf: _sort_bdp(rows) for tf, rows in bdp.items()}, 'sb': {tf: _sort_sb(rows) for tf, rows in sb.items()}}
def sb_scanner_html(rows: list[dict], tf_name: str, scanned: int) -> str:
    import html as _html
    rows = sorted(rows, key=lambda r: str(r['symbol']).casefold())
    on = [r for r in rows if r['on']]
    off = [r for r in rows if not r['on']]
    def card(r):
        tip = _html.escape(r['detail'], quote=True)
        lamp = 'sbdot on' if r['on'] else 'sbdot'
        left = r.get('to_tgt') if r['on'] else None
        if left is None:
            left_cell = '<div><span title="Percent the price still has to rise to reach UP cell 2">To target</span><b class="num">—</b></div>'
        elif left > 0:
            left_cell = f'<div><span title="Percent the price still has to rise to reach UP cell 2">To target</span><b class="num left">{left:.2f}%</b></div>'
        else:
            left_cell = '<div><span title="Price is already at or above UP cell 2">To target</span><b class="num hit">0%</b></div>'
        return (f'<div class="sbcard{" on" if r["on"] else ""}" data-sym="{_html.escape(r["symbol"], quote=True)}">'
                f'<div class="stop"><b>{_html.escape(r["symbol"])}</b><i class="{lamp}" title="{tip}"></i></div>'
                f'<div class="sname">{_html.escape(r["name"])}</div>'
                f'<div class="snums"><div><span>Price</span><b class="num">{fmt(r.get("ltp"))}</b></div>'
                f'<div><span>Target</span><b class="num">{fmt(r.get("target")) if r["on"] else "—"}</b></div>'
                f'{left_cell}</div></div>')
    head = (f'<div class="stats"><div class="stat onb"><em>Activated</em><b>{len(on)}</b></div>'
            f'<div class="stat offb"><em>Sleeping</em><b>{len(off)}</b></div>'
            f'<div class="stat"><em>SB</em><b>{len(rows)}</b></div>'
            f'<div class="stat"><em>Scanned</em><b>{scanned}</b></div>'
            f'<div class="stat"><em>Timeframe</em><b style="font-size:15px">{tf_name}</b></div></div>')
    if not rows:
        return head + '<div class="empty">No stock is SB on this timeframe.</div>'
    body = f'<div class="sec">SB stocks · A–Z · {len(rows)}</div><div class="sbgrid">' + ''.join(card(r) for r in rows) + '</div>'
    return head + body
def fetch_monthly_max(symbols: list[str]) -> dict[str, pd.DataFrame]:
    """Full monthly history per symbol from Yahoo (SYMBOL.NS), for all-time highs. Missing symbols are skipped."""
    import yfinance as yf
    if not symbols:
        return {}
    data = yf.download([s + '.NS' for s in symbols], period='max', interval='1mo', auto_adjust=False, progress=False, group_by='ticker', threads=True)
    out = {}
    for s in symbols:
        try:
            sub = data if len(symbols) == 1 else data[s + '.NS']
            sub = sub[['High', 'Close']].dropna(how='any')
            if sub.empty:
                continue
            idx = pd.to_datetime(sub.index)
            if getattr(idx, 'tz', None) is not None:
                idx = idx.tz_convert('Asia/Kolkata').tz_localize(None)
            sub.index = idx.normalize()
            out[s] = sub[~sub.index.duplicated(keep='last')].sort_index()
        except Exception:
            continue
    return out
def ath_scan(monthly: dict, names: dict, daily: dict | None = None, today: dt.date | None = None) -> list[dict]:
    """Stocks whose high this calendar month is above the highest high of every month before it.
    The month's high also uses the daily bars from the morning scan, when they are loaded, so the live price counts.
    A stock with no earlier month (listed this month) is skipped. Sorted A–Z."""
    today = today or dt.datetime.now(dt.timezone(dt.timedelta(hours=5, minutes=30))).date()
    m0 = pd.Timestamp(today.year, today.month, 1)
    rows = []
    for sym, mdf in monthly.items():
        before = mdf[mdf.index < m0]
        if before.empty:
            continue
        prior = float(before['High'].max())
        cur = mdf[mdf.index >= m0]
        high = float(cur['High'].max()) if not cur.empty else None
        ltp = float(cur['Close'].iloc[-1]) if not cur.empty else None
        ddf = (daily or {}).get(sym)
        if ddf is not None and not ddf.empty:
            dm = ddf[ddf.index >= m0]
            if not dm.empty:
                dh = float(dm['High'].max())
                high = dh if high is None else max(high, dh)
                ltp = float(dm['Close'].iloc[-1])
        if high is None or not high > prior:
            continue
        ath_when = before['High'].idxmax()
        rows.append({'symbol': sym, 'name': names.get(sym, sym), 'ltp': ltp, 'prior': prior, 'prior_at': pd.Timestamp(ath_when).strftime('%b %Y'), 'high': high,
                     'over': (high - prior) / prior * 100, 'from_ath': None if ltp is None else (ltp - prior) / prior * 100})
    rows.sort(key=lambda r: str(r['symbol']).casefold())
    return rows
def ath_scanner_html(rows: list[dict], scanned: int, month_name: str) -> str:
    import html as _html
    rows = sorted(rows, key=lambda r: str(r['symbol']).casefold())
    def card(r):
        fa = r.get('from_ath')
        fa_cls = 'ab' if fa is not None and fa >= 0 else 'fail'
        fa_txt = '—' if fa is None else f'{fa:+.2f}%'
        def num(label, value, cls='', formula=''):
            tip = f' data-formula="{_html.escape(formula, quote=True)}"' if formula else ''
            return f'<div><span>{label}</span><b class="num {cls} mag"{tip}>{value}</b></div>'
        return (f'<div class="scard ath" data-sym="{_html.escape(r["symbol"], quote=True)}">'
                f'<div class="stop"><b>{_html.escape(r["symbol"])}</b><span class="badge ath">ATH crossed</span></div>'
                f'<div class="sname">{_html.escape(r["name"])}</div><div class="snums">'
                + num('Price', fmt(r.get('ltp')), '', 'Latest price: the live price from the morning scan when loaded, else the latest Yahoo close')
                + num(f'Old ATH · {r["prior_at"]}', fmt(r['prior']), '', f'Highest monthly high before {month_name}, set in {r["prior_at"]}')
                + num(f'{month_name} high', fmt(r['high']), '', f'Highest high so far in {month_name}')
                + num('High above ATH', f'+{r["over"]:.2f}%', 'ab', f'({month_name} high {fmt(r["high"])} − old ATH {fmt(r["prior"])}) ÷ old ATH')
                + num('Price vs old ATH', fa_txt, fa_cls, f'(Price {fmt(r.get("ltp"))} − old ATH {fmt(r["prior"])}) ÷ old ATH')
                + '</div></div>')
    head = (f'<div class="stats"><div class="stat athb"><em>ATH crossed</em><b>{len(rows)}</b></div>'
            f'<div class="stat"><em>Scanned</em><b>{scanned}</b></div>'
            f'<div class="stat"><em>Timeframe</em><b style="font-size:15px">Monthly · {month_name}</b></div></div>')
    if not rows:
        return head + f'<div class="empty">No NIFTY 500 stock has crossed its all-time high in {month_name}.</div>'
    return head + f'<div class="sec athsec">ATH crossed this month · A–Z · {len(rows)}</div><div class="sgrid">' + ''.join(card(r) for r in rows) + '</div>'
HS_PARAMS = {  # pivot half-window, bars kept, right shoulder must be this recent, touch must be this recent
    'daily': (3, 160, 40, 10), 'weekly': (2, 120, 20, 4), 'monthly': (2, 60, 10, 3),
    'quarterly': (1, 40, 4, 2), 'halfyearly': (1, 20, 3, 2), 'yearly': (1, 10, 2, 2)}
def tf_bars(df: pd.DataFrame, tf: str) -> pd.DataFrame:
    """OHLC bars for a timeframe built from daily bars. Each bar is dated by its first trading day."""
    if df is None or df.empty:
        return pd.DataFrame(columns=['Open', 'High', 'Low', 'Close'])
    df = df[['Open', 'High', 'Low', 'Close']].sort_index()
    if tf == 'daily':
        return df
    keys = [period_key(pd.Timestamp(x), tf) for x in df.index]
    rows, idx, cur, start = [], [], None, None
    for (ts, r), k in zip(df.iterrows(), keys):
        if k != cur:
            if cur is not None:
                rows.append(bar); idx.append(start)
            cur, start = k, ts
            bar = [float(r['Open']), float(r['High']), float(r['Low']), float(r['Close'])]
        else:
            bar[1] = max(bar[1], float(r['High'])); bar[2] = min(bar[2], float(r['Low'])); bar[3] = float(r['Close'])
    if cur is not None:
        rows.append(bar); idx.append(start)
    return pd.DataFrame(rows, index=pd.DatetimeIndex(idx), columns=['Open', 'High', 'Low', 'Close'])
def _hs_find(H: list, L: list, k: int, recent_rs: int, recent_touch: int):
    """Regular head & shoulders on (H, L). Inverse is found by passing the mirrored series.
    Shoulders and head are pivot highs (highest bar within k bars each side). Neckline joins the lowest low
    between left shoulder and head and between head and right shoulder. Trigger = a bar after the right
    shoulder touches the neckline. A bar above the head after the right shoulder kills the pattern."""
    n = len(H)
    raw = [i for i in range(k, n - k) if H[i] == max(H[i - k:i + k + 1])]
    piv = []
    for i in raw:  # equal highs a few bars apart are one peak
        if piv and i - piv[-1] <= k:
            if H[i] > H[piv[-1]]:
                piv[-1] = i
            continue
        piv.append(i)
    for j in range(len(piv) - 1, 1, -1):
        a, b, c = piv[j - 2], piv[j - 1], piv[j]
        if c < n - recent_rs:
            return None
        ls, hd, rs = H[a], H[b], H[c]
        if not (hd > ls and hd > rs):
            continue
        if b - a < 2 or c - b < 2:
            continue
        t1 = a + 1 + min(range(b - a - 1), key=lambda x: L[a + 1 + x])  # strictly between the peaks
        t2 = b + 1 + min(range(c - b - 1), key=lambda x: L[b + 1 + x])
        n1, n2 = L[t1], L[t2]
        height = hd - (n1 + n2) / 2
        if height <= 0 or t2 == t1:
            continue
        if abs(n2 - n1) > 0.3 * height:  # neckline must be fairly flat
            continue
        if abs(ls - rs) > 0.35 * height or hd - max(ls, rs) < 0.1 * height or min(ls, rs) - max(n1, n2) < 0.25 * height:
            continue
        w1, w2 = b - a, c - b
        if w1 <= 0 or w2 <= 0 or not (1 / 3 <= w1 / w2 <= 3):
            continue
        w = max(w1, 3)
        if a - w < 0 or min(L[a - w:a]) >= min(n1, n2):
            continue
        slope = (n2 - n1) / (t2 - t1)
        neck = lambda i: n1 + slope * (i - t1)
        touch, dead = None, False
        for i in range(c + 1, n):
            if H[i] > hd:
                dead = True
                break
            if L[i] <= neck(i):
                touch = i
                break
        if dead or (touch is not None and touch < n - recent_touch):
            continue
        return {'a': a, 'b': b, 'c': c, 't1': t1, 't2': t2, 'ls': ls, 'head': hd, 'rs': rs, 'n1': n1, 'n2': n2,
                'height': height, 'touch': touch, 'neck_now': neck(n - 1), 'neck_touch': neck(touch) if touch is not None else None}
    return None
def hs_scan_frame(sym: str, name: str, df: pd.DataFrame, tf: str) -> dict | None:
    k, keep, recent_rs, recent_touch = HS_PARAMS.get(tf, HS_PARAMS['daily'])
    bars = tf_bars(df, tf).tail(keep)
    if len(bars) < 4 * k + 6:
        return None
    H, L = [float(x) for x in bars['High']], [float(x) for x in bars['Low']]
    found = []  # inverse head & shoulders only (bullish)
    q = _hs_find([-x for x in L], [-x for x in H], k, recent_rs, recent_touch)
    if q:
        for key in ('ls', 'head', 'rs', 'n1', 'n2', 'neck_now', 'neck_touch'):
            if q[key] is not None:
                q[key] = -q[key]
        found.append(('ihs', q))
    if not found:
        return None
    kind, p = max(found, key=lambda kp: kp[1]['c'])
    sign = -1 if kind == 'hs' else 1
    base = p['neck_touch'] if p['touch'] is not None else p['neck_now']
    dates = list(bars.index)
    pt = lambda i: pd.Timestamp(dates[i])
    return {'symbol': sym, 'name': name, 'tf': tf, 'kind': kind, 'ltp': float(bars['Close'].iloc[-1]),
            'triggered': p['touch'] is not None, 'above': float(bars['Close'].iloc[-1]) > p['neck_now'], 'ls': p['ls'], 'head': p['head'], 'rs': p['rs'], 'neck': p['neck_now'],
            'target': base + sign * p['height'], 'stop': p['rs'],
            'pts': {'a': pt(p['a']), 't1': pt(p['t1']), 'b': pt(p['b']), 't2': pt(p['t2']), 'c': pt(p['c']),
                    'touch': pt(p['touch']) if p['touch'] is not None else None},
            'n1': p['n1'], 'n2': p['n2']}
def collect_hs(frames: dict, names: dict, tf: str) -> list[dict]:
    rows = []
    for sym, df in frames.items():
        try:
            hit = hs_scan_frame(sym, names.get(sym, sym), df, tf)
        except Exception:
            hit = None
        if hit:
            rows.append(hit)
    rows.sort(key=lambda r: str(r['symbol']).casefold())
    return rows
def hs_scanner_html(rows: list[dict], tf_name: str, scanned: int, selected: str | None = None) -> str:
    import html as _html
    rows = sorted(rows, key=lambda r: str(r['symbol']).casefold())
    trig = sum(1 for r in rows if r['triggered'])
    def num(label, value, cls='', formula=''):
        tip = f' data-formula="{_html.escape(formula, quote=True)}"' if formula else ''
        return f'<div><span>{label}</span><b class="num {cls} mag"{tip}>{value}</b></div>'
    def card(r):
        inv = r['kind'] == 'ihs'
        kind = 'Inverse H&amp;S' if inv else 'H&amp;S'
        badge = f'<span class="badge hs">{kind} · touched</span>' if r['triggered'] else f'<span class="badge hsw">{kind} · forming</span>'
        sel = ' sel' if r['symbol'] == selected else ''
        brk = ' brk' if r.get('above') else ''
        return (f'<div class="scard hs{sel}{brk}" data-sym="{_html.escape(r["symbol"], quote=True)}">'
                f'<div class="stop"><b>{_html.escape(r["symbol"])}</b>{badge}</div>'
                f'<div class="sname">{_html.escape(r["name"])}</div><div class="snums">'
                + num('Price', fmt(r['ltp']), '', 'Latest close, live when the morning scan has live prices')
                + num('Neckline', fmt(r['neck']), 'hsn', 'Line through the two lows either side of the head, at the latest bar')
                + num('Head', fmt(r['head']), '', 'Lowest low of the pattern' if inv else 'Highest high of the pattern')
                + num('Target', fmt(r['target']), 'ab' if inv else 'fail', 'Neckline at the touch ' + ('+' if inv else '−') + ' pattern height (head to neckline)')
                + num('Stop loss', fmt(r['stop']), '', 'Right shoulder ' + ('low' if inv else 'high'))
                + '</div></div>')
    head = (f'<div class="stats"><div class="stat hsb"><em>Patterns</em><b>{len(rows)}</b></div>'
            f'<div class="stat hsb"><em>Neckline touched</em><b>{trig}</b></div>'
            f'<div class="stat"><em>Forming</em><b>{len(rows) - trig}</b></div>'
            f'<div class="stat"><em>Scanned</em><b>{scanned}</b></div>'
            f'<div class="stat"><em>Timeframe</em><b style="font-size:15px">{tf_name}</b></div></div>')
    if not rows:
        return head + '<div class="empty">No NIFTY 500 stock shows an inverse head &amp; shoulders pattern on this timeframe.</div>'
    return head + f'<div class="sec hssec">Inverse head &amp; shoulders · A–Z · {len(rows)}</div><div class="sgrid">' + ''.join(card(r) for r in rows) + '</div>'
def hs_chart(df: pd.DataFrame, r: dict, dark: bool):
    """TradingView-style candle chart with the head & shoulders drawn on it. Returns (options, legend specs)."""
    tf = r['tf']
    bars = tf_bars(df, tf)
    pts = r['pts']
    ia, ic = bars.index.get_loc(pts['a']), bars.index.get_loc(pts['c'])
    lo_i = max(0, ia - max(12, (ic - ia) // 2))
    bars = bars.iloc[max(0, lo_i - 120):]
    pos = {t: i for i, t in enumerate(bars.index)}
    view0 = pos[pts['a']] - max(12, (ic - ia) // 2)
    freq = {'daily': 'B', 'weekly': 'W-MON', 'monthly': 'MS', 'quarterly': 'QS', 'halfyearly': '6MS', 'yearly': 'YS'}.get(tf, 'B')
    n_future = 14 if tf == 'daily' else 8
    future = list(pd.date_range(bars.index[-1], periods=n_future + 1, freq=freq))[1:]
    fmt_d = '%d %b %y' if tf in ('daily', 'weekly') else "%b %Y"
    cats = [pd.Timestamp(t).strftime(fmt_d) for t in list(bars.index) + future]
    seen = {}
    for i, c in enumerate(cats):  # category names must be unique
        if c in seen:
            cats[i] = c + ' ' * (seen[c] + 1)
        seen[c] = seen.get(c, 0) + 1
    o, h, l, c = ([round(float(x), 2) for x in bars[k]] for k in ('Open', 'High', 'Low', 'Close'))
    candles = [[o[i], c[i], min(l[i], o[i], c[i]), max(h[i], o[i], c[i])] for i in range(len(o))] + ['-'] * n_future
    n_real = len(o)
    up_col, dn_col = '#089981', '#f23645'
    hs_col = '#f670c7' if dark else '#c11574'
    hs_fill = 'rgba(246,112,199,0.16)' if dark else 'rgba(193,21,116,0.12)'
    ink = '#d1d4dc' if dark else '#131722'
    axis_txt = '#8b96b3' if dark else '#6a6d78'
    grid_line = 'rgba(42,46,57,0.9)' if dark else '#f0f3fa'
    panel = '#111a2e' if dark else '#ffffff'
    inv = r['kind'] == 'ihs'
    ia, it1, ib, it2, ic = (pos[pts[k]] for k in ('a', 't1', 'b', 't2', 'c'))
    slope = (r['n2'] - r['n1']) / max(1, it2 - it1)
    neck = lambda i: r['n1'] + slope * (i - it1)
    # entry = neckline at the touch, or at the last bar while forming
    i_entry = pos[pts['touch']] if pts.get('touch') is not None else n_real - 1
    entry = neck(i_entry)
    last_i = n_real - 1 + n_future
    pct = lambda v: (v - entry) / entry * 100
    # filled pattern polygon (TradingView H&S tool look), drawn once from the first visible item
    poly = [[ia, round(neck(ia), 2)], [ia, round(r['ls'], 2)], [it1, round(r['n1'], 2)], [ib, round(r['head'], 2)],
            [it2, round(r['n2'], 2)], [ic, round(r['rs'], 2)], [ic, round(neck(ic), 2)]]
    render = ('function (params, api) { if (params.dataIndexInside !== 0) return; var pts = ' + json.dumps(poly) + ';'
              ' return {type: "polygon", shape: {points: pts.map(function (p) { return api.coord(p); })},'
              ' style: {fill: "' + hs_fill + '", stroke: null}, silent: true}; }')
    box = lambda txt, p: {'show': True, 'formatter': txt, 'position': p, 'distance': 8, 'color': '#fff', 'backgroundColor': hs_col,
                          'padding': [3, 7], 'borderRadius': 3, 'fontSize': 11, 'fontWeight': 600}
    top, bot = ('bottom', 'top') if inv else ('top', 'bottom')
    path = [{'value': [ia, round(r['ls'], 2)], 'label': box('Left Shoulder', top)},
            {'value': [it1, round(r['n1'], 2)]},
            {'value': [ib, round(r['head'], 2)], 'label': box('Head', top)},
            {'value': [it2, round(r['n2'], 2)]},
            {'value': [ic, round(r['rs'], 2)], 'label': box('Right Shoulder', top)}]
    last_c = c[-1]
    last_col = up_col if c[-1] >= o[-1] else dn_col
    zone_from, zone_to = cats[i_entry], cats[last_i]
    tgt_fill = 'rgba(8,153,129,0.16)'
    stop_fill = 'rgba(242,54,69,0.14)'
    zlab = lambda txt, col: {'show': True, 'position': 'insideRight', 'formatter': txt, 'color': '#fff', 'backgroundColor': col,
                             'padding': [2, 6], 'borderRadius': 3, 'fontSize': 11, 'fontWeight': 600}
    ohlc_js = ('function (ps) { var p = null; for (var i = 0; i < ps.length; i++) { if (ps[i].seriesType === "candlestick") { p = ps[i]; } }'
               ' if (!p || !Array.isArray(p.data)) return ""; var v = p.data; function n(x) { return Number(x).toLocaleString("en-IN", {minimumFractionDigits: 2, maximumFractionDigits: 2}); }'
               ' var col = v[1] >= v[0] ? "' + up_col + '" : "' + dn_col + '"; var ch = (v[1] - v[0]) / v[0] * 100;'
               ' function k(t, x) { return "<span style=\\"color:' + axis_txt + '\\">" + t + "</span> <b style=\\"color:" + col + "\\">" + n(x) + "</b>"; }'
               ' return "<span style=\\"color:' + ink + ';font-weight:600\\">' + r['symbol'] + ' · ' + dict(TFS).get(tf, tf) + '</span> &nbsp;" + p.axisValue.trim() + " &nbsp;" + k("O", v[0]) + " " + k("H", v[3]) + " " + k("L", v[2]) + " " + k("C", v[1]) +'
               ' " <b style=\\"color:" + col + "\\">" + (ch >= 0 ? "+" : "") + ch.toFixed(2) + "%</b>"; }')
    ax_fmt = 'function (v) { return Number(v).toLocaleString("en-IN", {maximumFractionDigits: 2}); }'
    lv = [o[-1], h[-1], l[-1], c[-1]]
    ch0 = (c[-1] - o[-1]) / o[-1] * 100 if o[-1] else 0
    static_ohlc = (f"{r['symbol']} · {dict(TFS).get(tf, tf)}   O {lv[0]:,.2f}  H {lv[1]:,.2f}  L {lv[2]:,.2f}  C {lv[3]:,.2f}  {ch0:+.2f}%")
    opt = {
        'backgroundColor': 'transparent', 'animation': False,
        'grid': {'left': 6, 'right': 72, 'top': 34, 'bottom': 30},
        'graphic': [
            {'type': 'text', 'left': 'center', 'top': 'middle', 'silent': True, 'z': 0,
             'style': {'text': f"{r['symbol']}\n{dict(TFS).get(tf, tf)}", 'fill': 'rgba(120,123,134,0.10)', 'font': '700 54px Inter, sans-serif', 'textAlign': 'center'}},
            {'type': 'text', 'left': 10, 'top': 8, 'silent': True, 'z': 1,
             'style': {'text': static_ohlc, 'fill': ink, 'font': '600 12px Inter, sans-serif'}},
        ],
        'tooltip': {
            'trigger': 'axis', 'position': [6, 2], 'backgroundColor': panel, 'borderWidth': 0, 'padding': [6, 6],
            'extraCssText': 'box-shadow:none;border-radius:0;', 'textStyle': {'fontSize': 12, 'color': ink}, 'transitionDuration': 0,
            'axisPointer': {'type': 'cross', 'lineStyle': {'color': '#9598a1', 'type': 'dashed', 'width': 1},
                            'crossStyle': {'color': '#9598a1', 'type': 'dashed', 'width': 1},
                            'label': {'backgroundColor': '#363a45', 'color': '#fff', 'fontSize': 11, 'padding': [3, 6]}},
            ':formatter': ohlc_js,
        },
        'xAxis': {'type': 'category', 'data': cats, 'boundaryGap': True, 'axisLine': {'lineStyle': {'color': grid_line}},
                  'axisTick': {'show': False}, 'axisLabel': {'color': axis_txt, 'fontSize': 11, 'hideOverlap': True},
                  'splitLine': {'show': True, 'lineStyle': {'color': grid_line}}},
        'yAxis': {'scale': True, 'boundaryGap': ['8%', '8%'], 'position': 'right', 'axisLine': {'show': False}, 'axisTick': {'show': False},
                  'axisLabel': {'color': axis_txt, 'fontSize': 11, ':formatter': ax_fmt}, 'splitLine': {'lineStyle': {'color': grid_line}}},
        'dataZoom': [{'type': 'inside', 'start': round(100 * max(0, view0) / len(cats), 2), 'end': 100, 'minValueSpan': 15,
                      'zoomOnMouseWheel': True, 'moveOnMouseMove': True, 'moveOnMouseWheel': False}],
        'series': [
            {'type': 'custom', 'name': 'Pattern area', 'renderItem': None, ':renderItem': render, 'data': [[i, round(neck(i), 2)] for i in range(ia, ic + 1)],
             'z': 1, 'silent': True, 'tooltip': {'show': False}},
            {'type': 'candlestick', 'name': 'Price', 'data': candles, 'z': 3, 'barMaxWidth': 14,
             'itemStyle': {'color': up_col, 'color0': dn_col, 'borderColor': up_col, 'borderColor0': dn_col},
             'markLine': {'symbol': ['none', 'none'], 'silent': True, 'animation': False, 'data': [
                 {'yAxis': last_c, 'lineStyle': {'color': last_col, 'type': 'dotted', 'width': 1},
                  'label': {'show': True, 'position': 'end', 'formatter': f'{last_c:,.2f}', 'color': '#fff', 'backgroundColor': last_col, 'padding': [3, 6], 'borderRadius': 2, 'fontSize': 11}}]},
             'markArea': {'silent': True, 'data': [
                 [{'xAxis': zone_from, 'yAxis': round(entry, 2), 'itemStyle': {'color': tgt_fill}, 'label': zlab(f"Target {r['target']:,.2f} ({pct(r['target']):+.2f}%)", up_col)},
                  {'xAxis': zone_to, 'yAxis': round(r['target'], 2)}],
                 [{'xAxis': zone_from, 'yAxis': round(entry, 2), 'itemStyle': {'color': stop_fill}, 'label': zlab(f"Stop {r['stop']:,.2f} ({pct(r['stop']):+.2f}%)", dn_col)},
                  {'xAxis': zone_to, 'yAxis': round(r['stop'], 2)}]]}},
            {'type': 'line', 'name': 'Pattern', 'data': path, 'z': 5, 'symbol': 'circle', 'symbolSize': 6, 'tooltip': {'show': False},
             'lineStyle': {'color': hs_col, 'width': 2}, 'itemStyle': {'color': hs_col, 'borderColor': panel, 'borderWidth': 1.5}},
            {'type': 'line', 'name': 'Neckline', 'data': [[ia, round(neck(ia), 2)], [last_i, round(neck(last_i), 2)]], 'z': 4,
             'symbol': 'none', 'tooltip': {'show': False}, 'lineStyle': {'color': hs_col, 'width': 1.5},
             'endLabel': {'show': True, 'formatter': 'Neckline', 'color': hs_col, 'fontSize': 11, 'fontWeight': 600}},
            {'type': 'scatter', 'name': 'extent', 'data': [[last_i, round(r['target'], 2)], [last_i, round(r['stop'], 2)]],
             'symbolSize': 0, 'silent': True, 'tooltip': {'show': False}},
        ],
    }
    if pts.get('touch') is not None:
        opt['series'].append({'type': 'scatter', 'name': 'Touch', 'z': 6, 'symbol': 'circle', 'symbolSize': 10, 'tooltip': {'show': False},
                              'itemStyle': {'color': panel, 'borderColor': hs_col, 'borderWidth': 2.5},
                              'data': [{'value': [i_entry, round(entry, 2)], 'label': box('Neckline touch', bot)}]})
    del opt['series'][0]['renderItem']
    legend = [('Neckline', r['neck'], hs_col, 'solid'), ('Target', r['target'], up_col, 'solid'), ('Stop loss', r['stop'], dn_col, 'solid')]
    return opt, legend
def scan_summary_html(rows: list[dict], tf_name: str, when: str) -> str:
    """Printable Scanner Pro summary: purple then white stocks, each A–Z, with FR / TP / CR / SL."""
    import html as _html
    purple = sorted((r for r in rows if r.get('purple') and not r.get('reached') and not r.get('failed')), key=lambda r: str(r['symbol']).casefold())
    white = sorted((r for r in rows if not r.get('purple') and not r.get('reached') and not r.get('failed')), key=lambda r: str(r['symbol']).casefold())
    def table(title, cls, items):
        head = f'<h2 class="{cls}">{title} <span>{len(items)}</span></h2>'
        if not items:
            return head + '<p class="none">No stocks.</p>'
        body = ''.join(
            f'<tr><td class="n">{i}</td><td class="sym"><b>{_html.escape(str(r["symbol"]))}</b><small>{_html.escape(str(r.get("name") or ""))}</small></td>'
            f'<td>{fmt(r.get("fr"))}</td><td>{fmt(r.get("tp"))}</td><td>{fmt(r.get("cr"))}</td><td>{fmt(r.get("sl"))}</td></tr>'
            for i, r in enumerate(items, 1))
        return (head + '<table><thead><tr><th class="n">#</th><th class="sym">Name</th><th>FR</th><th>TP</th><th>CR</th><th>SL</th></tr></thead>'
                f'<tbody>{body}</tbody></table>')
    css = ('*{box-sizing:border-box}body{font-family:Inter,-apple-system,Segoe UI,Roboto,sans-serif;color:#000;background:#fff;margin:0;padding:28px 32px;-webkit-print-color-adjust:economy;print-color-adjust:economy}'
           'header{display:flex;justify-content:space-between;align-items:flex-end;border-bottom:1.5px solid #000;padding-bottom:10px;margin-bottom:18px}'
           'h1{font-size:20px;margin:0}header p{margin:0;font-size:12px;color:#000;text-align:right}'
           'h2{font-size:13px;letter-spacing:.08em;text-transform:uppercase;margin:22px 0 8px;color:#000}h2 span{font-weight:400;margin-left:6px}'
           'table{width:100%;border-collapse:collapse;font-size:12.5px;table-layout:fixed}th.sym{width:44%}'
           'th{text-align:right;font-size:10.5px;letter-spacing:.06em;text-transform:uppercase;color:#000;border-bottom:1px solid #000;padding:6px 8px}'
           'td{text-align:right;padding:6px 8px;border-bottom:0.5px solid #bbb;color:#000;font-variant-numeric:tabular-nums;font-family:"JetBrains Mono",ui-monospace,Menlo,monospace}'
           'th.sym,td.sym{text-align:left;font-family:inherit}td.sym b{display:block;font-size:13px}td.sym small{color:#444;font-size:11px}'
           'th.n,td.n{width:34px;text-align:left}'
           'p.none{font-size:12px}footer{margin-top:20px;font-size:10.5px;color:#444}'
           '@media print{body{padding:0}tr{break-inside:avoid}h2{break-after:avoid}@page{margin:14mm}}')
    return (f'<!doctype html><html><head><meta charset="utf-8"><title>Scanner Pro summary · {tf_name}</title><style>{css}</style></head><body>'
            f'<header><h1>Scanner Pro summary · {tf_name}</h1><p>{when}<br>{len(purple)} purple · {len(white)} white</p></header>'
            + table('Purple · CR triggered', 'purple', purple) + table('White · above FR', 'white', white) +
            '<footer>FR = full range · TP = trigger price (the higher CB) · CR = compulsory range · SL = stop loss (Support in the FR column). Generated by Scan Trigger.</footer>'
            '</body></html>')
# One morning Scan now lives with the process, so a quiet stretch or a reconnect
# can rebuild the page without downloading the NIFTY 500 again.
DESK_SCAN = {'frames': {}, 'names': {}, 'scan_order': 'az', 'tf': 'daily', 'sb_tf': 'daily', 'bdp_tf': 'daily', 'view': None, 'expected': 0, 'shelf': {'scan': {}, 'bdp': {}, 'sb': {}}, 'partial': {'scan': {}, 'bdp': {}, 'sb': {}}}
_SCAN_TASKS = set()
def _release_scan_task(task):
    _SCAN_TASKS.discard(task)
    try:
        task.exception()
    except Exception:
        return
# ───────────────────────── Access control ─────────────────────────
# First login of a new name needs a one-time code that only the admin (Vishal Gala) sees, in his admin panel.
# After that the person logs in with name + password, lifelong, until the admin removes or blocks them.
# The web app keeps the user list (AUTH_DIR, a Railway volume). The desktop app asks the web app.
import os as _os
import hashlib as _hashlib
import hmac as _hmac
import secrets as _secrets
import threading as _threading
from fastapi import Request as _Request  # module level so FastAPI can resolve the type hint
AUTH_SERVER = _os.environ.get('AUTH_SERVER', 'https://scannerpro.up.railway.app').rstrip('/')
ADMIN_NAME = 'Vishal Gala'
OTP_VALID_HOURS = 24
# Name + password login with admin approval. Off until the server has ADMIN_PASSWORD and ADMIN_TOTP_SECRET
# (and persistent AUTH_DIR storage); until then the original passcode gate is used. Desktop: set AUTH_ENABLED=1.
AUTH_ENABLED = _os.environ.get('AUTH_ENABLED', '') == '1' or bool(_os.environ.get('ADMIN_PASSWORD') and _os.environ.get('ADMIN_TOTP_SECRET'))
_AUTH_LOCK = _threading.RLock()
_AUTH_FAILS = {}  # (kind, key) -> [timestamps] for rate limiting
def is_web_mode() -> bool:
    return bool(_os.environ.get('PORT') or _os.environ.get('WEB') or '--web' in sys.argv)
def _auth_dir() -> Path:
    d = Path(_os.environ.get('AUTH_DIR') or (HERE / 'auth'))
    d.mkdir(parents=True, exist_ok=True)
    return d
def _auth_file() -> Path:
    return _auth_dir() / 'users.json'
def _now() -> str:
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=5, minutes=30))).strftime('%Y-%m-%d %H:%M:%S')
def _auth_load() -> dict:
    try:
        data = json.loads(_auth_file().read_text())
    except Exception:
        data = {}
    data.setdefault('users', {})
    data.setdefault('sessions', {})
    data.setdefault('log', [])
    data.setdefault('admin_sessions', {})
    return data
def _auth_save(data: dict):
    data['log'] = data['log'][-500:]
    tmp = _auth_file().with_suffix('.tmp')
    tmp.write_text(json.dumps(data, indent=1))
    tmp.replace(_auth_file())
def _name_key(name: str) -> str:
    return ' '.join((name or '').split()).casefold()
def _clean_name(name: str) -> str:
    return ' '.join((name or '').split())[:60]
def _hash_pw(pw: str, salt: str | None = None) -> str:
    salt = salt or _secrets.token_hex(16)
    h = _hashlib.pbkdf2_hmac('sha256', pw.encode(), salt.encode(), 200_000).hex()
    return f'{salt}${h}'
def _check_pw(pw: str, stored: str) -> bool:
    try:
        salt, _h = stored.split('$', 1)
    except ValueError:
        return False
    return _hmac.compare_digest(_hash_pw(pw, salt), stored)
def _tok_hash(token: str) -> str:
    return _hashlib.sha256((token or '').encode()).hexdigest()
def _limited(kind: str, key: str, limit: int, window: int = 900) -> bool:
    """True when `key` already failed `limit` times in the last `window` seconds."""
    now = time.time()
    hits = [t for t in _AUTH_FAILS.get((kind, key), []) if now - t < window]
    _AUTH_FAILS[(kind, key)] = hits
    return len(hits) >= limit
def _fail(kind: str, key: str):
    _AUTH_FAILS.setdefault((kind, key), []).append(time.time())
def _log(data: dict, event: str, name: str, device: str = '', ip: str = ''):
    data['log'].append({'at': _now(), 'event': event, 'name': name, 'device': device[:120], 'ip': ip[:60]})
def _new_session(data: dict, key: str, device: str) -> str:
    token = _secrets.token_urlsafe(32)
    data['sessions'][_tok_hash(token)] = {'user': key, 'created': _now(), 'last_seen': _now(), 'device': device[:120]}
    return token
def _issue_otp(data: dict, u: dict, device: str, ip: str):
    otp = f'{_secrets.randbelow(1_000_000):06d}'
    u['otp'] = otp
    u['otp_expires'] = time.time() + OTP_VALID_HOURS * 3600
    u['otp_tries'] = 0
    _log(data, 'code waiting in admin panel', u['name'], device, ip)
def local_login(name: str, password: str, device: str = '', ip: str = '') -> dict:
    """{'status': 'ok', 'token', 'name'} | {'status': 'otp', 'message'} | {'status': 'denied', 'message'}"""
    name, key = _clean_name(name), _name_key(name)
    if len(name) < 2 or len(password or '') < 4:
        return {'status': 'denied', 'message': 'Enter your full name and a password of at least 4 characters.'}
    if key == _name_key(ADMIN_NAME):
        return {'status': 'denied', 'message': 'This name is reserved. The admin signs in on the admin page.'}
    if _limited('pw', key, 8) or _limited('ip', ip or '-', 30):
        return {'status': 'denied', 'message': 'Too many attempts. Try again in 15 minutes.'}
    with _AUTH_LOCK:
        data = _auth_load()
        u = data['users'].get(key)
        if u is None:
            u = {'name': name, 'pw': _hash_pw(password), 'status': 'pending', 'created': _now(), 'device': device[:120], 'ip': ip[:60], 'logins': 0, 'last_login': ''}
            data['users'][key] = u
            _log(data, 'new request', name, device, ip)
            _issue_otp(data, u, device, ip)
            _auth_save(data)
            return {'status': 'otp', 'message': f'First login. Ask {ADMIN_NAME} for your one-time code.'}
        if not _check_pw(password, u['pw']):
            _fail('pw', key); _fail('ip', ip or '-')
            _log(data, 'wrong password', u['name'], device, ip)
            _auth_save(data)
            return {'status': 'denied', 'message': 'Wrong name or password.'}
        if u['status'] == 'blocked':
            _log(data, 'blocked user tried', u['name'], device, ip)
            _auth_save(data)
            return {'status': 'denied', 'message': f'Access removed. Contact {ADMIN_NAME}.'}
        if u['status'] == 'pending':
            if not u.get('otp') or time.time() > u.get('otp_expires', 0):
                _issue_otp(data, u, device, ip)
                _auth_save(data)
                return {'status': 'otp', 'message': f'Your earlier code expired. Ask {ADMIN_NAME} for the new one-time code.'}
            return {'status': 'otp', 'message': f'Waiting for approval. Enter the one-time code from {ADMIN_NAME}.'}
        token = _new_session(data, key, device)
        u['logins'] = u.get('logins', 0) + 1
        u['last_login'] = _now()
        u['last_device'] = device[:120]
        _log(data, 'login', u['name'], device, ip)
        _auth_save(data)
        return {'status': 'ok', 'token': token, 'name': u['name']}
def local_verify_otp(name: str, password: str, otp: str, device: str = '', ip: str = '') -> dict:
    key = _name_key(name)
    if _limited('otp', key, 6) or _limited('ip', ip or '-', 30):
        return {'status': 'denied', 'message': 'Too many attempts. Try again in 15 minutes.'}
    with _AUTH_LOCK:
        data = _auth_load()
        u = data['users'].get(key)
        if u is None or not _check_pw(password or '', u['pw']):
            _fail('otp', key)
            return {'status': 'denied', 'message': 'Wrong name or password.'}
        if u['status'] == 'blocked':
            return {'status': 'denied', 'message': f'Access removed. Contact {ADMIN_NAME}.'}
        if u['status'] == 'pending':
            if time.time() > u.get('otp_expires', 0):
                _issue_otp(data, u, device, ip)
                _auth_save(data)
                return {'status': 'otp', 'message': f'That code expired. Ask {ADMIN_NAME} for the new one.'}
            if not _hmac.compare_digest((otp or '').strip(), u.get('otp', '')):
                _fail('otp', key)
                u['otp_tries'] = u.get('otp_tries', 0) + 1
                _log(data, 'wrong code', u['name'], device, ip)
                _auth_save(data)
                return {'status': 'otp', 'message': 'Wrong code. Check with ' + ADMIN_NAME + '.'}
            u['status'] = 'approved'
            u['approved'] = _now()
            u['approved_by'] = 'code'
            u.pop('otp', None); u.pop('otp_expires', None)
            _log(data, 'approved with code', u['name'], device, ip)
        token = _new_session(data, key, device)
        u['logins'] = u.get('logins', 0) + 1
        u['last_login'] = _now()
        u['last_device'] = device[:120]
        _log(data, 'login', u['name'], device, ip)
        _auth_save(data)
        return {'status': 'ok', 'token': token, 'name': u['name']}
def local_check(token: str) -> dict:
    if not token:
        return {'ok': False}
    with _AUTH_LOCK:
        data = _auth_load()
        s = data['sessions'].get(_tok_hash(token))
        u = data['users'].get(s['user']) if s else None
        if not s or not u or u.get('status') != 'approved':
            return {'ok': False}
        if s.get('last_seen', '')[:10] != _now()[:10]:
            s['last_seen'] = _now()
            _auth_save(data)
        return {'ok': True, 'name': u['name']}
def local_logout(token: str):
    with _AUTH_LOCK:
        data = _auth_load()
        if data['sessions'].pop(_tok_hash(token or ''), None) is not None:
            _auth_save(data)
# ── desktop app: same calls, answered by the web app ──
def _remote(path: str, payload: dict) -> dict:
    try:
        r = requests.post(AUTH_SERVER + path, json=payload, timeout=20)
        return r.json()
    except Exception:
        return {'status': 'denied', 'ok': False, 'offline': True, 'message': 'Cannot reach the login server. Check your internet connection and try again.'}
def auth_login(name, password, device='', ip=''):
    return local_login(name, password, device, ip) if is_web_mode() else _remote('/api/auth/login', {'name': name, 'password': password, 'device': device})
def auth_verify_otp(name, password, otp, device='', ip=''):
    return local_verify_otp(name, password, otp, device, ip) if is_web_mode() else _remote('/api/auth/otp', {'name': name, 'password': password, 'otp': otp, 'device': device})
_CHECK_CACHE = {}
def auth_check(token) -> dict:
    if is_web_mode():
        return local_check(token)
    hit = _CHECK_CACHE.get(token)
    if hit and time.time() - hit[0] < 600:
        return hit[1]
    res = _remote('/api/auth/check', {'token': token})
    if res.get('ok'):
        _CHECK_CACHE[token] = (time.time(), res)
    return res
def auth_logout(token):
    _CHECK_CACHE.pop(token, None)
    if is_web_mode():
        local_logout(token)
    else:
        _remote('/api/auth/logout', {'token': token})
# ── admin (Vishal Gala) ──
def admin_configured() -> bool:
    return bool(_os.environ.get('ADMIN_PASSWORD') and _os.environ.get('ADMIN_TOTP_SECRET'))
def admin_login(name: str, password: str, code: str, ip: str = '') -> dict:
    if not admin_configured():
        return {'ok': False, 'message': 'Admin access is not set up on this server.'}
    if _limited('admin', ip or '-', 5) or _limited('admin', 'all', 20):
        return {'ok': False, 'message': 'Too many attempts. Try again in 15 minutes.'}
    import pyotp
    good = (_name_key(name) == _name_key(ADMIN_NAME)
            and _hmac.compare_digest(password or '', _os.environ['ADMIN_PASSWORD'])
            and pyotp.TOTP(_os.environ['ADMIN_TOTP_SECRET']).verify((code or '').strip(), valid_window=1))
    with _AUTH_LOCK:
        data = _auth_load()
        if not good:
            _fail('admin', ip or '-'); _fail('admin', 'all')
            _log(data, 'admin login failed', _clean_name(name), '', ip)
            _auth_save(data)
            return {'ok': False, 'message': 'Wrong details.'}
        token = _secrets.token_urlsafe(32)
        data['admin_sessions'][_tok_hash(token)] = {'created': time.time()}
        _log(data, 'admin login', ADMIN_NAME, '', ip)
        _auth_save(data)
        return {'ok': True, 'token': token}
def admin_ok(token: str) -> bool:
    if not token:
        return False
    with _AUTH_LOCK:
        s = _auth_load()['admin_sessions'].get(_tok_hash(token))
    return bool(s and time.time() - s['created'] < 12 * 3600)
def admin_logout(token: str):
    with _AUTH_LOCK:
        data = _auth_load()
        data['admin_sessions'].pop(_tok_hash(token or ''), None)
        _auth_save(data)
def admin_snapshot() -> dict:
    with _AUTH_LOCK:
        data = _auth_load()
    users = sorted(data['users'].items(), key=lambda kv: kv[1]['name'].casefold())
    return {'users': users, 'log': list(reversed(data['log']))[:200],
            'sessions': sum(1 for s in data['sessions'].values() if s['user'] in data['users'])}
def admin_action(key: str, action: str) -> str:
    with _AUTH_LOCK:
        data = _auth_load()
        u = data['users'].get(key)
        if u is None:
            return 'User not found.'
        if action == 'approve':
            u['status'] = 'approved'; u['approved'] = _now(); u['approved_by'] = 'admin'
            u.pop('otp', None); u.pop('otp_expires', None)
        elif action == 'block':
            u['status'] = 'blocked'
        elif action == 'unblock':
            u['status'] = 'approved'
        elif action == 'remove':
            data['users'].pop(key)
        else:
            return 'Unknown action.'
        if action in ('block', 'remove'):
            data['sessions'] = {h: s for h, s in data['sessions'].items() if s['user'] != key}
        _log(data, f'admin: {action}', u['name'])
        _auth_save(data)
    return f"{u['name']}: {action} done."
def storage_secret() -> str:
    s = _os.environ.get('STORAGE_SECRET', '').strip()
    if s:
        return s
    f = _auth_dir() / '.storage_secret'
    try:
        s = f.read_text().strip()
    except Exception:
        s = ''
    if not s:
        s = _secrets.token_urlsafe(32)
        f.write_text(s)
    return s
AUTH_CSS = ('.gate.auth .q-field{width:min(300px,80vw);margin-top:4px}'
            '.gate.auth input{letter-spacing:.14em;font-size:15px}'
            '.gate.auth input::placeholder{color:#7a7a7a;letter-spacing:.32em;font-size:11px;opacity:1}'
            '.gate.auth .q-field__append{display:flex}.gate.auth .q-field__append .q-icon{color:#8a8a8a}'
            '.gate .authbtn{position:relative;z-index:1;margin-top:14px;color:#f3f3f3!important;letter-spacing:.4em;font-size:12px;border:1px solid #5c5c5c;border-radius:2px;padding:4px 22px}'
            '.gate .authbtn:hover{border-color:#d0d0d0}'
            '.gate .authback{position:relative;z-index:1;color:#8a8a8a;font-size:11px;letter-spacing:.2em;margin-top:4px}'
            '.gate .authmsg{position:relative;z-index:1;max-width:min(420px,86vw);text-align:center;line-height:1.5;margin-top:10px}'
            '.gate .authmsg.info{color:#cfcfcf}'
            '.adm{max-width:1100px;margin:22px auto;padding:0 16px;font-family:Inter,sans-serif;color:var(--ink)}'
            '.adm h1{font-size:22px;margin:0}.adm h1 span{color:var(--mute);font-weight:500}'
            '.adm .admstats{display:flex;gap:10px;flex-wrap:wrap;margin:16px 0}'
            '.adm .sec{margin:18px 0 8px;font-size:12px;font-weight:700;letter-spacing:.08em;text-transform:uppercase;color:#667085}'
            '.adm .empty{color:var(--mute);font-size:13px;padding:6px 0}'
            '.adm .admrow{display:flex;align-items:center;justify-content:space-between;gap:12px;background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:10px 14px;margin-bottom:8px;flex-wrap:wrap}'
            '.adm .admrow.pend{border-color:#fec84b;background:#fffaeb}'
            '.adm .who{display:flex;flex-direction:column;gap:2px;min-width:0;flex:1}.adm .who b{font-size:15px}.adm .who small{color:var(--mute);font-size:11.5px}'
            '.adm .code{font-family:JetBrains Mono,monospace;font-size:24px;font-weight:700;letter-spacing:.18em;color:#b54708;margin-right:10px}'
            '.adm .chip{font-size:10px;font-weight:700;text-transform:uppercase;letter-spacing:.06em;border-radius:999px;padding:2px 8px;margin-left:6px}'
            '.adm .chip.ok{background:#dcfae6;color:#067647}.adm .chip.bad{background:#fee4e2;color:#b42318}'
            '.adm table.admlog{width:100%;border-collapse:collapse;font-size:12px;background:var(--panel);border:1px solid var(--line);border-radius:12px;overflow:hidden}'
            '.adm .admlog th{text-align:left;font-size:10.5px;text-transform:uppercase;letter-spacing:.06em;color:var(--mute);padding:8px 10px;border-bottom:1px solid var(--line)}'
            '.adm .admlog td{padding:6px 10px;border-bottom:1px solid var(--line)}'
            'body.body--dark .adm .admrow.pend{background:#2a2110;border-color:#f5c451}body.body--dark .adm .code{color:#f5c451}')
GATE_PLATE_HTML = '<div class="stage"><div class="plate"><div class="corners"><span></span><span></span><span></span><span></span></div><div class="eyebrow">CONTROLLED DESK</div><h1><span>Scan</span><span>Trigger</span></h1><div class="rule"></div></div></div>'
def main_ui():
    # ***<module>.main_ui: Failure: Different bytecode
    from nicegui import ui, run
    cfg = load_config()
    if cfg.get('auto_refresh') and cfg['auto_refresh'] not in REFRESH_OPTS:
            cfg['auto_refresh'] = 'Auto · 30 sec'
    dhan = Dhan(cfg)
    groups_cache = {}
    from nicegui import app as _app
    def _client_meta():
        try:
            req = ui.context.client.request
            ua = req.headers.get('user-agent', '')
            ip = req.headers.get('x-forwarded-for', '').split(',')[0].strip() or (req.client.host if req.client else '')
        except Exception:
            ua, ip = '', ''
        if not is_web_mode():
            import platform
            return f'{platform.system()} {platform.release()}', ip
        osn = next((o for k, o in (('Windows', 'Windows'), ('Android', 'Android'), ('iPhone', 'iPhone'), ('iPad', 'iPad'), ('Mac OS X', 'Mac'), ('Linux', 'Linux')) if k in ua), 'Unknown OS')
        br = next((b for k, b in (('Edg/', 'Edge'), ('OPR/', 'Opera'), ('Chrome/', 'Chrome'), ('Firefox/', 'Firefox'), ('Safari/', 'Safari')) if k in ua), 'Browser')
        return f'Web · {br} on {osn}', ip
    def _get_token():
        return (_app.storage.user.get('auth') if is_web_mode() else cfg.get('auth_token')) or ''
    def _set_token(token):
        if is_web_mode():
            if token:
                _app.storage.user['auth'] = token
            else:
                _app.storage.user.pop('auth', None)
        else:
            if token:
                cfg['auth_token'] = token
            else:
                cfg.pop('auth_token', None)
            save_config(cfg)
    def do_logout():
        tok = _get_token()
        if tok:
            auth_logout(tok)
        _set_token(None)
        ui.navigate.reload()
    def login_screen(note: str = ''):
        ui.add_head_html(f'<style>{CSS}\n{DARK_CSS}\n{AUTH_CSS}</style>')
        ui.query('body').style('background:#000')
        st = {'stage': 'pw', 'busy': False}
        async def go():
            if st['busy']:
                return
            name, pw = (name_in.value or '').strip(), pw_in.value or ''
            device, ip = _client_meta()
            st['busy'] = True
            btn.disable()
            msg.classes(remove='info')
            msg.set_text('CHECKING…')
            try:
                if st['stage'] == 'pw':
                    res = await run.io_bound(auth_login, name, pw, device, ip)
                else:
                    res = await run.io_bound(auth_verify_otp, name, pw, otp_in.value or '', device, ip)
            finally:
                st['busy'] = False
                btn.enable()
            if res.get('status') == 'ok' and res.get('token'):
                _set_token(res['token'])
                msg.classes(add='info')
                msg.set_text(f"WELCOME, {res.get('name', name).upper()}")
                ui.timer(0.4, ui.navigate.reload, once=True)
            elif res.get('status') == 'otp':
                st['stage'] = 'otp'
                name_in.set_visibility(False)
                pw_in.set_visibility(False)
                otp_in.set_visibility(True)
                back.set_visibility(True)
                prompt.set_content(f'<div class="gprompt">ONE-TIME CODE FROM {ADMIN_NAME.upper()}</div>')
                btn.set_text('VERIFY')
                msg.classes(add='info')
                msg.set_text(res.get('message', ''))
                otp_in.set_value('')
                otp_in.run_method('focus')
            else:
                msg.set_text(res.get('message') or 'ACCESS DENIED')
        def go_back():
            st['stage'] = 'pw'
            name_in.set_visibility(True)
            pw_in.set_visibility(True)
            otp_in.set_visibility(False)
            back.set_visibility(False)
            prompt.set_content('<div class="gprompt">SIGN IN</div>')
            btn.set_text('ENTER')
            msg.set_text('')
        with ui.element('div').classes('gate auth'):
            ui.html(GATE_PLATE_HTML)
            prompt = ui.html('<div class="gprompt">SIGN IN</div>')
            name_in = ui.input(placeholder='FULL NAME').props('dark outlined dense autocomplete=username spellcheck=false').on('keydown.enter', go)
            pw_in = ui.input(placeholder='PASSWORD', password=True, password_toggle_button=True).props('dark outlined dense autocomplete=current-password').on('keydown.enter', go)
            otp_in = ui.input(placeholder='6-DIGIT CODE').props('dark outlined dense autocomplete=one-time-code inputmode=numeric maxlength=6').on('keydown.enter', go)
            otp_in.set_visibility(False)
            btn = ui.button('ENTER', on_click=go).props('flat no-caps').classes('authbtn')
            back = ui.button('Back', on_click=go_back).props('flat dense no-caps').classes('authback')
            back.set_visibility(False)
            msg = ui.label(note).classes('gdeny authmsg')
            ui.html(f'<div class="gfoot">RESTRICTED DESK · FIRST LOGIN NEEDS A CODE FROM {ADMIN_NAME.upper()}</div>')
        ui.timer(0.4, lambda: name_in.run_method('focus'), once=True)
    @ui.page('/admin')
    def admin_page():
        ui.add_head_html(f'<style>{CSS}\n{DARK_CSS}\n{AUTH_CSS}</style>')
        if not is_web_mode():
            ui.html(f'<div class="adm"><h1>Admin panel</h1><p>The admin panel runs on the web app: <a href="{AUTH_SERVER}/admin">{AUTH_SERVER}/admin</a></p></div>')
            return
        if not admin_ok(_app.storage.user.get('admin', '')):
            ui.query('body').style('background:#000')
            async def go():
                _, ip = _client_meta()
                res = await run.io_bound(admin_login, a_name.value or '', a_pw.value or '', a_code.value or '', ip)
                if res.get('ok'):
                    _app.storage.user['admin'] = res['token']
                    ui.navigate.reload()
                else:
                    a_msg.set_text(res.get('message', 'Wrong details.'))
                    a_code.set_value('')
            with ui.element('div').classes('gate auth'):
                ui.html(GATE_PLATE_HTML)
                ui.html('<div class="gprompt">ADMIN SIGN IN</div>')
                a_name = ui.input(placeholder='ADMIN NAME').props('dark outlined dense autocomplete=username').on('keydown.enter', go)
                a_pw = ui.input(placeholder='PASSWORD', password=True, password_toggle_button=True).props('dark outlined dense autocomplete=current-password').on('keydown.enter', go)
                a_code = ui.input(placeholder='AUTHENTICATOR CODE').props('dark outlined dense autocomplete=one-time-code inputmode=numeric maxlength=6').on('keydown.enter', go)
                ui.button('ENTER', on_click=go).props('flat no-caps').classes('authbtn')
                a_msg = ui.label('' if admin_configured() else 'Admin access is not set up on this server yet.').classes('gdeny authmsg')
            return
        ui.query('body').style('background:var(--bg)')
        def admin_out():
            admin_logout(_app.storage.user.get('admin', ''))
            _app.storage.user.pop('admin', None)
            ui.navigate.reload()
        def act(key, action, label):
            def run_it():
                ui.notify(admin_action(key, action))
                panel.refresh()
            if action == 'remove':
                with ui.dialog() as d, ui.card():
                    ui.label(f'Remove {label}? They will need a new code from you to come back.')
                    with ui.row():
                        ui.button('Remove', on_click=lambda: (d.close(), run_it())).props('unelevated color=red no-caps')
                        ui.button('Cancel', on_click=d.close).props('flat no-caps')
                d.open()
            else:
                run_it()
        @ui.refreshable
        def panel():
            snap = admin_snapshot()
            users = snap['users']
            pending = [(k, u) for k, u in users if u['status'] == 'pending']
            others = [(k, u) for k, u in users if u['status'] != 'pending']
            ui.html(f'<div class="admstats"><div class="stat"><em>Waiting for code</em><b>{len(pending)}</b></div>'
                    f'<div class="stat"><em>Approved users</em><b>{sum(1 for _, u in users if u["status"] == "approved")}</b></div>'
                    f'<div class="stat"><em>Blocked</em><b>{sum(1 for _, u in users if u["status"] == "blocked")}</b></div>'
                    f'<div class="stat"><em>Total logins</em><b>{sum(u.get("logins", 0) for _, u in users)}</b></div></div>')
            ui.html('<div class="sec">Waiting for a one-time code</div>')
            if not pending:
                ui.html('<div class="empty">No new login requests.</div>')
            for k, u in pending:
                expired = time.time() > u.get('otp_expires', 0)
                with ui.element('div').classes('admrow pend'):
                    ui.html(f'<div class="who"><b>{u["name"]}</b><small>asked {u.get("created", "")} · {u.get("device", "")}</small></div>'
                            f'<div class="code">{"expired" if expired else u.get("otp", "—")}</div>')
                    with ui.row().classes('gap-1 no-wrap'):
                        ui.button('Approve', on_click=lambda k=k, n=u['name']: act(k, 'approve', n)).props('unelevated dense no-caps color=green-8')
                        ui.button('Deny', on_click=lambda k=k, n=u['name']: act(k, 'remove', n)).props('flat dense no-caps color=red')
            ui.html('<div class="sec">Users</div>')
            if not others:
                ui.html('<div class="empty">No approved users yet.</div>')
            for k, u in others:
                with ui.element('div').classes('admrow'):
                    chip = 'ok' if u['status'] == 'approved' else 'bad'
                    ui.html(f'<div class="who"><div><b>{u["name"]}</b> <span class="chip {chip}">{u["status"]}</span></div>'
                            f'<small>since {u.get("approved") or u.get("created", "")} · {u.get("logins", 0)} logins · last {u.get("last_login") or "never"} · {u.get("last_device") or u.get("device", "")}</small></div>')
                    with ui.row().classes('gap-1 no-wrap'):
                        if u['status'] == 'approved':
                            ui.button('Block', on_click=lambda k=k, n=u['name']: act(k, 'block', n)).props('outline dense no-caps color=orange-9')
                        else:
                            ui.button('Unblock', on_click=lambda k=k, n=u['name']: act(k, 'unblock', n)).props('outline dense no-caps color=green-8')
                        ui.button('Remove', on_click=lambda k=k, n=u['name']: act(k, 'remove', n)).props('flat dense no-caps color=red')
            ui.html('<div class="sec">Login activity</div>')
            rows = ''.join(f'<tr><td>{e["at"]}</td><td>{e["name"]}</td><td>{e["event"]}</td><td>{e.get("device", "")}</td><td>{e.get("ip", "")}</td></tr>' for e in snap['log'][:150])
            ui.html(f'<table class="admlog"><thead><tr><th>Time (IST)</th><th>Name</th><th>Event</th><th>Device</th><th>IP</th></tr></thead><tbody>{rows}</tbody></table>')
        with ui.element('div').classes('adm'):
            with ui.row().classes('items-center justify-between w-full'):
                ui.html(f'<h1>Access control <span>· {ADMIN_NAME}</span></h1>')
                with ui.row().classes('gap-2'):
                    ui.button('Refresh', icon='refresh', on_click=lambda: panel.refresh()).props('outline dense no-caps color=primary')
                    ui.button('Sign out', icon='logout', on_click=admin_out).props('flat dense no-caps color=grey-8')
            panel()
        seen = {'pending': {k for k, u in admin_snapshot()['users'] if u['status'] == 'pending'}}
        def tick():
            now_pending = {k: u for k, u in admin_snapshot()['users'] if u['status'] == 'pending'}
            for k in set(now_pending) - seen['pending']:
                ui.notify(f"New login request: {now_pending[k]['name']} · code {now_pending[k].get('otp', '')}", type='warning', position='top', timeout=0, close_button='OK')
            seen['pending'] = set(now_pending)
            panel.refresh()
        ui.timer(10, tick)
    if is_web_mode():
        def _req_ip(req):
            return req.headers.get('x-forwarded-for', '').split(',')[0].strip() or (req.client.host if req.client else '')
        async def _body(req):
            try:
                b = await req.json()
                return b if isinstance(b, dict) else {}
            except Exception:
                return {}
        @_app.post('/api/auth/login')
        async def _api_login(req: _Request):
            b = await _body(req)
            return await run.io_bound(local_login, str(b.get('name', '')), str(b.get('password', '')), 'Desktop app · ' + str(b.get('device', ''))[:80], _req_ip(req))
        @_app.post('/api/auth/otp')
        async def _api_otp(req: _Request):
            b = await _body(req)
            return await run.io_bound(local_verify_otp, str(b.get('name', '')), str(b.get('password', '')), str(b.get('otp', '')), 'Desktop app · ' + str(b.get('device', ''))[:80], _req_ip(req))
        @_app.post('/api/auth/check')
        async def _api_check(req: _Request):
            b = await _body(req)
            return local_check(str(b.get('token', '')))
        @_app.post('/api/auth/logout')
        async def _api_logout(req: _Request):
            b = await _body(req)
            local_logout(str(b.get('token', '')))
            return {'ok': True}
    @ui.page('/', reconnect_timeout=3600)
    def page():
        """one independent session (widgets, instrument, timers) per browser tab / window"""
        _tok = _get_token() if AUTH_ENABLED else ''
        _who = (auth_check(_tok) if _tok else {'ok': False}) if AUTH_ENABLED else {'ok': True, 'name': ''}
        if not _who.get('ok'):
            login_screen('CANNOT REACH THE LOGIN SERVER. CHECK YOUR INTERNET.' if _who.get('offline') else '')
            return
        src = DataSource(dhan)
        if is_web_mode():
            # web: every visitor keeps their own settings in their own browser
            prefs = dict(_app.storage.user.get('prefs') or {})
            def save_prefs():
                _app.storage.user['prefs'] = dict(prefs)
            view_store = prefs
        else:
            prefs = cfg
            def save_prefs():
                save_config(cfg)
            view_store = DESK_SCAN
        if prefs.get('auto_refresh') and prefs['auto_refresh'] not in REFRESH_OPTS:
            prefs['auto_refresh'] = 'Auto · 30 sec'
        def set_view_pref(key, value):
            view_store[key] = value
            if view_store is prefs:
                save_prefs()
        state = {'sheet_date': None, 'levels': {}, 'adr': None, 'groups': groups_cache, 'busy': False, 'chart_tf': 'daily', 'chart_zoom': None, 'chart_ins': None, 'theme': 'dark' if prefs.get('theme') == 'dark' else 'light'}
        widgets = {}
        dark_mode = ui.dark_mode(state['theme'] == 'dark')
        def is_dark():
            return state.get('theme') == 'dark'
        def tone_props(on, on_color):
            if on:
                return f'color={on_color} text-color=white'
            return 'color=grey-4 text-color=grey-8'
        def table_tone(on):
            return tone_props(on, 'primary')
        def load_master():
            if state['groups']:
                return
            else:
                try:
                    state['groups'].update(build_instruments(load_scrip_master(), all_expiries=False))
                    src.error = ''
                except Exception as e:
                    src.error = f'instrument list: {e}'
                    state['groups'].update({'INDEX': [Instrument('INDEX', 'NIFTY 50  ·  NSE', '13', 'IDX_I', 'INDEX', 'NIFTY 50', yahoo='^NSEI')], 'STOCKS': [], 'FUTURES': [], 'COMMODITY': []})
        def refresh_history():
            if not src.ins:
                return
            else:
                try:
                    src.load_history()
                    today = dt.date.today()
                    state['sheet_date'] = sheet_date_for(today)
                    state['levels'] = src.levels(state['sheet_date'])
                    state['adr'] = src.adr(state['sheet_date'])
                    src.error = ''
                except Exception as e:
                    src.error = f'history: {e}'
                render()
        def refresh_ltp():
            if not src.ins:
                return
            else:
                # new trading day while the app stays open → rebuild periods now, else today's low mixes with yesterday's sheet
                if state['sheet_date'] and sheet_date_for(dt.date.today()) != state['sheet_date']:
                    refresh_history()
                try:
                    src.load_ltp()
                    src.error = ''
                    if state['sheet_date']:
                        state['adr'] = src.adr(state['sheet_date'])
                except Exception as e:
                    src.error = f'live price: {e}'
                render()
                refresh_scanner_live()
        def select_instrument(group: str, key):
            if key is None or state['busy']:
                return None
            else:
                state['busy'] = True
                for g in ['INDEX', 'STOCKS', 'FUTURES', 'COMMODITY']:
                    if g != group:
                        widgets['sel'][g].set_value(None)
                state['busy'] = False
                ins = next((i for i in state['groups'][group] if i.label == key), None)
                if not ins:
                    return
                else:
                    src.ins = ins
                    src.df = None
                    src.ltp = None
                    src.today_open = None
                    src.today_high = src.today_low = None
                    src.low_915 = src.close_930 = None
                    state['levels'] = {}
                    state['adr'] = None
                    base = ins.label.split('  ·  ')[0].strip()
                    ex = ins.exchange_segment.split('_')[0] if ins.group != 'INDEX' else ins.label.split('  ·  ')[(-1)].strip()
                    if ins.group == 'STOCKS':
                        base = ins.label.split('  ·  ')[(-1)].strip() + f' ({ins.symbol})'
                    if ins.group in ['FUTURES', 'COMMODITY']:
                        base = base.replace(' FUT', ' FUTURE') if base.endswith(' FUT') else base
                    widgets['title'].set_text(f'{base} ({ex})')
                    widgets['sheet'].set_text(f"Expiry: {dt.date.fromisoformat(ins.expiry).strftime('%d-%m-%Y')}" if ins.expiry else '')
                    refresh_history()
                    refresh_ltp()
        def render():
            # ***<module>.main_ui.render: Failure: Compilation Error
            if 'tiles' not in widgets:
                return
            else:
                ltp = src.ltp
                widgets['ltp'].set_text(fmt(ltp) if ltp else '')
                if ltp and src.prev_close:
                    ch = ltp - src.prev_close
                    pc = ch / src.prev_close * 100
                    widgets['chg'].set_text(f'{ch:+,.2f} ({pc:+.2f}%)')
                    widgets['chg'].style(f"color:{('#4ade80' if ch >= 0 else '#f87171')}")
                else:
                    widgets['chg'].set_text('')
                sd = state['sheet_date']
                if sd and 'brandsub' in widgets:
                        note = '' if is_trading_day(dt.date.today()) else ' · last working day'
                        widgets['brandsub'].set_text(f"Sheet {sd.strftime('%a %d %b %Y')}{note} · data: {src.source or '—'}")
                ins = src.ins
                a = state['adr']
                D = state['levels'].get('daily')
                fr = src.full_range(D)
                def cell(k, v, cls='', formula=''):
                    mag = ' mag' if formula else ''
                    tip = f' data-formula="{formula.replace(chr(34), "&quot;")}"' if formula else ''
                    return f'<div class=\"{cls}\"><span class=\"k\">{k}</span><span class=\"v num{mag}\"{tip}>{v}</span></div>'
                adr_txt = f"{a['adr5']:,.0f} <span style=\"color:var(--mute)\">/</span> {a['adr10']:,.0f}" if a else '—'
                fr_formula = ''
                cr_formula = ''
                frd = src.full_range_dn(D)
                frd_formula = ''
                crd_formula = ''
                if D is not None and D.rng is not None:
                    day_low = src.period_low('daily')
                    fr_formula = f'Day low {fmt(day_low)} + range {fmt(D.rng)}'
                    cr_formula = f'FR {fmt(fr)} + 50% of range {fmt(D.rng)}'
                    frd_formula = f'Day high {fmt(src.period_high("daily"))} − range {fmt(D.rng)}'
                    crd_formula = f'FRdwn {fmt(frd)} − 50% of range {fmt(D.rng)}. Turns purple once price trades below the DS under FRdwn, when that DS is lower than the 0.382 DS'
                widgets['tiles'].set_content('' if not ins else '<div class=\"kv\">' + cell('Prev close', fmt(src.prev_close)) + cell('Prev high', fmt(D.high) if D else '—') + cell('Prev low', fmt(D.low) if D else '—') + cell('Prev range', fmt(D.rng) if D else '—') + cell('FR', fmt(fr), 'fr', fr_formula) + cell('CR', fmt(src.compulsory_range(D)), 'crhit' if src.cr_reached(D) else ('cr' if src.cr_crossed(D) else 'crw'), cr_formula) + cell('FRdwn', fmt(frd), 'frd', frd_formula) + cell('CRdwn', fmt(src.compulsory_range_dn(D)), 'crhit' if src.cr_dn_reached(D) else ('cr' if src.cr_dn_crossed(D) else 'crw'), crd_formula) + cell('TPdwn', fmt(src.tp_dn_live(D)), 'crhit' if src.cr_dn_reached(D) else ('cr' if src.cr_dn_crossed(D) else 'crw'), 'The DS whose cross turned CRdwn purple' if src.cr_dn_crossed(D) else 'Live DS under FRdwn: the DS below the next Down level past FRdwn; the 0.382 DS when that would be the 1st or 2nd DS cell') + cell('SLdwn', fmt(src.sl_dn(D)), 'frd' if src.cr_dn_crossed(D) else '', 'Resis in the column FRdwn sits in (above FRdwn). Red once CRdwn is purple') + cell('Day low', fmt(src.today_low)) + cell('Day high', fmt(src.today_high)) + cell('ADR 5 / 10', adr_txt) + cell('Day BDP', fmt(D.bdp) if D else '—', 'bd', 'Highest of the last 2 periods: high − 38.2% of that range') + cell('Day WDP', fmt(D.wdp) if D else '—', 'wd', 'Lowest of the last 2 periods: low + 38.2% of that range') + '</div>')
                if 'brandsub' in widgets and src.error:
                        widgets['brandsub'].set_text(widgets['brandsub'].text + f'  ·  ⚠ {src.error}')
                for key, _ in TFS:
                    L = state['levels'].get(key)
                    if key not in widgets:
                        continue
                    else:
                        if not L:
                            widgets[key]['head'].set_content(f'<h3>{dict(TFS)[key]}</h3>')
                            widgets[key]['meta'].set_content('<span class=\"meta\">select an instrument</span>')
                            widgets[key]['table'].set_content('')
                        else:
                            br = src.fr_bracket(L)
                            p_low = src.period_low(key)
                            low_name = {'daily': 'Day', 'weekly': 'Week', 'monthly': 'Month', 'quarterly': 'Quarter', 'halfyearly': 'Half-year', 'yearly': 'Year'}[key]
                            if br is None:
                                cr_where = 'FR is below the first UP level'
                            else:
                                cr_where = f'FR sits between UP {fmt(br[1])} and UP {fmt(br[3])}' if br[3] is not None else f'FR sits above the last UP {fmt(br[1])}'
                                trig = src.cr_trigger(L)
                                third = L.up[2][0] if len(L.up) > 2 else None
                                if src.cr_crossed(L):
                                    cr_state = 'the higher CB was crossed and stays on'
                                elif not src._purple_cb(L, trig):
                                    cr_state = f'the higher CB is not above the 3rd CB cell ({fmt(third)})'
                                else:
                                    cr_state = 'the higher CB has not been crossed'
                                cr_where = f'{cr_where}; {cr_state} ({fmt(trig)})'
                            period = L.period_start if L.period_start == L.period_end else L.period_start + ' → ' + L.period_end
                            def stat(label, value, cls='', formula='', wide=False):
                                kind = ' class="wide"' if wide else ''
                                tip = f' data-formula="{formula.replace(chr(34), "&quot;")}"' if formula else ''
                                return f'<span{kind}><i>{label}</i><b class="num {cls} mag"{tip}>{value}</b></span>'
                            fr_now = src.full_range(L)
                            widgets[key]['meta'].set_content('<div class="meta">' + stat('Anchor', fmt(L.anchor)) + stat('Range', fmt(L.rng)) + stat('FR', fmt(fr_now), 'fr', f'{low_name} low {fmt(p_low)} + range {fmt(L.rng)}') + stat('CR', fmt(src.compulsory_range(L)), 'crhit' if src.cr_reached(L) else ('cr' if src.cr_crossed(L) else 'crw'), f'{cr_where}. CR = FR {fmt(fr_now)} + 50% of range {fmt(L.rng)}') + stat('FRdwn', fmt(src.full_range_dn(L)), 'frd', f'{low_name} high {fmt(src.period_high(key))} − range {fmt(L.rng)}') + stat('CRdwn', fmt(src.compulsory_range_dn(L)), 'crhit' if src.cr_dn_reached(L) else ('cr' if src.cr_dn_crossed(L) else 'crw'), f'CRdwn = FRdwn {fmt(src.full_range_dn(L))} − 50% of range {fmt(L.rng)}. Purple once price trades below the DS under FRdwn, when that DS is lower than the 0.382 DS ({fmt(L.dn[2][0])})') + stat('TPdwn', fmt(src.tp_dn_live(L)), 'crhit' if src.cr_dn_reached(L) else ('cr' if src.cr_dn_crossed(L) else ''), 'The DS whose cross turned CRdwn purple' if src.cr_dn_crossed(L) else 'Live DS under FRdwn: the DS below the next Down level past FRdwn; the 0.382 DS when that would be the 1st or 2nd DS cell') + stat('High', fmt(L.high)) + stat('Low', fmt(L.low)) + stat('TP', fmt(src.tp_live(L)), 'crhit' if src.cr_reached(L) else ('cr' if src.cr_crossed(L) else ''), 'The higher CB whose cross turned CR purple' if src.cr_crossed(L) else 'Live higher CB: the CB above the next UP level past FR; the 0.382 CB when that would be the 1st or 2nd CB cell. Turns purple once price trades above it (when above the 3rd CB cell)') + '<span class="wide slrow">' + stat('Timeframe', period) + (lambda sl, hit: f'<span class="sl{" slhit" if hit else ""}"><i>Stop loss</i><b class="num mag" data-formula="Support in the column FR sits in (below FR)">{fmt(sl)}</b></span>')(L.up[br[0]][2] if br is not None else None, br is not None and src.cr_crossed(L)) + (lambda sl, hit: f'<span class="sl{" slhit" if hit else ""}"><i>Stop loss dwn</i><b class="num mag" data-formula="Resis in the column FRdwn sits in (above FRdwn)">{fmt(sl)}</b></span>')(src.sl_dn(L), src.fr_bracket_dn(L) is not None and src.cr_dn_crossed(L)) + '</span></div>')
                            red = br[0] if br is not None and src.cr_crossed(L) else None
                            brd = src.fr_bracket_dn(L)
                            red_dn = brd[0] if brd is not None and src.cr_dn_crossed(L) else None
                            widgets[key]['table'].set_content(table_html(L, ltp, red, red_dn))
                a = state['adr']
                if 'adr' in widgets:
                    widgets['adr'].set_content('' if not a else f"<table class=\"lv\"><tr><td class=\"rl\">ADR</td><td class=\"ratio\">Open</td><td class=\"num g mag\">{fmt(a['open'])}</td><td class=\"ratio\">H5</td><td class=\"num dn mag\">{fmt(a['h5'])}</td><td class=\"ratio\">H10</td><td class=\"num dn mag\">{fmt(a['h10'])}</td><td class=\"ratio\">ADR5</td><td class=\"num g mag\">{fmt(a['adr5'])}</td></tr><tr><td class=\"rl\"></td><td class=\"ratio\"></td><td></td><td class=\"ratio\">L5</td><td class=\"num up mag\">{fmt(a['l5'])}</td><td class=\"ratio\">L10</td><td class=\"num up mag\">{fmt(a['l10'])}</td><td class=\"ratio\">ADR10</td><td class=\"num g mag\">{fmt(a['adr10'])}</td></tr></table>")
                paint_chart()
        def conn_render():
            if 'conn' not in widgets:
                return
            else:
                on = dhan.ok()
                exp = dhan.expiry.strftime('%d %b %H:%M') if dhan.expiry else '—'
                who = dhan.client_name or str(cfg.get('client_id', '')) or '—'
                txt = 'Dhan connected · ' + who + ' · token till ' + exp if on else 'Dhan disconnected' + (' · ' + dhan.last_error if dhan.last_error else '')
                widgets['conn'].set_content(f"<span class=\"conn {('on' if on else '')}\"><span class=\"dot\"></span>{txt}</span>")
                widgets['btnconn'].set_text('Disconnect' if on else 'Connect')
                widgets['btnconn'].props(f"color={('red' if on else 'green')}")
        def do_connect():
            if dhan.ok():
                dhan.disconnect()
                ui.notify('Disconnected from Dhan. Index/stocks continue on Yahoo.', type='warning')
            else:
                if not dhan.has_creds():
                    settings_dialog()
                    return
                else:
                    dhan.auth_failed = False
                    if dhan.ensure(allow_login=True):
                        ui.notify(f'Connected to Dhan as {dhan.client_name}', type='positive')
                    else:
                        ui.notify(f'Dhan login failed: {dhan.last_error}. Check PIN / TOTP secret, then Connect again. (Wait a few minutes if Dhan reports too many requests.)', type='negative', timeout=10000)
            conn_render()
            if src.ins:
                refresh_history()
                refresh_ltp()
        def keep_alive():
            """every 10 min: re-verify; renew only if the previous login succeeded (never loop on a bad PIN)"""
            was = dhan.ok()
            if dhan.h.get('access-token') or (dhan.has_creds() and cfg.get('auto_connect', True)):
                dhan.ensure(allow_login=cfg.get('auto_connect', True) and (not dhan.auth_failed))
            if was != dhan.ok():
                conn_render()
                render()
        def apply_tables():
            shown = set(prefs.get('tables_shown', [k for k, _ in TFS]))
            for key, _ in TFS:
                widgets['cards'][key].set_visibility(key in shown)
                widgets['tbtn'][key].props(table_tone(key in shown))
        def toggle_table(key):
            shown = set(prefs.get('tables_shown', [k for k, _ in TFS]))
            if key == '__all__':
                shown = {k for k, _ in TFS}
            else:
                if key == '__none__':
                    shown = set()
                else:
                    if key in shown:
                        shown.discard(key)
                    else:
                        shown.add(key)
            prefs['tables_shown'] = [k for k, _ in TFS if k in shown]
            save_prefs()
            apply_tables()
        def set_auto(label):
            secs = REFRESH_OPTS.get(label, 30)
            prefs['auto_refresh'] = label
            save_prefs()
            t = widgets.get('ltp_timer')
            if t:
                if secs > 0:
                    t.interval = secs
                    t.activate()
                else:
                    t.deactivate()
            if secs > 0:
                refresh_ltp()
        def settings_dialog():
            # ***<module>.main_ui.settings_dialog: Failure: Compilation Error
            with ui.dialog() as d:
                with ui.card().classes('w-[480px]'):
                    ui.label('Dhan API login').classes('text-lg font-semibold')
                    ui.label('Client ID + PIN + TOTP secret generate a 24-hour token; the app renews it before expiry. Enable TOTP in Dhan Web → DhanHQ Trading APIs and paste the secret shown beside the QR code. Stored only in config.json on this machine.').classes('meta')
                    cid = ui.input('Client ID', value=str(cfg.get('client_id', ''))).classes('w-full')
                    pin = ui.input('PIN', placeholder='Saved. Leave blank to keep it.' if cfg.get('pin') else '', password=True, password_toggle_button=True).classes('w-full')
                    sec = ui.input('TOTP secret (base32, from the QR code)', placeholder='Saved. Leave blank to keep it.' if cfg.get('totp_secret') else '', password=True, password_toggle_button=True).classes('w-full')
                    auto = ui.checkbox('Connect automatically on start and keep connected', value=cfg.get('auto_connect', True))
                    ui.separator().classes('my-1')
                    ui.label('Locked out by \'too many attempts\'? Generate a token on Dhan Web (DhanHQ Trading APIs → Access Token) and paste it here — it works immediately, no TOTP login needed.').classes('meta')
                    manual = ui.input('Access token from Dhan Web (optional)', password=True, password_toggle_button=True).classes('w-full')
                    def use_manual():
                        # ***<module>.main_ui.settings_dialog.use_manual: Failure: Different bytecode
                        tok = manual.value.strip()
                        if not tok:
                            ui.notify('Paste a token first', type='warning')
                            return
                        else:
                            cfg['client_id'] = cid.value.strip()
                            save_config(cfg)
                            dhan.cfg = cfg
                            cfg['access_token'] = tok
                            cfg['token_expiry'] = (dt.datetime.now() + dt.timedelta(hours=24)).isoformat()
                            save_config(cfg)
                            dhan._apply(tok, cfg['token_expiry'])
                            dhan.auth_failed = False
                            dhan.last_error = ''
                            if dhan.verify():
                                d.close()
                                ui.notify(f'Connected with the pasted token as {dhan.client_name}', type='positive')
                                conn_render()
                                if src.ins:
                                    refresh_history()
                                    refresh_ltp()
                            else:
                                ui.notify('Dhan rejected that token — copy it again from Dhan Web.', type='negative')
                    ui.button('Use pasted token', on_click=use_manual).props('flat color=green dense')
                    ui.label('Recent events').classes('meta mt-2')
                    ui.html('<pre style=\'font-size:11px;color:#c7cfe2;white-space:pre-wrap;margin:0\'>' + ('\n'.join(dhan.log[(-6):]) or '—') + '</pre>')
                    def save(connect: bool):
                        # ***<module>.main_ui.settings_dialog.save: Failure: Different bytecode
                        cfg['client_id'] = cid.value.strip()
                        if (pin.value or '').strip():
                            cfg['pin'] = pin.value.strip()
                        if (sec.value or '').strip():
                            cfg['totp_secret'] = sec.value.strip().replace(' ', '')
                        cfg['auto_connect'] = auto.value
                        save_config(cfg)
                        dhan.cfg = cfg
                        dhan.h['client-id'] = cfg['client_id']
                        dhan.auth_failed = False
                        dhan.last_error = ''
                        d.close()
                        if connect:
                            # do_connect() toggles, so mark the session down first to force a (re)login
                            dhan.connected = False
                            do_connect()
                        else:
                            conn_render()
                    with ui.row().classes('justify-end w-full gap-2'):
                        ui.button('Cancel', on_click=d.close).props('flat')
                        ui.button('Save', on_click=lambda: save(False)).props('flat color=amber')
                        ui.button('Save & connect', on_click=lambda: save(True)).props('color=green')
            d.open()
        # ***<module>.main_ui.page: Failure: Compilation Error
        ui.add_head_html(f'<style>{CSS}\n{DARK_CSS}</style>')
        ui.add_head_html('''<script>
function bootLoupe() {
  const loupe = document.createElement('div');
  loupe.className = 'loupe';
  loupe.setAttribute('role', 'status');
  loupe.setAttribute('aria-live', 'polite');
  loupe.innerHTML = '<em></em><strong></strong><small></small>';
  document.body.appendChild(loupe);
  const em = loupe.querySelector('em');
  const strong = loupe.querySelector('strong');
  const note = loupe.querySelector('small');
  let current = null;
  function labelFor(el) {
    if (el.closest('.meta')) {
      const i = el.parentElement && el.parentElement.querySelector('i');
      return i ? i.textContent.trim() : '';
    }
    if (el.closest('.snums')) {
      const sp = el.parentElement && el.parentElement.querySelector('span');
      if (sp) return sp.textContent.trim();
    }
    const k = el.parentElement && el.parentElement.querySelector('.k');
    if (k) return k.textContent.trim();
    const tr = el.closest('tr');
    const rl = tr && tr.querySelector('.rl');
    return rl ? rl.textContent.trim() : '';
  }
  function show(el) {
    const text = (el.textContent || '').trim();
    if (!text) { hide(); return; }
    if (current && current !== el) current.classList.remove('hot');
    current = el;
    el.classList.add('hot');
    em.textContent = labelFor(el);
    strong.textContent = text;
    note.textContent = el.getAttribute('data-formula') || '';
    loupe.classList.add('show');
    const r = el.getBoundingClientRect();
    const w = loupe.offsetWidth;
    const h = loupe.offsetHeight;
    let x = r.left + r.width / 2 - w / 2;
    let y = r.top - h - 10;
    if (y < 64) y = r.bottom + 10;
    x = Math.max(8, Math.min(x, window.innerWidth - w - 8));
    loupe.style.left = x + 'px';
    loupe.style.top = y + 'px';
  }
  function hide() {
    if (current) current.classList.remove('hot');
    current = null;
    loupe.classList.remove('show');
  }
  document.addEventListener('mouseover', function (e) {
    const el = e.target.closest && e.target.closest('.mag');
    if (el) show(el);
  });
  document.addEventListener('mouseout', function (e) {
    const el = e.target.closest && e.target.closest('.mag');
    if (!el || el !== current) return;
    if (e.relatedTarget && el.contains(e.relatedTarget)) return;
    hide();
  });
  window.addEventListener('scroll', hide, true);
}
if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', bootLoupe);
else bootLoupe();
</script>''')
        ui.query('body').style('background:#0b1220' if state['theme'] == 'dark' else 'background:#f4f6f8')
        load_master()
        opts = {g: [i.label for i in state['groups'].get(g, [])] for g in ['INDEX', 'STOCKS', 'FUTURES', 'COMMODITY']}
        DESK_SCAN.setdefault('shelf', {'scan': {}, 'bdp': {}, 'sb': {}})
        DESK_SCAN.setdefault('partial', {'scan': {}, 'bdp': {}, 'sb': {}})
        DESK_SCAN.setdefault('expected', 0)
        scan = {'frames': DESK_SCAN['frames'], 'names': DESK_SCAN['names'], 'tf': view_store.get('tf') or 'daily', 'busy': False, 'quoting': False, 'open': False, 'stop': False, 'runner': None, 'progress': '', 'shelf': DESK_SCAN['shelf'], 'partial': DESK_SCAN['partial'], 'expected': DESK_SCAN.get('expected', 0)}
        sbscan = {'tf': view_store.get('sb_tf') or 'daily', 'busy': False, 'open': False}
        bdpscan = {'tf': view_store.get('bdp_tf') or 'daily', 'busy': False, 'open': False}
        def shelf_label(which):
            if which == 'sb':
                return dict(SB_TFS).get(sbscan['tf'], 'Daily')
            if which == 'bdp':
                return dict(TFS).get(bdpscan['tf'], 'Daily')
            return dict(TFS).get(scan['tf'], 'Daily')
        def current_tf(which):
            if which == 'sb':
                return sbscan['tf']
            if which == 'bdp':
                return bdpscan['tf']
            return scan['tf']
        def has_scan(which):
            return current_tf(which) in ((scan.get('shelf') or {}).get(which) or {})
        def need_scan_html(which):
            label = shelf_label(which)
            return (f'<div class="empty needscan"><b>{label}</b>'
                    f'<div>Press Scan now for {label}.</div>'
                    f'<div class="hint">Each timeline needs its own scan. The list for the previous timeline is cleared so this is not mixed with old results.</div></div>')
        def coverage():
            have = len(scan['frames'])
            need = int(scan.get('expected') or 0) or have
            return have, need
        def status_line(which, extra=''):
            label = shelf_label(which)
            tf = current_tf(which)
            if not has_scan(which):
                text = f'{label} · Press Scan now for {label}'
            elif ((scan.get('partial') or {}).get(which) or {}).get(tf):
                have, need = coverage()
                text = f'{label} · Incomplete · {have} of {need or "?"} · Press Scan now again for the full list'
            else:
                have, _ = coverage()
                text = f'{label} · {have} stocks'
            if extra:
                text = f'{text} · {extra}'
            return text
        def mark_go(which, need=False):
            key = {'scan': 'scan_go', 'bdp': 'bdp_go', 'sb': 'sb_go'}[which]
            color = {'scan': 'purple', 'bdp': 'blue', 'sb': 'red'}[which]
            btn = widgets.get(key)
            if btn is None:
                return
            if need:
                btn.props(f'unelevated no-caps color=orange text-color=white')
                btn.set_text(f'Scan {shelf_label(which)}')
            else:
                btn.props(f'unelevated no-caps color={color}')
                btn.set_text('Scan now')
        def blank_scanner(which):
            body = widgets.get({'scan': 'scan_body', 'bdp': 'bdp_body', 'sb': 'sb_body'}[which])
            status = widgets.get({'scan': 'scan_status', 'bdp': 'bdp_status', 'sb': 'sb_status'}[which])
            if body is not None:
                body.classes(remove='shifting')
                body.classes(add='rise')
                body.set_content(need_scan_html(which))
            if status is not None:
                status.set_text(status_line(which))
            mark_go(which, True)
        def paint_shelf(which, rise=False):
            tf = current_tf(which)
            book = (scan.get('shelf') or {}).get(which) or {}
            if tf not in book:
                return False
            rows = book[tf]
            if which == 'bdp':
                html = bdp_scanner_html(rows, dict(TFS)[tf], len(scan['frames']))
                body = widgets.get('bdp_body')
            elif which == 'sb':
                html = sb_scanner_html(rows, dict(SB_TFS).get(tf, tf), len(scan['frames']))
                body = widgets.get('sb_body')
            else:
                html = scanner_html(rows, dict(TFS)[tf], len(scan['frames']), view_store.get('scan_order', 'az'))
                body = widgets.get('scan_body')
            if body is None:
                return False
            body.classes(remove='shifting')
            if rise:
                body.classes(add='rise')
            else:
                body.classes(remove='rise')
            body.set_content(html)
            mark_go(which, False)
            return True
        def show_filter(which):
            if has_scan(which):
                paint_shelf(which, True)
                status = widgets.get({'scan': 'scan_status', 'bdp': 'bdp_status', 'sb': 'sb_status'}[which])
                if status is not None:
                    status.set_text(status_line(which))
                return
            blank_scanner(which)
        async def store_rows(which, rows, partial=False):
            tf = current_tf(which)
            scan['shelf'].setdefault(which, {})[tf] = rows
            scan['partial'].setdefault(which, {})[tf] = bool(partial)
            DESK_SCAN['shelf'] = scan['shelf']
            DESK_SCAN['partial'] = scan['partial']
        async def recompute():
            rows = await run.io_bound(collect_hits, scan['frames'], scan['names'], scan['tf'])
            await store_rows('scan', rows, False)
            paint_shelf('scan', False)
            widgets['scan_status'].set_text(status_line('scan'))
            paint_tf()
        async def recompute_sb():
            rows = await run.io_bound(collect_sb, scan['frames'], scan['names'], sbscan['tf'])
            await store_rows('sb', rows, False)
            paint_shelf('sb', False)
            widgets['sb_status'].set_text(status_line('sb'))
            paint_sb_tf()
        async def recompute_bdp():
            rows = await run.io_bound(collect_bdp, scan['frames'], scan['names'], bdpscan['tf'])
            await store_rows('bdp', rows, False)
            paint_shelf('bdp', False)
            widgets['bdp_status'].set_text(status_line('bdp'))
            paint_bdp_tf()
        def refresh_scanner_live():
            """Same moment the main price refreshes: pull fresh prices and redraw the open timeline if it was scanned."""
            if scan['busy'] or sbscan['busy'] or bdpscan['busy'] or scan['quoting'] or not scan['frames']:
                return
            open_which = 'scan' if scan['open'] else 'sb' if sbscan['open'] else 'bdp' if bdpscan['open'] else None
            if open_which is None or not has_scan(open_which):
                return
            scan['quoting'] = True
            async def go():
                try:
                    quotes = await run.io_bound(fetch_live_quotes, list(scan['frames']))
                    if quotes:
                        await run.io_bound(apply_live_quotes, scan['frames'], quotes)
                    if open_which == 'scan':
                        rows = await run.io_bound(collect_hits, scan['frames'], scan['names'], scan['tf'])
                        await store_rows('scan', rows, ((scan.get('partial') or {}).get('scan') or {}).get(scan['tf'], False))
                    elif open_which == 'sb':
                        rows = await run.io_bound(collect_sb, scan['frames'], scan['names'], sbscan['tf'])
                        await store_rows('sb', rows, ((scan.get('partial') or {}).get('sb') or {}).get(sbscan['tf'], False))
                    else:
                        rows = await run.io_bound(collect_bdp, scan['frames'], scan['names'], bdpscan['tf'])
                        await store_rows('bdp', rows, ((scan.get('partial') or {}).get('bdp') or {}).get(bdpscan['tf'], False))
                    stamp = f"Live · updated {dt.datetime.now():%H:%M:%S} with the main screen"
                    if paint_shelf(open_which, False):
                        widgets[{'scan': 'scan_status', 'sb': 'sb_status', 'bdp': 'bdp_status'}[open_which]].set_text(status_line(open_which, stamp))
                except Exception:
                    pass
                finally:
                    scan['quoting'] = False
            ui.timer(0.01, go, once=True)
        def lock_scans(locked):
            for key in ('scan_go', 'sb_go', 'bdp_go'):
                btn = widgets.get(key)
                if btn is None:
                    continue
                if locked:
                    btn.disable()
                else:
                    btn.enable()
        def paint_tf():
            for k, b in widgets.get('scan_tf', {}).items():
                on = k == scan['tf']
                b.props(f"dense unelevated no-caps {tone_props(on, 'purple')}")
        def paint_sb_tf():
            for k, b in widgets.get('sb_tf', {}).items():
                on = k == sbscan['tf']
                b.props(f"dense unelevated no-caps {tone_props(on, 'red')}")
        def paint_bdp_tf():
            for k, b in widgets.get('bdp_tf', {}).items():
                on = k == bdpscan['tf']
                b.props(f"dense unelevated no-caps {tone_props(on, 'blue')}")
        async def pick(tf):
            scan['tf'] = tf
            set_view_pref('tf', tf)
            paint_tf()
            if scan.get('runner') == 'scan' and scan['busy']:
                mark_section('scan')
                if not scan.get('stop'):
                    widgets['scan_status'].set_text(f'{section_name()} · {scan.get("progress") or "scanning"}')
                return
            if scan['busy'] or sbscan['busy'] or bdpscan['busy']:
                return
            show_filter('scan')
        async def pick_sb(tf):
            sbscan['tf'] = tf
            set_view_pref('sb_tf', tf)
            paint_sb_tf()
            if scan.get('runner') == 'sb' and sbscan['busy']:
                mark_section('sb')
                if not scan.get('stop'):
                    widgets['sb_status'].set_text(f'{section_name()} · {scan.get("progress") or "scanning"}')
                return
            if scan['busy'] or sbscan['busy'] or bdpscan['busy']:
                return
            show_filter('sb')
        async def pick_bdp(tf):
            bdpscan['tf'] = tf
            set_view_pref('bdp_tf', tf)
            paint_bdp_tf()
            if scan.get('runner') == 'bdp' and bdpscan['busy']:
                mark_section('bdp')
                if not scan.get('stop'):
                    widgets['bdp_status'].set_text(f'{section_name()} · {scan.get("progress") or "scanning"}')
                return
            if scan['busy'] or sbscan['busy'] or bdpscan['busy']:
                return
            show_filter('bdp')
        def section_name():
            runner = scan.get('runner')
            if runner == 'sb':
                return dict(SB_TFS).get(sbscan['tf'], 'Daily')
            if runner == 'bdp':
                return dict(TFS).get(bdpscan['tf'], 'Daily')
            return dict(TFS).get(scan['tf'], 'Daily')
        def mark_section(which):
            groups = {
                'scan': ('scan_pills', 'scan_tf', scan['tf']),
                'bdp': ('bdp_pills', 'bdp_tf', bdpscan['tf']),
                'sb': ('sb_pills', 'sb_tf', sbscan['tf']),
            }
            for name, (pills_key, btn_key, active) in groups.items():
                pills = widgets.get(pills_key)
                if pills is not None:
                    if which == name:
                        pills.classes(add='live')
                    else:
                        pills.classes(remove='live')
                for key, btn in widgets.get(btn_key, {}).items():
                    if which == name and key == active:
                        btn.classes(add='scanning')
                    else:
                        btn.classes(remove='scanning')
        def show_stop(on):
            for key in ('scan_stop', 'bdp_stop', 'sb_stop'):
                btn = widgets.get(key)
                if btn is not None:
                    btn.set_visibility(on)
        def request_stop():
            if not (scan['busy'] or sbscan['busy'] or bdpscan['busy']):
                return
            scan['stop'] = True
            key = {'scan': 'scan_status', 'bdp': 'bdp_status', 'sb': 'sb_status'}.get(scan.get('runner'))
            lab = widgets.get(key) if key else None
            if lab is not None:
                lab.set_text(f'{section_name()} · Stopping the scan…')
        def say(status, detail):
            scan['progress'] = detail
            mark_section(scan.get('runner'))
            status.set_text(f'{section_name()} · {detail}')
        async def step(fn, *args):
            task = asyncio.create_task(run.io_bound(fn, *args))
            _SCAN_TASKS.add(task)
            task.add_done_callback(_release_scan_task)
            while not task.done():
                if scan.get('stop'):
                    return None
                await asyncio.sleep(0.25)
            return task.result()
        async def fill_frames(status):
            say(status, 'Fetching the NIFTY 500 list…')
            names = await step(load_nifty500)
            if scan.get('stop') or names is None:
                return False
            scan['expected'] = len(names)
            DESK_SCAN['expected'] = scan['expected']
            scan['names'].clear()
            scan['names'].update({s: n for s, n in names})
            missing = [s for s, _ in names if s not in scan['frames']]
            batch = 40
            total = len(missing)
            for i in range(0, total, batch):
                if scan.get('stop'):
                    return False
                chunk = missing[i:i + batch]
                say(status, f'Downloading {min(i + batch, total)} of {total} stocks…')
                got = await step(fetch_histories, chunk)
                if scan.get('stop') or got is None:
                    return False
                scan['frames'].update(got)
            if scan.get('stop'):
                return False
            say(status, 'Reading live prices…')
            quotes = await step(fetch_live_quotes, list(scan['frames']))
            if scan.get('stop') or quotes is None:
                return False
            if quotes:
                await step(apply_live_quotes, scan['frames'], quotes)
                if scan.get('stop'):
                    return False
            return True
        async def drive(which, status_key, compute, computing):
            if scan['busy'] or sbscan['busy'] or bdpscan['busy']:
                return
            flags = {'scan': scan, 'bdp': bdpscan, 'sb': sbscan}
            flags[which]['busy'] = True
            scan['stop'] = False
            scan['runner'] = which
            scan['progress'] = ''
            tf = current_tf(which)
            scan['shelf'].setdefault(which, {}).pop(tf, None)
            scan['partial'].setdefault(which, {}).pop(tf, None)
            blank_scanner(which)
            lock_scans(True)
            show_stop(True)
            mark_section(which)
            status = widgets[status_key]
            try:
                finished = await fill_frames(status)
                if finished and not scan.get('stop'):
                    say(status, computing)
                    await compute()
                    scan['partial'].setdefault(which, {})[tf] = bool(scan.get('stop'))
                    status.set_text(status_line(which))
                elif scan['frames']:
                    await compute()
                    scan['partial'].setdefault(which, {})[tf] = True
                    status.set_text(status_line(which))
                else:
                    blank_scanner(which)
            except Exception as e:
                status.set_text(f'{section_name()} · Scan failed: {e}')
            finally:
                flags[which]['busy'] = False
                scan['stop'] = False
                scan['runner'] = None
                scan['progress'] = ''
                lock_scans(False)
                show_stop(False)
                mark_section(None)
                mark_go(which, not has_scan(which))
        async def start_scan():
            await drive('scan', 'scan_status', recompute, 'Computing FR and CR…')
        async def start_bdp():
            await drive('bdp', 'bdp_status', recompute_bdp, 'Checking BDP against the CB row…')
        async def start_sb():
            await drive('sb', 'sb_status', recompute_sb, 'Checking SB…')
        def show_view(which):
            """Overview and the three scanners are one desk. Switching only hides a panel."""
            scan['open'] = which == 'scan'
            bdpscan['open'] = which == 'bdp'
            sbscan['open'] = which == 'sb'
            set_view_pref('view', which)
            for key, on in (('scan_panel', which == 'scan'), ('bdp_panel', which == 'bdp'), ('sb_panel', which == 'sb'), ('ath_panel', which == 'ath'), ('hs_panel', which == 'hs')):
                panel = widgets.get(key)
                if panel is not None:
                    panel.set_visibility(on)
            over = widgets.get('nav_over')
            if over is not None:
                mark = ' on' if which is None else ''
                over.set_content(f'<div class="navitem{mark}" role="button">Overview</div>')
            for key, view in (('nav_scan', 'scan'), ('nav_bdp', 'bdp'), ('nav_sb', 'sb'), ('nav_ath', 'ath'), ('nav_hs', 'hs')):
                btn = widgets.get(key)
                if btn is None:
                    continue
                if which == view:
                    btn.classes(add='on')
                else:
                    btn.classes(remove='on')
            desk = widgets.get('maincol')
            if desk is not None:
                desk.set_visibility(which is None)
            if not which:
                return
            if which in ('ath', 'hs'):
                paint = widgets.get(f'paint_{which}')
                if paint is not None:
                    paint()
                return
            show_filter(which)
            if scan['busy'] or sbscan['busy'] or bdpscan['busy'] or scan['quoting']:
                return
            if has_scan(which):
                status = widgets.get({'scan': 'scan_status', 'bdp': 'bdp_status', 'sb': 'sb_status'}[which])
                if status is not None:
                    status.set_text(status_line(which, 'Opening the saved scan…'))
                ui.timer(0.05, refresh_scanner_live, once=True)
        def pick_stock(e):
            sym = e.args
            if isinstance(sym, (list, tuple)):
                sym = sym[0] if sym else ''
            sym = '' if sym is None else str(sym).strip()
            if not sym:
                return
            show_view(None)
            ins = next((i for i in state['groups'].get('STOCKS', []) if str(i.symbol).upper() == sym.upper()), None)
            if ins is None:
                ui.notify(f'{sym} is not in the NSE stock list', type='warning')
                return
            widgets['sel']['STOCKS'].set_value(ins.label)
        def mount_scanners():
            with ui.element('div').classes('scanwrap') as panel:
                widgets['scan_panel'] = panel
                with ui.element('div').classes('scanbar'):
                    with ui.column().classes('gap-0'):
                        ui.html('<h2>Scanner Pro <span>(CR/FR)</span></h2>')
                        ui.label('Purple cards first: the higher CB has been crossed this period, that CB is above the 3rd CB cell, and CR has not been reached. A cross of the 1st, 2nd, or 3rd CB cell stays white. Purple stays even if price falls back below that CB or FR. Plain cards are above FR only. Sea-green cards stay once price has traded at or above CR in this period, even if price comes back. A red CR failed card sits under those only after the higher CB has been reached and a later bar trades below the Support under the red ratio. It stays failed for the period. After Scan now, this list refreshes on the same timer as the main screen. Use the menu to move between Overview and the other scanners; the scan stays put. Click a stock to open it on the main page.').classes('sub')
                    with ui.row().classes('items-center gap-2'):
                        widgets['scan_go'] = ui.button('Scan now', on_click=start_scan).props('unelevated color=purple no-caps')
                        widgets['scan_stop'] = ui.button('Stop scan', on_click=request_stop).props('unelevated color=red no-caps')
                        def open_summary():
                            rows = (scan.get('shelf') or {}).get('scan', {}).get(scan['tf'])
                            if not rows:
                                ui.notify('Run Scan now first, then open the summary.', type='warning')
                                return
                            tf_name = dict(TFS).get(scan['tf'], 'Daily')
                            when = dt.datetime.now().strftime('%d %b %Y, %H:%M')
                            doc = scan_summary_html(rows, tf_name, when)
                            fname = f"scanner-pro-summary-{scan['tf']}-{dt.datetime.now():%Y%m%d-%H%M}.html"
                            def do_print():
                                ui.run_javascript('(function(h){var f=document.createElement("iframe");f.style.cssText="position:fixed;right:0;bottom:0;width:0;height:0;border:0";document.body.appendChild(f);'
                                                  'var d=f.contentWindow.document;d.open();d.write(h);d.close();setTimeout(function(){f.contentWindow.focus();f.contentWindow.print();setTimeout(function(){f.remove();},2000);},300);})(' + json.dumps(doc) + ')')
                            with ui.dialog() as dlg, ui.card().classes('sumdlg'):
                                with ui.row().classes('items-center justify-between w-full no-wrap'):
                                    ui.html(f'<div class="sumdlg-t">Scanner Pro summary · {tf_name}</div>')
                                    with ui.row().classes('items-center gap-2 no-wrap'):
                                        ui.button('Print', icon='print', on_click=do_print).props('unelevated color=purple no-caps')
                                        ui.button('Download', icon='download', on_click=lambda: ui.download.content(doc, fname, 'text/html')).props('outline color=purple no-caps')
                                        ui.button(icon='close', on_click=dlg.close).props('flat round dense color=grey')
                                ui.html(f'<iframe class="sumframe" srcdoc="{doc.replace("&", "&amp;").replace(chr(34), "&quot;")}"></iframe>').classes('w-full')
                            dlg.open()
                        ui.button('Summary', icon='description', on_click=open_summary).props('outline color=purple no-caps').tooltip('Purple and white stocks A–Z with FR, TP, CR, SL — print or download')
                        def toggle_order(e):
                            set_view_pref('scan_order', 'az' if e.value else 'pct')
                            paint_shelf('scan')
                        with ui.row().classes('items-center no-wrap sortsw').tooltip('A–Z keeps the colour groups (purple, white, CR reached, CR failed) and sorts each group by name. % to CR is the original order.'):
                            ui.label('% to CR').classes('sortlbl')
                            widgets['scan_order'] = ui.switch(value=view_store.get('scan_order', 'az') == 'az', on_change=toggle_order).props('color=purple keep-color dense')
                            ui.label('A–Z').classes('sortlbl')
                        widgets['scan_stop'].set_visibility(False)
                        ui.button('Overview', on_click=lambda: show_view(None)).props('flat color=grey no-caps')
                with ui.element('div').classes('pills') as pills:
                    widgets['scan_pills'] = pills
                    widgets['scan_tf'] = {}
                    for key, name in TFS:
                        def make(k):
                            async def go():
                                await pick(k)
                            return go
                        on = key == scan['tf']
                        widgets['scan_tf'][key] = ui.button(name, on_click=make(key)).props(f"dense unelevated no-caps {tone_props(on, 'purple')}")
                widgets['scan_status'] = ui.label('').classes('sub')
                widgets['scan_body'] = ui.html(need_scan_html('scan')).classes('scanbody')
                mark_go('scan', True)
                widgets['scan_body'].on('click', pick_stock, js_handler='(e) => { const n = e.target && e.target.closest ? e.target.closest("[data-sym]") : null; if (n) emit(n.getAttribute("data-sym")); }')
            panel.set_visibility(False)
            with ui.element('div').classes('scanwrap') as panel:
                widgets['bdp_panel'] = panel
                with ui.element('div').classes('scanbar'):
                    with ui.column().classes('gap-0'):
                        ui.html('<h2>BDP <span style="color:#4fc3f7">crossed</span></h2>')
                        ui.label('A stock is listed only when both are true. The period high has traded above the first CB above BDP, and the live price is above the 0.618 CB. On each card the blue mark is BDP, gold is the 0.618 CB, cyan is the CB just above BDP, and the white dot is the live price. The morning scan is shared with the other scanners. Click a stock to open it on the main page.').classes('sub')
                    with ui.row().classes('items-center gap-2'):
                        widgets['bdp_go'] = ui.button('Scan now', on_click=start_bdp).props('unelevated color=blue no-caps')
                        widgets['bdp_stop'] = ui.button('Stop scan', on_click=request_stop).props('unelevated color=red no-caps')
                        widgets['bdp_stop'].set_visibility(False)
                        ui.button('Overview', on_click=lambda: show_view(None)).props('flat color=grey no-caps')
                with ui.element('div').classes('pills') as pills:
                    widgets['bdp_pills'] = pills
                    widgets['bdp_tf'] = {}
                    for key, name in TFS:
                        def make(k):
                            async def go():
                                await pick_bdp(k)
                            return go
                        on = key == bdpscan['tf']
                        widgets['bdp_tf'][key] = ui.button(name, on_click=make(key)).props(f"dense unelevated no-caps {tone_props(on, 'blue')}")
                widgets['bdp_status'] = ui.label('').classes('sub')
                widgets['bdp_body'] = ui.html(need_scan_html('bdp')).classes('scanbody')
                mark_go('bdp', True)
                widgets['bdp_body'].on('click', pick_stock, js_handler='(e) => { const n = e.target && e.target.closest ? e.target.closest("[data-sym]") : null; if (n) emit(n.getAttribute("data-sym")); }')
            panel.set_visibility(False)
            with ui.element('div').classes('scanwrap') as panel:
                widgets['sb_panel'] = panel
                with ui.element('div').classes('scanbar'):
                    with ui.column().classes('gap-0'):
                        ui.html('<h2>SB <span style="color:#ff4d43">Scanner</span></h2>')
                        ui.label('Only SB stocks are listed, with a red dot. A stock is SB when BDP is between Down 1 and 3 and WDP is outside Down 4 and 5. On monthly, the first week’s low and close also have to sit between DS 1 and DS 3, or the first two weeks when that opening week has fewer than two trading days. The dot turns green when the opening low and close are both between DS 1 and 3 and the live price is above Resis 1. Daily uses the 9:15 to 9:30 low and the 9:30 price. Weekly uses the first day low and close. A green stock shows UP cell 2 as the target and the percent left to reach it. Otherwise Target and To target show a dash. Stocks are listed A–Z. The morning scan is shared with the other scanners. Click a stock to open it on the main page.').classes('sub')
                    with ui.row().classes('items-center gap-2'):
                        widgets['sb_go'] = ui.button('Scan now', on_click=start_sb).props('unelevated color=red no-caps')
                        widgets['sb_stop'] = ui.button('Stop scan', on_click=request_stop).props('unelevated color=red no-caps')
                        widgets['sb_stop'].set_visibility(False)
                        ui.button('Overview', on_click=lambda: show_view(None)).props('flat color=grey no-caps')
                with ui.element('div').classes('pills') as pills:
                    widgets['sb_pills'] = pills
                    widgets['sb_tf'] = {}
                    for key, name in SB_TFS:
                        def make(k):
                            async def go():
                                await pick_sb(k)
                            return go
                        on = key == sbscan['tf']
                        widgets['sb_tf'][key] = ui.button(name, on_click=make(key)).props(f"dense unelevated no-caps {tone_props(on, 'red')}")
                widgets['sb_status'] = ui.label('').classes('sub')
                widgets['sb_body'] = ui.html(need_scan_html('sb')).classes('scanbody')
                mark_go('sb', True)
                widgets['sb_body'].on('click', pick_stock, js_handler='(e) => { const n = e.target && e.target.closest ? e.target.closest("[data-sym]") : null; if (n) emit(n.getAttribute("data-sym")); }')
            panel.set_visibility(False)
            athscan = DESK_SCAN.setdefault('ath', {'rows': None, 'scanned': 0, 'month': '', 'at': ''})
            athstate = {'busy': False}
            def ath_month_name():
                return dt.datetime.now(dt.timezone(dt.timedelta(hours=5, minutes=30))).strftime('%B %Y')
            def paint_ath():
                body = widgets.get('ath_body')
                if body is None:
                    return
                if athscan.get('rows') is None:
                    body.set_content('<div class="empty">Press Scan now to check every NIFTY 500 stock against its all-time high.</div>')
                    widgets['ath_status'].set_text('')
                    return
                body.set_content(ath_scanner_html(athscan['rows'], athscan['scanned'], athscan.get('month') or ath_month_name()))
                widgets['ath_status'].set_text(f"Scanned {athscan['scanned']} stocks · {athscan.get('at', '')}")
            async def start_ath():
                if athstate['busy']:
                    return
                athstate['busy'] = True
                widgets['ath_go'].disable()
                status = widgets['ath_status']
                try:
                    names = dict(scan['names'])
                    if not names:
                        status.set_text('Fetching the NIFTY 500 list…')
                        names = {s: n for s, n in await run.io_bound(load_nifty500)}
                    syms = list(names)
                    monthly = {}
                    batch = 50
                    for i in range(0, len(syms), batch):
                        status.set_text(f'Downloading full monthly history {min(i + batch, len(syms))} of {len(syms)}…')
                        monthly.update(await run.io_bound(fetch_monthly_max, syms[i:i + batch]))
                    status.set_text('Checking all-time highs…')
                    rows = await run.io_bound(ath_scan, monthly, names, scan['frames'])
                    athscan.update({'rows': rows, 'scanned': len(monthly), 'month': ath_month_name(), 'at': dt.datetime.now().strftime('%d %b %H:%M')})
                    paint_ath()
                except Exception as e:
                    status.set_text(f'ATH scan failed: {e}')
                finally:
                    athstate['busy'] = False
                    widgets['ath_go'].enable()
            with ui.element('div').classes('scanwrap') as panel:
                widgets['ath_panel'] = panel
                with ui.element('div').classes('scanbar'):
                    with ui.column().classes('gap-0'):
                        ui.html('<h2>ATH <span class="athh">crossed</span></h2>')
                        ui.label('Monthly only. Lists NIFTY 500 stocks whose high in the current month is above their all-time high, the highest high of every earlier month in the full Yahoo history. When the morning scan is loaded, its daily bars and live price also count toward this month’s high. Stocks are listed A–Z. Click a stock to open it on the main page.').classes('sub')
                    with ui.row().classes('items-center gap-2'):
                        widgets['ath_go'] = ui.button('Scan now', on_click=start_ath).props('unelevated color=green-9 no-caps')
                        ui.button('Overview', on_click=lambda: show_view(None)).props('flat color=grey no-caps')
                widgets['ath_status'] = ui.label('').classes('sub')
                widgets['ath_body'] = ui.html('').classes('scanbody')
                paint_ath()
                widgets['ath_body'].on('click', pick_stock, js_handler='(e) => { const n = e.target && e.target.closest ? e.target.closest("[data-sym]") : null; if (n) emit(n.getAttribute("data-sym")); }')
            widgets['paint_ath'] = paint_ath
            panel.set_visibility(False)
            hsscan = DESK_SCAN.setdefault('hs', {'tf': 'daily', 'rows': {}, 'at': {}, 'sel': None})
            hsstate = {'busy': False}
            def hs_tf_name():
                return dict(TFS).get(hsscan['tf'], 'Daily')
            def paint_hs_tf():
                for k, b in widgets.get('hs_tf', {}).items():
                    b.props(f"dense unelevated no-caps {tone_props(k == hsscan['tf'], 'pink-8')}")
            def hs_hide_chart():
                hsscan['sel'] = None
                widgets['hs_chartbox'].set_visibility(False)
            def paint_hs():
                body = widgets.get('hs_body')
                if body is None:
                    return
                rows = hsscan['rows'].get(hsscan['tf'])
                if rows is None:
                    hs_hide_chart()
                    body.set_content('<div class="empty">Press Scan now to look for inverse head &amp; shoulders patterns across the NIFTY 500.</div>')
                    widgets['hs_status'].set_text('')
                    return
                if not rows:
                    hs_hide_chart()
                elif hsscan.get('sel') not in {r['symbol'] for r in rows}:
                    hs_show(rows[0]['symbol'])
                    if hsscan.get('sel') == rows[0]['symbol']:
                        return
                    hs_hide_chart()
                body.set_content(hs_scanner_html(rows, hs_tf_name(), len(scan['frames']), hsscan.get('sel')))
                widgets['hs_status'].set_text(f"{hs_tf_name()} · {len(rows)} patterns · {hsscan['at'].get(hsscan['tf'], '')}")
            widgets['paint_hs'] = paint_hs
            def hs_select(e):
                sym = e.args[0] if isinstance(e.args, (list, tuple)) and e.args else e.args
                hs_show(sym, scroll=True)
            def hs_show(sym, scroll=False):
                rows = hsscan['rows'].get(hsscan['tf']) or []
                r = next((x for x in rows if x['symbol'] == sym), None)
                df = scan['frames'].get(sym)
                if r is None or df is None:
                    return
                try:
                    opt, legend = hs_chart(df, r, is_dark())
                except Exception as ex:
                    widgets['hs_status'].set_text(f'Chart failed for {sym}: {ex}')
                    return
                hsscan['sel'] = sym
                kind = 'Inverse head &amp; shoulders' if r['kind'] == 'ihs' else 'Head &amp; shoulders'
                state_txt = 'neckline touched' if r['triggered'] else 'forming'
                widgets['hs_title'].set_content(f'<div class="hstitle"><b>{sym}</b><span>{kind} · {state_txt} · {hs_tf_name()}</span></div>')
                bits = []
                for name, val, color, dash in legend:
                    v = f' <b class="num">{fmt(val)}</b>' if val is not None else ''
                    bits.append(f'<span><i style="border-top-color:{color};border-top-style:{dash}"></i>{name}{v}</span>')
                widgets['hs_legend'].set_content('<div class="chartlegend">' + ''.join(bits) + '</div>')
                widgets['hs_chart']._props['options'] = opt
                widgets['hs_chart'].update()
                widgets['hs_chartbox'].set_visibility(True)
                paint_hs()
                if scroll:
                    ui.run_javascript(f'document.getElementById("c{widgets["hs_chartbox"].id}").scrollIntoView({{behavior: "smooth", block: "start"}})')
            def hs_open_main():
                sym = hsscan.get('sel')
                if sym:
                    pick_stock(type('E', (), {'args': sym})())
            async def hs_compute():
                rows = await run.io_bound(collect_hs, scan['frames'], scan['names'], hsscan['tf'])
                hsscan['rows'][hsscan['tf']] = rows
                hsscan['at'][hsscan['tf']] = dt.datetime.now().strftime('%d %b %H:%M')
                paint_hs()
            async def start_hs():
                if hsstate['busy'] or scan['busy'] or sbscan['busy'] or bdpscan['busy']:
                    return
                hsstate['busy'] = True
                widgets['hs_go'].disable()
                lock_scans(True)
                status = widgets['hs_status']
                scan['stop'] = False
                try:
                    finished = await fill_frames(status)
                    if scan['frames']:
                        status.set_text(f'{hs_tf_name()} · Looking for inverse head & shoulders…')
                        await hs_compute()
                        if not finished:
                            status.set_text(status.text + ' · partial list')
                    else:
                        status.set_text('No stock data downloaded.')
                except Exception as ex:
                    status.set_text(f'{hs_tf_name()} · Scan failed: {ex}')
                finally:
                    hsstate['busy'] = False
                    scan['stop'] = False
                    widgets['hs_go'].enable()
                    lock_scans(False)
            async def pick_hs(tf):
                if hsstate['busy']:
                    return
                hsscan['tf'] = tf
                paint_hs_tf()
                if tf not in hsscan['rows'] and scan['frames']:
                    widgets['hs_status'].set_text(f'{hs_tf_name()} · Looking for inverse head & shoulders…')
                    hsstate['busy'] = True
                    try:
                        await hs_compute()
                    finally:
                        hsstate['busy'] = False
                else:
                    paint_hs()
            with ui.element('div').classes('scanwrap') as panel:
                widgets['hs_panel'] = panel
                with ui.element('div').classes('scanbar'):
                    with ui.column().classes('gap-0'):
                        ui.html('<h2>Inverse <span class="hsh">H&amp;S</span></h2>')
                        ui.label('Lists NIFTY 500 stocks showing an inverse head & shoulders, a bullish reversal: three troughs where the middle one (the head) is the lowest, after a fall. The neckline joins the two highs either side of the head. A pattern is triggered when price touches the neckline after the right shoulder; one where price falls below the head is dropped. A stock glows while its price is above the neckline (breakout). Target = neckline + pattern height, stop loss = right shoulder low. Stocks are listed A–Z. The candle chart above the list shows the selected stock with the pattern drawn on it; click any stock to switch the chart to it.').classes('sub')
                    with ui.row().classes('items-center gap-2'):
                        widgets['hs_go'] = ui.button('Scan now', on_click=start_hs).props('unelevated color=pink-8 no-caps')
                        ui.button('Overview', on_click=lambda: show_view(None)).props('flat color=grey no-caps')
                with ui.element('div').classes('pills'):
                    widgets['hs_tf'] = {}
                    for key, name in TFS:
                        def make_hs(k):
                            async def go():
                                await pick_hs(k)
                            return go
                        widgets['hs_tf'][key] = ui.button(name, on_click=make_hs(key)).props(f"dense unelevated no-caps {tone_props(key == hsscan['tf'], 'pink-8')}")
                widgets['hs_status'] = ui.label('').classes('sub')
                with ui.element('div').classes('hschartbox') as box:
                    widgets['hs_chartbox'] = box
                    with ui.row().classes('items-center justify-between w-full no-wrap'):
                        widgets['hs_title'] = ui.html('')
                        with ui.row().classes('items-center gap-1 no-wrap'):
                            ui.button('Open on main page', on_click=hs_open_main).props('flat dense no-caps color=pink-8')
                            ui.button(icon='close', on_click=hs_hide_chart).props('flat dense round color=grey')
                    widgets['hs_chart'] = ui.echart({'backgroundColor': 'transparent', 'series': []}).classes('w-full hschart')
                    widgets['hs_legend'] = ui.html('')
                box.set_visibility(False)
                widgets['hs_body'] = ui.html('').classes('scanbody')
                paint_hs()
                widgets['hs_body'].on('click', hs_select, js_handler='(e) => { const n = e.target && e.target.closest ? e.target.closest("[data-sym]") : null; if (n) emit(n.getAttribute("data-sym")); }')
            panel.set_visibility(False)
        def paint_chart():
            if 'chart' not in widgets:
                return
            rows = candle_rows(src)
            if not rows:
                widgets['chart'].set_visibility(False)
                widgets['chart_empty'].set_visibility(True)
                widgets['chart_legend'].set_content('')
                return
            widgets['chart'].set_visibility(True)
            widgets['chart_empty'].set_visibility(False)
            tf = state.get('chart_tf') or 'daily'
            levels = chart_level_specs(src, state['levels'].get(tf))
            ins_key = id(src.ins) if src.ins else None
            fresh = state.get('chart_ins') != ins_key
            if fresh:
                state['chart_zoom'] = None
                state['chart_ins'] = ins_key
            shown = chart_window(rows, state.get('chart_zoom'))
            lows = [r[3] for r in shown]
            highs = [r[4] for r in shown]
            lo, hi = (min(lows), max(highs))
            span = max(hi - lo, hi * 0.01, 1)
            y0, y1 = (lo - span * 0.08, hi + span * 0.1)
            near = [v for _, v, _, _ in levels if y0 - span * 0.5 <= v <= y1 + span * 0.5]
            if near:
                y0 = min(y0, min(near) - span * 0.04)
                y1 = max(y1, max(near) + span * 0.05)
            bits = []
            for name, val, color, dash in levels:
                place = '<em>above</em>' if val > y1 else '<em>below</em>' if val < y0 else ''
                bits.append(f'<span><i style="border-top-color:{color};border-top-style:{dash}"></i>{name} <b class="num">{fmt(val)}</b> {place}</span>')
            widgets['chart_legend'].set_content('<div class="chartlegend">' + ''.join(bits) + '</div>')
            if fresh or state.get('chart_zoom') is None:
                n = len(rows)
                start = 0 if n <= 120 else round(100 * (n - 120) / n, 2)
                state['chart_zoom'] = (start, 100)
            state['chart_echo'] = True
            widgets['chart']._props['options'] = chart_options(rows, levels, y0, y1, state['chart_zoom'], is_dark())
            widgets['chart'].update()
        def on_chart_zoom(e):
            if state.pop('chart_echo', False):
                return
            args = e.args if isinstance(e.args, dict) else {}
            batch = args.get('batch') if isinstance(args, dict) else None
            if batch:
                args = batch[0] or {}
            start, end = (args.get('start'), args.get('end'))
            if start is None or end is None:
                return
            prev = state.get('chart_zoom')
            nxt = (round(float(start), 2), round(float(end), 2))
            if prev and abs(prev[0] - nxt[0]) < 0.4 and abs(prev[1] - nxt[1]) < 0.4:
                return
            state['chart_zoom'] = nxt
            paint_chart()
        def set_chart_tf(key):
            state['chart_tf'] = key
            for k, b in widgets.get('cbtn', {}).items():
                on = k == key
                b.props(f"dense unelevated no-caps {table_tone(on)}")
            paint_chart()
        def apply_theme():
            dark = is_dark()
            if dark:
                dark_mode.enable()
            else:
                dark_mode.disable()
            ui.query('body').style('background:#0b1220' if dark else 'background:#f4f6f8')
            if widgets.get('tbtn'):
                apply_tables()
            for k, b in widgets.get('cbtn', {}).items():
                b.props(f"dense unelevated no-caps {table_tone(k == state.get('chart_tf', 'daily'))}")
            paint_tf()
            paint_sb_tf()
            paint_bdp_tf()
            btn = widgets.get('theme_btn')
            if btn:
                if dark:
                    btn.set_text('')
                    btn.props('outline no-caps dense color=grey-8 text-color=grey-4 icon=light_mode aria-label=Theme')
                else:
                    btn.set_text('')
                    btn.props('outline no-caps dense color=grey-8 text-color=grey-9 icon=dark_mode aria-label=Theme')
            selects = []
            if widgets.get('auto'):
                selects.append(widgets['auto'])
            selects.extend((widgets.get('sel') or {}).values())
            for sel in selects:
                if dark:
                    sel.props('dark')
                else:
                    sel.props(remove='dark')
        def toggle_theme():
            state['theme'] = 'light' if is_dark() else 'dark'
            prefs['theme'] = state['theme']
            save_prefs()
            apply_theme()
            paint_chart()
        with ui.element('div').classes('shell'):
            with ui.element('header').classes('menubar'):
                ui.html('<div class="brand">Scan Trigger<small>Developer view</small></div>')
                with ui.element('nav').classes('menunav'):
                    widgets['nav_over'] = ui.html('<div class="navitem on" role="button">Overview</div>')
                    widgets['nav_over'].on('click', lambda: show_view(None))
                    widgets['nav_scan'] = ui.button('Scanner Pro', on_click=lambda: show_view('scan')).props('flat no-caps dense').classes('navbtn scan')
                    widgets['nav_bdp'] = ui.button('BDP crossed', on_click=lambda: show_view('bdp')).props('flat no-caps dense').classes('navbtn bdp')
                    widgets['nav_sb'] = ui.button('SB scanner', on_click=lambda: show_view('sb')).props('flat no-caps dense').classes('navbtn sb')
                    widgets['nav_ath'] = ui.button('ATH crossed', on_click=lambda: show_view('ath')).props('flat no-caps dense').classes('navbtn ath')
                    widgets['nav_hs'] = ui.button('Inverse H&S', on_click=lambda: show_view('hs')).props('flat no-caps dense').classes('navbtn hs')
                widgets['brandsub'] = ui.label('Scanner Pro (CR/FR)').classes('menusub')
                with ui.element('div').classes('menuend'):
                    widgets['conn'] = ui.html('')
                    widgets['btnconn'] = ui.button('Connect', on_click=do_connect).props('unelevated color=primary no-caps dense text-color=white')
                    widgets['login'] = ui.button('Login', on_click=settings_dialog).props('flat no-caps dense color=grey-8').tooltip('Login details')
                    if AUTH_ENABLED:
                        ui.button(icon='logout', on_click=do_logout).props('flat dense round color=grey-8').tooltip(f"Signed in as {_who.get('name', '')} · Sign out")
                    widgets['theme_btn'] = ui.button(icon='dark_mode', on_click=toggle_theme).props('outline no-caps dense color=grey-8 text-color=grey-9 icon=dark_mode aria-label=Theme').classes('themebtn').tooltip('Switch between light and the original dark desk')
                    widgets['auto'] = ui.select(list(REFRESH_OPTS), value=prefs.get('auto_refresh', 'Auto · 30 sec'), on_change=lambda e: set_auto(e.value)).props('outlined dense options-dense').tooltip('Auto-refresh interval')
                    widgets['refresh'] = ui.button(icon='refresh', on_click=lambda: (setattr(dhan, 'last_error', ''), conn_render(), refresh_history(), refresh_ltp())).props('unelevated round color=primary dense text-color=white size=sm').tooltip('Refresh history + price')
            mount_scanners()
            with ui.element('div').classes('maincol') as maincol:
                widgets['maincol'] = maincol
                with ui.element('div').classes('card w-full band'):
                    widgets['sel'] = {}
                    with ui.element('div').classes('selrow'):
                        for g, lab in [('INDEX', f"INDEX  ·  NSE & BSE  ({len(opts['INDEX'])})"), ('STOCKS', f"STOCKS  ·  NSE  ({len(opts['STOCKS'])})"), ('FUTURES', f"FUTURES  ·  NSE & BSE  ({len(opts['FUTURES'])})"), ('COMMODITY', f"COMMODITY  ·  MCX  ({len(opts['COMMODITY'])})")]:
                            widgets['sel'][g] = ui.select(opts[g], label=lab, with_input=True, clearable=True, on_change=lambda e, g=g: select_instrument(g, e.value)).props('outlined dense')
                with ui.element('div').classes('card w-full band'):
                    with ui.element('div').classes('hero'):
                        with ui.element('div').classes('top'):
                            with ui.element('div').classes('ltpline'):
                                widgets['title'] = ui.label('Choose an instrument').classes('name')
                                widgets['sheet'] = ui.label('').classes('sub')
                                widgets['ltp'] = ui.label('').classes('lv num')
                                widgets['chg'] = ui.label('').classes('lc num')
                            with ui.element('div').classes('tsel'):
                                ui.html('<span class=\"lbl\">Tables</span>')
                                widgets['tbtn'] = {}
                                shown = set(prefs.get('tables_shown', [k for k, _ in TFS]))
                                for key, name in TFS:
                                    widgets['tbtn'][key] = ui.button(name, on_click=lambda e, k=key: toggle_table(k)).props(f"dense unelevated no-caps {table_tone(key in shown)}")
                                widgets['allbtn'] = ui.button('All', on_click=lambda: toggle_table('__all__')).props('dense flat no-caps color=grey-8')
                                widgets['nonebtn'] = ui.button('None', on_click=lambda: toggle_table('__none__')).props('dense flat no-caps color=grey-8')
                        widgets['tiles'] = ui.html('')
                with ui.element('div').classes('card w-full chartcard bleed'):
                    with ui.element('div').classes('charthead'):
                        with ui.column().classes('gap-0'):
                            ui.html('<h3>Chart</h3>')
                            ui.label('Daily candles. Scroll to zoom, drag to move. The lines follow the timeframe you pick.').classes('chartnote')
                        with ui.element('div').classes('tsel'):
                            ui.html('<span class="lbl">Levels</span>')
                            widgets['cbtn'] = {}
                            for key, name in TFS:
                                widgets['cbtn'][key] = ui.button(name, on_click=lambda e, k=key: set_chart_tf(k)).props(f"dense unelevated no-caps {table_tone(key == 'daily')}")
                    widgets['chart_legend'] = ui.html('')
                    widgets['chart_empty'] = ui.html('<div class="chartempty">Choose an instrument to open its chart.</div>')
                    widgets['chart'] = ui.echart({'backgroundColor': 'transparent', 'series': []}).classes('w-full pricechart')
                    widgets['chart'].on('chart:datazoom', on_chart_zoom)
                    widgets['chart'].set_visibility(False)
                widgets['cards'] = {}
                with ui.element('div').classes('grid2'):
                    for key, name in TFS:
                        with ui.element('div').classes('card w-full tcard') as card:
                            widgets['cards'][key] = card
                            with ui.element('div').classes('cardhead'):
                                head = ui.html(f'<h3>{name}</h3>')
                                meta = ui.html('')
                            table = ui.html('')
                            widgets[key] = {'head': head, 'meta': meta, 'table': table}
                            if key == 'daily':
                                ui.separator().classes('my-1')
                                widgets['adr'] = ui.html('')
                ui.html('<div class=\"legend foot\"><span title=\"the two cells nearest to the live price\"><i style=\"background:var(--hl)\"></i>nearest level below / above price</span><span title=\"grid cell closest to the BDP and to the WDP value\"><i style=\"background:#fff;box-shadow:inset 0 0 0 1.5px #101828\"></i>cell nearest to BDP / WDP</span><span title=\"BDP = previous High − 38.2% of range; highest of the last 2 periods\"><i style=\"background:var(--bdp)\"></i>BDP = High − 38.2% range</span><span title=\"WDP = previous Low + 38.2% of range; lowest of the last 2 periods\"><i style=\"background:var(--wdp)\"></i>WDP = Low + 38.2% range</span></div>').classes('w-full band')
        if view_store.get('view') in ('scan', 'bdp', 'sb', 'ath', 'hs'):
            try:  # a remembered view must never stop the page from loading
                show_view(view_store['view'])
            except Exception as exc:
                print(f'[view] could not reopen {view_store.get("view")!r}, showing Overview: {exc!r}', flush=True)
                set_view_pref('view', None)
                try:
                    show_view(None)
                except Exception:
                    pass
        apply_theme()
        def paint_clocks():
            now = dt.datetime.now(dt.timezone(dt.timedelta(hours=5, minutes=30)))
            session = sheet_date_for(now.date())
            widgets['gl'].set_content(f'<i></i><em>MUMBAI</em><strong>{now.strftime("%H %M")}</strong><span>GMT +5:30</span>')
            widgets['gc'].set_content('<i></i><em>DEVELOPED BY</em><strong>KAAVYA &amp; VISHAL GALA</strong>')
            widgets['gr'].set_content(f'<i></i><em>SESSION</em><strong>{session.strftime("%d %b").upper()}</strong><span>{session.strftime("%A").upper()}</span>')
        def try_gate():
            typed = (widgets['gatein'].value or '').strip()
            widgets['gatein'].set_value('')
            if typed == GATE_CODE:
                widgets['gatemsg'].set_text('')
                widgets['gate'].set_visibility(False)
            else:
                widgets['gatemsg'].set_text('ACCESS DENIED')
        with ui.element('div').classes('gate') as gate:
            widgets['gate'] = gate
            widgets['gl'] = ui.html('').classes('gclock l')
            widgets['gc'] = ui.html('').classes('gclock c credit')
            widgets['gr'] = ui.html('').classes('gclock r')
            ui.html('<div class="stage"><div class="plate"><div class="corners"><span></span><span></span><span></span><span></span></div><div class="eyebrow">CONTROLLED DESK</div><h1><span>Scan</span><span>Trigger</span></h1><div class="rule"></div></div></div>')
            ui.html('<div class="gprompt">ENTER PASSCODE</div>')
            widgets['gatein'] = ui.input(password=True, password_toggle_button=False).props('dark outlined dense autocomplete=off').on('keydown.enter', try_gate)
            widgets['gatemsg'] = ui.label('').classes('gdeny')
            ui.html('<div class="gfoot">RESTRICTED DESK</div>')
        if AUTH_ENABLED:
            gate.set_visibility(False)  # replaced by the name + password login above
        paint_clocks()
        ui.timer(30, paint_clocks)
        if not AUTH_ENABLED:
            ui.timer(0.4, lambda: widgets['gatein'].run_method('focus'), once=True)
        dhan.last_error = ''
        if dhan.h.get('access-token') or dhan.has_creds():
            dhan.ensure(allow_login=bool(cfg.get('auto_connect', True)))
        conn_render()
        apply_tables()
        if not dhan.ok():
            ui.notify('Not connected to Dhan' + (f': {dhan.last_error}' if dhan.last_error else '') + ' — index/stocks use Yahoo meanwhile; MCX needs Dhan.', type='warning', timeout=8000)
        ui.timer(600, keep_alive)
        nifty = next((i.label for i in state['groups']['INDEX'] if i.symbol.upper() in ['NIFTY 50', 'NIFTY']), None)
        if nifty:
            widgets['sel']['INDEX'].set_value(nifty)
        secs0 = REFRESH_OPTS.get(prefs.get('auto_refresh', 'Auto · 30 sec'), LTP_EVERY_SEC)
        widgets['ltp_timer'] = ui.timer(secs0 if secs0 > 0 else 30, refresh_ltp, active=secs0 > 0)
        ui.timer(HIST_EVERY_MIN * 60, refresh_history)
    def free_port(start):
        import socket
        for p in range(start, start + 20):
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s_:
                try:
                    s_.bind(('0.0.0.0', p))
                    return p
                except OSError:
                    pass
        return start
    import os
    web = bool(os.environ.get('PORT') or os.environ.get('WEB') or '--web' in sys.argv)
    native = (not web) and ('--native' in sys.argv or (FROZEN and '--browser' not in sys.argv))
    if web:
        port = int(os.environ.get('PORT', PORT))
        host = os.environ.get('HOST', '0.0.0.0')
    else:
        port = free_port(PORT)
        host = '127.0.0.1'
        if port != PORT:
            print(f'Port {PORT} busy — using {port}.')
    if native:
        from nicegui import app as _app
        _app.native.settings['ALLOW_DOWNLOADS'] = True
    ui.run(title='Scan Trigger · Developer view', storage_secret=storage_secret(), host=host, port=port, native=native, window_size=(1360, 900) if native else None, dark=False, reload=False, show=False if web else (not native))
def check():
    print('Loading scrip master…')
    g = build_instruments(load_scrip_master())
    for k, v in g.items():
        print(f'  {k:<10} {len(v):>6}   e.g. {[i.label for i in v[:3]]}')
    cfg = load_config()
    d = Dhan(cfg)
    d.ensure(allow_login='--login' in sys.argv)
    print('Dhan connected:', d.ok(), '|', d.client_name, '| error:', d.last_error or 'none')
    for line in d.log:
        print('   ', line)
    ins = next((i for i in g['INDEX'] if i.symbol.upper() in ['NIFTY 50', 'NIFTY']), g['INDEX'][0] if g['INDEX'] else None)
    if ins and d.ok():
            src = DataSource(d)
            src.ins = ins
            src.load_history()
            src.load_ltp()
            print(f"{ins.label}: {len(src.df)} daily bars, last {src.df.index[(-1)].date()} close {src.df['Close'].iloc[(-1)]:.2f}, LTP {src.ltp}")
            for k, L in src.levels(sheet_date_for(dt.date.today())).items():
                print(f'  {k:<11} anchor {L.anchor:>10.2f} range {L.rng:>8.2f} low {fmt(src.period_low(k))} FR {fmt(src.full_range(L))} CR {fmt(src.compulsory_range(L))}{(' (crossed)' if src.cr_crossed(L) else '')} BDP {fmt(L.bdp)} WDP {fmt(L.wdp)}')
if __name__ in {'__main__', '__mp_main__'}:
    import multiprocessing
    multiprocessing.freeze_support()
    if '--check' in sys.argv:
        check()
    else:
        main_ui()