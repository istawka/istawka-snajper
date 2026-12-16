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


def get_price(offer):
    for p in offer.get("params") or []:
        if p.get("key") == "price":
            val = p.get("value") or {}
            if isinstance(val, dict) and val.get("value") is not None:
                return float(val["value"]), val.get("label", f"{val['value']} zł"), bool(val.get("negotiable"))
    return None, "", False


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
    headers = {
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "pl-PL,pl;q=0.9,en;q=0.8",
        "Referer": "https://www.olx.pl/",
    }

    home_status = "err"
    try:
        home_resp = session.get("https://www.olx.pl/elektronika/telefony/", timeout=20)
        home_status = str(home_resp.status_code)
        time.sleep(1.5)
    except Exception as e:
        home_status = str(e)[:40]

    for rule in SEARCHES:
        params = {
            "offset": 0,
            "limit": 40,
            "category_id": 1518,
            "query": rule["query"],
            "sort_by": "created_at:desc",
        }
        try:
            resp = session.get(
                "https://www.olx.pl/api/v1/offers/",
                params=params,
                headers=headers,
                timeout=20,
            )
            if resp.status_code != 200:
                errors.append(f"{rule['name']}: HTTP {resp.status_code}")
                continue
            offers = resp.json().get("data") or []
        except Exception as e:
            errors.append(f"{rule['name']}: {e}")
            continue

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

            if offer.get("business"):
                continue
            if any(w in title_l for w in TITLE_BLACKLIST):
                continue
            if any(w in desc_l for w in DESC_BLACKLIST):
                continue

            price, price_label, negotiable = get_price(offer)
            if price is None or not (rule["min_price"] <= price <= rule["max_price"]):
                continue

            city = ((offer.get("location") or {}).get("city") or {}).get("name") or "Nieznane"
            delivery = ((offer.get("delivery") or {}).get("rock") or {}).get("active", False)

            if first_run and sent_count >= 3:
                continue

            is_nearby = any(k in city.lower() for k in NEARBY_CITIES)
            badge = "📍 BLISKO (Odbiór!)" if is_nearby else ("📦 Przesyłka OLX" if delivery else "⚠️ Brak Przesyłki OLX")
            neg_txt = " (do negocjacji)" if negotiable else ""

            photos = offer.get("photos") or []
            thumb = photos[0]["link"].replace("{width}x{height}", "600x600") if photos and photos[0].get("link") else None

            embed = {
                "title": title,
                "url": offer.get("url") or "",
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
            msg = f"⚠️ **Test (Chrome/TLS) — OLX dalej blokuje:** `{', '.join(errors)}` | Strona WWW: `{home_status}`"
        else:
            msg = "✅ **iStawka Snajper działa!** OLX przepuścił zapytanie — na razie brak nowych ofert w Twoich widełkach."
        send_discord({"content": msg})
    elif errors:
        print("Błędy OLX:", errors, "WWW:", home_status)


if __name__ == "__main__":
    main()
    
