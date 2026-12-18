#!/usr/bin/env python3
"""GF-Sortiment- und Angebots-Scanner.

Scannt das komplette glutenfreie Sortiment jeder Kette aus dem Tab "Einstellungen"
(SHOP_CONFIG + gf_custom_shops der App) - jede Kette nur einmal, egal wie viele Filialen.
Pro Produkt: Marke, Name, Preis, Streichpreis, Angebotsstatus, Foto, Direktlink.

Ausgabe:
  - gf_scan_result.json im selben Ordner
      {date, shops:{key:{name,status,count,offerCount,withImg,withUrl,note}},
       products:[{shop,shopName,brand,name,price,oldPrice,onOffer,img,url}],
       counts, errors, hits, top}
  - stdout im bisherigen Format {counts, errors, hits, top} (fuer die geplante Aufgabe)
"""
import datetime
import html as htmlmod
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
APP_HTML = os.path.join(os.path.dirname(HERE), "glutenfreie-produkte.html")
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/130.0 Safari/537.36")
PAUSE = 0.35  # Sekunden zwischen Requests

KEYWORDS = {
    "hammermühle": ["hafer", "nougat bits", "schoko", "kokos", "mandel", "haferkeks"],
    "schär": ["milk cake", "melto", "mehl", "maxi break", "notes", "pausa", "curvies", "mix b", "mix c",
              "classic brot", "mini snack", "chicken finger", "calzone", "fusilli", "spaghetti", "penne"],
    "freefrom": ["nougatkuss", "nougatkisse", "fruchtjoghurt", "semmelbrösel"],
    "iglo": ["fischstäbchen"],
    "ristorante": ["ristorante", "salame"],
    "3 pauly": ["bandnudeln"],
    "alnavit": ["schoko muffin"],
    "weizenfrei": ["topfengolatsche"],
}

# Marken, deren Sortiment (praktisch) komplett zertifiziert glutenfrei ist
GF_BRANDS = ["schär", "schaer", "dr. schär", "schnitzer", "3 pauly", "pauly", "hammermühle", "hammermuehle",
             "alnavit", "lizza", "bezgluten", "nutri free", "massimo zero", "piaceri mediterranei", "glutano",
             "free from", "freefrom", "frei von", "weizenfrei", "kozo", "bauck gf", "rummo senza glutine"]
GF_WORD = re.compile(r"gluten\s*-?\s*frei|glutenfree|gluten[\s-]free|ohne gluten|senza glutine|\bgf\b", re.I)

# ── Kette je Shop-Key (Filialen → Kette) ─────────────────────────────────────
CHAIN_NAMES = {
    "billa": "BILLA", "spar": "SPAR", "dm": "dm", "lidl": "LIDL", "hofer": "HOFER", "mueller": "Müller",
    "reform": "Reformstark", "thomasphilipps": "Th. Philipps", "schaer": "Dr. Schär", "schnitzer": "Schnitzer",
    "weizenfrei": "Weizenfrei", "pauly": "3 Pauly", "hammermuehle": "Hammermühle", "vital_gourmet": "Vital Gourmet",
    "bipa": "BIPA", "nahfrisch": "Nah&Frisch", "glutenfree": "Gluten Free Krems", "reschfrisch": "Resch&Frisch",
    "apotheke": "Apotheke",
}


def chain_key(key, name=""):
    """Filial-/Shop-Key → Ketten-Key (bevorzugt Key aus SHOP_CONFIG)."""
    s = f"{key} {name}".lower()
    rules = [
        ("reform", "reform"), ("philipps", "thomasphilipps"), ("spar", "spar"), ("billa", "billa"),
        ("hofer", "hofer"), ("lidl", "lidl"), ("mueller", "mueller"), ("müller", "mueller"),
        ("schaer", "schaer"), ("schär", "schaer"), ("schnitzer", "schnitzer"), ("weizenfrei", "weizenfrei"),
        ("pauly", "pauly"), ("hammerm", "hammermuehle"), ("vital", "vital_gourmet"), ("bipa", "bipa"),
        ("nahfrisch", "nahfrisch"), ("nah & frisch", "nahfrisch"), ("nah&frisch", "nahfrisch"),
        ("glutenfree", "glutenfree"), ("gluten free", "glutenfree"), ("resch", "reschfrisch"),
        ("apotheke", "apotheke"),
    ]
    for needle, ck in rules:
        if needle in s:
            return ck
    if key == "dm" or s.startswith("dm "):
        return "dm"
    return key


def app_shops():
    """Liest SHOP_CONFIG-Keys + gf_custom_shops aus der App-HTML. Liefert {chainKey: Anzeigename}."""
    chains = {}
    try:
        src = open(APP_HTML, encoding="utf-8").read()
    except OSError:
        return {k: v for k, v in CHAIN_NAMES.items()}
    m = re.search(r"const SHOP_CONFIG = \{(.*?)\n\};", src, re.S)
    if m:
        for k, n in re.findall(r"^\s*(\w+):\s*\{\s*name:'([^']*)'", m.group(1), re.M):
            chains.setdefault(chain_key(k, n), CHAIN_NAMES.get(chain_key(k, n), n))
    for line in src.split("\n"):
        if line.startswith("window.__GF_DATA__ = "):
            js = line[len("window.__GF_DATA__ = "):]
            js = js[:js.rfind(";")]
            try:
                for s in json.loads(js).get("gf_custom_shops", []):
                    ck = chain_key(s.get("key", ""), s.get("name", ""))
                    chains.setdefault(ck, CHAIN_NAMES.get(ck, s.get("name") or ck))
            except ValueError:
                pass
            break
    return chains or dict(CHAIN_NAMES)


# ── HTTP ─────────────────────────────────────────────────────────────────────
def fetch(url, accept="text/html,application/json;q=0.9,*/*;q=0.8", extra=None, timeout=30, pause=PAUSE):
    h = {"User-Agent": UA, "Accept": accept, "Accept-Language": "de-AT,de;q=0.9"}
    h.update(extra or {})
    for attempt in range(4):
        time.sleep(pause)
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=timeout) as r:
                return r.read().decode("utf-8", "ignore")
        except urllib.error.HTTPError as e:
            # 429 = zu viele Anfragen → Wartezeit des Servers respektieren und erneut versuchen
            if e.code != 429 or attempt == 3:
                raise
            try:
                wait = int(e.headers.get("Retry-After") or 0)
            except ValueError:
                wait = 0
            time.sleep(min(max(wait, 5 * (attempt + 1)), 60))


def fetch_json(url, extra=None, pause=PAUSE):
    return json.loads(fetch(url, "application/json", extra, pause=pause))


def is_gf(brand, name):
    t = f"{brand} {name}".lower()
    return bool(GF_WORD.search(t)) or any(b in t for b in GF_BRANDS)


def money(s):
    if s is None:
        return None
    if isinstance(s, (int, float)):
        return float(s)
    m = re.search(r"(\d+(?:[.,]\d{1,2})?)", str(s).replace("\xa0", " "))
    return float(m.group(1).replace(",", ".")) if m else None


def prod(shop, brand, name, price=None, old=None, offer=None, img=None, url=None):
    price = money(price)
    old = money(old)
    if old is not None and price is not None and old <= price:
        old = None
    if offer is None:
        offer = old is not None
    return {"shop": shop, "shopName": CHAIN_NAMES.get(shop, shop), "brand": (brand or "").strip(),
            "name": htmlmod.unescape(htmlmod.unescape((name or "").strip())), "price": price, "oldPrice": old,
            "onOffer": bool(offer), "img": img or "", "url": url or ""}


# ── Scanner je Kette ─────────────────────────────────────────────────────────
def scan_billa():
    out, seen = [], set()
    for page in range(0, 12):
        d = fetch_json("https://shop.billa.at/api/product-discovery/products/search/glutenfrei"
                       f"?page={page}&pageSize=100&enableStatistics=false&enablePersonalization=false",
                       {"Referer": "https://shop.billa.at/"})
        res = d.get("results") or []
        gf_on_page = 0
        for r in res:
            brand = (r.get("brand") or {}).get("name") or ""
            name = r.get("name") or ""
            if not is_gf(brand, name) or r.get("sku") in seen:
                continue
            seen.add(r.get("sku"))
            gf_on_page += 1
            p = r.get("price") or {}
            cur = (p.get("regular") or {}).get("value")
            std = (p.get("standard") or {}).get("value") if isinstance(p.get("standard"), dict) else None
            o = prod("billa", brand, name, cur / 100 if cur else None, std / 100 if std else None,
                     bool(r.get("inPromotion")), (r.get("images") or [None])[0],
                     f"https://shop.billa.at/produkte/{r.get('slug')}" if r.get("slug") else "")
            o["_sku"] = r.get("sku")
            out.append(o)
        if len(res) < 100 or gf_on_page == 0:
            break
    # Angebote: nur über inPromotion=true sichtbar (dort stehen Aktions- und Streichpreis)
    byid = {o["_sku"]: o for o in out}
    for page in range(0, 5):
        d = fetch_json("https://shop.billa.at/api/product-discovery/products/search/glutenfrei"
                       f"?page={page}&pageSize=100&enableStatistics=false&enablePersonalization=false&inPromotion=true",
                       {"Referer": "https://shop.billa.at/"})
        res = d.get("results") or []
        for r in res:
            brand = (r.get("brand") or {}).get("name") or ""
            name = r.get("name") or ""
            if not is_gf(brand, name):
                continue
            p = r.get("price") or {}
            cur = (p.get("regular") or {}).get("value")
            old = (p.get("standard") or {}).get("value") if isinstance(p.get("standard"), dict) else None
            old = old or p.get("crossed")
            o = prod("billa", brand, name, cur / 100 if cur else None, old / 100 if old else None, True,
                     (r.get("images") or [None])[0],
                     f"https://shop.billa.at/produkte/{r.get('slug')}" if r.get("slug") else "")
            o["_sku"] = r.get("sku")
            if r.get("sku") in byid:
                byid[r.get("sku")].update({k: o[k] for k in ("price", "oldPrice", "onOffer")})
            else:
                out.append(o)
        if len(res) < 100:
            break
    for o in out:
        o.pop("_sku", None)
    return out, ""


def _spar_hits(query, extra_filter=""):
    hits, page = [], 1
    while page <= 15:
        d = fetch_json("https://api-scp.spar-ics.com/ecom/pw/v1/search/v1/search?"
                       f"query={urllib.parse.quote(query)}&sort=Relevancy:asc&page={page}&marketId=8999"
                       f"{extra_filter}&hitsPerPage=40", {"Origin": "https://www.spar.at"})
        h = d.get("hits") or []
        hits += h
        total = d.get("totalHits") or 0
        if not h or page * 40 >= total:
            break
        page += 1
    return hits


def scan_spar():
    out, seen = [], set()
    hits = _spar_hits("glutenfrei")
    for b in ("schär", "schnitzer", "free from", "hammermühle", "3 pauly", "alnavit", "lizza", "bezgluten"):
        hits += _spar_hits(b, "&filter=withoutGluten:true")
    for h in hits:
        m = h.get("masterValues") or {}
        brand = m.get("name1") or ""
        name = m.get("name2") or ""
        pid = m.get("productId") or h.get("id")
        if pid in seen or not is_gf(brand, name):
            continue
        seen.add(pid)
        g = ((m.get("geoInformation") or [{}])[0]).get("geoValues") or {}
        img = (m.get("productImage_assetUrl") or "").replace("HB_{size}px.{ext}", "HB_200px.jpg") \
            .replace("{size}", "200").replace("{ext}", "jpg")
        url = f"https://www.spar.at/produktwelt/{m['slug']}" if m.get("slug") else ""
        out.append(prod("spar", brand, name, g.get("calculatedPrice"), g.get("stattPrice"),
                        bool(g.get("inAngebot")) or bool(g.get("stattPrice")), img, url))
    return out, "Produktlink aus API-Slug gebaut (spar.at blockt automatische Prüfung)"


def scan_dm():
    out, seen, page, pages = [], set(), 0, 1
    while page < min(pages, 25):
        d = fetch_json("https://product-search.services.dmtech.com/at/search/crawl"
                       f"?query=glutenfrei&pageSize=60&currentPage={page}",
                       None, pause=2.0)
        pages = d.get("totalPages") or 1
        gf_on_page = 0
        for p in d.get("products") or []:
            t = p.get("tileData") or {}
            brand = p.get("brandName") or ((t.get("brand") or {}).get("name")) or ""
            name = p.get("title") or ((t.get("title") or {}).get("tileHeadline")) or ""
            if p.get("dan") in seen or not is_gf(brand, name):
                continue
            seen.add(p.get("dan"))
            gf_on_page += 1
            pr = ((t.get("price") or {}).get("price")) or {}
            old = None
            for k, v in pr.items():
                if k != "current" and isinstance(v, dict) and v.get("value"):
                    old = v.get("value")
            img = ((t.get("images") or [{}])[0]).get("tileSrc") or ""
            rel = t.get("self") or p.get("relativeProductUrl") or ""
            out.append(prod("dm", brand, name, (pr.get("current") or {}).get("value"), old, None, img,
                            ("https://www.dm.at" + rel) if rel.startswith("/") else rel))
        if gf_on_page == 0:  # Treffer nach Relevanz sortiert → ab hier nichts Glutenfreies mehr
            break
        page += 1
    return out, ""


def _shopify(base, shop, brand_default, keep=lambda p: True):
    out = []
    for page in range(1, 15):
        d = fetch_json(f"{base}/products.json?limit=250&page={page}")
        ps = d.get("products") or []
        for p in ps:
            if not keep(p):
                continue
            vs = p.get("variants") or [{}]
            v = min(vs, key=lambda x: money(x.get("price")) or 9e9)
            img = ((p.get("images") or [{}])[0]).get("src") or ""
            if img and "?" not in img:
                img += "?width=300"
            elif img:
                img += "&width=300"
            vendor = (p.get("vendor") or brand_default).strip()
            if vendor.lower() in ("nimm dir weizenfrei",):
                vendor = "Weizenfrei"
            title = (p.get("title") or "").strip()
            title = re.sub(r"\s+-\s+" + re.escape(vendor) + r"\s*$", "", title, flags=re.I)  # "… - Schär"
            title = re.sub(r"\*\*.*?\*\*|\(NEU\)|NEU\s*!+", " ", title, flags=re.I)  # "**MHD …**", "NEU !!"
            parts = title.rsplit(" - ", 1)  # Hersteller-Anhang "… 250g - Schär" entfernen
            if len(parts) == 2 and not re.search(r"\d", parts[1]) and len(parts[1].split()) <= 4:
                title = parts[0]
            title = re.sub(r"\s{2,}", " ", title).strip(" -")
            out.append(prod(shop, vendor, title, v.get("price"),
                            v.get("compare_at_price"), None, img, f"{base}/products/{p.get('handle')}"))
        if len(ps) < 250:
            break
    return out


def scan_weizenfrei():
    return _shopify("https://weizenfrei.co.at", "weizenfrei", "Weizenfrei",
                    lambda p: p.get("vendor", "").lower() != "gutschein" and "gutschein" not in p.get("title", "").lower()), \
        "ganzes Sortiment glutenfrei"


def scan_schnitzer():
    def keep(p):  # schnitzer.eu verkauft auch Getreidemühlen → nur Lebensmittel mit GF-Kennzeichnung
        tags = [t.lower() for t in p.get("tags") or []]
        return p.get("product_type") == "Lebensmittel" or "glutenfrei" in tags or "mail-glutenfree" in tags
    return _shopify("https://www.schnitzer.eu", "schnitzer", "Schnitzer", keep),         "Shop schnitzer.eu (schnitzer.de hat SSL-Fehler); Mühlen/Zubehör ausgefiltert"


def scan_vital():
    def keep(p):
        tags = [t.lower() for t in p.get("tags") or []]
        return "glutenfrei" in tags
    return _shopify("https://vital-gourmet.at", "vital_gourmet", "Vital Gourmet", keep), "nur Artikel mit Tag GLUTENFREI"


def scan_hammermuehle():
    out, seen = [], set()
    box = re.compile(r'class="card product-box(.*?)(?=class="card product-box|</main>|$)', re.S)
    for page in range(1, 25):
        h = fetch(f"https://www.hammermuehle-shop.de/shop/alle-produkte/?p={page}")
        new = 0
        for b in box.findall(h):
            m = re.search(r'<a href="([^"]+)"\s*title="([^"]+)"\s*class="product-image-link', b)
            if not m or m.group(1) in seen:
                continue
            url, name = m.group(1), htmlmod.unescape(m.group(2))
            seen.add(url)
            new += 1
            if re.search(r"backbuch|gutschein|tasse|tasche|\bbuch\b|merch|probierpaket", name, re.I):
                continue
            img = re.search(r'<img src="([^"]+)"', b)
            price = re.search(r'class="product-price[^"]*">\s*([\d.,]+)', b)
            old = re.search(r'class="list-price-price">\s*([\d.,]+)', b)
            out.append(prod("hammermuehle", "Hammermühle", name, price and price.group(1),
                            old and old.group(1), None, img and img.group(1), url))
        if new == 0:
            break
    return out, "ganzes Sortiment glutenfrei"


def scan_schaer():
    out, seen = [], set()
    art = re.compile(r'<article about="(/de-at/p/[^"]+)"(.*?)</article>', re.S)
    for page in range(0, 30):
        h = fetch("https://www.schaer.com/de-at/produkte" + (f"?page={page}" if page else ""))
        new = 0
        for path, body in art.findall(h):
            if path in seen:
                continue
            seen.add(path)
            new += 1
            name = re.search(r'itemprop="name" content="([^"]+)"', body)
            img = re.search(r'itemprop="image" content="([^"]+)"', body)
            out.append(prod("schaer", "Schär", name.group(1) if name else path.rsplit("/", 1)[-1],
                            None, None, False, img and img.group(1), "https://www.schaer.com" + path))
        if new == 0:
            break
    return out, "Hersteller-Seite ohne Preise/Angebote"


def _nuxt(html):
    m = re.search(r'<script[^>]*id="__NUXT_DATA__"[^>]*>(.*?)</script>', html, re.S)
    if not m:
        return None
    arr = json.loads(m.group(1))

    def R(i, depth=0):
        v = arr[i]
        if depth > 14:
            return None
        if isinstance(v, dict):
            return {k: R(x, depth + 1) if isinstance(x, int) else x for k, x in v.items()}
        if isinstance(v, list):
            if v and isinstance(v[0], str) and v[0] in ("Reactive", "ShallowReactive", "Ref", "ShallowRef"):
                return R(v[1], depth + 1) if len(v) > 1 else None
            return [R(x, depth + 1) if isinstance(x, int) else x for x in v]
        return v

    for i, v in enumerate(arr):
        if isinstance(v, dict) and "products" in v and "pagination" in v:
            return R(i)
    return None


def scan_pauly():
    out, seen = [], set()
    for cat in ("brot", "backzutaten", "fruehstueck", "gebaeck", "snacks", "teigwaren"):
        for page in range(1, 6):
            d = _nuxt(fetch(f"https://www.3paulyshop.de/{cat}" + (f"?page={page}" if page > 1 else "")))
            if not d:
                break
            ps = d.get("products") or []
            for p in ps:
                try:
                    iid, vid = p["item"]["id"], p["variation"]["id"]
                except (KeyError, TypeError):
                    continue
                if (iid, vid) in seen:
                    continue
                seen.add((iid, vid))
                t = p.get("texts") or {}
                pr = (p.get("prices") or {})
                cur = ((pr.get("default") or {}).get("price") or {}).get("value")
                rrp = ((pr.get("rrp") or {}).get("price") or {}).get("value") if isinstance(pr.get("rrp"), dict) else None
                imgs = ((p.get("images") or {}).get("all") or [{}])
                out.append(prod("pauly", "3 Pauly", t.get("name1") or t.get("name2"), cur, rrp, None,
                                imgs[0].get("urlMiddle") if imgs else "",
                                f"https://www.3paulyshop.de/{t.get('urlPath')}_{iid}_{vid}"))
            total = (d.get("pagination") or {}).get("totals") or 0
            if page * max(len(ps), 1) >= total or not ps:
                break
    return out, "ganzes Sortiment glutenfrei"


def blocked(url, why):
    """Eine normale Anfrage; liefert der Shop Daten, wird trotzdem nicht geparst (kein Parser hinterlegt)."""
    def fn():
        try:
            fetch(url)
            return None, f"{why} – Seite erreichbar, aber Produkte werden per JavaScript nachgeladen"
        except urllib.error.HTTPError as e:
            return None, f"{why} (HTTP {e.code}{' – Bot-Schutz' if e.code in (401, 403) else ''})"
        except Exception as e:
            return None, f"{why} ({type(e).__name__})"
    return fn


def static(note):
    return lambda: (None, note)


SCANNERS = {
    "billa": scan_billa,
    "spar": scan_spar,
    "dm": scan_dm,
    "lidl": blocked("https://www.lidl.at/c/glutenfrei/s10074673", "Lidl-Produktsuche verlangt Login-Token"),
    "hofer": blocked("https://www.hofer.at/de/sortiment.html", "hofer.at sperrt automatische Abrufe"),
    "mueller": blocked("https://www.mueller.at/search/?q=glutenfrei", "mueller.at sperrt automatische Abrufe"),
    "schaer": scan_schaer,
    "schnitzer": scan_schnitzer,
    "weizenfrei": scan_weizenfrei,
    "pauly": scan_pauly,
    "hammermuehle": scan_hammermuehle,
    "vital_gourmet": scan_vital,
    "reform": static("reformstark.at hat keinen Online-Shop/keine Produktliste"),
    "thomasphilipps": static("thomas-philipps.at: keine durchsuchbare Lebensmittel-Produktliste gefunden"),
    "bipa": static("bipa.at: kein glutenfreies Lebensmittel-Sortiment online"),
    "nahfrisch": static("Nah&Frisch: Einzelhändler ohne Online-Sortiment"),
    "glutenfree": static("Gluten Free Krems: Website nicht erreichbar (DNS)"),
    "reschfrisch": static("Resch&Frisch: keine öffentliche Produktliste mit GF-Filter"),
    "apotheke": static("Apotheke: kein Online-Shop"),
}


# ── Favoriten (gleiche Regel wie in der App: ≥ FAV_MIN Einkäufe + manuell gf_favorites) ──
FAV_MIN = 3
_ALIASES = [
    (re.compile(r"\bdr\.?\s*sch(ae|a|ä)r\b|\bsch(ae|ä)r\b|\bschar\b"), " schaer "),
    (re.compile(r"\bhammerm(ue|ü|u)hle\b|\bhm\b"), " hammermuehle "),
    (re.compile(r"\brewe frei von\b|\bfrei von\b"), " freivon "),
    (re.compile(r"\bspar free from\b|\bfree ?from\b"), " freefrom "),
    (re.compile(r"\bnimm dir weizenfrei\b"), " weizenfrei "),
    (re.compile(r"\b3 ?pauly\b"), " pauly "),
]
_STOP = set("glutenfrei glutenfreie glutenfreier glutenfreies gluten frei free gf glutenfr bio und mit der die das "
            "von the and stk stueck packung pkg neu laktosefrei vegan st ca senza glutine".split())


def _clean(name):
    t = re.sub(r"\((?=[^)]*(\d+\s*x|coupon|nach|rabatt|preis|aktion|%|korrektur))[^)]*\)", " ", name or "", flags=re.I)
    t = re.sub(r"^\s*\d+\s*x\s+", " ", t, flags=re.I)
    t = re.sub(r"\*\*.*?\*\*", " ", t)
    return re.sub(r"\s{2,}", " ", t).strip()


def norm(brand, name):
    t = (" " + (brand or "") + " " + _clean(name) + " ").lower()
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss"), ("é", "e"), ("è", "e"), ("ê", "e")):
        t = t.replace(a, b)
    for rx, rp in _ALIASES:
        t = rx.sub(rp, t)
    qty = []

    def q(m):
        v = float(m.group(1).replace(",", "."))
        u = m.group(2)
        if u in ("kg", "l"):
            v *= 1000
        u = {"gr": "g", "kg": "g", "l": "ml"}.get(u, u)
        qty.append(f"{round(v)}{u}")
        return " "
    t = re.sub(r"(\d+(?:[.,]\d+)?)\s*(kg|g|gr|ml|l|stk|stueck|er)\b", q, t)
    toks = sorted(set(w for w in re.sub(r"[^a-z0-9]+", " ", t).split()
                      if len(w) >= 2 and w not in _STOP and not re.fullmatch(r"\d+x?", w)))
    return {"key": " ".join(toks), "toks": toks, "qty": ",".join(sorted(qty))}


def _same_qty(a, b):
    return not a["qty"] or not b["qty"] or a["qty"] == b["qty"]


class Index:
    def __init__(self, prods=()):
        self.by_key, self.by_tok = {}, {}
        for p in prods:
            self.add(p)

    def add(self, p):
        n = norm(p.get("brand"), p.get("name"))
        if not n["key"]:
            return
        self.by_key.setdefault(n["key"], []).append((p, n))
        for t in n["toks"]:
            self.by_tok.setdefault(t, []).append((p, n))

    def find(self, n):
        for p, pn in self.by_key.get(n["key"], []):
            if _same_qty(pn, n):
                return p
        if len(n["toks"]) < 2:
            return None
        rare = min(n["toks"], key=lambda t: len(self.by_tok.get(t, [])))
        for p, c in self.by_tok.get(rare, []):
            if not _same_qty(c, n) or len(c["toks"]) < 2:
                continue
            small, big = (c["toks"], n["toks"]) if len(c["toks"]) <= len(n["toks"]) else (n["toks"], c["toks"])
            if len(small) < 3 or len(big) - len(small) > 1:
                continue
            if all(t in big for t in small):
                return p
        return None


FAV_FILE = os.path.join(HERE, "gf_favorites.json")


def load_favorites():
    """Favoriten [{id,brand,name,buys}] und Quelle.
    1) aus der App-HTML (Elternordner) → zusätzlich nach gf_favorites.json schreiben
    2) sonst aus gf_favorites.json (z.B. Cloud-Aufgabe, die nur onlinecheck/ sieht)
    3) sonst [] (KEYWORDS-Fallback)"""
    favs = favorites_from_html()
    if favs is not None:
        try:
            with open(FAV_FILE, "w", encoding="utf-8") as f:
                json.dump({"updated": datetime.datetime.now().isoformat(timespec="seconds"), "minBuys": FAV_MIN,
                           "favorites": favs}, f, ensure_ascii=False, indent=1)
        except OSError:
            pass
        return favs, "html"
    try:
        with open(FAV_FILE, encoding="utf-8") as f:
            return json.load(f).get("favorites") or [], "gf_favorites.json"
    except (OSError, ValueError):
        return [], None


def favorites_from_html():
    """Favoriten aus der zuletzt gespeicherten App-HTML; None wenn die HTML nicht erreichbar ist."""
    try:
        src = open(APP_HTML, encoding="utf-8").read()
    except OSError:
        return None
    static = []
    m = re.search(r"const PRODUCTS = \[(.*?)\n\];", src, re.S)
    if m:
        for line in m.group(1).split("\n"):
            pid = re.search(r"\bid:'([^']*)'", line)
            nm = re.search(r"\bname:'((?:[^'\\]|\\.)*)'", line)
            if pid and nm:
                br = re.search(r"\bbrand:'((?:[^'\\]|\\.)*)'", line)
                static.append({"id": pid.group(1), "brand": br.group(1) if br else "", "name": nm.group(1)})
    data = {}
    for line in src.split("\n"):
        if line.startswith("window.__GF_DATA__ = "):
            js = line[len("window.__GF_DATA__ = "):]
            try:
                data = json.loads(js[:js.rfind(";")])
            except ValueError:
                data = {}
            break
    custom = data.get("gf_custom_products") or []
    allp = static + custom
    by_id = {p["id"]: p for p in allp}
    idx = Index(allp)
    buys = {}
    for pur in data.get("gf_purchases") or []:
        seen = set()
        for it in pur.get("items") or []:
            if it.get("gf") not in (True, "natur") or not it.get("name"):
                continue
            p = by_id.get(it.get("productId")) or idx.find(norm("", it["name"]))
            if p and p["id"] not in seen:
                seen.add(p["id"])
                buys[p["id"]] = buys.get(p["id"], 0) + 1
    fav = data.get("gf_favorites") or {}
    add, remove = set(fav.get("add") or []), set(fav.get("remove") or [])
    out = []
    for p in allp:
        n = buys.get(p["id"], 0)
        if p["id"] in add or (p["id"] not in remove and n >= FAV_MIN):
            out.append({"id": p["id"], "brand": p.get("brand") or "", "name": p.get("name") or "", "buys": n})
    return out


# ── Von Natur aus glutenfrei im Angebot (laut Shop glutenfrei, aber nicht zertifiziert) ──
NONFOOD = re.compile(r"shampoo|duschgel|waschmittel|weichspüler|spülmittel|zahnpasta|deo\b|windel|tierfutter|katzen|hunde|"
                     r"reiniger|toilett|klopapier|taschentuch|kosmetik|creme\b|lotion|batterie|kerze|blumen|pflanze", re.I)


def _nat(shop, brand, name, price, old, url):
    price, old = money(price), money(old)
    save = round(old - price, 2) if old and price is not None and old > price else 0
    return {"shop": CHAIN_NAMES.get(shop, shop), "brand": (brand or "").strip(), "name": (name or "").strip(),
            "price": price, "was": old if save else None, "save": save, "url": url or ""}


def natural_offers():
    out, errs = [], {}
    # BILLA: Aktionen mit Glutenfrei-Badge (pp-glutenfr), ohne GF-Kennzeichnung/GF-Marke
    try:
        for page in range(0, 5):
            d = fetch_json("https://shop.billa.at/api/product-discovery/products/search/glutenfrei"
                           f"?page={page}&pageSize=100&enableStatistics=false&enablePersonalization=false&inPromotion=true",
                           {"Referer": "https://shop.billa.at/"})
            res = d.get("results") or []
            for r in res:
                brand = (r.get("brand") or {}).get("name") or ""
                name = r.get("name") or ""
                if is_gf(brand, name) or "pp-glutenfr" not in (r.get("badges") or []) or NONFOOD.search(name):
                    continue
                p = r.get("price") or {}
                cur = (p.get("regular") or {}).get("value")
                old = ((p.get("standard") or {}).get("value") if isinstance(p.get("standard"), dict) else None) or p.get("crossed")
                out.append(_nat("billa", brand, name, cur / 100 if cur else None, old / 100 if old else None,
                                f"https://shop.billa.at/produkte/{r.get('slug')}" if r.get("slug") else ""))
            if len(res) < 100:
                break
    except Exception as e:
        errs["BILLA"] = f"{type(e).__name__}: {e}"[:150]
    # SPAR: inAngebot + withoutGluten, ohne GF-Kennzeichnung/GF-Marke
    try:
        for h in _spar_hits("*", "&filter=inAngebot:true&filter=withoutGluten:true"):
            m = h.get("masterValues") or {}
            brand, name = m.get("name1") or "", m.get("name2") or ""
            if is_gf(brand, name) or NONFOOD.search(name):
                continue
            g = ((m.get("geoInformation") or [{}])[0]).get("geoValues") or {}
            out.append(_nat("spar", brand, name, g.get("calculatedPrice"), g.get("stattPrice"),
                            f"https://www.spar.at/produktwelt/{m['slug']}" if m.get("slug") else ""))
    except Exception as e:
        errs["SPAR"] = f"{type(e).__name__}: {e}"[:150]
    seen, byshop = set(), {}
    for o in out:
        k = (o["shop"], o["brand"].lower(), o["name"].lower())
        if k in seen:
            continue
        seen.add(k)
        byshop.setdefault(o["shop"], []).append(o)
    for v in byshop.values():
        v.sort(key=lambda o: -o["save"])
    return byshop, errs


def match(it):
    brand = it["brand"].lower()
    text = (it["brand"] + " " + it["name"]).lower()
    for b, kws in KEYWORDS.items():
        if b in brand or (b == "schär" and ("schar" in brand or "schaer" in brand)) or \
                (b == "freefrom" and "free from" in brand):
            for k in kws:
                if k in text:
                    return True
    return False


def main():
    only = set(a for a in sys.argv[1:] if not a.startswith("-"))
    chains = app_shops()
    for k in SCANNERS:  # bekannte Scanner immer mitnehmen
        chains.setdefault(k, CHAIN_NAMES.get(k, k))
    result = {"date": datetime.date.today().isoformat(), "scannedAt": datetime.datetime.now().isoformat(timespec="seconds"),
              "shops": {}, "products": [], "counts": {}, "errors": {}, "hits": [], "top": []}
    for ck, cname in chains.items():
        if only and ck not in only:
            continue
        fn = SCANNERS.get(ck)
        info = {"name": CHAIN_NAMES.get(ck, cname), "status": "nicht scanbar", "count": 0, "offerCount": 0,
                "withImg": 0, "withUrl": 0, "note": ""}
        t0 = time.time()
        if not fn:
            info["note"] = "kein Scanner für diesen Shop hinterlegt"
        else:
            try:
                items, note = fn()
                info["note"] = note or ""
                if items is not None:
                    seen, uniq = set(), []
                    for it in items:
                        key = (it["brand"].lower(), it["name"].lower())
                        if it["name"] and key not in seen:
                            seen.add(key)
                            uniq.append(it)
                    info.update(status="ok", count=len(uniq), offerCount=sum(1 for i in uniq if i["onOffer"]),
                                withImg=sum(1 for i in uniq if i["img"]), withUrl=sum(1 for i in uniq if i["url"]))
                    result["products"] += uniq
                    result["counts"][info["name"]] = info["offerCount"]
            except Exception as e:
                info.update(status="fehler", note=f"{type(e).__name__}: {e}"[:200])
                result["errors"][info["name"]] = info["note"]
        info["secs"] = round(time.time() - t0, 1)
        result["shops"][ck] = info
        print(f"# {ck:15s} {info['status']:14s} {info['count']:4d} Produkte, {info['offerCount']:3d} Angebote "
              f"({info['secs']}s) {info['note']}", file=sys.stderr)

    # Schutz vor Teil-Ergebnissen (04.12.2026): Shops, die heute mit Fehler abbrechen (z. B. Cloud-VM ohne
    # Zugriff), behalten ihre Produkte vom letzten erfolgreichen Lauf (gf_scan_lastgood.json).
    # Alte Angebote werden dabei NICHT übernommen (onOffer=False), damit kein veralteter Preis gemeldet wird.
    lg_path = os.path.join(HERE, "gf_scan_lastgood.json")
    try:
        with open(lg_path, encoding="utf-8") as f:
            lastgood = json.load(f)
    except Exception:
        lastgood = {}
    for ck, info in result["shops"].items():
        if info["status"] == "ok" and info["count"] > 0:
            lastgood[ck] = {"scannedAt": result["scannedAt"],
                            "products": [p for p in result["products"] if p["shop"] == ck]}
        elif info["status"] == "fehler" and lastgood.get(ck, {}).get("products"):
            old_p = [dict(p, onOffer=False, oldPrice=None) for p in lastgood[ck]["products"]]
            result["products"] += old_p
            info.update(status="alt", count=len(old_p), offerCount=0,
                        withImg=sum(1 for i in old_p if i["img"]), withUrl=sum(1 for i in old_p if i["url"]),
                        note=f"heute nicht erreichbar ({info['note'][:80]}) – Produkte vom {lastgood[ck]['scannedAt'][:10]} behalten")
    with open(lg_path, "w", encoding="utf-8") as f:
        json.dump(lastgood, f, ensure_ascii=False)

    offers = []
    for p in result["products"]:
        if not p["onOffer"]:
            continue
        o = {"shop": p["shopName"], "brand": p["brand"], "name": p["name"], "price": p["price"],
             "was": p["oldPrice"], "url": p["url"], "img": p["img"]}
        o["save"] = round(o["was"] - o["price"], 2) if o["was"] and o["price"] is not None else 0
        offers.append(o)
    # Treffer = Angebote für Favoriten (oft gekauft / manuell), KEYWORDS als Ergänzung/Fallback
    favs, fav_src = load_favorites()
    if not fav_src:
        result["errors"]["Favoriten"] = "Favoriten nicht gefunden (weder App-HTML noch gf_favorites.json) – nur KEYWORDS"
    fidx = Index(favs)
    for o in offers:
        f = fidx.find(norm(o["brand"], o["name"]))
        if f:
            o["fav"] = f"{f['brand']} {f['name']}".strip()
            o["buys"] = f["buys"]
    result["favorites"] = len(favs)
    result["favoritesSource"] = fav_src
    result["hits"] = sorted([o for o in offers if o.get("fav") or match(o)],
                            key=lambda o: (not o.get("fav"), -(o.get("buys") or 0), -o["save"]))
    hk = {(o["shop"], o["brand"], o["name"]) for o in result["hits"]}
    result["top"] = sorted([o for o in offers if (o["shop"], o["brand"], o["name"]) not in hk],
                           key=lambda o: -o["save"])[:5]
    # others = alle übrigen GF-Angebote (nicht in hits), je Shop nach Ersparnis sortiert
    others = {}
    for o in offers:
        if (o["shop"], o["brand"], o["name"]) in hk:
            continue
        others.setdefault(o["shop"], []).append(
            {"name": f"{o['brand']} {o['name']}".strip() if o["brand"] and o["brand"].lower() not in o["name"].lower() else o["name"],
             "price": o["price"], "was": o["was"], "save": o["save"], "url": o["url"]})
    for v in others.values():
        v.sort(key=lambda o: -o["save"])
    result["others"] = dict(sorted(others.items(), key=lambda kv: -len(kv[1])))
    result["notScannable"] = {i["name"]: i["note"] for i in result["shops"].values() if i["status"] != "ok"}
    # 2. Kategorie: von Natur aus glutenfrei im Angebot (nicht in "Produkte", keine Duplikate zu hits/others)
    natural = {}
    if not only or only & {"billa", "spar"}:
        t0 = time.time()
        gfkeys = {(o["shop"], o["brand"].lower(), o["name"].lower()) for o in offers}
        nat, nerr = natural_offers()
        for shop, lst in nat.items():
            lst = [o for o in lst if (o["shop"], o["brand"].lower(), o["name"].lower()) not in gfkeys]
            if lst:
                natural[shop] = lst
        result["naturalErrors"] = nerr
        print(f"# natural         {sum(len(v) for v in natural.values())} Angebote ({round(time.time() - t0, 1)}s) {nerr or ''}",
              file=sys.stderr)
    result["natural"] = natural
    with open(os.path.join(HERE, "gf_scan_result.json"), "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=1)
    out = json.dumps({"counts": result["counts"], "errors": result["errors"],
                      "hits": [{k: v for k, v in o.items() if k != "img"} for o in result["hits"]],
                      "top": [{k: v for k, v in o.items() if k != "img"} for o in result["top"]],
                      "others": result["others"], "notScannable": result["notScannable"],
                      "natural": result["natural"]},
                     ensure_ascii=False, indent=1)
    sys.stdout.buffer.write(out.encode("utf-8") + b"\n")


if __name__ == "__main__":
    main()
