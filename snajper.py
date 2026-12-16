import json
import os
import time
from pathlib import Path
import requests
from curl_cffi import requests as cffi_requests

WEBHOOK_URL = os.environ["DISCORD_WEBHOOK"].strip()
SEEN_FILE = Path("seen.json")

# Twoje limity zakupu (tylko ogloszenia prywatne)
SEARCHES = [
    {"name": "iPhone 14", "query": "iphone 14", "must_have": "iphone 14", "exclude_title": ["pro", "plus", "max"], "min_price": 400, "max_price": 650},
    {"name": "iPhone 14 Pro", "query": "iphone 14 pro", "must_have": "iphone 14 pro", "exclude_title": [], "min_price": 600, "max_price": 1000},
    {"name": "iPhone 15", "query": "iphone 15", "must_have": "iphone 15", "exclude_title": [], "min_price": 700, "max_price": 1150},
]

TITLE_BLACKLIST = [
    "etui", "case", "szkło", "szklo", "folia", "pudełko", "pudelko",
    "ładowark", "ladowark", "kabel", "obudow", "korpus", "ekran",
    "wyświetlacz", "wyswietlacz", "bateria", "uszkodzon", "zbity", "zbita",
    "pęknięt", "pekniet", "rozbit", "blokad", "icloud", "części", "czesci",
    "skup", "kupię", "kupie", "zamian", "raty", "lombard",
]

DESC_BLACKLIST = [
    "na części", "na czesci", "blokada icloud", "zablokowany",
    "nie działa face id", "face id nie działa", "brak face id", "bez face id",
    "nie włącza się", "nie wlacza sie", "pęknięty ekran", "pekniety ekran",
    "rozbity ekran", "zbita szybka", "pęknięta szybka", "zbite plecki",
    "pęknięte plecki", "lombard",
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


def parse_prerendered_ads(html):
    marker = "window.__PRERENDERED_STATE__"
    idx = html.find(marker)
    if idx == -1:
        return None
    eq = html.find("=", idx)
    if eq == -1:
        return None
    pos = eq + 1
    while pos < len(html) and html[pos] in " \t\r\n":
        pos += 1
    raw_val, _ = json.JSONDecoder().raw_decode(html, pos)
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
        return bool((deliv.get("rock") or {}).get("active", False))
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
    scanned_total = 0
    sent_count = 0
    errors = []

    session = cffi_requests.Session(impersonate="chrome")

    for rule in SEARCHES:
        offers, err = fetch_offers(session, rule)
        time.sleep(1.0)
        if err:
            errors.append(err)
            continue

        scanned_total += len(offers)

        for offer in offers:
            oid = str(offer.get("id", ""))
            if not oid or oid in seen_set:
                continue

            title = offer.get("title") or ""
            title_l = title.lower()
            desc_l = (offer.get("description") or "").lower()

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

            if first_run and sent_count >= 3:
                continue

            is_nearby = any(k in city.lower() for k in NEARBY_CITIES)
            badge = "📍 BLISKO (Odbiór!)" if is_nearby else ("📦 Przesyłka OLX" if delivery else "⚠️ Brak Przesyłki OLX")
            neg_txt = " (do negocjacji)" if negotiable else ""

            url = offer.get("url") or ""
            if url.startswith("/"):
                url = "https://www.olx.pl" + url

            thumb = get_thumb(offer)
            embed = {
                "title": title,
                "url": url,
                "color": 0x10B981 if (is_nearby or delivery) else 0xF59E0B,
                "fields": [
                    {"name": "Cena", "value": f"**{price_label}**{neg_txt}", "inline": True},
                    {"name": "Miasto", "value": city, "inline": True},
                    {"name": "Opcja", "value": badge, "inline": False},
                ],
                "footer": {"text": f"iStawka Snajper • {rule['name']}"},
            }
            if thumb:
                embed["thumbnail"] = {"url": thumb}

            send_discord({"embeds": [embed]})
            sent_count += 1

    seen_list.extend(new_ids)
    save_seen(seen_list)

    if first_run and sent_count == 0:
        if errors:
            msg = f"⚠️ **Błąd pobierania OLX:** `{'; '.join(errors)}`"
        else:
            msg = f"✅ **iStawka Snajper działa!** Przeskanowano **{scanned_total}** ogłoszeń z OLX — na razie brak nowych okazji w Twoich widełkach."
        send_discord({"content": msg})
    elif errors:
        print("Błędy OLX:", errors)


if __name__ == "__main__":
    main()
