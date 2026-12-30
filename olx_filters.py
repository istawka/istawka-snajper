import html, re

MAX_ALERTS_PER_SCAN = 10
MAX_SEEN_ITEMS = 15000
MIN_BATTERY = 75
LOOP_DURATION_SECONDS = 2100
MIN_SLEEP, MAX_SLEEP = 12, 18
SESSION_REFRESH_SECONDS = 900
SEARCH_QUERY = "iphone"

MODELS = {
    "iPhone 12": (250, 450), "iPhone 12 mini": (250, 400),
    "iPhone 12 Pro": (380, 580), "iPhone 12 Pro Max": (480, 680),
    "iPhone 13": (350, 550), "iPhone 13 mini": (350, 500),
    "iPhone 13 Pro": (600, 850), "iPhone 13 Pro Max": (750, 1000),
    "iPhone 14": (450, 680), "iPhone 14 Plus": (500, 780),
    "iPhone 14 Pro": (750, 1050), "iPhone 14 Pro Max": (900, 1200),
    "iPhone 15": (750, 1150), "iPhone 15 Plus": (800, 1250),
    "iPhone 15 Pro": (1050, 1500), "iPhone 15 Pro Max": (1400, 1800),
    "iPhone 16e": (800, 1200), "iPhone 16": (1050, 1600),
    "iPhone 16 Plus": (1100, 1700), "iPhone 16 Pro": (1400, 2100),
    "iPhone 16 Pro Max": (1650, 2400),
    "iPhone 17e": (1000, 1500), "iPhone 17": (1450, 2200),
    "iPhone Air": (1550, 2300), "iPhone 17 Pro": (1900, 2800),
    "iPhone 17 Pro Max": (2100, 3100),
    "iPhone 18 Pro": (2300, 3400), "iPhone 18 Pro Max": (2500, 3800),
}

SAFE_NEGATIONS = [
    r"(?:bez|brak|nie ma)\s+(?:zadnych\s+|jakichkolwiek\s+)?(?:uszkodzen|pekniec|zbic|wad|blokad\w*|icloud\w*|simlock\w*|rys\w*)",
    r"ani\s+(?:uszkodzen|pekniec|zbic|wad|blokad\w*|rys\w*)",
    r"(?:nigdy\s+)?nie\s+(?:jest\s+|byl\s+|byla\s+|bylo\s+)?(?:uszkodzon\w*|zablokowan\w*|zalan\w*|rozbit\w*|pekni\w*|zbit\w*|serwisowan\w*|naprawian\w*|otwieran\w*)",
    r"wylogowany\s+z\s+icloud", r"bez\s+rat", r"nie\s+(?:jest\s+|byl\s+)?(?:na\s+raty|w\s+ratach)",
]

TITLE_BLACKLIST = (
    "etui|case|szklo|folia|pudelko|ladowark|kabel|obudow|korpus|ekran|wyswietlacz|"
    "bateria|uszkodz|zbit|pekniet|rozbit|stlucz|blokad|icloud|czesci|dawca|skup|"
    "kupie|zamian|raty|lombard|zamiennik|replik|podrob|klon|atrapa|naprawa|serwis|hurt"
).split("|")

DESC_BLACKLIST = (
    "uszkodz|zbit|pekniet|peknieci|rozbit|stlucz|ukrusz|wylany|rozlan|wypalon|wypaleni|"
    "pasek na ekranie|paski na ekranie|pasy na ekranie|linia na ekranie|linie na ekranie|"
    "zielona lini|zielony ekran|rozowy ekran|plama na ekranie|plamka na ekranie|czarna plam|"
    "zielona plam|martwy piksel|martwe piksel|nie wyswietla|brak obrazu|wygiety|wygieta|"
    "pogiet|na czesci|dawca|pod naprawe|do naprawy|do serwisu|nie wlacza|nie uruchamia|"
    "martwy|zalany|po zalaniu|nie dziala|przestal dzialac|nie reaguje|nie laduje|"
    "nie czyta karty|nie czyta sim|brak zasiegu|nie lapie zasiegu|brak sieci|trzeszczy|"
    "nie ostrzy|drga aparat|szkielko aparatu|brak face id|bez face id|face id nie|faceid nie|"
    "brak true tone|bez true tone|true tone nie|nieznana czesc|nieoryginaln|zamiennik|"
    "ekran lcd|komunikat serwis|bateria serwis|stan baterii serwis|bateria do wymiany|"
    "do wymiany bateria|wymaga wymiany|tryb odzyskiwania|recovery mode|nie sprawdzany|"
    "niesprawdzony|icloud|zablokowan|bypass|mdm|simlock|blokada ratalna|blokada operatora|"
    "niesplacon|czarna lista|lombard|podrobk|replik|klon|atrapa|samo pudelko|puste pudelko"
).split("|")

SCAM_PHRASES = (
    "nie realizujemy wysylek|nie korzystamy z przesylek|nie wysylamy przez olx|"
    "do celow reklamowych|celach reklamowych|link do naszej strony|link w nazwie|"
    "link w profilu|link w opisie|whatsapp|telegram|przedplata|zaliczka|przelew z gory"
).split("|")

PRIVATE_SHOP_TRAPS = (
    "wystawiam faktur|wystawiamy faktur|faktura vat 23|vat 23%|12 miesiecy gwarancji|"
    "12-miesieczna gwarancja|gwarancja 12 mies|14 dni na zwrot|godziny otwarcia|"
    "sklep stacjonarny|zapraszamy do naszego sklepu|nasz sklep"
).split("|")

PICKUP_ONLY = ["tylko odbior", "wylacznie odbior", "nie wysylam", "bez wysylki"]
NEARBY_CITIES = [
    "warszawa", "piaseczno", "konstancin", "pruszkow", "marki", "zabki",
    "jozefow", "otwock", "lesznowola", "gora kalwaria", "legionowo",
]
PL_MAP = str.maketrans("ąćęłńóśźżĄĆĘŁŃÓŚŹŻ", "acelnoszzACELNOSZZ")


def normalize(raw):
    if not raw: return ""
    t = re.sub(r"<[^>]+>", " ", html.unescape(str(raw))).translate(PL_MAP).lower()
    return re.sub(r"\s+", " ", t).strip()


def clean_text(raw):
    if not raw: return ""
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html.unescape(str(raw)))).strip()


def get_state_text(offer):
    parts = []
    for p in offer.get("params") or []:
        if not isinstance(p, dict): continue
        if str(p.get("key") or "").lower() in ("state", "stan") or "stan" in str(p.get("name") or "").lower():
            val = p.get("value")
            parts.append(str(p.get("normalizedValue") or ""))
            parts.extend([str(val.get("key") or ""), str(val.get("label") or "")] if isinstance(val, dict) else [str(val or "")])
    return normalize(" ".join(parts))


def has_damage_text(norm_title, norm_desc):
    if any(w in norm_title for w in TITLE_BLACKLIST): return True
    cleaned = norm_desc
    for pat in SAFE_NEGATIONS: cleaned = re.sub(pat, " ", cleaned)
    return any(w in cleaned for w in DESC_BLACKLIST)


def is_scam_offer(offer, norm_title, norm_desc):
    full = f"{norm_title} {norm_desc}"
    if any(p in full for p in SCAM_PHRASES) or any(t in norm_desc for t in PRIVATE_SHOP_TRAPS): return True
    if re.search(r"(?:www\.|https?://|[a-z0-9]{4,}\.\s?(?:com|net|shop|store|xyz|online|site)\b|[a-z0-9]{5,}\.pl\b)", full): return True
    if re.search(r"[a-z],[a-z]", norm_title): return True
    st = get_state_text(offer).split()
    if ("new" in st or "nowe" in st) and any(w in norm_desc for w in ["uzywan", "nie grzeje", "serwisowan", "kondycj", "bateri", "noszony w etui"]): return True
    return "prostokatna obudowa" in norm_desc or ("kolorystyce" in norm_desc and "krawedziach" in norm_desc)


def detect_model(norm_title):
    if "iphone" not in norm_title: return None
    if re.search(r"iphone\s*(?:17\s*)?air\b", norm_title): return "iPhone Air"
    m_e = re.search(r"iphone\s*(16|17)\s*e\b", norm_title)
    if m_e: return f"iPhone {m_e.group(1)}e"
    m_gen = re.search(r"iphone\s*(1[2-8])(?!\d)", norm_title)
    if not m_gen: return None
    gen = m_gen.group(1)
    if re.search(r"(?:(?:1[2-8]|\b)pro\s*max\b|1[2-8]\s*pm\b)", norm_title): return f"iPhone {gen} Pro Max"
    if re.search(r"(?:1[2-8]|\b)pro\b", norm_title): return f"iPhone {gen} Pro"
    if re.search(r"(?:1[2-8]|\b)plus\b", norm_title): return f"iPhone {gen} Plus"
    if re.search(r"(?:1[2-8]|\b)mini\b", norm_title): return f"iPhone {gen} mini"
    return f"iPhone {gen}"


def extract_specs(norm_title, norm_desc):
    c = f"{norm_title} {norm_desc}"
    m_gb, m_tb = re.search(r"\b(64|128|256|512)\s*gb\b", c), re.search(r"\b(1|2)\s*tb\b", c)
    storage = f"{m_gb.group(1)} GB" if m_gb else (f"{m_tb.group(1)} TB" if m_tb else "Nie podano")
    bval = None
    for pat in [
        r"(?:bateri\w*|kondycj\w*|stan baterii|bh|battery)[^\d]{0,18}(\d{2,3})\s*%",
        r"(\d{2,3})\s*%\s*(?:bateri\w*|kondycj\w*|bh)",
        r"\b(5\d|6\d|7\d|8\d|9\d|100)\s*%(?!\s*(?:sprawn|oryginal|pewn|zadowolen|legaln))",
    ]:
        m = re.search(pat, c)
        if m and 50 <= int(m.group(1)) <= 100:
            bval = int(m.group(1))
            break
    return storage, bval, (f"{bval}%" if bval is not None else "Nie podano")
