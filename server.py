#!/usr/bin/env python3
"""
GF-Tracker Speicher-Server  –  wird von 'GF-Tracker OEFFNEN.bat' gestartet.
Nicht direkt oeffnen – stattdessen die BAT-Datei doppelklicken.
"""
import http.server, json, sys, re, datetime
from pathlib import Path
from urllib.parse import urlparse, parse_qs, urlencode
import urllib.request

# ── GF-Erkennungs-Keywords ────────────────────────────────────────────────────
GF_KEYWORDS = [
    'glutenfrei', 'gluten-frei', 'gluten frei', 'ohne gluten',
    'schär', 'schaer', 'dr. schär', 'dr schär',
    'schnitzer', 'hammermühle', 'hammermuhle',
    'rummo', 'fria', '3 pauly', 'pauly',
    'eat natural', 'nairns', 'schar',
]

HDRS = {
    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36',
    'Accept': 'text/html,application/xhtml+xml,application/json,*/*;q=0.9',
    'Accept-Language': 'de-AT,de;q=0.9,en;q=0.8',
}

def is_gf(text):
    t = text.lower()
    return any(kw in t for kw in GF_KEYWORDS)

def fetch_url(url, timeout=12, extra_headers=None):
    h = dict(HDRS)
    if extra_headers:
        h.update(extra_headers)
    req = urllib.request.Request(url, headers=h)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        ct = r.headers.get('Content-Type', '')
        raw = r.read(300000)
        return raw, ct

# ── Shop-Scraper ──────────────────────────────────────────────────────────────

def scrape_billa():
    """BILLA product-discovery API – GF Aktionsprodukte
    Endpoint: /api/product-discovery/products/search/glutenfrei?inPromotion=true
    Preis in Cents (z.B. 499 = EUR 4.99)
    """
    offers = []
    url = 'https://shop.billa.at/api/product-discovery/products/search/glutenfrei?pageSize=40&enableStatistics=false&enablePersonalization=false&inPromotion=true'
    try:
        raw, _ = fetch_url(url, extra_headers={
            'Accept': 'application/json',
            'Referer': 'https://shop.billa.at/',
            'Origin': 'https://shop.billa.at',
        })
        data = json.loads(raw)
        for it in data.get('results', []):
            if not it.get('inPromotion'):
                continue
            name  = it.get('name', '')
            brand = (it.get('brand') or {}).get('name', '')
            full_name = f"{brand} {name}".strip() if brand and brand.lower() not in name.lower() else name
            slug  = it.get('slug', '')
            imgs  = it.get('images', [])
            img   = imgs[0] if imgs else None
            price_obj  = it.get('price', {})
            promo_val  = (price_obj.get('regular') or {}).get('value')    # cents
            normal_val = (price_obj.get('standard') or {}).get('value')   # cents
            price    = round(promo_val  / 100, 2) if promo_val  else None
            old_price= round(normal_val / 100, 2) if normal_val else None
            prod_url = f'https://shop.billa.at/produkte/{slug}' if slug else 'https://shop.billa.at/aktionen'
            offers.append({'name': full_name, 'price': price, 'oldPrice': old_price,
                           'img': img, 'url': prod_url})
    except Exception as e:
        return [], str(e)
    return offers, None

def scrape_spar():
    """SPAR spar-ics.com API – GF Angebote
    Endpoint: api-scp.spar-ics.com/ecom/pw/v1/search/v1/search
    Filter: inAngebot:true + withoutGluten:true
    Bild-URL: productImage_assetUrl mit {size} → 200x200.jpg
    """
    offers = []
    url = ('https://api-scp.spar-ics.com/ecom/pw/v1/search/v1/search'
           '?query=*&sort=Relevancy:asc&page=1&marketId=8999'
           '&filter=inAngebot:true&filter=withoutGluten:true'
           '&showPermutedSearchParams=false&hitsPerPage=40')
    try:
        raw, _ = fetch_url(url, extra_headers={
            'Accept': 'application/json',
            'Origin': 'https://www.spar.at',
            'Referer': 'https://www.spar.at/',
        })
        data = json.loads(raw)
        for it in data.get('hits', []):
            mv  = it.get('masterValues', {})
            geo = next((g.get('geoValues', {}) for g in mv.get('geoInformation', []) if g.get('market') == '8999'), {})
            brand      = mv.get('name1', '')
            prod_name  = mv.get('name2', '')
            size       = mv.get('name3', '')
            full_name  = f"{brand} {prod_name}".strip() if brand else prod_name
            if size:
                full_name += f' {size}'
            slug       = mv.get('slug', '')
            prod_id    = mv.get('productId', '')
            img_tpl    = mv.get('productImage_assetUrl', '')
            img        = img_tpl.replace('{size}', '200x200.jpg') if img_tpl else None
            price      = geo.get('calculatedPrice')
            old_price  = geo.get('stattPrice') or geo.get('basePrice')
            if old_price == price:
                old_price = None
            prod_url   = f'https://www.spar.at/produkt/{slug}' if slug else f'https://www.spar.at/produkt/{prod_id}'
            if not prod_url.strip('/').endswith(prod_id or slug or ''):
                prod_url = 'https://www.spar.at/produktwelt/suche?inAngebot=true&withoutGluten=true'
            offers.append({'name': full_name, 'price': price, 'oldPrice': old_price,
                           'img': img, 'url': prod_url})
    except Exception as e:
        return [], str(e)
    return offers, None

def scrape_dm():
    """DM Österreich – GF Produktseite (SSR).
    Format im Text: 'Marke: X; Produktname: Y; Preis: Z,ZZ €; Grundpreis: ...'
    """
    offers = []
    url = 'https://www.dm.at/ernaehrung/glutenfrei-878404'
    try:
        raw, _ = fetch_url(url)
        html = raw.decode('utf-8', errors='ignore')
        # SSR-Format: "Marke: X; Produktname: Y; Preis: Z,ZZ €;"
        pattern = re.compile(
            r'Marke:\s*([^;]{1,60});\s*Produktname:\s*([^;]{1,120});\s*Preis:\s*([\d,]+)\s*€'
        )
        seen = set()
        for m in pattern.finditer(html):
            brand    = m.group(1).strip()
            prod     = m.group(2).strip()
            price_s  = m.group(3).replace(',', '.')
            try:
                price = float(price_s)
            except ValueError:
                price = None
            full = f'{brand} {prod}'.strip() if brand else prod
            key  = full.lower()[:40]
            if key in seen:
                continue
            seen.add(key)
            offers.append({'name': full, 'price': price, 'oldPrice': None,
                           'img': None, 'url': url})
            if len(offers) >= 20:
                break
    except Exception as e:
        return [], str(e)
    return offers, None


def scrape_3pauly():
    """3 Pauly Online Shop – alle GF Produkte (SSR).
    Format: 'Produktname\\ngewicht | preis_kg € / Kilogramm\\nX,YY €*'
    """
    offers = []
    categories = [
        ('https://www.3paulyshop.de/Brot',          'https://www.3paulyshop.de/Brot'),
        ('https://www.3paulyshop.de/Backmischungen', 'https://www.3paulyshop.de/Backmischungen'),
        ('https://www.3paulyshop.de/Knabbergebäck',  'https://www.3paulyshop.de/Knabbergebaeck'),
    ]
    try:
        for cat_url, fallback in categories:
            try:
                raw, _ = fetch_url(cat_url)
            except Exception:
                continue
            html = raw.decode('utf-8', errors='ignore')
            # Preis-Pattern: "X,YY €*" surrounded by newlines in SSR text
            price_pat = re.compile(r'([\d,]+)\s*€\*')
            # Produkt-Pattern: lines with "3 PAULY" or "3 Pauly"
            name_pat  = re.compile(r'(3\s*P[Aa][Uu][Ll][Yy][^\n\r]{5,120?}),\s*\d')
            seen_names = set()
            prices = price_pat.findall(html)
            names  = name_pat.findall(html)
            for i, name in enumerate(names):
                name = re.sub(r',\s*Verpackungseinheit.*$', '', name).strip()
                key  = name.lower()[:40]
                if key in seen_names:
                    continue
                seen_names.add(key)
                price = None
                if i < len(prices):
                    try:
                        price = float(prices[i].replace(',', '.'))
                    except ValueError:
                        pass
                offers.append({'name': name, 'price': price, 'oldPrice': None,
                               'img': None, 'url': cat_url})
            if len(offers) >= 15:
                break
    except Exception as e:
        return [], str(e)
    return offers[:15], None


def scrape_generic_html(shop_key, angebote_url):
    """Generischer HTML-Scraper: sucht GF-Keywords auf der Angebote-Seite"""
    offers = []
    err = None
    try:
        raw, _ = fetch_url(angebote_url)
        html = raw.decode('utf-8', errors='ignore')
        # JSON-LD ItemList
        for m in re.finditer(r'"name"\s*:\s*"([^"]{4,100})"', html):
            name = m.group(1)
            if is_gf(name):
                price_m = re.search(r'"price"\s*:\s*"?([0-9]+(?:[.,][0-9]{1,2})?)"?', html[m.start():m.start()+200])
                p = float(price_m.group(1).replace(',','.')) if price_m else None
                offers.append({'name': name, 'price': p, 'oldPrice': None,
                                'img': None, 'url': angebote_url})
        # Deduplizieren
        seen = set()
        deduped = []
        for o in offers:
            k = o['name'].lower()[:40]
            if k not in seen:
                seen.add(k)
                deduped.append(o)
        offers = deduped[:15]
    except Exception as e:
        err = str(e)
    return offers, err

SCRAPERS = {
    'billa':   (scrape_billa,   'https://shop.billa.at/aktionen'),
    'spar':    (scrape_spar,    'https://www.spar.at/produktwelt/suche?inAngebot=true&withoutGluten=true'),
    'hofer':   (lambda: scrape_generic_html('hofer', 'https://www.hofer.at/de/angebote.html'),   'https://www.hofer.at/de/angebote.html'),
    'lidl':    (lambda: scrape_generic_html('lidl',  'https://www.lidl.at/c/glutenfrei/s10074673'), 'https://www.lidl.at/c/glutenfrei/s10074673'),
    'dm':      (scrape_dm,      'https://www.dm.at/ernaehrung/glutenfrei-878404'),
    'mueller': (lambda: scrape_generic_html('mueller', 'https://www.mueller.at/search/?q=glutenfrei'), 'https://www.mueller.at/search/?q=glutenfrei'),
    'pauly':   (scrape_3pauly,  'https://www.3paulyshop.de/'),
}

PORT = 8042
DIR  = Path(__file__).parent
FILE = DIR / 'glutenfreie-produkte.html'
BACKUP = DIR / 'backup' / 'glutenfreie-produkte_vor-letztem-speichern.html'
SCAN_SCRIPT = DIR / 'onlinecheck' / 'gf_scan.py'
SCAN_RESULT = DIR / 'onlinecheck' / 'gf_scan_result.json'

import subprocess, threading
_SCAN_LOCK = threading.Lock()

def update_favorites_file():
    """Nach dem Speichern: Favoritenliste nach onlinecheck/gf_favorites.json (fuer die Cloud-Aufgabe)."""
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location('gf_scan_mod', str(SCAN_SCRIPT))
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        favs, src = mod.load_favorites()
        print(f"Favoriten aktualisiert: {len(favs)} ({src})")
    except Exception as e:
        print('Favoriten-Datei nicht aktualisiert:', e)

def run_scan():
    """Startet gf_scan.py (nur ein Lauf gleichzeitig). Rueckgabe: Fehlertext oder None."""
    if not _SCAN_LOCK.acquire(blocking=False):
        # laeuft schon → auf Ende warten und dann das frische Ergebnis liefern
        with _SCAN_LOCK:
            return None
    try:
        r = subprocess.run([sys.executable, str(SCAN_SCRIPT)], cwd=str(SCAN_SCRIPT.parent),
                           capture_output=True, timeout=900)
        if r.returncode != 0:
            return 'gf_scan.py Fehler: ' + r.stderr.decode('utf-8', 'ignore')[-500:]
        print('Scan fertig.')
        return None
    except subprocess.TimeoutExpired:
        return 'gf_scan.py Timeout (15 Min.)'
    except Exception as e:
        return 'gf_scan.py nicht startbar: ' + str(e)
    finally:
        _SCAN_LOCK.release()

# Nur der Tracker selbst darf zugreifen, keine fremden Webseiten im selben Browser
OWN_HOSTS   = (f'localhost:{PORT}', f'127.0.0.1:{PORT}')
OWN_ORIGINS = tuple('http://' + h for h in OWN_HOSTS)
PAGE_PATHS  = ('/', '/index.html', '/glutenfreie-produkte.html')

def is_app_html(body):
    """True, wenn body die vollstaendige Tracker-Datei ist (Datenzeile und Dateiende vorhanden)."""
    return (re.search(rb'^window\.__GF_DATA__ = .+// GF_DATA_PLACEHOLDER', body, re.M) is not None
            and body.rstrip().endswith(b'</html>'))

class Handler(http.server.BaseHTTPRequestHandler):
    def reject(self, code, text):
        body = json.dumps({'ok': False, 'error': text}, ensure_ascii=False).encode('utf-8')
        self.send_response(code)
        self.send_header('Content-Type', 'application/json; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def is_own_request(self):
        """Prueft Host (gegen DNS-Rebinding), Origin und Sec-Fetch-Site (gegen fremde Webseiten)."""
        if self.headers.get('Host') not in OWN_HOSTS:
            return False
        origin = self.headers.get('Origin')
        if origin is not None and origin not in OWN_ORIGINS:
            return False
        if self.command == 'POST':
            return origin is not None
        # Die Seite selbst darf auch ueber einen Link geoeffnet werden, die Schnittstellen nicht
        return (self.path.split('?')[0] in PAGE_PATHS
                or self.headers.get('Sec-Fetch-Site') not in ('cross-site', 'same-site'))

    def do_GET(self):
        import time
        if not self.is_own_request():
            self.reject(403, 'Anfrage kommt nicht vom GF-Tracker')
            return
        path = self.path.split('?')[0]
        if path in ('/', '/index.html', '/glutenfreie-produkte.html'):
            # Redirect bare requests to versioned URL to bust browser cache
            if '?v=' not in self.path:
                ts = int(time.time())
                self.send_response(302)
                self.send_header('Location', f'/glutenfreie-produkte.html?v={ts}')
                self.end_headers()
                return
            content = FILE.read_bytes()
            self.send_response(200)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Content-Length', str(len(content)))
            self.send_header('Cache-Control', 'no-cache, no-store, must-revalidate')
            self.send_header('Pragma', 'no-cache')
            self.send_header('Expires', '0')
            self.end_headers()
            self.wfile.write(content)
        elif path == '/fetch-offers':
            qs = parse_qs(self.path.split('?',1)[1] if '?' in self.path else '')
            shop_key = qs.get('shop', ['all'])[0]
            now_iso  = datetime.datetime.utcnow().isoformat() + 'Z'

            results = []
            target_shops = list(SCRAPERS.keys()) if shop_key == 'all' else [shop_key]
            for key in target_shops:
                if key not in SCRAPERS:
                    continue
                scraper_fn, fallback_url = SCRAPERS[key]
                try:
                    offers, err = scraper_fn()
                except Exception as e:
                    offers, err = [], str(e)
                results.append({
                    'shop': key,
                    'offers': offers[:20],
                    'scraped': len(offers) > 0,
                    'error': err,
                    'fallbackUrl': fallback_url,
                    'fetchedAt': now_iso,
                })

            body = json.dumps(results, ensure_ascii=False).encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        elif path in ('/scan-result', '/run-scan'):
            # /run-scan: onlinecheck/gf_scan.py ausfuehren (dauert 1-4 Min.), danach Ergebnis liefern
            # /scan-result: zuletzt gespeichertes Ergebnis onlinecheck/gf_scan_result.json
            err = None
            if path == '/run-scan':
                err = run_scan()
            try:
                body = SCAN_RESULT.read_bytes()
                if err:
                    d = json.loads(body.decode('utf-8'))
                    d['runError'] = err
                    body = json.dumps(d, ensure_ascii=False).encode('utf-8')
                code = 200
            except (OSError, ValueError):
                body = json.dumps({'error': err or 'noch kein Scan-Ergebnis vorhanden'}, ensure_ascii=False).encode('utf-8')
                code = 404 if not err else 500
            self.send_response(code)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        elif path == '/og-fetch':
            qs = parse_qs(self.path.split('?',1)[1] if '?' in self.path else '')
            urls = qs.get('url', [])
            result = {'img': None, 'valid': False}
            if urls:
                target = urls[0]
                try:
                    req = urllib.request.Request(target, headers={
                        'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/120 Safari/537.36',
                        'Accept': 'text/html,application/xhtml+xml',
                        'Accept-Language': 'de-AT,de;q=0.9,en;q=0.8',
                    })
                    with urllib.request.urlopen(req, timeout=10) as resp:
                        final_url = resp.url
                        po = urlparse(target)
                        pf = urlparse(final_url)
                        # Redirect auf andere Domain → tot
                        if po.netloc != pf.netloc:
                            result['valid'] = False
                        # Suchanfrage hatte Query-String, Ergebnis hat keinen mehr → auf Homepage umgeleitet
                        elif po.query and not pf.query and len(pf.path.rstrip('/')) <= 1:
                            result['valid'] = False
                        # Direkt auf Root-Pfad ohne Query gelandet (nur für direkte Links prüfen)
                        elif not po.query and len(pf.path.rstrip('/')) < 4:
                            result['valid'] = False
                        else:
                            html_b = resp.read(120000)
                            html_s = html_b.decode('utf-8', errors='ignore')
                            # og:image (beide Attributreihenfolgen)
                            m = re.search(r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)["\']', html_s)
                            if not m:
                                m = re.search(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image["\']', html_s)
                            if m:
                                img = m.group(1).strip()
                                # Kategorie-/Banner-Bilder ausfiltern (Schär-Problem)
                                if not any(x in img for x in ('panoramic','category','banner','placeholder','logo')):
                                    result['img'] = img
                            result['valid'] = True
                except Exception:
                    result['valid'] = False
            body = json.dumps(result).encode()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            self.send_response(404)
            self.end_headers()

    def do_POST(self):
        if not self.is_own_request():
            self.reject(403, 'Anfrage kommt nicht vom GF-Tracker')
            return
        if self.path == '/save':
            n = int(self.headers.get('Content-Length', 0))
            body = self.rfile.read(n)
            if len(body) != n or not is_app_html(body):
                self.reject(400, 'Inhalt ist keine vollstaendige Tracker-Datei')
                return
            BACKUP.parent.mkdir(exist_ok=True)
            BACKUP.write_bytes(FILE.read_bytes())
            FILE.write_bytes(body)
            print(f"Gespeichert ({len(body):,} Bytes)")
            update_favorites_file()
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.end_headers()
            self.wfile.write(b'{"ok":true}')
        else:
            self.send_response(404)
            self.end_headers()

    def log_message(self, *a): pass

try:
    server = http.server.ThreadingHTTPServer(('localhost', PORT), Handler)  # Threads: /run-scan blockiert nichts
    print(f"GF-Server laeuft  –  http://localhost:{PORT}")
    print(f"Datei: {FILE}")
    print("Dieses Fenster offen lassen.\n")
    server.serve_forever()
except OSError:
    # Port bereits belegt = Server laeuft schon → kein Problem
    print("Server laeuft bereits. Dieses Fenster kann geschlossen werden.")
    sys.exit(0)
