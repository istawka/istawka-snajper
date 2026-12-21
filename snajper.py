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
MAX_SEEN_ITEMS = 15000       # wieksza pamiec, zeby stare ogloszenia nie wracaly
MIN_BATTERY = 75             # odrzuca oferty z wykryta bateria ponizej 75%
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

# Podniesione dolne progi antyscam dla drozszych modeli (gorne limity zachowane/zblizone)
MODELS = {
    # Seria 12
    "iPhone 12": (250, 450),
    "iPhone 12 mini": (250, 400),
    "iPhone 12 Pro": (380, 580),
    "iPhone 12 Pro Max": (480, 680),
    # Seria 13
    "iPhone 13": (350, 550),
    "iPhone 13 mini": (350, 500),
    "iPhone 13 Pro": (600, 850),
    "iPhone 13 Pro Max": (750, 1000),
    # Seria 14
    "iPhone 14": (450, 680),
    "iPhone 14 Plus": (500, 780),
    "iPhone 14 Pro": (750, 1050),
    "iPhone 14 Pro Max": (900, 1200),
    # Seria 15
    "iPhone 15": (750, 1150),
    "iPhone 15 Plus": (800, 1250),
    "iPhone 15 Pro": (1050, 1500),
    "iPhone 15 Pro Max": (1400, 1800),
    # Seria 16
    "iPhone 16e": (800, 1200),
    "iPhone 16": (1050, 1600),
    "iPhone 16 Plus": (1100, 1700),
    "iPhone 16 Pro": (1400, 2100),
    "iPhone 16 Pro Max": (1650, 2400),
    # Seria 17 / Air / 18
    "iPhone 17e": (1000, 1500),
    "iPhone 17": (1450, 2200),
    "iPhone Air": (1550, 2300),
    "iPhone 17 Pro": (1900, 2800),
    "iPhone 17 Pro Max": (2100, 3100),
    "iPhone 18 Pro": (2300, 3400),
    "iPhone 18 Pro Max": (2500, 3800),
}

# Bezpieczne zaprzeczenia usuwane z opisu PRZED sprawdzeniem czarnej listy uszkodzen
# (bez "face id" i "true tone", zeby "bez face id" nadal bylo wykrywane jako wada!)
SAFE_NEGATIONS = [
    r"bez\s+(?:zadnych\s+|jakichkolwiek\s+)?(?:uszkodzen|pekniec|zbic|wad|blokad\w*|icloud\w*|simlock\w*|rys\w*)",
    r"brak\s+(?:zadnych\s+|jakichkolwiek\s+)?(?:uszkodzen|pekniec|zbic|wad|blokad\w*|icloud\w*|simlock\w*|rys\w*)",
    r"nie\s+ma\s+(?:zadnych\s+|jakichkolwiek\s+)?(?:uszkodzen|pekniec|zbic|wad|blokad\w*|icloud\w*|simlock\w*|rys\w*)",
    r"ani\s+(?:uszkodzen|pekniec|zbic|wad|blokad\w*|rys\w*)",
    r"nie\s+(?:jest\s+|byl\s+|byla\s+|bylo\s+)?(?:uszkodzon\w*|zablokowan\w*|zalan\w*|rozbit\w*|pekni\w*|zbit\w*|serwisowan\w*|naprawian\w*|otwieran\w*)",
    r"nigdy\s+nie\s+(?:byl\s+|byla\s+|bylo\s+)?(?:uszkodzon\w*|zalan\w*|serwisowan\w*|naprawian\w*|otwieran\w*)",
    r"wylogowany\s+z\s+icloud",
    r"bez\s+rat",
    r"nie\s+(?:jest\s+|byl\s+)?(?:na\s+raty|w\s+ratach)",
]

# Wszystko ponizej bez polskich znakow (bo porownujemy z tekstem po normalize())
TITLE_BLACKLIST = [
    "etui", "case", "szklo", "folia", "pudelko", "ladowark", "kabel",
    "obudow", "korpus", "ekran", "wyswietlacz", "bateria", "uszkodz",
    "zbit", "pekniet", "rozbit", "stlucz", "blokad", "icloud", "czesci",
    "dawca", "skup", "kupie", "zamian", "raty", "lombard", "zamiennik",
    "replik", "podrob", "klon", "atrapa", "naprawa", "serwis", "hurt",
]

DESC_BLACKLIST = [
    # Uszkodzenia fizyczne / ekran (rdzenie lapia wszystkie odmiany)
    "uszkodz", "zbit", "pekniet", "peknieci", "rozbit", "stlucz", "ukrusz",
    "wylany", "rozlan", "wypalon", "wypaleni", "pasek na ekranie",
    "paski na ekranie", "pasy na ekranie", "linia na ekranie",
    "linie na ekranie", "zielona lini", "zielony ekran", "rozowy ekran",
    "plama na ekranie", "plamka na ekranie", "czarna plam", "zielona plam",
    "martwy piksel", "martwe piksel", "nie wyswietla", "brak obrazu",
    "wygiety", "wygieta", "pogiet",
    # Awarie elektroniki / czesci / biometria
    "na czesci", "dawca", "pod naprawe", "do naprawy", "do serwisu",
    "nie wlacza", "nie uruchamia", "martwy", "zalany", "po zalaniu",
    "nie dziala", "przestal dzialac", "nie reaguje", "nie laduje",
    "nie czyta karty", "nie czyta sim", "brak zasiegu", "nie lapie zasiegu",
    "brak sieci", "trzeszczy", "nie ostrzy", "drga aparat", "szkielko aparatu",
    "brak face id", "bez face id", "face id nie", "faceid nie",
    "brak true tone", "bez true tone", "true tone nie",
    "nieznana czesc", "nieoryginaln", "zamiennik", "ekran lcd",
    "komunikat serwis", "bateria serwis", "stan baterii serwis",
    "bateria do wymiany", "do wymiany bateria", "wymaga wymiany",
    "tryb odzyskiwania", "recovery mode", "nie sprawdzany", "niesprawdzony",
    # Blokady / podrobki / lombard
    "icloud", "zablokowan", "bypass", "mdm", "simlock", "blokada ratalna",
    "blokada operatora", "niesplacon", "czarna lista", "lombard",
    "podrobk", "replik", "klon", "atrapa", "samo pudelko", "puste pudelko",
]

SCAM_PHRASES = [
    "nie realizujemy wysylek",
    "nie korzystamy z przesylek",
    "nie wysylamy przez olx",
    "do celow reklamowych",
    "celach reklamowych",
    "link do naszej strony",
    "link w nazwie",
    "link w profilu",
    "link w opisie",
    "whatsapp",
    "telegram",
    "przedplata",
    "zaliczka",
    "przelew z gory",
]

# Frazy typowe dla prywatnych kont udajacych sklepy (biznesowe i tak sa odrzucane wczesniej)
PRIVATE_SHOP_TRAPS = [
    "wystawiam faktur", "wystawiamy faktur", "faktura vat 23", "vat 23%",
    "12 miesiecy gwarancji", "12-miesieczna gwarancja", "gwarancja 12 mies",
    "14 dni na zwrot", "godziny otwarcia", "sklep stacjonarny",
    "zapraszamy do naszego sklepu", "nasz sklep",
]

PICKUP_ONLY_PHRASES = [
    "tylko odbior", "wylacznie odbior", "nie wysylam", "bez wysylki",
]

NEARBY_CITIES = [
    "warszawa", "piaseczno", "konstancin", "pruszkow", "marki",
    "zabki", "jozefow", "otwock", "lesznowola", "gora kalwaria",
    "legionowo",
]

PL_MAP = str.maketrans("ąćęłńóśźżĄĆĘŁŃÓŚŹŻ", "acelnoszzACELNOSZZ")


def normalize(raw):
    if not raw:
        return ""
    text = html.unescape(str(raw))
    text = re.sub(r"<[^>]+>", " ", text)
    text = text.translate(PL_MAP).lower()
    return re.sub(r"\s+", " ", text).strip()


def clean_text(raw):
    if not raw:
        return ""
    text = html.unescape(str(raw))
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def load_seen():
    if SEEN_FILE.exists():
        try:
            data = json.loads(SEEN_FILE.read_text(encoding="utf-8"))
            # Automatyczna migracja ze starego formatu (zwykla lista ID)
            if isinstance(data, list):
                return {"ids": [str(x) for x in data][-MAX_SEEN_ITEMS:], "fps": []}
            if isinstance(data, dict):
                return {
                    "ids": [str(x) for x in data.get("ids", [])][-MAX_SEEN_ITEMS:],
                    "fps": [str(x) for x in data.get("fps", [])][-MAX_SEEN_ITEMS:],
                }
        except Exception as e:
            print(f"[WARN] Blad odczytu seen.json: {e}")
    return {"ids": [], "fps": []}


def save_seen(seen_data):
    payload = {
        "ids": seen_data["ids"][-MAX_SEEN_ITEMS:],
        "fps": seen_data["fps"][-MAX_SEEN_ITEMS:],
    }
    tmp = SEEN_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    tmp.replace(SEEN_FILE)


def get_seller_key(offer):
    user = offer.get("user") or {}
    if isinstance(user, dict):
        uid = user.get("id") or user.get("name")
        if uid:
            return normalize(str(uid))
    return normalize(get_city(offer))


def make_fingerprint(offer, norm_title, price):
    seller = get_seller_key(offer)
    alnum_title = re.sub(r"[^a-z0-9]+", "", norm_title)
    price_bucket = int(round(price / 50.0) * 50)
    return f"{seller}|{alnum_title}|{price_bucket}"


def get_state_text(offer):
    parts = []
    for p in offer.get("params") or []:
        if not isinstance(p, dict):
            continue
        key = str(p.get("key") or "").lower()
        name = str(p.get("name") or "").lower()
        if key in ("state", "stan") or "stan" in name:
            val = p.get("value")
            parts.append(str(p.get("normalizedValue") or ""))
            if isinstance(val, dict):
                parts.extend([str(val.get("key") or ""), str(val.get("label") or "")])
            else:
                parts.append(str(val or ""))
    return normalize(" ".join(parts))


def is_damaged_param(offer):
    joined = get_state_text(offer)
    return "damaged" in joined or "uszkodzon" in joined


def is_new_param(offer):
    joined = get_state_text(offer)
    return "new" in joined.split() or "nowe" in joined.split()


def has_damage_text(norm_title, norm_desc):
    if any(w in norm_title for w in TITLE_BLACKLIST):
        return True

    cleaned_desc = norm_desc
    for pat in SAFE_NEGATIONS:
        cleaned_desc = re.sub(pat, " ", cleaned_desc)

    if any(w in cleaned_desc for w in DESC_BLACKLIST):
        return True
    return False


def is_scam_offer(offer, norm_title, norm_desc):
    full_norm = f"{norm_title} {norm_desc}"

    # 1. Twarde frazy scamowe (odsyłanie poza OLX, zaliczki)
    if any(p in full_norm for p in SCAM_PHRASES):
        return True

    # 2. Rozbite domeny typu "KonsolXpl. Com" albo linki w opisie
    if re.search(r"(?:www\.|https?://)", full_norm):
        return True
    if re.search(r"[a-z0-9]{4,}\.\s?(?:com|net|shop|store|xyz|online|site)\b", full_norm):
        return True
    if re.search(r"[a-z0-9]{5,}\.pl\b", full_norm):
        return True

    # 3. Celowe przecinki w srodku slowa w tytule (np. "m,ax", "p,ro")
    if re.search(r"[a-z],[a-z]", norm_title):
        return True

    # 4. Prywatne konto udajace sklep (biznesowe odfiltrowane wczesniej)
    if any(t in norm_desc for t in PRIVATE_SHOP_TRAPS):
        return True

    # 5. Status "Nowe" sprzeczny z opisem uzywanego telefonu
    if is_new_param(offer) and any(
        w in norm_desc for w in ["uzywan", "nie grzeje", "serwisowan", "kondycj", "bateri", "noszony w etui"]
    ):
        return True

    # 6. Automatyczny opis AI z OLX bez konkretow
    if "prostokatna obudowa" in norm_desc or ("kolorystyce" in norm_desc and "krawedziach" in norm_desc):
        return True

    return False


def detect_model(norm_title):
    if "iphone" not in norm_title:
        return None

    if re.search(r"iphone\s*(?:17\s*)?air\b", norm_title):
        return "iPhone Air"

    m_e = re.search(r"iphone\s*(16|17)\s*e\b", norm_title)
    if m_e:
        return f"iPhone {m_e.group(1)}e"

    m_gen = re.search(r"iphone\s*(1[2-8])(?!\d)", norm_title)
    if not m_gen:
        return None
    gen = m_gen.group(1)

    if re.search(r"(?:(?:1[2-8]|\b)pro\s*max\b|1[2-8]\s*pm\b)", norm_title):
        return f"iPhone {gen} Pro Max"
    if re.search(r"(?:1[2-8]|\b)pro\b", norm_title):
        return f"iPhone {gen} Pro"
    if re.search(r"(?:1[2-8]|\b)plus\b", norm_title):
        return f"iPhone {gen} Plus"
    if re.search(r"(?:1[2-8]|\b)mini\b", norm_title):
        return f"iPhone {gen} mini"
    return f"iPhone {gen}"


def extract_specs(norm_title, norm_desc):
    combined = f"{norm_title} {norm_desc}"

    storage = "Nie podano"
    m_gb = re.search(r"\b(64|128|256|512)\s*gb\b", combined)
    m_tb = re.search(r"\b(1|2)\s*tb\b", combined)
    if m_gb:
        storage = f"{m_gb.group(1)} GB"
    elif m_tb:
        storage = f"{m_tb.group(1)} TB"

    battery_val = None
    patterns = [
        r"(?:bateri\w*|kondycj\w*|stan baterii|bh|battery)[^\d]{0,18}(\d{2,3})\s*%",
        r"(\d{2,3})\s*%\s*(?:bateri\w*|kondycj\w*|bh)",
        # Nie myli "100% sprawny / oryginalny / pewny" z kondycja baterii
        r"\b(5\d|6\d|7\d|8\d|9\d|100)\s*%(?!\s*(?:sprawn|oryginal|pewn|zadowolen|legaln))",
    ]
    for pat in patterns:
        m_bat = re.search(pat, combined)
        if m_bat:
            val = int(m_bat.group(1))
            if 50 <= val <= 100:
                battery_val = val
                break

    battery_str = f"{battery_val}%" if battery_val is not None else "Nie podano"
    return storage, battery_val, battery_str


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
                if val.get("currency", "PLN") != "PLN":
                    return None, "", False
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
    for attempt in range(3):
        try:
            r = requests.post(webhook_url, json=payload, timeout=15)
            if r.status_code in (200, 204):
                time.sleep(1.2)
                return True
            if r.status_code == 429:
                retry_after = float(r.json().get("retry_after", 2))
                time.sleep(min(retry_after + 0.5, 10))
                continue
            print(f"[WARN] Discord HTTP {r.status_code}: {r.text[:120]}")
            return False
        except Exception as e:
            print(f"[WARN] Blad wysylki Discord (proba {attempt + 1}): {e}")
            time.sleep(1.5)
    return False


def scan_once(session, seen_data, seen_ids, seen_fps):
    sent_count = 0
    errors = []
    dirty = False

    for query in FETCH_QUERIES:
        offers, err = fetch_offers(session, query)
        time.sleep(1.0)
        if err:
            errors.append(err)
            continue

        for offer in offers:
            oid = str(offer.get("id") or "").strip()
            if not oid or oid in seen_ids:
                continue

            title = clean_text(offer.get("title"))
            desc = clean_text(offer.get("description"))
            norm_title = normalize(title)
            norm_desc = normalize(desc)
            full_norm = f"{norm_title} {norm_desc}"

            model_name = detect_model(norm_title)
            if not model_name or model_name not in MODELS:
                continue

            seen_ids.add(oid)
            seen_data["ids"].append(oid)
            dirty = True

            # 1. Konta firmowe i parametr uszkodzenia
            if offer.get("business") or offer.get("isBusiness"):
                continue
            if is_damaged_param(offer):
                continue

            # 2. Uszkodzenia w tytule i opisie (z wykluczeniem bezpiecznych zaprzeczen)
            if has_damage_text(norm_title, norm_desc):
                continue

            # 3. Filtry antyscamowe
            if is_scam_offer(offer, norm_title, norm_desc):
                continue

            # 4. Widełki cenowe (min antyscam + max pod flipa)
            min_price, max_price = MODELS[model_name]
            price, price_label, negotiable = get_price(offer)
            if price is None or not (min_price <= price <= max_price):
                continue

            # 5. Deduplikacja po sprzedawcy + tytule + cenie (wycina duble z nowym ID)
            fp = make_fingerprint(offer, norm_title, price)
            if fp in seen_fps:
                continue

            # 6. Lokalizacja / przesylka OLX
            city = get_city(offer)
            delivery = has_delivery(offer)
            is_nearby = any(k in normalize(city) for k in NEARBY_CITIES)

            if not is_nearby:
                if not delivery:
                    continue
                if any(p in full_norm for p in PICKUP_ONLY_PHRASES):
                    continue

            # 7. Specyfikacja i minimalna kondycja baterii
            storage, battery_val, battery_str = extract_specs(norm_title, norm_desc)
            if battery_val is not None and battery_val < MIN_BATTERY:
                continue

            if sent_count >= MAX_ALERTS_PER_SCAN:
                continue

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
                    {"name": "Bateria / Pamięć", "value": f"🔋 {battery_str} • 💾 {storage}", "inline": True},
                    {"name": "Miasto / Opcja", "value": f"{city} • {badge}", "inline": False},
                ],
                "footer": {"text": f"iStawka Snajper v5 • {model_name}"},
            }
            if thumb:
                embed["thumbnail"] = {"url": thumb}

            payload = {"embeds": [embed]}
            if is_nearby:
                payload["content"] = "@everyone 📍 **Lokalna okazja w zasięgu odbioru!**"

            target_webhook = WEBHOOK_LOCAL if is_nearby else WEBHOOK_DELIVERY
            if send_discord(target_webhook, payload):
                seen_fps.add(fp)
                seen_data["fps"].append(fp)
                sent_count += 1
                # Zapisujemy od razu po wyslaniu alertu, zeby zaden blad go nie powtorzyl
                save_seen(seen_data)
                dirty = False

    if dirty:
        save_seen(seen_data)

    return sent_count, errors


def main():
    seen_data = load_seen()
    seen_ids = set(seen_data["ids"])
    seen_fps = set(seen_data["fps"])
    session = cffi_requests.Session(impersonate="chrome")

    start_time = time.time()
    iteration = 0

    try:
        while True:
            iteration += 1
            sent, errors = scan_once(session, seen_data, seen_ids, seen_fps)
            print(
                f"[Skan #{iteration}] Wysłano alertów: {sent} | "
                f"Błędy: {len(errors)} | Zapamiętane ID: {len(seen_data['ids'])}"
            )
            if errors:
                print("Błędy OLX:", errors[:3])

            elapsed = time.time() - start_time
            sleep_time = random.randint(MIN_SLEEP, MAX_SLEEP)
            if elapsed + sleep_time >= LOOP_DURATION_SECONDS:
                print(f"Koniec tury po {int(elapsed)}s ({iteration} skanów).")
                break

            time.sleep(sleep_time)
    finally:
        save_seen(seen_data)


if __name__ == "__main__":
    main()
