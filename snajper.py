import html
import json
import os
import random
import re
import time
from pathlib import Path
import requests
from curl_cffi import requests as cffi_requests

WEBHOOK_LOCAL = os.environ["DISCORD_WEBHOOK"].strip()
WEBHOOK_DELIVERY = os.environ.get("DISCORD_WEBHOOK_DELIVERY", "").strip() or WEBHOOK_LOCAL
SEEN_FILE = Path("seen.json")

MAX_ALERTS_PER_SCAN = 10
LOOP_DURATION_SECONDS = 810  # 13,5 minuty skanowania w jednej turze
MIN_SLEEP = 60               # minimalna przerwa miedzy skanami (sekundy)
MAX_SLEEP = 75               # maksymalna przerwa miedzy skanami (sekundy)

FETCH_QUERIES = [
    "iphone 12",
    "iphone 13",
    "iphone 14",
    "iphone 15",
    "iphone 16",
    "iphone 17",
    "iphone air",
    "iphone 18",
]

MODELS = {
    # Seria 12
    "iPhone 12": (250, 450),
    "iPhone 12 mini": (250, 400),
    "iPhone 12 Pro": (350, 550),
    "iPhone 12 Pro Max": (400, 650),
    # Seria 13
    "iPhone 13": (350, 550),
    "iPhone 13 mini": (350, 550),
    "iPhone 13 Pro": (500, 800),
    "iPhone 13 Pro Max": (550, 900),
    # Seria 14
    "iPhone 14": (400, 650),
    "iPhone 14 Plus": (450, 750),
    "iPhone 14 Pro": (600, 1000),
    "iPhone 14 Pro Max": (700, 1150),
    # Seria 15
    "iPhone 15": (700, 1150),
    "iPhone 15 Plus": (750, 1250),
    "iPhone 15 Pro": (900, 1500),
    "iPhone 15 Pro Max": (1000, 1700),
    # Seria 16
    "iPhone 16e": (750, 1200),
    "iPhone 16": (1000, 1600),
    "iPhone 16 Plus": (1050, 1700),
    "iPhone 16 Pro": (1300, 2100),
    "iPhone 16 Pro Max": (1500, 2400),
    # Seria 17 / Air / 18
    "iPhone 17e": (950, 1500),
    "iPhone 17": (1400, 2200),
    "iPhone Air": (1500, 2300),
    "iPhone 17 Pro": (1800, 2800),
    "iPhone 17 Pro Max": (2000, 3100),
    "iPhone 18 Pro": (2200, 3400),
    "iPhone 18 Pro Max": (2500, 3800),
}

TITLE_BLACKLIST = [
    "etui", "case", "szkło", "szklo", "folia", "pudełko", "pudelko",
    "ładowark", "ladowark", "kabel", "obudow", "korpus", "ekran",
    "wyświetlacz", "wyswietlacz", "bateria", "uszkodzon", "zbity", "zbita",
    "pęknięt", "pekniet", "rozbit", "blokad", "icloud", "części", "czesci",
    "skup", "kupię", "kupie", "zamian", "raty", "lombard", "zamiennik",
    "replika", "podrób", "podrob",
]

DESC_BLACKLIST = [
    "na części", "na czesci", "blokada icloud", "zablokowany",
    "nie działa face id", "face id nie działa", "brak face id", "bez face id",
    "nie działa true tone", "brak true tone", "nie włącza się", "nie wlacza sie",
    "pęknięty ekran", "pekniety ekran", "rozbity ekran", "zbita szybka",
    "pęknięta szybka", "zbite plecki", "pęknięte plecki", "lombard",
    "blokada ratalna", "nie czyta karty", "simlock", "zielona linia",
    "zielona plamka", "plama na ekranie", "plamka na ekranie", "czarna plama",
    "wypalony ekran", "rozlany ekran", "ekran rozlany", "pasek na ekranie",
    "paski na ekranie", "linia na ekranie", "linie na ekranie",
    "wygięta obudowa", "wygieta obudowa", "wygięty", "wygiety",
    "tryb odzyskiwania", "recovery mode", "pod naprawę", "pod naprawe",
    "do naprawy", "jako uszkodzony", "jako uszkodzone", "stan uszkodzony",
    "uszkodzona płyta", "uszkodzona plyta", "nie działa dotyk", "nie dziala dotyk",
    "brak zasięgu", "brak zasiegu", "nie ładuje", "nie laduje",
]

PICKUP_ONLY_PHRASES = [
    "tylko odbiór", "tylko odbior", "wyłącznie odbiór", "wylacznie odbior",
    "nie wysyłam", "nie wysylam", "bez wysyłki", "bez wysylki",
]

NEARBY_CITIES = [
    "warszawa", "piaseczno", "konstancin", "pruszków", "pruszkow",
    "marki", "ząbki", "zabki", "józefów", "jozefow", "otwock",
    "lesznowola", "góra kalwaria", "gora kalwaria", "legionowo",
]


def load_seen():
    if SEEN_FILE.exists():
        return json.loads(SEEN_FILE.read_text(encoding="utf-8"))
    return []


def save_seen(seen_list):
    SEEN_FILE.write_text(json.dumps(seen_list[-4000:]), encoding="utf-8")


def clean_text(raw):
    if not raw:
        return ""
    text = html.unescape(str(raw))
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def is_damaged_param(offer):
    for p in offer.get("params") or []:
        if not isinstance(p, dict):
            continue
        key = str(p.get("key") or "").lower()
        name = str(p.get("name") or "").lower()
        if key in ("state", "stan") or "stan" in name:
            val = p.get("value")
            parts = [str(p.get("normalizedValue") or "")]
            if isinstance(val, dict):
                parts.extend([str(val.get("key") or ""), str(val.get("label") or "")])
            else:
                parts.append(str(val or ""))
            joined = " ".join(parts).lower()
            if "damaged" in joined or "uszkodzon" in joined:
                return True
    return False


def detect_model(title_l):
    if "iphone" not in title_l:
        return None

    if re.search(r"iphone\s*(?:17\s*)?air\b", title_l):
        return "iPhone Air"

    m_e = re.search(r"iphone\s*(16|17)\s*e\b", title_l)
    if m_e:
        return f"iPhone {m_e.group(1)}e"

    m_gen = re.search(r"iphone\s*(1[2-8])(?!\d)", title_l)
    if not m_gen:
        return None
    gen = m_gen.group(1)

    if re.search(r"(?:(?:1[2-8]|\b)pro\s*max\b|1[2-8]\s*pm\b)", title_l):
        return f"iPhone {gen} Pro Max"
    if re.search(r"(?:1[2-8]|\b)pro\b", title_l):
        return f"iPhone {gen} Pro"
    if re.search(r"(?:1[2-8]|\b)plus\b", title_l):
        return f"iPhone {gen} Plus"
    if re.search(r"(?:1[2-8]|\b)mini\b", title_l):
        return f"iPhone {gen} mini"
    return f"iPhone {gen}"


def extract_specs(title, desc):
    combined = f"{title} {desc}"

    storage = "Nie podano"
    m_gb = re.search(r"\b(64|128|256|512)\s*gb\b", combined, re.IGNORECASE)
    m_tb = re.search(r"\b(1|2)\s*tb\b", combined, re.IGNORECASE)
    if m_gb:
        storage = f"{m_gb.group(1)} GB"
    elif m_tb:
        storage = f"{m_tb.group(1)} TB"

    battery = "Nie podano"
    patterns = [
        r"(?:bateria|kondycja|stan baterii|bh|battery)[^\d]{0,18}(\d{2,3})\s*%",
        r"(\d{2,3})\s*%\s*(?:baterii|bateria|kondycji|kondycja|bh)",
        r"\b(7\d|8\d|9\d|100)\s*%",
    ]
    for pat in patterns:
        m_bat = re.search(pat, combined, re.IGNORECASE)
        if m_bat:
            val = int(m_bat.group(1))
            if 50 <= val <= 100:
                battery = f"{val}%"
                break

    return storage, battery


def parse_prerendered_ads(html_text):
    marker = "window.__PRERENDERED_STATE__"
    idx = html_text.find(marker)
    if idx == -1:
        return None
    eq = html_text.find("=", idx)
    if eq == -1:
        return None
    pos = eq + 1
    while pos < len(html_text) and html_text[pos] in " \t\r\n":
        pos += 1
    raw_val, _ = json.JSONDecoder().raw_decode(html_text, pos)
    state = json.loads(raw_val) if isinstance(raw_val, str) else raw_val
    if not isinstance(state, dict):
        return None
    return (((state.get("listing") or {}).get("listing") or {}).get("ads")) or []


def fetch_offers(session, query):
    api_err = ""
    try:
        r = cffi_requests.get(
            "https://www.olx.pl/api/v1/offers/",
            params={
                "offset": 0,
                "limit": 50,
                "query": query,
                "sort_by": "created_at:desc",
            },
            headers={
                "Accept": "application/json",
                "Accept-Language": "pl-PL,pl;q=0.9",
            },
            impersonate="chrome",
            timeout=20,
        )
        if r.status_code == 200:
            return r.json().get("data") or [], None
        api_err = f"API {r.status_code}"
    except Exception as e:
        api_err = f"API err: {str(e)[:40]}"

    slug = query.strip().lower().replace(" ", "-")
    web_url = f"https://www.olx.pl/elektronika/telefony/q-{slug}/?search%5Border%5D=created_at:desc"
    try:
        r2 = session.get(web_url, timeout=20)
        if r2.status_code == 200:
            ads = parse_prerendered_ads(r2.text)
            if ads is not None:
                return ads, None
            return [], f"{query}: {api_err} | WWW 200 (brak JSON)"
        return [], f"{query}: {api_err} | WWW {r2.status_code}"
    except Exception as e:
        return [], f"{query}: {api_err} | WWW err: {str(e)[:40]}"


def get_price(offer):
    for p in offer.get("params") or []:
        if isinstance(p, dict) and p.get("key") == "price":
            val = p.get("value") or {}
            if isinstance(val, dict) and val.get("value") is not None:
                return float(val["value"]), val.get("label", f"{val['value']} zł"), bool(val.get("negotiable"))
    pr = offer.get("price")
    if isinstance(pr, dict):
        reg = pr.get("regularPrice") or pr
        val = reg.get("value")
        if val is not None:
            label = pr.get("displayValue") or f"{int(val)} zł"
            neg = bool(reg.get("negotiable") or pr.get("negotiable"))
            return float(val), label, neg
    return None, "", False


def get_city(offer):
    loc = offer.get("location") or {}
    if isinstance(loc, dict):
        if loc.get("cityName"):
            return str(loc["cityName"])
        city = loc.get("city")
        if isinstance(city, dict) and city.get("name"):
            return str(city["name"])
    return "Nieznane"


def has_delivery(offer):
    if offer.get("isDeliveryEnabled"):
        return True
    deliv = offer.get("delivery") or {}
    if isinstance(deliv, dict):
        if (deliv.get("rock") or {}).get("active"):
            return True
        if deliv.get("isActive"):
            return True
    safedeal = offer.get("safedeal") or {}
    if isinstance(safedeal, dict) and safedeal.get("isActive"):
        return True
    return False


def get_thumb(offer):
    photos = offer.get("photos") or []
    if not photos:
        return None
    first = photos[0]
    if isinstance(first, str):
        return first.replace("{width}x{height}", "600x600")
    if isinstance(first, dict) and first.get("link"):
        return first["link"].replace("{width}x{height}", "600x600")
    return None


def send_discord(webhook_url, payload):
    r = requests.post(webhook_url, json=payload, timeout=15)
    r.raise_for_status()
    time.sleep(1.2)


def scan_once(session, seen_set, new_ids):
    sent_count = 0
    errors = []

    for query in FETCH_QUERIES:
        offers, err = fetch_offers(session, query)
        time.sleep(1.0)
        if err:
            errors.append(err)
            continue

        for offer in offers:
            oid = str(offer.get("id", ""))
            if not oid or oid in seen_set:
                continue

            title = clean_text(offer.get("title"))
            desc = clean_text(offer.get("description"))
            title_l = title.lower()
            desc_l = desc.lower()
            full_l = f"{title_l} {desc_l}"

            model_name = detect_model(title_l)
            if not model_name or model_name not in MODELS:
                continue

            seen_set.add(oid)
            new_ids.append(oid)

            if offer.get("business") or offer.get("isBusiness"):
                continue
            if is_damaged_param(offer):
                continue
            if any(w in title_l for w in TITLE_BLACKLIST):
                continue
            if any(w in desc_l for w in DESC_BLACKLIST):
                continue

            min_price, max_price = MODELS[model_name]
            price, price_label, negotiable = get_price(offer)
            if price is None or not (min_price <= price <= max_price):
                continue

            city = get_city(offer)
            delivery = has_delivery(offer)
            is_nearby = any(k in city.lower() for k in NEARBY_CITIES)

            if not is_nearby:
                if not delivery:
                    continue
                if any(p in full_l for p in PICKUP_ONLY_PHRASES):
                    continue

            if sent_count >= MAX_ALERTS_PER_SCAN:
                continue

            storage, battery = extract_specs(title, desc)
            short_desc = (desc[:220] + "...") if len(desc) > 220 else (desc or "Brak opisu")

            badge = "📍 BLISKO (Odbiór!)" if is_nearby else "📦 Przesyłka OLX"
            neg_txt = " (do negocjacji)" if negotiable else ""

            url = offer.get("url") or ""
            if url.startswith("/"):
                url = "https://www.olx.pl" + url

            thumb = get_thumb(offer)
            embed = {
                "title": title,
                "url": url,
                "description": f"*{short_desc}*",
                "color": 0x10B981 if is_nearby else 0x3B82F6,
                "fields": [
                    {"name": "Cena", "value": f"**{price_label}**{neg_txt}", "inline": True},
                    {"name": "Bateria / Pamięć", "value": f"🔋 {battery} • 💾 {storage}", "inline": True},
                    {"name": "Miasto / Opcja", "value": f"{city} • {badge}", "inline": False},
                ],
                "footer": {"text": f"iStawka Snajper • {model_name}"},
            }
            if thumb:
                embed["thumbnail"] = {"url": thumb}

            payload = {"embeds": [embed]}
            if is_nearby:
                payload["content"] = "@everyone 📍 **Lokalna okazja w zasięgu odbioru!**"

            target_webhook = WEBHOOK_LOCAL if is_nearby else WEBHOOK_DELIVERY
            send_discord(target_webhook, payload)
            sent_count += 1

    return sent_count, errors


def main():
    seen_list = load_seen()
    seen_set = set(seen_list)
    new_ids = []
    session = cffi_requests.Session(impersonate="chrome")

    start_time = time.time()
    iteration = 0

    while True:
        iteration += 1
        sent, errors = scan_once(session, seen_set, new_ids)
        print(f"[Skan #{iteration}] Wysłano alertów: {sent} | Błędy: {len(errors)}")
        if errors:
            print("Błędy OLX:", errors[:3])

        if new_ids:
            seen_list.extend(new_ids)
            new_ids.clear()
            save_seen(seen_list)

        elapsed = time.time() - start_time
        sleep_time = random.randint(MIN_SLEEP, MAX_SLEEP)
        if elapsed + sleep_time >= LOOP_DURATION_SECONDS:
            print(f"Koniec tury po {int(elapsed)}s ({iteration} skanów).")
            break

        time.sleep(sleep_time)


if __name__ == "__main__":
    main()
