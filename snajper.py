import json, os, random, re, time
from datetime import datetime, timezone
from pathlib import Path
import requests
from curl_cffi import requests as cffi_requests
from olx_filters import (
    LOOP_DURATION_SECONDS, MAX_ALERTS_PER_SCAN, MAX_SEEN_ITEMS, MAX_SLEEP,
    MIN_BATTERY, MIN_SLEEP, MODELS, NEARBY_CITIES, PICKUP_ONLY, SEARCH_QUERY,
    SESSION_REFRESH_SECONDS, clean_text, detect_model, extract_specs,
    get_state_text, has_damage_text, is_scam_offer, normalize,
)

WEBHOOK_LOCAL = os.environ["DISCORD_WEBHOOK"].strip()
WEBHOOK_DELIVERY = os.environ.get("DISCORD_WEBHOOK_DELIVERY", "").strip() or WEBHOOK_LOCAL
SEEN_FILE = Path("seen.json")


def load_seen():
    if SEEN_FILE.exists():
        try:
            d = json.loads(SEEN_FILE.read_text(encoding="utf-8"))
            if isinstance(d, list): return {"ids": [str(x) for x in d][-MAX_SEEN_ITEMS:], "fps": []}
            if isinstance(d, dict):
                return {"ids": [str(x) for x in d.get("ids", [])][-MAX_SEEN_ITEMS:], "fps": [str(x) for x in d.get("fps", [])][-MAX_SEEN_ITEMS:]}
        except Exception as e:
            print(f"[WARN] Blad seen.json: {e}")
    return {"ids": [], "fps": []}


def save_seen(seen_data):
    p = {"ids": seen_data["ids"][-MAX_SEEN_ITEMS:], "fps": seen_data["fps"][-MAX_SEEN_ITEMS:]}
    tmp = SEEN_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(p, ensure_ascii=False), encoding="utf-8")
    tmp.replace(SEEN_FILE)


def get_city(offer):
    loc = offer.get("location") or {}
    if isinstance(loc, dict):
        if loc.get("cityName"): return str(loc["cityName"])
        c = loc.get("city")
        if isinstance(c, dict) and c.get("name"): return str(c["name"])
    return "Nieznane"


def make_fingerprint(offer, norm_title, price):
    u = offer.get("user") or {}
    seller = normalize(str(u.get("id") or u.get("name"))) if isinstance(u, dict) and (u.get("id") or u.get("name")) else normalize(get_city(offer))
    return f"{seller}|{re.sub(r'[^a-z0-9]+', '', norm_title)}|{int(round(price / 50.0) * 50)}"


def create_olx_session():
    s = cffi_requests.Session(impersonate="chrome")
    s.headers.update({"Accept": "application/json, text/plain, */*", "Accept-Language": "pl-PL,pl;q=0.9,en-US;q=0.8", "Referer": "https://www.olx.pl/"})
    return s


def fetch_offers(session, query):
    api_err, api_status = "", 0
    try:
        r = session.get("https://www.olx.pl/api/v1/offers/", params={"offset": 0, "limit": 50, "query": query, "sort_by": "created_at:desc"}, timeout=15)
        api_status = r.status_code
        if r.status_code == 200: return r.json().get("data") or [], None, 200
        api_err = f"API {r.status_code}"
    except Exception as e:
        api_err = f"API err: {str(e)[:40]}"
    try:
        r2 = session.get(f"https://www.olx.pl/elektronika/telefony/q-{query.lower().replace(' ', '-')}/?search%5Border%5D=created_at:desc", timeout=15)
        if r2.status_code == 200:
            idx = r2.text.find("window.__PRERENDERED_STATE__")
            eq = r2.text.find("=", idx) if idx != -1 else -1
            if eq != -1:
                pos = eq + 1
                while pos < len(r2.text) and r2.text[pos] in " \t\r\n": pos += 1
                raw_val, _ = json.JSONDecoder().raw_decode(r2.text, pos)
                st = json.loads(raw_val) if isinstance(raw_val, str) else raw_val
                if isinstance(st, dict):
                    return (((st.get("listing") or {}).get("listing") or {}).get("ads")) or [], None, 200
            return [], f"{api_err} | WWW 200 (brak JSON)", 200
        return [], f"{api_err} | WWW {r2.status_code}", r2.status_code
    except Exception as e:
        return [], f"{api_err} | WWW err: {str(e)[:40]}", api_status


def get_price(offer):
    for p in offer.get("params") or []:
        if isinstance(p, dict) and p.get("key") == "price":
            v = p.get("value") or {}
            if isinstance(v, dict) and v.get("value") is not None:
                if v.get("currency", "PLN") != "PLN": return None, "", False
                return float(v["value"]), v.get("label", f"{v['value']} zł"), bool(v.get("negotiable"))
    pr = offer.get("price")
    if isinstance(pr, dict):
        reg = pr.get("regularPrice") or pr
        if reg.get("value") is not None:
            return float(reg["value"]), (pr.get("displayValue") or f"{int(reg['value'])} zł"), bool(reg.get("negotiable") or pr.get("negotiable"))
    return None, "", False


def has_delivery(offer):
    if offer.get("isDeliveryEnabled"): return True
    d, sd = offer.get("delivery") or {}, offer.get("safedeal") or {}
    return bool((isinstance(d, dict) and ((d.get("rock") or {}).get("active") or d.get("isActive"))) or (isinstance(sd, dict) and sd.get("isActive")))


def send_discord(ds, webhook_url, payload):
    for i in range(3):
        try:
            r = ds.post(webhook_url, json=payload, timeout=12)
            if r.status_code in (200, 204):
                time.sleep(0.4)
                return True
            if r.status_code == 429:
                time.sleep(min(float(r.json().get("retry_after", 2)) + 0.5, 10))
                continue
            print(f"[WARN] Discord HTTP {r.status_code}")
            return False
        except Exception as e:
            print(f"[WARN] Discord err ({i+1}): {e}")
            time.sleep(1.0)
    return False


def scan_once(olx_s, disc_s, seen_data, seen_ids, seen_fps):
    sent, dirty = 0, False
    offers, err, status = fetch_offers(olx_s, SEARCH_QUERY)
    if err: return 0, len(offers), err, status
    for o in offers:
        oid = str(o.get("id") or "").strip()
        if not oid or oid in seen_ids: continue
        title, desc = clean_text(o.get("title")), clean_text(o.get("description"))
        nt, nd = normalize(title), normalize(desc)
        model = detect_model(nt)
        if not model or model not in MODELS: continue
        seen_ids.add(oid); seen_data["ids"].append(oid); dirty = True
        st_txt = get_state_text(o)
        if o.get("business") or o.get("isBusiness") or "damaged" in st_txt or "uszkodzon" in st_txt: continue
        if has_damage_text(nt, nd) or is_scam_offer(o, nt, nd): continue
        min_p, max_p = MODELS[model]
        price, plabel, neg = get_price(o)
        if price is None or not (min_p <= price <= max_p): continue
        fp = make_fingerprint(o, nt, price)
        if fp in seen_fps: continue
        city = get_city(o)
        nearby = any(k in normalize(city) for k in NEARBY_CITIES)
        if not nearby and (not has_delivery(o) or any(p in f"{nt} {nd}" for p in PICKUP_ONLY)): continue
        storage, bval, bstr = extract_specs(nt, nd)
        if (bval is not None and bval < MIN_BATTERY) or sent >= MAX_ALERTS_PER_SCAN: continue
        url = o.get("url") or ""
        if url.startswith("/"): url = "https://www.olx.pl" + url
        photos = o.get("photos") or []
        thumb = (photos[0].get("link") if isinstance(photos[0], dict) else photos[0]).replace("{width}x{height}", "600x600") if photos else None
        embed = {
            "title": title, "url": url, "description": f"*{(desc[:220] + '...') if len(desc) > 220 else (desc or 'Brak opisu')}*",
            "color": 0x10B981 if nearby else 0x3B82F6,
            "fields": [
                {"name": "Cena", "value": f"**{plabel}**{' (do negocjacji)' if neg else ''}", "inline": True},
                {"name": "Bateria / Pamięć", "value": f"🔋 {bstr} • 💾 {storage}", "inline": True},
                {"name": "Miasto / Opcja", "value": f"{city} • {'📍 BLISKO (Odbiór!)' if nearby else '📦 Przesyłka OLX'}", "inline": False},
            ],
            "footer": {"text": f"iStawka Snajper v6 • {model}"},
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        if thumb: embed["thumbnail"] = {"url": thumb}
        payload = {"embeds": [embed]}
        if nearby: payload["content"] = "@everyone 📍 **Lokalna okazja w zasięgu odbioru!**"
        if send_discord(disc_s, WEBHOOK_LOCAL if nearby else WEBHOOK_DELIVERY, payload):
            seen_fps.add(fp); seen_data["fps"].append(fp); sent += 1; save_seen(seen_data); dirty = False
    if dirty: save_seen(seen_data)
    return sent, len(offers), None, 200


def main():
    seen_data = load_seen()
    seen_ids, seen_fps = set(seen_data["ids"]), set(seen_data["fps"])
    olx_s, disc_s = create_olx_session(), requests.Session()
    t0 = t_ref = time.time()
    it = errs = 0
    try:
        while True:
            it += 1
            if time.time() - t_ref >= SESSION_REFRESH_SECONDS:
                olx_s, t_ref = create_olx_session(), time.time()
            sent, fetched, err, status = scan_once(olx_s, disc_s, seen_data, seen_ids, seen_fps)
            if err:
                errs += 1
                print(f"[Skan #{it}] BLAD: {err} (z rzedu: {errs})")
                if status in (403, 429): olx_s, t_ref = create_olx_session(), time.time()
                sl = min(120, 20 * errs)
            else:
                errs = 0
                if it == 1 or sent > 0 or it % 5 == 0:
                    print(f"[Skan #{it}] Pobrano: {fetched} | Alerty: {sent} | ID: {len(seen_data['ids'])}")
                sl = random.uniform(MIN_SLEEP, MAX_SLEEP)
            if time.time() - t0 + sl >= LOOP_DURATION_SECONDS:
                print(f"Koniec tury po {int(time.time() - t0)}s ({it} skanow).")
                break
            time.sleep(sl)
    finally:
        save_seen(seen_data)


if __name__ == "__main__":
    main()
