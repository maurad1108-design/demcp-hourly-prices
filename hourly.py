import urllib.request, json, time
from mcp.server.fastmcp import FastMCP

mcp = FastMCP("hourly-prices", host="0.0.0.0", port=8080)
CACHE = {}
CACHE_TTL = 600
BASE = "https://min-api.cryptocompare.com/data/v2/histohour"

def _fetch(symbol, hours, quote="USD"):
    key = f"{symbol}-{quote}-{hours}"
    now = time.time()
    if key in CACHE and now - CACHE[key][0] < CACHE_TTL:
        return CACHE[key][1]
    url = f"{BASE}?fsym={symbol.upper()}&tsym={quote}&limit={hours}"
    with urllib.request.urlopen(url, timeout=30) as r:
        data = json.loads(r.read().decode())
    if data.get("Response") != "Success":
        raise ValueError(data.get("Message", "symbole absent de CryptoCompare"))
    out = [{
        "t": c["time"],
        "iso": time.strftime("%Y-%m-%dT%H", time.gmtime(c["time"])),
        "o": c["open"], "h": c["high"], "l": c["low"],
        "c": c["close"], "v": c.get("volumeto", 0)
    } for c in data["Data"]["Data"]]
    CACHE[key] = (now, out)
    return out

def _clamp(hours):
    return max(24, min(2000, int(hours)))

@mcp.tool()
def get_hourly_prices(symbol: str, hours: int = 720, quote: str = "USD") -> dict:
    """Bougies horaires OHLCV d'un symbole via CryptoCompare (gratuit, sans cle)."""
    try:
        c = _fetch(symbol, _clamp(hours), quote)
        return {"symbol": symbol.upper(), "count": len(c), "candles": c}
    except Exception as e:
        return {"error": f"{symbol}: {str(e)[:150]} ; reessayer ou repli web"}

@mcp.tool()
def get_hourly_batch(symbols: str, hours: int = 720, quote: str = "USD") -> dict:
    """Plusieurs symboles en un appel, separes par virgule ex. 'INJ,AKT,FET'."""
    out = {}
    for s in [x.strip() for x in symbols.split(",") if x.strip()][:12]:
        try:
            c = _fetch(s, _clamp(hours), quote)
            out[s.upper()] = {"count": len(c), "candles": c}
        except Exception as e:
            out[s.upper()] = {"error": str(e)[:150]}
    return {"hours": _clamp(hours), "batch": out}

def _rsi(closes, n=14):
    if len(closes) < n + 1: return None
    g = l = 0
    for i in range(1, n + 1):
        d = closes[i] - closes[i - 1]
        if d > 0: g += d
        else: l -= d
    ag, al = g / n, l / n
    for i in range(n + 1, len(closes)):
        d = closes[i] - closes[i - 1]
        ag = (ag * (n - 1) + max(d, 0)) / n
        al = (al * (n - 1) + max(-d, 0)) / n
    return round(100 - 100 / (1 + (100 if al == 0 else ag / al)), 1)

def _macd(closes):
    if len(closes) < 35: return None
    def ema(vals, n):
        k, e = 2 / (n + 1), vals[0]
        for v in vals[1:]: e = v * k + e * (1 - k)
        return e
    line = [c - ema(closes[:i + 1], 26) for i, c in enumerate(closes)] if False else None
    ka, kb = 2 / 13, 2 / 27
    a = b = closes[0]
    lines = []
    for c in closes:
        a = c * ka + a * (1 - ka); b = c * kb + b * (1 - kb)
        lines.append(a - b)
    ks = 2 / 10
    s = lines[0]
    sig = []
    for v in lines:
        s = v * ks + s * (1 - ks)
        sig.append(s)
    return {"macd": round(lines[-1], 6), "signal": round(sig[-1], 6), "bullish": lines[-1] > sig[-1]}

@mcp.tool()
def get_indicators(symbol: str, hours: int = 720, quote: str = "USD") -> dict:
    """RSI 14, MACD et volume relatif sur bougies horaires (dernieres valeurs)."""
    try:
        c = _fetch(symbol, _clamp(hours), quote)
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
            "change_24h_pct": round((closes[-1] / closes[-25] - 1) * 100, 2) if len(closes) >= 25 else None
        }
    except Exception as e:
        return {"error": f"{symbol}: {str(e)[:150]}"}

@mcp.tool()
def check_signal(symbol: str, rsi_buy: float = 30.0, quote: str = "USD") -> dict:
    """Verifie si la condition d'entree V1 (RSI 14 horaire sous le seuil) est remplie maintenant."""
    try:
        c = _fetch(symbol, 200, quote)
        r = _rsi([x["c"] for x in c])
        return {"symbol": symbol.upper(), "rsi14_h": r, "signal": bool(r is not None and r < rsi_buy)}
    except Exception as e:
        return {"error": f"{symbol}: {str(e)[:150]}"}

@mcp.tool()
def get_price_now(symbol: str, quote: str = "USD") -> dict:
    """Dernier prix horaire et variations 1 h / 24 h d'un symbole."""
    try:
        c = _fetch(symbol, 200, quote)
        closes = [x["c"] for x in c]
        return {
            "symbol": symbol.upper(), "price": closes[-1],
            "at": c[-1]["iso"],
            "chg_1h_pct": round((closes[-1] / closes[-2] - 1) * 100, 2),
            "chg_24h_pct": round((closes[-1] / closes[-25] - 1) * 100, 2)
        }
    except Exception as e:
        return {"error": f"{symbol}: {str(e)[:150]}"}

@mcp.tool()
def get_symbols(check: str = "INJ,AKT,ATOM,GRT,ANKR,FET,HYPE,ASTER,JASMY,ARB,SOL,RSR,IO,SYRUP,MLN,SNX,QNT") -> dict:
    """Verifie la couverture CryptoCompare d'une liste de symboles."""
    out = {}
    for s in [x.strip() for x in check.split(",") if x.strip()][:20]:
        try:
            c = _fetch(s, 48)
            out[s.upper()] = {"ok": True, "last": c[-1]["iso"] if c else None}
        except Exception as e:
            out[s.upper()] = {"ok": False, "error": str(e)[:80]}
    return {"coverage": out}

if __name__ == "__main__":
    mcp.run(transport="streamable-http")
