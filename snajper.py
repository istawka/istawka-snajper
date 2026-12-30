import html
import json
import os
import random
import re
import time
from datetime import datetime, timezone
from pathlib import Path
import requests
from curl_cffi import requests as cffi_requests

WEBHOOK_LOCAL = os.environ["DISCORD_WEBHOOK"].strip()
WEBHOOK_DELIVERY = os.environ.get("DISCORD_WEBHOOK_DELIVERY", "").strip() or WEBHOOK_LOCAL
SEEN_FILE = Path("seen.json")

MAX_ALERTS_PER_SCAN = 10
MAX_SEEN_ITEMS = 15000
MIN_BATTERY = 75
LOOP_DURATION_SECONDS = 2100     # 35 min (tryb sztafety pod cron co 30 min -> brak luk)
MIN_SLEEP = 12                   # skan co 12-18 sekund
MAX_SLEEP = 18
SESSION_REFRESH_SECONDS = 900    # odswiezenie sesji co 15 min

SEARCH_QUERY = "iphone"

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

TITLE_BLACKLIST = [
    "etui", "case", "szklo", "folia", "pudelko", "ladowark", "kabel",
    "obudow", "korpus", "ekran", "wyswietlacz", "bateria", "uszkodz",
    "zbit", "pekniet", "rozbit", "stlucz", "blokad", "icloud", "czesci",
    "dawca", "skup", "kupie", "zamian", "raty", "lombard", "zamiennik",
    "replik", "podrob", "klon", "atrapa", "naprawa", "serwis", "hurt",
]

DESC_BLACKLIST = [
    "uszkodz", "zbit", "pekniet", "peknieci", "rozbit", "stlucz", "ukrusz",
    "wylany", "rozlan", "wypalon", "wypaleni", "pasek na ekranie",
    "paski na ekranie", "pasy na ekranie", "linia na ekranie",
    "linie na ekranie", "zielona lini", "zielony ekran", "rozowy ekran",
    "plama na ekranie", "plamka na ekranie", "czarna plam", "zielona plam",
    "martwy piksel", "martwe piksel", "nie wyswietla", "brak obrazu",
    "wygiety", "wygieta", "pogiet",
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

PRIVATE_SHOP_TRAPS = [
    "wystawiam faktur", "wystawiamy faktur", "faktura vat
