import json
import os
import random
import re
import time
from datetime import datetime, timezone
from curl_cffi import requests as cffi_requests

# =========================================================
# 1. PROGI CENOWE iStawka (PLN)
# min         = odrzuca etui, pudełka i totalne złomy
# max_odbior  = maks. cena ogłoszenia dla Warszawy i okolic
# max_wysylka = maks. REALNY koszt (cena + ochrona Vinted + 13 zł wysyłka)
# =========================================================
MODELS_CONFIG = {
    "iphone 15 pro max": {"min": 1000, "max_odbior": 1950, "max_wysylka": 1850},
    "iphone 15 pro":     {"min": 900,  "max_odbior": 1650, "max_wysylka": 1550},
    "iphone 15 plus":    {"min": 750,  "max_odbior": 1350, "max_wysylka": 1250},
    "iphone 15":         {"min": 700,  "max_odbior": 1250, "max_wysylka": 1150},
    "iphone 14 pro max": {"min": 700,  "max_odbior": 1400, "max_wysylka": 1300},
    "iphone 14 pro":     {"min": 650,  "max_odbior": 1200, "max_wysylka": 1100},
    "iphone 14 plus":    {"min": 550,  "max_odbior": 950,  "max_wysylka": 870},
    "iphone 14":         {"min": 500,  "max_odbior": 900,  "max_wysylka": 820},
    "iphone 13 pro max": {"min": 600,  "max_odbior": 1150, "max_wysylka": 1050},
    "iphone 13 pro":     {"min": 550,  "max_odbior": 1000, "max_wysylka": 920},
    "iphone 13":         {"min": 400,  "max_odbior": 750,  "max_wysylka": 680},
    "iphone 12 pro max": {"min": 450,  "max_odbior": 800,  "max_wysylka": 720},
    "iphone 12 pro":     {"min": 400,  "max_odbior": 700,  "max_wysylka": 620},
    "iphone 12":         {"min": 300,  "max_odbior": 550,  "max_wysylka": 480},
}

# Słowa-miny (w tytule i opisie -> natychmiastowe odrzucenie)
BLACKLIST_KEYWORDS = [
    "etui", "case", "pokrowiec", "obudowa", "szkło", "szklo", "szybka",
    "folia", "pudełko", "pudelko", "kartonik", "ładowarka", "ladowarka",
    "kabel", "uchwyt", "powerbank", "atrapa", "replika", "podróbka", "podrobka",
    "tylko zdjęcie", "tylko zdjecie", "zdjęcie", "tapeta", "zamiana", "zamienię",
    "zamienie", "kupię", "kupie", "szukam", "skup", "watch", "airpods", "ipad",
    "uszkodzony", "uszkodzona", "uszkodzone", "na części", "na czesci",
    "dawca", "zbity", "zbita", "zbite", "pęknięty", "pekniety", "pęknięta",
    "peknieta", "pęknięte", "pekniete", "rozbity", "rozbita", "stłuczony",
    "stluczony", "wylany", "wylanie", "plama", "kropka", "pasy na ekranie",
    "zielony ekran", "nie włącza", "nie wlacza", "nie ładuje", "nie laduje",
    "nie działa", "nie dziala", "bez face id", "brak face id", "face id nie",
    "faceid nie", "icloud", "zablokowany", "blokada", "simlock", "mdm",
    "zalany", "po zalaniu", "płyta główna", "plyta glowna", "na raty",
    "spłacany", "splacany", "niespłacony", "niesplacony", "własność operatora",
    "komunikat nieznana", "nieznana część", "nieznana czesc", "zamiennik ekranu",
    "zamiennik wyświetlacza", "ekran zamiennik", "ekran lcd",
]

WARSAW_AREA = [
    "warszawa", "warsaw", "piaseczno", "konstancin", "pruszków", "pruszkow",
    "marki", "ząbki", "zabki", "otwock", "legionowo", "wołomin", "wolomin",
    "józefów", "jozefow", "łomianki", "lomianki", "raszyn", "lesznowola",
    "kobyłka", "kobylka", "zielonka", "sulejówek", "sulejowek", "grodzisk",
    "góra kalwaria", "gora kalwaria", "bródno", "mokotów", "ursynów",
    "wilanów", "bemowo", "bielany", "wola", "ochota", "praga", "wawer",
    "targówek", "białołęka", "ursus", "włochy", "śródmieście", "żoliborz",
]

SEEN_FILE = "seen_vinted.json"
SHIPPING_ESTIMATE = 13.0
LOOP_DURATION_SEC = 28 * 60   # 28 minut ciągłego nasłuchu
SCAN_INTERVAL_MIN = 25        # sekundy między skanami
SCAN_INTERVAL_MAX = 35
SESSION_REFRESH_SEC = 12 * 60

WEBHOOK_ODBIOR = os.environ.get("DISCORD_WEBHOOK", "").strip()
WEBHOOK_WYSYLKA = os.environ.get("DISCORD_WEBHOOK_DELIVERY", "").strip()

GLOBAL_MIN_PRICE = min(c["min"] for c in MODELS_CONFIG.values())
GLOBAL_MAX_PRICE = max(c["max_odbior"] for c in MODELS_CONFIG.values())


def load_seen():
    if os.path.exists(SEEN_FILE):
        try:
            with open(SEEN_FILE, "r", encoding="utf-8") as f:
                return set(json.load(f))
        except Exception:
            return set()
    return set()


def save_seen(seen_ids):
    trimmed = list(seen_ids)[-3000:]
    with open(SEEN_FILE, "w", encoding="utf-8") as f:
        json.dump(trimmed, f)


def parse_price(value):
    if value is None:
        return None
    if isinstance(value, dict):
        value = value.get("amount") or value.get("numeric")
    try:
        return float(str(value).replace(",", ".").replace(" ", "").strip())
    except Exception:
        return None


def calc_vinted_total(base_price, api_total=None):
    if api_total and api_total >= base_price:
        protected = api_total
    else:
        protected = round(base_price * 1.05 + 2.90, 2)
    return round(protected + SHIPPING_ESTIMATE, 2)


def has_blacklisted_word(text):
    t = (text or "").lower()
    for word in BLACKLIST_KEYWORDS:
        if word in t:
            return word
    return None


def detect_model(title):
    """Rozpoznaje dokładny model iPhone 12–15 Pro Max z tytułu w jednym przebiegu."""
    t = (title or "").lower()
    t = re.sub(r"[^a-z0-9\s]", " ", t)
    t = re.sub(r"\s+", " ", t).strip()

    if "iphone" not in t and "ip " not in t:
        return None

    m = re.search(r"\b(1[2-5])\s*(pm|pro\s*max|promax|pro|plus|mini)?\b", t)
    if not m:
        return None

    gen = m.group(1)
    suffix = (m.group(2) or "").replace(" ", "")

    if suffix == "mini" or re.search(r"\bmini\b", t):
        return None
    if suffix in ("promax", "pm") or (re.search(r"\bpro\b", t) and re.search(r"\bmax\b", t)):
        candidate = f"iphone {gen} pro max"
    elif suffix == "pro" or re.search(r"\bpro\b", t):
        candidate = f"iphone {gen} pro"
    elif suffix == "plus" or re.search(r"\bplus\b", t):
        candidate = f"iphone {gen} plus"
    else:
        candidate = f"iphone {gen}"

    return candidate if candidate in MODELS_CONFIG else None


def extract_storage(text):
    t = (text or "").lower()
    m_tb = re.search(r"\b(1|2)\s*tb\b", t)
    if m_tb:
        return f"{m_tb.group(1)} TB"
    m_gb = re.search(r"\b(64|128|256|512)\s*(?:gb)?\b", t)
    if m_gb:
        return f"{m_gb.group(1)} GB"
    return "brak w opisie"


def extract_battery(text):
    t = (text or "").lower()
    m = re.search(r"(?:bateri\w*|kondycj\w*)[^0-9]{0,20}(\d{2,3})\s*%", t)
    if not m:
        m = re.search(r"(\d{2,3})\s*%[^a-z]{0,15}(?:bateri\w*|kondycj\w*)", t)
    if m:
        val = int(m.group(1))
        if 50 <= val <= 100:
            return f"{val}%"
    return "brak w opisie"


def is_warsaw_area(city_text):
    c = (city_text or "").lower()
    return any(area in c for area in WARSAW_AREA)


def create_vinted_session():
    session = cffi_requests.Session(impersonate="chrome")
    session.headers.update({
        "Accept-Language": "pl-PL,pl;q=0.9,en-US;q=0.8,en;q=0.7",
        "Accept": "application/json, text/plain, */*",
        "Referer": "https://www.vinted.pl/",
    })
    try:
        resp = session.get("https://www.vinted.pl/", timeout=20)
        print(f"[INIT] Sesja Vinted status: {resp.status_code}")
    except Exception as e:
        print(f"[INIT] Błąd startu sesji: {e}")
    time.sleep(random.uniform(1.5, 2.5))
    return session


def fetch_latest_iphones(session):
    url = "https://www.vinted.pl/api/v2/catalog/items"
    params = {
        "search_text": "iphone",
        "order": "newest_first",
        "per_page": 48,
        "price_from": int(GLOBAL_MIN_PRICE),
        "price_to": int(GLOBAL_MAX_PRICE),
        "currency": "PLN",
    }
    resp = session.get(url, params=params, timeout=20)
    return resp.status_code, (resp.json().get("items", []) if resp.status_code == 200 else [])


def fetch_item_details(session, item_id):
    url = f"https://www.vinted.pl/api/v2/items/{item_id}"
    try:
        time.sleep(random.uniform(0.6, 1.2))
        resp = session.get(url, timeout=15)
        if resp.status_code == 200:
            return resp.json().get("item", {})
    except Exception as e:
        print(f"[WARN] Szczegóły {item_id}: {e}")
    return {}


def send_discord_alert(webhook_url, data, is_local):
    if not webhook_url:
        print("[WARN] Brak webhooka Discord!")
        return

    reviews = data["reviews"]
    if reviews == 0:
        color = 0xE67E22
        trust_text = "⚠️ 0 opinii (NOWE KONTO — uważaj!)"
    elif is_local:
        color = 0x22C55E
        trust_text = f"⭐ {data['rating']}/5 ({reviews} opinii)"
    else:
        color = 0x3B82F6
        trust_text = f"⭐ {data['rating']}/5 ({reviews} opinii)"

    tag = "📍 VINTED ODBIÓR" if is_local else "📦 VINTED WYSYŁKA"
    desc_preview = (data["description"] or "Brak opisu").strip()
    if len(desc_preview) > 260:
        desc_preview = desc_preview[:257] + "..."

    embed = {
        "title": f"{tag} | {data['title']}",
        "url": data["url"],
        "color": color,
        "fields": [
            {"name": "💰 Cena bazowa", "value": f"**{data['price']:.0f} zł**", "inline": True},
            {"name": "🧾 Z ochroną + wysyłką", "value": f"~{data['total_price']:.0f} zł", "inline": True},
            {"name": "📍 Lokalizacja", "value": data["city"] or "Nie podano", "inline": True},
            {"name": "💾 Pamięć", "value": data["storage"], "inline": True},
            {"name": "🔋 Bateria", "value": data["battery"], "inline": True},
            {"name": "👤 Sprzedający", "value": f"{data['seller']} | {trust_text}", "inline": True},
            {"name": "📝 Fragment opisu", "value": desc_preview, "inline": False},
        ],
        "footer": {"text": f"iStawka Vinted Snajper • {data['model'].upper()}"},
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }

    if data.get("photo"):
        embed["thumbnail"] = {"url": data["photo"]}

    try:
        resp = cffi_requests.post(webhook_url, json={"embeds": [embed]}, timeout=15)
        print(f"[DISCORD] Wysłano {data['id']} ({'ODBIOR' if is_local else 'WYSYLKA'}) -> HTTP {resp.status_code}")
    except Exception as e:
        print(f"[DISCORD] Błąd wysyłki {data['id']}: {e}")


def main():
    seen = load_seen()
    session = create_vinted_session()
    start_time = time.time()
    last_session_refresh = start_time
    consecutive_errors = 0
    total_alerts = 0
    cycle = 0

    while (time.time() - start_time) < LOOP_DURATION_SEC:
        cycle += 1
        seen_changed = False

        # Okresowe odświeżenie sesji
        if (time.time() - last_session_refresh) > SESSION_REFRESH_SEC:
            session = create_vinted_session()
            last_session_refresh = time.time()

        try:
            status, items = fetch_latest_iphones(session)
        except Exception as e:
            print(f"[ERROR] Cykl #{cycle}: {e}")
            status, items = 0, []

        if status != 200:
            consecutive_errors += 1
            print(f"[WARN] Cykl #{cycle}: HTTP {status} (błędy z rzędu: {consecutive_errors})")
            if status in (401, 403):
                session = create_vinted_session()
                last_session_refresh = time.time()
            wait_sec = min(180, 30 * consecutive_errors)
            time.sleep(wait_sec)
            continue

        consecutive_errors = 0
        print(f"[SCAN #{cycle}] Pobrano {len(items)} najnowszych ofert")

        for item in items:
            item_id = str(item.get("id", ""))
            if not item_id or item_id in seen:
                continue

            title = item.get("title") or ""
            price = parse_price(item.get("price"))
            if price is None:
                continue

            model_name = detect_model(title)
            if not model_name:
                continue

            cfg = MODELS_CONFIG[model_name]
            if price < cfg["min"] or price > cfg["max_odbior"]:
                continue

            # Oznaczamy jako sprawdzone (nawet jeśli odpadnie w filtrach)
            seen.add(item_id)
            seen_changed = True

            if has_blacklisted_word(title):
                continue

            # Etap 2: pełny opis + miasto + opinie tylko dla obiecujących sztuk
            details = fetch_item_details(session, item_id)
            description = details.get("description") or ""
            bad_desc = has_blacklisted_word(description)
            if bad_desc:
                print(f"[SKIP] {item_id} odrzucone przez opis: '{bad_desc}'")
                continue

            api_total = parse_price(item.get("total_item_price") or details.get("total_item_price"))
            total_price = calc_vinted_total(price, api_total)

            user_info = details.get("user") or item.get("user") or {}
            city = details.get("city") or user_info.get("city") or ""
            is_local = is_warsaw_area(city)

            if is_local and price <= cfg["max_odbior"]:
                target_webhook = WEBHOOK_ODBIOR
            elif total_price <= cfg["max_wysylka"]:
                target_webhook = WEBHOOK_WYSYLKA
                is_local = False
            else:
                continue

            reviews = int(user_info.get("feedback_count") or 0)
            rep = float(user_info.get("feedback_reputation") or 0.0)
            rating = round(rep * 5, 1) if rep > 0 else 0.0

            photo_obj = item.get("photo") or {}
            photo_url = photo_obj.get("url") if isinstance(photo_obj, dict) else ""

            full_text = f"{title} {description}"
            alert_data = {
                "id": item_id,
                "model": model_name,
                "title": title,
                "url": item.get("url") or f"https://www.vinted.pl/items/{item_id}",
                "price": price,
                "total_price": total_price,
                "city": city,
                "description": description,
                "storage": extract_storage(full_text),
                "battery": extract_battery(full_text),
                "seller": user_info.get("login") or "nieznany",
                "reviews": reviews,
                "rating": rating,
                "photo": photo_url,
            }

            send_discord_alert(target_webhook, alert_data, is_local)
            total_alerts += 1

        if seen_changed:
            save_seen(seen)

        remaining = LOOP_DURATION_SEC - (time.time() - start_time)
        if remaining <= 0:
            break
        sleep_time = min(random.uniform(SCAN_INTERVAL_MIN, SCAN_INTERVAL_MAX), remaining)
        time.sleep(sleep_time)

    save_seen(seen)
    print(f"[DONE] Koniec pętli Vinted ({cycle} skanów). Wysłano alertów: {total_alerts}")


if __name__ == "__main__":
    main()
