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

def _fetch_binance(symbol, hours):
    data = _get(f"https://api.binance.com/api/v3/klines?symbol={symbol.upper()}USDT&interval=1h&limit={hours}")
    return [{
        "iso": time.strftime("%Y-%m-%dT%H", time.gmtime(c[0] / 1000)),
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

@mcp.tool()
def get_indicators(symbol: str, hours: int = 720) -> dict:
    """RSI 14, MACD et volume relatif sur bougies horaires (dernieres valeurs)."""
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
            "vol_vs_avg30": round(vols[-1] / avg30, 2) if avg30 else None,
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

if __name__ == "__main__":
    mcp.run(transport="streamable-http")
