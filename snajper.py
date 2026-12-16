import html
import json
import os
import re
import time
from pathlib import Path
import requests
from curl_cffi import requests as cffi_requests

WEBHOOK_URL = os.environ["DISCORD_WEBHOOK"].strip()
SEEN_FILE = Path("seen.json")

# Twoje limity zakupu (tylko ogloszenia prywatne)
# Wskazowka: podnies max_price o 150-250 zl, jesli chcesz lapac sztuki do negocjacji
SEARCHES = [
    {"name": "iPhone 14", "query": "iphone 14", "must_have": "iphone 14", "exclude_title": ["pro", "plus", "max"], "min_price": 400, "max_price": 650},
    {"name": "iPhone 14 Pro", "query": "iphone 14 pro", "must_have": "iphone 14 pro", "exclude_title": ["max"], "min_price": 600, "max_price": 1000},
    {"name": "iPhone 15", "query": "iphone 15", "must_have": "iphone 15", "exclude_title": ["pro", "plus", "max"], "min_price": 700, "max_price": 1150},
]

TITLE_BLACKLIST = [
    "etui", "case", "szkło", "szklo", "folia", "pudełko", "pudelko",
    "ładowark", "ladowark", "kabel", "obudow", "korpus", "ekran",
    "wyświetlacz", "wyswietlacz", "bateria", "uszkodzon", "zbity", "zbita",
    "pęknięt", "pekniet", "rozbit", "blokad", "icloud", "części", "czesci",
    "skup", "kupię", "kupie", "zamian", "raty", "lombard", "zamiennik",
]

DESC_BLACKLIST = [
    "na części", "na czesci", "blokada icloud", "zablokowany",
    "nie działa face id", "face id nie działa", "brak face id", "bez face id",
    "nie działa true tone", "brak true tone", "nie włącza się", "nie wlacza sie",
    "pęknięty ekran", "pekniety ekran", "rozbity ekran", "zbita szybka",
    "pęknięta szybka", "zbite plecki", "pęknięte plecki", "lombard",
    "blokada ratalna", "nie czyta karty", "simlock", "zielona linia",
    "plama na ekranie", "wypalony ekran",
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
    SEEN_FILE.write_text(json.dumps(seen_list[-1500:]), encoding="utf-8")


def clean_text(raw):
    if not raw:
        return ""
    text = html.unescape(str(raw))
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def extract_specs(title, desc):
    combined = f"{title} {desc}"

    # Pojemnosc pamieci
    storage = "Nie podano"
    m_gb = re.search(r"\b(64|128|256|512)\s*gb\b", combined, re.IGNORECASE)
    m_tb = re.search(r"\b(1|2)\s*tb\b", combined, re.IGNORECASE)
    if m_gb:
        storage = f"{m_gb.group(1)} GB"
    elif m_tb:
        storage = f"{m_tb.group(1)} TB"

    # Kondycja baterii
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


def fetch_offers(session, rule):
    api_err = ""
    try:
        r = cffi_requests.get(
            "https://www.olx.pl/api/v1/offers/",
            params={
                "offset": 0,
                "limit": 40,
                "query": rule["query"],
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

    slug = rule["query"].strip().lower().replace(" ", "-")
    web_url = f"https://www.olx.pl/elektronika/telefony/q-{slug}/?search%5Border%5D=created_at:desc"
    try:
        r2 = session.get(web_url, timeout=20)
        if r2.status_code == 200:
            ads = parse_prerendered_ads(r2.text)
            if ads is not None:
                return ads, None
            return [], f"{rule['name']}: {api_err} | WWW 200 (brak JSON)"
        return [], f"{rule['name']}: {api_err} | WWW {r2.status_code}"
    except Exception as e:
        return [], f"{rule['name']}: {api_err} | WWW err: {str(e)[:40]}"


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


def send_discord(payload):
    r = requests.post(WEBHOOK_URL, json=payload, timeout=15)
    r.raise_for_status()
    time.sleep(1.2)


def main():
    seen_list = load_seen()
    first_run = len(seen_list) == 0
    seen_set = set(seen_list)
    new_ids = []
    sent_count = 0
    errors = []

    session = cffi_requests.Session(impersonate="chrome")

    for rule in SEARCHES:
        offers, err = fetch_offers(session, rule)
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

            if rule["must_have"] not in title_l:
                continue
            if any(w in title_l for w in rule["exclude_title"]):
                continue

            seen_set.add(oid)
            new_ids.append(oid)

            if offer.get("business") or offer.get("isBusiness"):
                continue
            if any(w in title_l for w in TITLE_BLACKLIST):
                continue
            if any(w in desc_l for w in DESC_BLACKLIST):
                continue

            price, price_label, negotiable = get_price(offer)
            if price is None or not (rule["min_price"] <= price <= rule["max_price"]):
                continue

            city = get_city(offer)
            delivery = has_delivery(offer)
            is_nearby = any(k in city.lower() for k in NEARBY_CITIES)

            # Odrzuc dalekie oferty bez Przesylki OLX lub z zakazem wysylki
            if not is_nearby:
                if not delivery:
                    continue
                if any(p in full_l for p in PICKUP_ONLY_PHRASES):
                    continue

            if first_run and sent_count >= 3:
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
                "footer": {"text": f"iStawka Snajper • {rule['name']}"},
            }
            if thumb:
                embed["thumbnail"] = {"url": thumb}

            payload = {"embeds": [embed]}
            if is_nearby:
                payload["content"] = "@everyone 📍 **Lokalna okazja w zasięgu odbioru!**"

            send_discord(payload)
            sent_count += 1

    seen_list.extend(new_ids)
    save_seen(seen_list)

    if errors:
        print("Błędy OLX:", errors)


if __name__ == "__main__":
    main()
