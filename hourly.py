import urllib.request, json, time
from mcp.server.fastmcp import FastMCP

mcp = FastMCP("hourly-prices", host="0.0.0.0", port=8080)
CACHE = {}
CACHE_TTL = 600

CG_IDS = {
    "INJ": "injective", "AKT": "akash-network", "ATOM": "cosmos", "GRT": "the-graph",
    "ANKR": "ankr", "FET": "artificial-superintelligence-alliance", "JASMY": "jasmycoin",
    "ARB": "arbitrum", "SOL": "solana", "RSR": "reserve-rights-token",
    "IO": "io-net", "HYPE": "hyperliquid", "BTC": "bitcoin", "ETH": "ethereum"
}

def _get(url, timeout=30):
    req = urllib.request.Request(url, headers={"User-Agent": "demcp-hourly/0.1"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())

def _fetch_binance(symbol, hours, interval="1h"):
    data = _get(f"https://api.binance.com/api/v3/klines?symbol={symbol.upper()}USDT&interval={interval}&limit={hours}")
    return [{
        "iso": time.strftime("%Y-%m-%dT%H" if interval == "1h" else "%Y-%m-%d", time.gmtime(c[0] / 1000)),
        "o": float(c[1]), "h": float(c[2]), "l": float(c[3]),
        "c": float(c[4]), "v": round(float(c[7]))
    } for c in data]

def _fetch_coingecko(symbol, hours):
    cid = CG_IDS.get(symbol.upper())
    if not cid:
        raise ValueError("id CoinGecko inconnu pour " + symbol)
    days = min(90, max(2, hours // 24 + 1))
    d = _get(f"https://api.coingecko.com/api/v3/coins/{cid}/market_chart?vs_currency=usd&days={days}")
    vols = {t: v for t, v in d.get("total_volumes", [])}
    out = []
    for t, p in d.get("prices", []):
        th = int(t / 1000 // 3600 * 3600)
        out.append({
            "iso": time.strftime("%Y-%m-%dT%H", time.gmtime(th)),
            "c": p, "v": round(vols.get(t, 0)), "o": None, "h": None, "l": None
        })
    seen = {}
    for c in out:
        seen.setdefault(c["iso"], c)
    return list(seen.values())[-hours:]

def _fetch(symbol, hours, quote="USD"):
    key = f"{symbol}-{hours}"
    now = time.time()
    if key in CACHE and now - CACHE[key][0] < CACHE_TTL:
        return CACHE[key][1]
    out = None
    try:
        out = _fetch_binance(symbol, hours)
    except Exception:
        out = None
    if not out:
        out = _fetch_coingecko(symbol, hours)
    CACHE[key] = (now, out)
    return out

def _clamp(hours):
    return max(24, min(2000, int(hours)))

@mcp.tool()
def get_hourly_prices(symbol: str, hours: int = 720) -> dict:
    """Bougies horaires OHLCV d'un symbole (Binance en priorite, repli CoinGecko)."""
    try:
        c = _fetch(symbol, _clamp(hours))
        return {"symbol": symbol.upper(), "count": len(c), "candles": c}
    except Exception as e:
        return {"error": f"{symbol}: {str(e)[:150]} ; reessayer ou repli web"}

@mcp.tool()
def get_hourly_batch(symbols: str, hours: int = 720) -> dict:
    """Plusieurs symboles en un appel, separes par virgule ex. 'INJ,AKT,FET'."""
    out = {}
    for s in [x.strip() for x in symbols.split(",") if x.strip()][:12]:
        try:
            c = _fetch(s, _clamp(hours))
            out[s.upper()] = {"count": len(c), "candles": c}
        except Exception as e:
            out[s.upper()] = {"error": str(e)[:150]}
    return {"hours": _clamp(hours), "batch": out}

def _rsi(closes, n=14):
    if len(closes) < n + 1:
        return None
    g = l = 0
    for i in range(1, n + 1):
        d = closes[i] - closes[i - 1]
        if d > 0:
            g += d
        else:
            l -= d
    ag, al = g / n, l / n
    for i in range(n + 1, len(closes)):
        d = closes[i] - closes[i - 1]
        ag = (ag * (n - 1) + max(d, 0)) / n
        al = (al * (n - 1) + max(-d, 0)) / n
    return round(100 - 100 / (1 + (100 if al == 0 else ag / al)), 1)

def _macd(closes):
    if len(closes) < 35:
        return None
    ka, kb = 2 / 13, 2 / 27
    a = b = closes[0]
    lines = []
    for c in closes:
        a = c * ka + a * (1 - ka)
        b = c * kb + b * (1 - kb)
        lines.append(a - b)
    ks = 2 / 10
    s = lines[0]
    sig = []
    for v in lines:
        s = v * ks + s * (1 - ks)
        sig.append(s)
    return {"macd": round(lines[-1], 6), "signal": round(sig[-1], 6), "bullish": lines[-1] > sig[-1]}

def _macd_hist(closes):
    """Histogramme MACD sur les 2 dernieres bougies, pour la regle d'entree (hist en hausse)."""
    if len(closes) < 36:
        return None
    ka, kb = 2 / 13, 2 / 27
    a = b = closes[0]
    lines = []
    for c in closes:
        a = c * ka + a * (1 - ka)
        b = c * kb + b * (1 - kb)
        lines.append(a - b)
    ks = 2 / 10
    s = lines[0]
    hist = []
    for v in lines:
        s = v * ks + s * (1 - ks)
        hist.append(v - s)
    return {"hist": round(hist[-1], 6), "hist_prev": round(hist[-2], 6),
            "hist_rising": hist[-1] > hist[-2]}

def _atr_pct(candles, n=14):
    """ATR n en pourcentage du dernier close. Necessite o/h/l (bougies Binance)."""
    if len(candles) < n + 1:
        return None
    trs = []
    for i in range(1, len(candles)):
        h, l, pc = candles[i]["h"], candles[i]["l"], candles[i - 1]["c"]
        if h is None or l is None:
            return None
        trs.append(max(h - l, abs(h - pc), abs(l - pc)))
    return round((sum(trs[-n:]) / n) / candles[-1]["c"] * 100, 2)

def _stoch_k(candles, n=14):
    """Stochastique %K n sur bougies horaires. Necessite h/l."""
    if len(candles) < n:
        return None
    win = candles[-n:]
    if any(c["h"] is None or c["l"] is None for c in win):
        return None
    hh = max(c["h"] for c in win)
    ll = min(c["l"] for c in win)
    if hh == ll:
        return 50.0
    return round(100 * (candles[-1]["c"] - ll) / (hh - ll), 1)

@mcp.tool()
def get_indicators(symbol: str, hours: int = 720) -> dict:
    """RSI 14, MACD, volume relatif, ATR 14 et stochastique 14 sur bougies horaires."""
    try:
        c = _fetch(symbol, _clamp(hours))
        closes = [x["c"] for x in c]
        vols = [x["v"] for x in c]
        avg30 = sum(vols[-50:-20]) / 30 if len(vols) >= 50 else None
        return {
            "symbol": symbol.upper(),
            "last_close": closes[-1],
            "rsi14_h": _rsi(closes),
            "rsi14_4h": _rsi(closes[-1::-4][::-1]),
            "macd": _macd(closes),
            "macd_hist": _macd_hist(closes),
            "vol_vs_avg30": round(vols[-1] / avg30, 2) if avg30 else None,
            "atr14_pct": _atr_pct(c),
            "stoch14_k": _stoch_k(c),
            "chg_24h_pct": round((closes[-1] / closes[-25] - 1) * 100, 2) if len(closes) >= 25 else None
        }
    except Exception as e:
        return {"error": f"{symbol}: {str(e)[:150]}"}

@mcp.tool()
def check_signal(symbol: str, rsi_buy: float = 30.0) -> dict:
    """Condition d'entree V1 (RSI 14 horaire sous le seuil) remplie maintenant ?"""
    try:
        c = _fetch(symbol, 200)
        r = _rsi([x["c"] for x in c])
        return {"symbol": symbol.upper(), "rsi14_h": r, "signal": bool(r is not None and r < rsi_buy)}
    except Exception as e:
        return {"error": f"{symbol}: {str(e)[:150]}"}

@mcp.tool()
def get_price_now(symbol: str) -> dict:
    """Dernier prix horaire et variations 1 h / 24 h d'un symbole."""
    try:
        c = _fetch(symbol, 200)
        closes = [x["c"] for x in c]
        return {
            "symbol": symbol.upper(), "price": closes[-1], "at": c[-1]["iso"],
            "chg_1h_pct": round((closes[-1] / closes[-2] - 1) * 100, 2),
            "chg_24h_pct": round((closes[-1] / closes[-25] - 1) * 100, 2)
        }
    except Exception as e:
        return {"error": f"{symbol}: {str(e)[:150]}"}

@mcp.tool()
def get_symbols(check: str = "INJ,AKT,ATOM,GRT,ANKR,FET,JASMY,ARB,SOL,RSR,IO,HYPE,SYRUP,MLN,SNX,QNT") -> dict:
    """Couverture d'une liste de symboles et source qui les fournit."""
    out = {}
    for s in [x.strip() for x in check.split(",") if x.strip()][:20]:
        try:
            c = _fetch(s, 48)
            src = "coingecko"
            try:
                _fetch_binance(s, 48)
                src = "binance"
            except Exception:
                pass
            out[s.upper()] = {"ok": True, "source": src, "last": c[-1]["iso"] if c else None}
        except Exception as e:
            out[s.upper()] = {"ok": False, "error": str(e)[:80]}
    return {"coverage": out}

@mcp.tool()
def get_market_regime() -> dict:
    """Regime de marche global base sur BTC : prix vs EMA 200 horaire + pente 24 h.
    Retourne regime = 'bull' (prix>EMA et pente>0) | 'bear' (prix<EMA et pente<0) | 'range'."""
    try:
        c = _fetch_binance("BTC", 300)
        if len(c) < 250:
            return {"error": f"donnees BTC insuffisantes ({len(c)} bougies)"}
        closes = [x["c"] for x in c]
        k = 2 / 201
        e = closes[0]
        emas = [e]
        for cl in closes[1:]:
            e = cl * k + e * (1 - k)
            emas.append(e)
        price, ema_now, ema_24h = closes[-1], emas[-1], emas[-25]
        slope = (ema_now - ema_24h) / ema_24h * 100
        if price > ema_now and slope > 0:
            regime = "bull"
        elif price < ema_now and slope < 0:
            regime = "bear"
        else:
            regime = "range"
        return {"regime": regime, "price": price,
                "ema200_h": round(ema_now, 2), "slope_24h_pct": round(slope, 3),
                "at": c[-1]["iso"]}
    except Exception as e:
        return {"error": f"BTC: {str(e)[:150]} ; reessayer ou repli web"}

@mcp.tool()
def get_regime_board() -> dict:
    """Boitier v2 : etat du regime journalier BTC avec hysteresis 3 clotures, bande range +/-3 %,
    anciennete du regime et zone grise. base du filtre de commutation du wallet d'essai."""
    try:
        c = _fetch_binance("BTC", 310, interval="1d")
        if len(c) < 210:
            return {"error": f"donnees BTC insuffisantes ({len(c)})"}
        closes = [x["c"] for x in c]
        k = 2 / 201
        e = closes[0]
        emas = [e]
        for cl in closes[1:]:
            e = cl * k + e * (1 - k)
            emas.append(e)
        cons = 0
        prev = ""
        confirmed = ""
        age = -1
        dev = 0.0
        grey = True
        for i in range(200, len(c)):
            dev = (closes[i] / emas[i] - 1) * 100
            raw = "range" if abs(dev) < 3 else ("bull" if dev > 0 else "bear")
            cons = cons + 1 if raw == prev else 1
            prev = raw
            if not confirmed:
                if cons >= 3:
                    confirmed = raw
                    age = 3
            elif raw != confirmed and cons >= 3:
                confirmed = raw
                age = 0
            elif raw == confirmed:
                age += 1
            grey = raw != confirmed
        return {
            "regime": confirmed, "grey": grey, "dev_pct": round(dev, 2),
            "age_days": age, "cable_entree_bull_ok": (not grey and confirmed == "bull" and age >= 5),
            "at": c[-1]["iso"]
        }
    except Exception as e:
        return {"error": f"BTC: {str(e)[:150]} ; reessayer ou repli web"}


@mcp.tool()
def get_daily_klines(symbol: str, days: int = 365) -> dict:
    """Bougies journalieres Binance (paire USDT) pour calibrage long terme. Max 1000 jours. Pas de repli CoinGecko."""
    d = max(30, min(1000, int(days)))
    try:
        c = _fetch_binance(symbol, d, interval="1d")
        return {"symbol": symbol.upper(), "days": len(c), "candles": c}
    except Exception as e:
        return {"error": f"{symbol}: {str(e)[:150]} ; paire {symbol.upper()}USDT inexistante sur Binance ou repli non disponible"}

if __name__ == "__main__":
    mcp.run(transport="streamable-http")

