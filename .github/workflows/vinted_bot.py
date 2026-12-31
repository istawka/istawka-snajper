import json, os, random, re, time
from datetime import datetime, timezone
from pathlib import Path
from curl_cffi import requests as cffi_requests
from olx_filters import (
    MAX_ALERTS_PER_SCAN, MAX_SEEN_ITEMS, MODELS, NEARBY_CITIES,
    TITLE_BLACKLIST, clean_text, detect_model, normalize,
)

WEBHOOK_LOCAL = os.environ["DISCORD_WEBHOOK"].strip()
WEBHOOK_DELIVERY = os.environ.get("DISCORD_WEBHOOK_DELIVERY", "").strip() or WEBHOOK_LOCAL
SEEN_FILE = Path("seen_vinted.json")
LOOP_DURATION_SECONDS, MIN_SLEEP, MAX_SLEEP = 1680, 18, 28
SESSION_REFRESH_SECONDS, SHIPPING_ESTIMATE_PLN, SEARCH_QUERY = 600, 12.0, "iphone"


def load_seen():
    if SEEN_FILE.exists():
        try:
            d = json.loads(SEEN_FILE.read_text(encoding="utf-8"))
            ids = d if isinstance(d, list) else d.get("ids", [])
            return [str(x) for x in ids][-MAX_SEEN_ITEMS:]
        except Exception as e:
            print(f"[WARN] Blad seen_vinted.json: {e}")
    return []


def save_seen(seen_list):
    tmp = SEEN_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(seen_list[-MAX_SEEN_ITEMS:], ensure_ascii=False), encoding="utf-8")
    tmp.replace(SEEN_FILE)


def init_session():
    s = cffi_requests.Session(impersonate="chrome")
    s.headers.update({
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "pl-PL,pl;q=0.9,en-US;q=0.8",
        "Referer": "https://www.vinted.pl/",
    })
    anon_id = ""
    try:
        r = s.get("https://www.vinted.pl/", timeout=20)
        anon_id = r.headers.get("X-Anon-Id") or r.headers.get("x-anon-id") or ""
        print(f"[INIT] Sesja Vinted status: {r.status_code} | anon_id: {'OK' if anon_id else 'brak'}")
    except Exception as e:
        print(f"[INIT] Blad startu sesji: {str(e)[:80]}")
    return s, anon_id


def parse_rsc_items(html_text):
    start_tag, end_tag = 'self.__next_f.push([1,"', '"])</script>'
    parts, idx = [], html_text.find(start_tag)
    while idx >= 0:
        end = html_text.find(end_tag, idx + len(start_tag))
        if end < 0: break
        try: parts.append(json.loads(f'"{html_text[idx + len(start_tag):end]}"'))
        except ValueError: pass
        idx = html_text.find(start_tag, end + len(end_tag))
    stream = "".join(parts)
    if not stream: return []
    dec = json.JSONDecoder()
    pos = 0
    while True:
        pos = stream.find('"items":[', pos)
        if pos < 0: break
        try:
            arr, _ = dec.raw_decode(stream, pos + 8)
            if isinstance(arr, list) and arr and isinstance(arr[0], dict):
                out = [x["productItem"] if isinstance(x, dict) and isinstance(x.get("productItem"), dict) else x for x in arr]
                if any(isinstance(x, dict) and "title" in x and "id" in x for x in out[:3]):
                    return out
        except ValueError:
            pass
        pos += 9
    return []


def fetch_items(session, anon_id):
    hdrs = {
        "Accept": "application/json, text/plain, */*",
        "Origin": "https://www.vinted.pl",
        "Referer": "https://www.vinted.pl/catalog?search_text=iphone&order=newest_first",
        "Locale": "pl-PL",
    }
    if anon_id: hdrs["X-Anon-Id"] = anon_id
    params = {"search_text": SEARCH_QUERY, "order": "newest_first", "page": 1, "per_page": 48}
    api_err, status = "", 0
    try:
        r = session.get("https://api.vinted.pl/svc-catalogue/items", params=params, headers=hdrs, timeout=18)
        status = r.status_code
        if r.status_code == 200:
            data = r.json()
            items = data.get("items") or (data.get("catalog") or {}).get("items") or []
            if items: return items, "API", None, 200
            api_err = "API 200 (0 ofert)"
        else:
            api_err = f"API {r.status_code}"
    except Exception as e:
        api_err = f"API err: {str(e)[:40]}"
    try:
        r2 = session.get("https://www.vinted.pl/catalog", params={"search_text": SEARCH_QUERY, "order": "newest_first"}, timeout=25)
        status = r2.status_code
        if r2.status_code == 200:
            items = parse_rsc_items(r2.text)
            return (items, "WWW", None, 200) if items else ([], "WWW", f"{api_err} | WWW 200 (brak RSC)", 200)
        return [], "WWW", f"{api_err} | WWW {r2.status_code}", r2.status_code
    except Exception as e:
        return [], "WWW", f"{api_err} | WWW err: {str(e)[:40]}", status


def parse_price(obj):
    if isinstance(obj, (int, float)): return float(obj), "PLN"
    if isinstance(obj, str):
        m = re.search(r"\d+(?:[.,]\d+)?", obj)
        return (float(m.group(0).replace(",", ".")), "PLN") if m else (None, "")
    if isinstance(obj, dict):
        amt = obj.get("amount")
        cur = str(obj.get("currency_code") or obj.get("currencyCode") or "PLN").upper()
        try: return (float(str(amt).replace(",", ".")), cur) if amt is not None else (None, cur)
        except ValueError: return None, cur
    return None, ""


def extract_item(raw):
    if not isinstance(raw, dict): return None
    iid, title = str(raw.get("id") or "").strip(), clean_text(raw.get("title") or "")
    if not iid or not title: return None
    price, cur = parse_price(raw.get("price"))
    if price is None or cur != "PLN": return None
    tot, _ = parse_price(raw.get("total_item_price") or raw.get("totalItemPrice"))
    total_prot = tot if tot is not None else round(price * 1.05 + 3.0, 2)
    url = str(raw.get("url") or raw.get("path") or f"/items/{iid}")
    if url.startswith("/"): url = "https://www.vinted.pl" + url
    box = raw.get("itemBox") or raw.get("item_box") or {}
    sl = str(box.get("secondLine") or box.get("second_line") or "")
    cond = str(raw.get("status") or (sl.split("·")[-1].strip() if sl else "") or "Nie podano")
    user = raw.get("user") if isinstance(raw.get("user"), dict) else {}
    city = str(raw.get("city") or user.get("city") or "").strip()
    photo = raw.get("photo") or (raw["photos"][0] if isinstance(raw.get("photos"), list) and raw["photos"] else None)
    thumb = (photo.get("url") or photo.get("full_size_url")) if isinstance(photo, dict) else (photo if isinstance(photo, str) else None)
    return {"id": iid, "title": title, "price": price, "total_prot": total_prot, "url": url, "condition": cond, "city": city, "thumb": thumb}


def send_discord(webhook_url, payload):
    for i in range(3):
        try:
            r = cffi_requests.post(webhook_url, json=payload, timeout=12)
            if r.status_code in (200, 204):
                time.sleep(0.4)
                return True
            if r.status_code == 429:
                time.sleep(min(float(r.json().get("retry_after", 2)) + 0.5, 10))
                continue
            print(f"[WARN] Discord HTTP {r.status_code}")
            return False
        except Exception as e:
            print(f"[WARN] Discord err ({i + 1}): {str(e)[:60]}")
            time.sleep(1.0)
    return False


def scan_once(session, anon_id, seen_list, seen_set):
    items, src, err, status = fetch_items(session, anon_id)
    if err: return 0, 0, src, err, status
    sent, dirty = 0, False
    for raw in items:
        item = extract_item(raw)
        if not item or item["id"] in seen_set: continue
        nt = normalize(item["title"])
        model = detect_model(nt)
        if not model or model not in MODELS: continue
        seen_set.add(item["id"]); seen_list.append(item["id"]); dirty = True
        if any(w in nt for w in TITLE_BLACKLIST) or "zadowalajac" in normalize(item["condition"]): continue
        min_p, max_p = MODELS[model]
        nearby = bool(item["city"]) and any(k in normalize(item["city"]) for k in NEARBY_CITIES)
        eff = item["price"] if nearby else (item["total_prot"] + SHIPPING_ESTIMATE_PLN)
        if not (min_p <= eff <= max_p) or sent >= MAX_ALERTS_PER_SCAN: continue
        badge = "📍 VINTED ODBIÓR" if nearby else "📦 VINTED WYSYŁKA"
        embed = {
            "title": f"{badge} • {item['title']}", "url": item["url"],
            "color": 0x10B981 if nearby else 0x06B6D4,
            "fields": [
                {"name": "Cena", "value": f"**{item['price']:.0f} zł** (z ochroną: {item['total_prot']:.0f} zł)", "inline": True},
                {"name": "Stan", "value": item["condition"], "inline": True},
                {"name": "Miasto / Model", "value": f"{item['city'] or 'Wysyłka PL'} • {model}", "inline": False},
            ],
            "footer": {"text": f"iStawka Vinted ({src}) • {model}"},
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        if item["thumb"]: embed["thumbnail"] = {"url": item["thumb"]}
        payload = {"embeds": [embed]}
        if nearby: payload["content"] = "@everyone 📍 **Lokalna okazja Vinted!**"
        if send_discord(WEBHOOK_LOCAL if nearby else WEBHOOK_DELIVERY, payload):
            sent += 1; save_seen(seen_list); dirty = False
    if dirty: save_seen(seen_list)
    return sent, len(items), src, None, 200


def main():
    seen_list = load_seen()
    seen_set = set(seen_list)
    session, anon_id = init_session()
    t0 = t_ref = time.time()
    it = errs = 0
    try:
        while True:
            it += 1
            if time.time() - t_ref >= SESSION_REFRESH_SECONDS:
                session, anon_id = init_session(); t_ref = time.time()
            sent, fetched, src, err, status = scan_once(session, anon_id, seen_list, seen_set)
            if err:
                errs += 1
                print(f"[WARN] Cykl #{it}: {err} (bledy z rzedu: {errs})")
                if status in (401, 403, 429):
                    session, anon_id = init_session(); t_ref = time.time()
                sl = min(90, 15 * errs)
            else:
                errs = 0
                if it == 1 or sent > 0 or it % 4 == 0:
                    print(f"[SCAN #{it}] ({src}) Pobrano: {fetched} | Alerty: {sent} | ID: {len(seen_list)}")
                sl = random.uniform(MIN_SLEEP, MAX_SLEEP)
            if time.time() - t0 + sl >= LOOP_DURATION_SECONDS:
                print(f"[DONE] Koniec tury po {int(time.time() - t0)}s ({it} skanow).")
                break
            time.sleep(sl)
    finally:
        save_seen(seen_list)


if __name__ == "__main__":
    main()
