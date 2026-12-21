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
WEBHOOK_SUSPICIOUS = os.environ.get("DISCORD_WEBHOOK_SUSPICIOUS", "").strip()
SEEN_FILE = Path("seen.json")

MAX_ALERTS_PER_SCAN = 10
MAX_SEEN_IDS = 25000
MAX_SEEN_FPS = 10000
LOOP_DURATION_SECONDS = 810  # 13,5 minuty skanowania w jednej turze
MIN_SLEEP = 60
MAX_SLEEP = 75

PL_MAP = str.maketrans("ąćęłńóśźżĄĆĘŁŃÓŚŹŻ", "acelnoszzACELNOSZZ")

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

# (min_price_antyscam, max_price_okazja)
MODELS = {
    # Seria 12
    "iPhone 12": (250, 450),
    "iPhone 12 mini": (250, 400),
    "iPhone 12 Pro": (380, 560),
    "iPhone 12 Pro Max": (450, 660),
    # Seria 13
    "iPhone 13": (350, 550),
    "iPhone 13 mini": (350, 500),
    "iPhone 13 Pro": (600, 850),
    "iPhone 13 Pro Max": (750, 1000),
    # Seria 14
    "iPhone 14": (500, 700),
    "iPhone 14 Plus": (550, 780),
    "iPhone 14 Pro": (800, 1100),
    "iPhone 14 Pro Max": (950, 1250),
    # Seria 15
    "iPhone 15": (850, 1200),
    "iPhone 15 Plus": (900, 1300),
    "iPhone 15 Pro": (1100, 1500),
    "iPhone 15 Pro Max": (1350, 1750),
    # Seria 16
    "iPhone 16e": (850, 1250),
    "iPhone 16": (1150, 1600),
    "iPhone 16 Plus": (1200, 1700),
    "iPhone 16 Pro": (1500, 2100),
    "iPhone 16 Pro Max": (1750, 2400),
    # Seria 17 / Air / 18
    "iPhone 17e": (1100, 1550),
    "iPhone 17": (1550, 2200),
    "iPhone Air": (1650, 2300),
    "iPhone 17 Pro": (2000, 2800),
    "iPhone 17 Pro Max": (2200, 3100),
    "iPhone 18 Pro": (2400, 3400),
    "iPhone 18 Pro Max": (2700, 3800),
}

# Twarde odrzuty w tytule (zawsze wycinane)
TITLE_HARD_BLACKLIST = [
    "uszkodzon", "zbity", "zbita", "zbite", "pekniet", "rozbit", "stlucz",
    "blokad", "icloud", "bypass", "mdm", "simlock", "na czesci", "czesci",
    "skup", "kupie", "zamian", "lombard", "zamiennik", "replika", "podrob",
    "atrapa", "samo pudelko", "puste pudelko", "tylko pudelko", "bez telefonu",
    "wyswietlacz", "korpus", "plyta glowna", "hurt", "partia", "sztuk",
    "airpods", "ipad", "macbook", "apple watch",
]

# Tytuły zaczynające się od akcesoriów albo typu "etui do iphone"
ACCESSORY_START_RE = re.compile(
    r"^(?:etui|case|szklo|szkla|folia|pudelko|ladowark\w*|kabel|obudow\w*|"
    r"korpus|ekran|wyswietlacz|bateria|pokrowiec|plecki|ramka|zestaw\s+etui|"
    r"zestaw\s+szkiel|szkielko|aparat|glosnik|tasma)\b"
)
ACCESSORY_FOR_RE = re.compile(
    r"\b(?:etui|case|szklo|szkla|folia|pudelko|ladowark\w*|kabel|obudow\w*|"
    r"ekran|bateria|pokrowiec|plecki)\b.{0,25}\b(?:do|dla|na|po|od)\s+iphone\b"
)

# Bezpieczne zaprzeczenia usuwane PRZED sprawdzaniem uszkodzeń w opisie
SAFE_NEGATIONS = [
    r"\b(?:bez|brak|zero)\s+uszkodzen\w*",
    r"\bnie\s+(?:jest\s+|byl[ao]?\s+)?uszkodzon\w*",
    r"\b(?:bez|brak|zero)\s+pekniec\w*",
    r"\bnie\s+(?:jest\s+|byl[ao]?\s+)?pekniet\w*",
    r"\bnie\s+(?:jest\s+|byl[ao]?\s+)?(?:rozbit\w*|zbit\w*|wygiet\w*)",
    r"\b(?:bez|brak|zero|nie\s+ma)\s+blokad\w*",
    r"\bnie\s+(?:jest\s+|byl[ao]?\s+)?zablokowan\w*",
    r"\b(?:wylogowan\w*\s+z|bez|brak|czysty)\s+icloud\w*",
    r"\bicloud\s+wylogowan\w*",
    r"\b(?:bez|brak)\s+simlock\w*",
    r"\b(?:nigdy\s+)?nie\s+(?:jest\s+|byl[ao]?\s+)?zalan\w*",
    r"\b(?:nigdy\s+)?nie\s+(?:byl[ao]?\s+)?(?:serwisowan\w*|naprawian\w*|otwieran\w*|rozbieran\w*)",
    r"\bnic\s+nie\s+(?:bylo\s+)?wymienian\w*",
    r"\b(?:bez|brak|zero|nie\s+ma)\s+wad\w*",
    r"\b(?:bez|brak|wolny\s+od)\s+rat\b",
    r"\bnie\s+(?:jest\s+|byl\s+)?(?:brany\s+)?na\s+raty\b",
    r"\bsplacon\w*\s+rat\w*|\braty\s+splacon\w*",
    r"\b(?:szklo|folia)\s+(?:hartowan\w*\s+|ochronn\w*\s+)?do\s+wymiany\b",
    r"\b(?:face\s?id|true\s?tone)\s+dziala\b",
    r"\bdziala\s+(?:face\s?id|true\s?tone)\b",
]

# Twarde wzorce uszkodzeń i blokad (na oczyszczonym opisie)
DAMAGED_PATTERNS = [
    r"\buszkodz\w*",
    r"\bzbit[yaeo]\b",
    r"\bzbil[ao]?\b",
    r"\bpekniet\w*",
    r"\bpeknieci\w*",
    r"\bpekl[ao]?\b",
    r"\brozbit\w*",
    r"\brozbil[ao]?\b",
    r"\bstlucz\w*",
    r"\bna\s+czesci\b",
    r"\bdawc[ay]\b",
    r"\b(?:pod|do)\s+napraw[ye]\b",
    r"\b(?:ekran|wyswietlacz|szybk\w*|plecki|tyl|aparat|plyt\w*|gniazdo|port)\s+do\s+wymiany\b",
    r"\b(?:po\s+zalaniu|zalan[yae])\b",
    r"\bwypalon\w*|\bwypaleni\w*|\brozlan\w*",
    r"\b(?:zielon\w*|czarn\w*|bial\w*|rozow\w*|fioletow\w*)\s+(?:lini\w*|pasek|paski|pasy|plam\w*|kropk\w*|kresk\w*|ekran)\b",
    r"\b(?:plam\w*|pasek|paski|pasy|lini[ae]|kresk\w*|kropk\w*)\s+na\s+(?:ekranie|wyswietlaczu)\b",
    r"\b(?:wygiet\w*|krzyw\w*)\s+(?:obudow\w*|ramk\w*|korpus|telefon)\b",
    r"\bnie\s+(?:wlacza|laduje|dziala|reaguje|czyta|lapie|widzi\s+sim)\b",
    r"\b(?:brak|bez)\s+(?:face\s?id|true\s?tone|zasiegu|dzwieku|glosu|wibracji)\b",
    r"\b(?:face\s?id|true\s?tone|dotyk|glosnik|mikrofon|aparat|ladowanie|wi-?fi|bluetooth)\s+nie\s+dziala\b",
    r"\b(?:poza|oprocz)\s+(?:face\s?id|true\s?tone|aparat\w*|glosnik\w*|mikrofon\w*|dotyk\w*)\b",
    r"\bnieznan\w*\s+czesc\b",
    r"\bnieoryginaln\w*\s+(?:ekran|wyswietlacz|bateri\w*|aparat|czesc)\b",
    r"\bzamiennik\b",
    r"\bicloud\b|\bzablokowan\w*|\bblokad\w*|\bbypass\b|\bmdm\b|\bsimlock\b",
    r"\bczarn\w*\s+list\w*|\btryb\s+odzyskiwania\b|\brecovery\s+mode\b|\bbootloop\b|\bmartwy\b",
    r"\b(?:spuchniet\w*|napuchniet\w*)\s+bateri\w*|\bbateri\w*\s+(?:spuchniet\w*|napuchniet\w*)\b",
]
DAMAGED_RE = re.compile("|".join(DAMAGED_PATTERNS))

# Twarde wzorce scamów (działają także dla Warszawy!)
SCAM_PATTERNS = [
    r"nie\s+realizujemy\s+wysylek",
    r"nie\s+korzystamy\s+z\s+przesylek",
    r"(?:do|w)\s+cel(?:ow|ach)\s+reklamowych",
    r"link\s+(?:do\s+naszej\s+strony|w\s+nazwie|w\s+profilu)",
    r"(?:zamowienia|zakup|kup)\s+przez\s+strone",
    r"\b(?:whatsapp|telegram|viber)\b",
    r"\b(?:zaliczk\w*|przedplat\w*)\b",
    r"\b(?:replika|podrob\w*|atrap\w*)\b",
    # Konto prywatne udające sklep/lombard
    r"(?:wystawiam\w*|mozliwa)\s+faktur\w*\s+vat",
    r"paragon\s+(?:i|
