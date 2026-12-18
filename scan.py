import json
import os
import sys
import time

import requests

# ---- Filtre ayarları ----
MARKET_CAP_MIN = 1_000_000_000
VOLUME_24H_MIN = 100_000_000
CHANGE_24H_MIN = 2
CHANGE_24H_MAX = 8
VOLUME_CHANGE_MIN = 10
COIN_LIMIT = 100
COOLDOWN_HOURS = 6
STATE_FILE = "state.json"

# ---- İşlem stratejisi ayarları ----
RSI_MIN = 50
RSI_MAX = 68
MAX_EXTENSION_ATR = 1.5
STOP_ATR_MULT = 1.5
MIN_RISK_PCT = 1.5
MAX_RISK_PCT = 5.0
TP_R = (1, 2, 3)
H1_CHANGE_MIN = -1.0
H1_CHANGE_MAX = 4.0

CMC_KEY = os.environ.get("CMC_API_KEY", "")
TG_TOKEN = os.environ.get("TELEGRAM_TOKEN", "")
TG_CHAT = os.environ.get("TELEGRAM_CHAT_ID", "")


def send_telegram(text):
    url = f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage"
    r = requests.post(
        url,
        json={"chat_id": TG_CHAT, "text": text, "disable_web_page_preview": True},
        timeout=30,
    )
    r.raise_for_status()


def fetch_coins():
    url = "https://pro-api.coinmarketcap.com/v1/cryptocurrency/listings/latest"
    params = {
        "start": 1,
        "limit": COIN_LIMIT,
        "convert": "USD",
        "sort": "volume_24h",
        "sort_dir": "desc",
        "market_cap_min": MARKET_CAP_MIN,
        "volume_24h_min": VOLUME_24H_MIN,
        "percent_change_24h_min": CHANGE_24H_MIN,
        "percent_change_24h_max": CHANGE_24H_MAX,
    }
    headers = {"X-CMC_PRO_API_KEY": CMC_KEY, "Accept": "application/json"}
    r = requests.get(url, params=params, headers=headers, timeout=30)
    r.raise_for_status()
    return r.json()["data"]


def fetch_candles(sym):
    try:
        r = requests.get(
            "https://data-api.binance.vision/api/v3/klines",
            params={"symbol": f"{sym}USDT", "interval": "1h", "limit": 120},
            timeout=15,
        )
        if r.status_code == 200:
            rows = r.json()[:-1]
            if len(rows) >= 60:
                return (
                    [float(x[2]) for x in rows],
                    [float(x[3]) for x in rows],
                    [float(x[4]) for x in rows],
                )
    except Exception:
        pass
    try:
        r = requests.get(
            "https://www.okx.com/api/v5/market/candles",
            params={"instId": f"{sym}-USDT", "bar": "1H", "limit": "120"},
            timeout=15,
        )
        data = r.json().get("data", [])
        rows = list(reversed(data))[:-1]
        if len(rows) >= 60:
            return (
                [float(x[2]) for x in rows],
                [float(x[3]) for x in rows],
                [float(x[4]) for x in rows],
            )
    except Exception:
        pass
    return None


def ema_series(values, period):
    k = 2 / (period + 1)
    out = [values[0]]
    for v in values[1:]:
        out.append(v * k + out[-1] * (1 - k))
    return out


def rsi(closes, period=14):
    gains, losses = [], []
    for i in range(1, len(closes)):
        d = closes[i] - closes[i - 1]
        gains.append(max(d, 0))
        losses.append(max(-d, 0))
    avg_g = sum(gains[:period]) / period
    avg_l = sum(losses[:period]) / period
    for i in range(period, len(gains)):
        avg_g = (avg_g * (period - 1) + gains[i]) / period
        avg_l = (avg_l * (period - 1) + losses[i]) / period
    if avg_l == 0:
        return 100.0
    return 100 - 100 / (1 + avg_g / avg_l)


def atr(highs, lows, closes, period=14):
    trs = []
    for i in range(1, len(closes)):
        trs.append(
            max(
                highs[i] - lows[i],
                abs(highs[i] - closes[i - 1]),
                abs(lows[i] - closes[i - 1]),
            )
        )
    a = sum(trs[:period]) / period
    for t in trs[period:]:
        a = (a * (period - 1) + t) / period
    return a


def macd_hist(closes):
    e12 = ema_series(closes, 12)
    e26 = ema_series(closes, 26)
    macd = [a - b for a, b in zip(e12, e26)]
    sig = ema_series(macd, 9)
    return macd[-1] - sig[-1]


def analyze(price, h1_change, candles):
    if candles is None:
        return {"go": False, "reasons": ["grafik verisi alınamadı"], "rsi": None, "e20": None}

    highs, lows, closes = candles
    e20 = ema_series(closes, 20)[-1]
    e50 = ema_series(closes, 50)[-1]
    r = rsi(closes)
    a = atr(highs, lows, closes)
    hist = macd_hist(closes)

    reasons = []
    if not (price > e20 > e50):
        reasons.append("trend yukarı değil (fiyat > EMA20 > EMA50 sağlanmıyor)")
    if r < RSI_MIN:
        reasons.append(f"RSI zayıf ({r:.0f})")
    if r > RSI_MAX:
        reasons.append(f"RSI aşırı alımda ({r:.0f})")
    if hist <= 0:
        reasons.append("MACD momentumu negatif")
    if a > 0 and (price - e20) / a > MAX_EXTENSION_ATR:
        reasons.append("fiyat ortalamadan çok uzaklaştı (kovalama riski)")
    if h1_change is not None:
        if h1_change > H1_CHANGE_MAX:
            reasons.append(f"son 1 saatte sert yükselmiş (%{h1_change:.1f})")
        if h1_change < H1_CHANGE_MIN:
            reasons.append(f"son 1 saatte geri düşüyor (%{h1_change:.1f})")

    risk = STOP_ATR_MULT * a
    risk_pct = risk / price * 100
    if risk_pct > MAX_RISK_PCT:
        reasons.append(f"oynaklık çok yüksek (stop mesafesi %{risk_pct:.1f})")
    if risk_pct < MIN_RISK_PCT:
        risk = price * MIN_RISK_PCT / 100
        risk_pct = MIN_RISK_PCT

    stop = price - risk
    tps = [price + risk * m for m in TP_R]
    return {
        "go": not reasons,
        "reasons": reasons,
        "rsi": r,
        "e20": e20,
        "entry": price,
        "stop": stop,
        "risk_pct": risk_pct,
        "tps": tps,
    }


def fp(x):
    if x >= 100:
        return f"{x:,.2f}"
    if x >= 1:
        return f"{x:,.3f}"
    if x >= 0.01:
        return f"{x:.5f}"
    return f"{x:.8f}"


def fmt_money(x):
    if x >= 1e9:
        return f"{x / 1e9:.2f}B $"
    return f"{x / 1e6:.0f}M $"


def build_message(coin, q, vol_change, res):
    price = q["price"]
    h1 = q.get("percent_change_1h")
    h1_txt = f"%{h1:.2f}" if h1 is not None else "-"
    rsi_txt = f"{res['rsi']:.0f}" if res.get("rsi") is not None else "-"
    head = "✅" if res["go"] else "⛔"
    verdict = "İŞLEME GİR" if res["go"] else "İŞLEME GİRME"

    lines = [
        f"{head} {coin['name']} ({coin['symbol']}) - {verdict}",
        f"Fiyat: {fp(price)} $",
        f"24s: %{q['percent_change_24h']:.2f} | 1s: {h1_txt} | RSI(1s): {rsi_txt}",
        f"Hacim: {fmt_money(q['volume_24h'])} (değişim %{vol_change:.0f})",
        "",
    ]

    if res["go"]:
        entry, stop, tps = res["entry"], res["stop"], res["tps"]
        rp = res["risk_pct"]
        lines += [
            "🎯 İşlem planı",
            f"Giriş: {fp(entry)} $",
            f"Stop-loss: {fp(stop)} $ (-%{rp:.1f})",
            f"TP1: {fp(tps[0])} $ (+%{rp * TP_R[0]:.1f}) -> pozisyonun %40'ını sat, stop'u girişe çek",
            f"TP2: {fp(tps[1])} $ (+%{rp * TP_R[1]:.1f}) -> %40'ını sat",
            f"TP3: {fp(tps[2])} $ (+%{rp * TP_R[2]:.1f}) -> kalanı sat, işlemden çık",
            f"Risk/ödül: 1:{TP_R[-1]}",
            "Stop'a gelirse tamamını kapat.",
        ]
    else:
        lines.append("Girmeme nedenleri:")
        for r in res["reasons"]:
            lines.append(f"- {r}")
        e20 = res.get("e20")
        if e20 and price > e20:
            lines.append(f"İzleme seviyesi (EMA20): {fp(e20)} $")

    lines += [
        "",
        f"https://coinmarketcap.com/currencies/{coin['slug']}/",
        "Yatırım tavsiyesi değildir.",
    ]
    return "\n".join(lines)


def load_state():
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            raw = json.load(f)
    except Exception:
        return {}
    state = {}
    for k, v in raw.items():
        if isinstance(v, dict):
            state[k] = v
        else:
            state[k] = {"t": v, "go": False}
    return state


def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)


def main():
    if "--test" in sys.argv:
        send_telegram("✅ Coin Tarayıcı çalışıyor. Test mesajı.")
        return

    now = time.time()
    state = load_state()
    cooldown = COOLDOWN_HOURS * 3600

    items = []
    for coin in fetch_coins():
        q = coin["quote"]["USD"]
        vol_change = q.get("volume_change_24h")
        if vol_change is None or vol_change < VOLUME_CHANGE_MIN:
            continue
        sym = coin["symbol"]
        res = analyze(q["price"], q.get("percent_change_1h"), fetch_candles(sym))
        prev = state.get(sym)
        if prev and now - prev["t"] < cooldown and not (res["go"] and not prev["go"]):
            continue
        state[sym] = {"t": now, "go": res["go"]}
        items.append((res["go"], build_message(coin, q, vol_change, res)))

    items.sort(key=lambda x: not x[0])
    for _, msg in items:
        send_telegram(msg)

    state = {k: v for k, v in state.items() if now - v["t"] < cooldown * 4}
    save_state(state)


if __name__ == "__main__":
    main()
