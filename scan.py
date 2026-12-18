import json
import os
import sys
import time

import requests

MARKET_CAP_MIN = 1_000_000_000
VOLUME_24H_MIN = 100_000_000
CHANGE_24H_MIN = 2
CHANGE_24H_MAX = 8
VOLUME_CHANGE_MIN = 10
COIN_LIMIT = 100
COOLDOWN_HOURS = 6
STATE_FILE = "state.json"

CMC_KEY = os.environ["CMC_API_KEY"]
TG_TOKEN = os.environ["TELEGRAM_TOKEN"]
TG_CHAT = os.environ["TELEGRAM_CHAT_ID"]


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


def load_state():
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_state(state):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=2)


def fmt_money(x):
    if x >= 1e9:
        return f"{x / 1e9:.2f}B $"
    return f"{x / 1e6:.0f}M $"


def main():
    if "--test" in sys.argv:
        send_telegram("✅ Coin Tarayıcı çalışıyor. Test mesajı.")
        return

    now = time.time()
    state = load_state()
    cooldown = COOLDOWN_HOURS * 3600

    lines = []
    for coin in fetch_coins():
        q = coin["quote"]["USD"]
        vol_change = q.get("volume_change_24h")
        if vol_change is None or vol_change < VOLUME_CHANGE_MIN:
            continue
        sym = coin["symbol"]
        if now - state.get(sym, 0) < cooldown:
            continue
        state[sym] = now
        price = q["price"]
        price_txt = f"{price:,.2f}" if price >= 1 else f"{price:.6f}"
        lines.append(
            f"{coin['name']} ({sym})\n"
            f"Fiyat: {price_txt} $\n"
            f"24s değişim: %{q['percent_change_24h']:.2f}\n"
            f"Hacim: {fmt_money(q['volume_24h'])} (değişim %{vol_change:.0f})\n"
            f"https://coinmarketcap.com/currencies/{coin['slug']}/"
        )

    if lines:
        send_telegram("📈 Filtreye uyan yeni coinler:\n\n" + "\n\n".join(lines))

    state = {k: v for k, v in state.items() if now - v < cooldown * 4}
    save_state(state)


if __name__ == "__main__":
    main()
