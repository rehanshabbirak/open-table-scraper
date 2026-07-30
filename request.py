import requests
import json
import subprocess
import os
import csv
import socket
import select
import base64
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from urllib.parse import urlparse, parse_qs, quote_plus
from lxml import html
from curl_cffi import requests as curl_requests
from DrissionPage import ChromiumPage, ChromiumOptions
import time
import re
import random

def refresh_cookies():
    """Run the Puppeteer script to get fresh cookies"""
    print("Fetching fresh cookies via Puppeteer...")
    result = subprocess.run(
        ["node", "script.js"],
        capture_output=True,
        text=True,
        cwd=os.path.dirname(os.path.abspath(__file__))
    )
    if result.returncode != 0:
        raise Exception(f"Puppeteer script failed: {result.stderr}")
    print(result.stdout)

def load_cookies():
    """Load cookies from JSON file"""
    with open("cookies.json", "r") as f:
        return json.load(f)

def load_hashes():
    """Load persisted query hashes from JSON file"""
    try:
        with open("hashes.json", "r") as f:
            return json.load(f)
    except FileNotFoundError:
        return {}

def _geocode_opentable(location, cookies, hashes):
    """Try OpenTable's Autocomplete API. Returns (lat, lon, metro_id) or None."""
    auto_hash = hashes.get('Autocomplete', '')
    if not auto_hash:
        print("  [geo] Autocomplete hash missing from hashes.json — skipping OT API")
        return None
    try:
        payload = {
            'operationName': 'Autocomplete',
            'variables': {
                'term': location,
                'latitude': 37.7829745,
                'longitude': -122.4182459,
                'useNewVersion': True,
            },
            'extensions': {
                'persistedQuery': {'version': 1, 'sha256Hash': auto_hash},
            },
        }
        auto_headers = {
            'accept': '*/*',
            'content-type': 'application/json',
            'origin': 'https://www.opentable.com',
            'user-agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/146.0.0.0 Safari/537.36',
            'x-csrf-token': cookies.get('OT-Interactive-SessionId', ''),
        }
        resp = requests.post(
            'https://www.opentable.com/dapi/fe/gql',
            params={'optype': 'query', 'opname': 'Autocomplete'},
            cookies=cookies,
            headers=auto_headers,
            json=payload,
            timeout=10,
        )
        print(f"  [geo] Autocomplete HTTP {resp.status_code}")
        if not resp.text.strip():
            print("  [geo] Empty response body")
            return None
        body = resp.json()
        if isinstance(body, list):
            body = body[0]
        data = body.get('data') or {}
        suggestions = (
            (data.get('autocomplete') or {}).get('suggestions') or
            (data.get('autocomplete') or {}).get('results') or
            data.get('suggestions') or []
        )
        if not suggestions:
            print(f"  [geo] No suggestions — raw: {str(body)[:300]}")
            return None
        best = suggestions[0]
        lat      = best.get('latitude')  or best.get('lat')
        lon      = best.get('longitude') or best.get('lon') or best.get('lng')
        metro_id = best.get('metroId')   or best.get('metro_id')
        if lat is None or lon is None:
            print(f"  [geo] No coords in suggestion — keys: {list(best.keys())}")
            return None
        return float(lat), float(lon), metro_id
    except Exception as e:
        print(f"  [geo] OT Autocomplete error: {e}")
        return None


def _geocode_nominatim(location):
    """Fall back to Nominatim (OpenStreetMap). Returns (lat, lon, None) or None."""
    try:
        resp = requests.get(
            "https://nominatim.openstreetmap.org/search",
            params={'q': location, 'format': 'json', 'limit': 1, 'countrycodes': 'us'},
            headers={'User-Agent': 'OpenTableScraper/1.0'},
            timeout=10,
        )
        results = resp.json()
        if not results:
            return None
        r = results[0]
        return float(r['lat']), float(r['lon']), None
    except Exception as e:
        print(f"  [geo] Nominatim error: {e}")
        return None


def geocode_location(location, cookies, hashes):
    """
    Resolve a location string to coordinates.
    Tries OpenTable's Autocomplete API first, falls back to Nominatim.
    Returns (lat, lon, nw_lat, nw_lon, se_lat, se_lon, metro_id) or None.
    """
    result = _geocode_opentable(location, cookies, hashes) or _geocode_nominatim(location)
    if not result:
        return None
    lat, lon, metro_id = result
    span = 0.3
    print(f"  [geo] '{location}' → lat={lat:.4f}, lon={lon:.4f}" +
          (f", metroId={metro_id}" if metro_id else " (no metroId)"))
    return lat, lon, lat + span, lon - span, lat - span, lon + span, metro_id


def _get_geo_from_browser(keyword):
    """
    Open Chrome, search OpenTable with the keyword, wait for the URL to be
    updated with geocoded coordinates, then return the parsed geo tuple and
    intent term.  Returns (geo, intent_term) or (None, keyword.lower()).
    """
    co = ChromiumOptions()
    co.set_browser_path(_CHROME_PATH)
    co.auto_port()
    co.set_argument("--disable-blink-features=AutomationControlled")
    co.set_argument("--disable-infobars")
    co.set_argument("--no-sandbox")
    co.set_argument("--window-size=1920,1080")

    print(f"  [browser] Opening Chrome for '{keyword}'...")
    browser = ChromiumPage(co)
    browser.get(f"https://www.opentable.com/s?term={quote_plus(keyword)}")

    captured_url = None
    deadline = time.time() + 20
    while time.time() < deadline:
        current_url = browser.url
        if 'latitude=' in current_url and 'metroId=' in current_url:
            captured_url = current_url
            break
        time.sleep(0.5)

    browser.quit()

    if not captured_url:
        print("  [browser] URL never updated with coordinates — falling back to geocoding.")
        return None, keyword.lower()

    qs = parse_qs(urlparse(captured_url).query)

    def _get(key, default=None):
        v = qs.get(key)
        return v[0] if v else default

    lat      = _get('latitude')
    lon      = _get('longitude')
    metro_id = _get('metroId')

    if lat is None or lon is None:
        print("  [browser] No coordinates found in URL.")
        return None, keyword.lower()

    lat, lon = float(lat), float(lon)
    if metro_id:
        metro_id = int(metro_id)

    intent_term = _get('intentModifiedTerm') or keyword.lower()
    span = 0.3
    geo = (lat, lon, lat + span, lon - span, lat - span, lon + span, metro_id)

    print(f"  [browser] lat={lat}, lon={lon}, metroId={metro_id}, intent='{intent_term}'")
    return geo, intent_term


def parse_opentable_url(url):
    """
    Parse an OpenTable search URL and extract all search parameters.
    Returns (location, date_str, time_str, party_size, geo, intent_term).
    """
    qs = parse_qs(urlparse(url).query)

    def get(key, default=None):
        v = qs.get(key)
        return v[0] if v else default

    # Coordinates
    lat      = get('latitude')
    lon      = get('longitude')
    metro_id = get('metroId')
    if lat is None or lon is None:
        return None
    lat, lon = float(lat), float(lon)
    if metro_id:
        metro_id = int(metro_id)
    span = 0.3
    geo = (lat, lon, lat + span, lon - span, lat - span, lon + span, metro_id)

    # Date / time  — dateTime=2026-04-23T19:00:00
    date_str = datetime.today().strftime("%Y-%m-%d")
    time_str = "19:00"
    raw_dt = get('dateTime')
    if raw_dt:
        try:
            dt = datetime.strptime(raw_dt[:16], "%Y-%m-%dT%H:%M")
            date_str = dt.strftime("%Y-%m-%d")
            time_str = dt.strftime("%H:%M")
        except ValueError:
            pass

    # Party size
    party_size = int(get('covers', 2))

    # Location label (use originalTerm or term)
    location = get('originalTerm') or get('term') or get('intentModifiedTerm') or 'unknown'
    intent_term = get('intentModifiedTerm') or location.lower()

    print(f"  [url] Parsed: '{location}' | {date_str} {time_str} | {party_size} people")
    print(f"  [url] Coords: lat={lat}, lon={lon}, metroId={metro_id}")
    return location, date_str, time_str, party_size, geo, intent_term


def get_user_inputs():
    """Prompt user for all search parameters including keywords and proxy choice."""
    print("\n=== OpenTable Restaurant Search ===\n")

    # Step 1: keywords (comma-separated)
    raw = input("Enter keyword(s), comma-separated (e.g. 'sushi in LA, pizza NYC'): ").strip()
    if not raw:
        raw = "restaurants"
    keywords = [k.strip() for k in raw.split(",") if k.strip()]
    if not keywords:
        keywords = ["restaurants"]

    # Step 2: date
    while True:
        date_str = input("Enter date (YYYY-MM-DD) [default: today]: ").strip()
        if not date_str:
            date_str = datetime.today().strftime("%Y-%m-%d")
        try:
            datetime.strptime(date_str, "%Y-%m-%d")
            break
        except ValueError:
            print("Invalid date format. Please use YYYY-MM-DD.")

    # Step 3: time
    while True:
        time_str = input("Enter time (HH:MM, 24h format) [default: 19:00]: ").strip()
        if not time_str:
            time_str = "19:00"
        try:
            datetime.strptime(time_str, "%H:%M")
            break
        except ValueError:
            print("Invalid time format. Please use HH:MM (e.g. 19:00).")

    # Step 4: party size
    while True:
        party_str = input("Enter number of people [default: 2]: ").strip()
        if not party_str:
            party_size = 2
            break
        try:
            party_size = int(party_str)
            if party_size > 0:
                break
            print("Party size must be at least 1.")
        except ValueError:
            print("Please enter a valid number.")

    # Step 5: page limit
    while True:
        page_limit_str = input("Scrape all pages or enter a max number of pages [default: all]: ").strip().lower()
        if not page_limit_str or page_limit_str == 'all':
            max_pages = None
            break
        try:
            max_pages = int(page_limit_str)
            if max_pages > 0:
                break
            print("Number of pages must be at least 1.")
        except ValueError:
            print("Please enter a valid number or 'all'.")

    # Step 6: proxy
    proxy_ans = input("Use residential proxy? (yes/no) [default: no]: ").strip().lower()
    use_proxy = proxy_ans in ("yes", "y")

    return keywords, date_str, time_str, party_size, max_pages, use_proxy

DETAIL_FIELDS = [
    'location', 'price', 'dining_style', 'hours_of_operation',
    'website', 'payment_options', 'dress_code', 'catering',
    'private_party_facilities', 'delivery_and_takeout', 'phone_number',
    'cuisines', 'neighborhood_detail', 'cross_street', 'parking_details',
    'executive_chef', 'additional',
]


# ---------------------------------------------------------------------------
# Browser profile pool — each entry pairs a curl_cffi impersonate target with
# matching UA + sec-ch-ua headers so TLS fingerprint and headers stay coherent.
# Profiles cover Chrome 116-133 on Windows and macOS.
# ---------------------------------------------------------------------------
_BROWSER_PROFILES = [
    {
        'impersonate': 'chrome116',
        'user_agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/116.0.0.0 Safari/537.36',
        'sec_ch_ua': '"Chromium";v="116", "Not)A;Brand";v="24", "Google Chrome";v="116"',
        'sec_ch_ua_platform': '"Windows"',
        'sec_ch_ua_mobile': '?0',
    },
    {
        'impersonate': 'chrome119',
        'user_agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/119.0.0.0 Safari/537.36',
        'sec_ch_ua': '"Google Chrome";v="119", "Chromium";v="119", "Not?A_Brand";v="24"',
        'sec_ch_ua_platform': '"Windows"',
        'sec_ch_ua_mobile': '?0',
    },
    {
        'impersonate': 'chrome120',
        'user_agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
        'sec_ch_ua': '"Not_A Brand";v="8", "Chromium";v="120", "Google Chrome";v="120"',
        'sec_ch_ua_platform': '"Windows"',
        'sec_ch_ua_mobile': '?0',
    },
    {
        'impersonate': 'chrome124',
        'user_agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36',
        'sec_ch_ua': '"Chromium";v="124", "Google Chrome";v="124", "Not-A.Brand";v="99"',
        'sec_ch_ua_platform': '"Windows"',
        'sec_ch_ua_mobile': '?0',
    },
    {
        'impersonate': 'chrome131',
        'user_agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36',
        'sec_ch_ua': '"Google Chrome";v="131", "Chromium";v="131", "Not_A Brand";v="24"',
        'sec_ch_ua_platform': '"Windows"',
        'sec_ch_ua_mobile': '?0',
    },
    {
        'impersonate': 'chrome124',
        'user_agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36',
        'sec_ch_ua': '"Chromium";v="124", "Google Chrome";v="124", "Not-A.Brand";v="99"',
        'sec_ch_ua_platform': '"macOS"',
        'sec_ch_ua_mobile': '?0',
    },
    {
        'impersonate': 'chrome131',
        'user_agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36',
        'sec_ch_ua': '"Google Chrome";v="131", "Chromium";v="131", "Not_A Brand";v="24"',
        'sec_ch_ua_platform': '"macOS"',
        'sec_ch_ua_mobile': '?0',
    },
]

_ACCEPT_LANGUAGES = [
    'en-US,en;q=0.9',
    'en-US,en;q=0.9,es;q=0.8',
    'en-US,en;q=0.8',
    'en-GB,en-US;q=0.9,en;q=0.8',
    'en-US,en;q=0.9,fr;q=0.7',
]


def _random_profile():
    return random.choice(_BROWSER_PROFILES)


def _random_lang():
    return random.choice(_ACCEPT_LANGUAGES)


# ---------------------------------------------------------------------------
# DrissionPage detail scraping
# Drives a real Chrome instance — Akamai's JS sensor executes normally.
#
# Proxy: Chrome → local forwarder (127.0.0.1:18181) → ScrapeOps residential.
# Chrome never sees a proxy auth challenge so no popup appears.
# ---------------------------------------------------------------------------
_CHROME_PATH          = "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe"
_PROXY_HOST           = "residential-proxy.scrapeops.io"
_PROXY_PORT           = 8181
_PROXY_USER           = "scrapeops"
_PROXY_PASS           = "fe41d9b5-9504-41bc-bb15-ed4f91c38917"
_LOCAL_PORT           = 18181   # local listen port — must differ from _PROXY_PORT
_SESSION_ROTATE_EVERY = 12      # rotate residential IP every N restaurant pages

# # Resources that add no scraping value but cost proxy bandwidth.
# # Blocking these cuts consumption by ~70-80%.
_BLOCKED_PATTERNS = [
    "*.jpg", "*.jpeg", "*.png", "*.gif", "*.webp", "*.svg", "*.ico",
    "*.woff", "*.woff2", "*.ttf", "*.eot", "*.otf",
    "*.mp4", "*.mp3", "*.webm", "*.avi",
    "*google-analytics*", "*googletagmanager*", "*doubleclick*",
    "*facebook.com/tr*", "*amplitude*", "*segment.io*", "*mixpanel*",
]


class _ProxyForwarder:
    """
    Local TCP proxy: Chrome → 127.0.0.1:18181 → ScrapeOps (with auth injected).
    Handles both plain HTTP and HTTPS CONNECT tunnels.

    Sticky sessions: the same residential IP is reused for _SESSION_ROTATE_EVERY
    pages, then a fresh IP is requested.
    """
    def __init__(self):
        self._session_id = 0
        self._lock = threading.Lock()
        self._server = None
        self._refresh_auth()

    def _refresh_auth(self):
        session_user = f"{_PROXY_USER}-session-{self._session_id}"
        creds = base64.b64encode(f"{session_user}:{_PROXY_PASS}".encode()).decode()
        self._auth = f"Proxy-Authorization: Basic {creds}"

    def rotate_session(self):
        with self._lock:
            self._session_id += 1
            self._refresh_auth()
        print(f"  [proxy] IP rotated → session {self._session_id}")

    def _get_auth(self):
        with self._lock:
            return self._auth

    def start(self):
        self._server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._server.bind(("127.0.0.1", _LOCAL_PORT))
        self._server.listen(128)
        threading.Thread(target=self._accept_loop, daemon=True).start()
        print(f"  [proxy] Forwarder listening on 127.0.0.1:{_LOCAL_PORT} → {_PROXY_HOST}:{_PROXY_PORT}")

    def stop(self):
        if self._server:
            try: self._server.close()
            except Exception: pass

    def _accept_loop(self):
        while True:
            try:
                client, _ = self._server.accept()
                threading.Thread(target=self._handle, args=(client,), daemon=True).start()
            except Exception:
                break

    @staticmethod
    def _relay(src, dst):
        try:
            while True:
                r, _, _ = select.select([src], [], [], 15)
                if not r: break
                data = src.recv(65536)
                if not data: break
                dst.sendall(data)
        except Exception:
            pass
        for s in (src, dst):
            try: s.close()
            except Exception: pass

    def _handle(self, client):
        try:
            buf = b""
            while b"\r\n\r\n" not in buf:
                chunk = client.recv(4096)
                if not chunk: client.close(); return
                buf += chunk

            first_line = buf.split(b"\r\n")[0].decode(errors="replace")
            method = first_line.split(" ")[0].upper()

            try:
                upstream = socket.create_connection((_PROXY_HOST, _PROXY_PORT), timeout=20)
            except Exception as e:
                print(f"  [proxy] Cannot reach upstream: {e}")
                client.close(); return

            if method == "CONNECT":
                hdr, _, tail = buf.partition(b"\r\n\r\n")
                lines = hdr.decode(errors="replace").split("\r\n")
                lines.insert(1, self._get_auth())
                upstream.sendall(("\r\n".join(lines) + "\r\n\r\n").encode() + tail)

                resp = b""
                while b"\r\n\r\n" not in resp:
                    chunk = upstream.recv(4096)
                    if not chunk: break
                    resp += chunk

                status = resp.split(b"\r\n")[0]
                print(f"  [proxy] CONNECT {first_line.split()[1] if len(first_line.split()) > 1 else '?'} → {status.decode(errors='replace')}")
                if b"200" in status:
                    client.sendall(b"HTTP/1.1 200 Connection established\r\n\r\n")
                    threading.Thread(target=self._relay, args=(upstream, client), daemon=True).start()
                    self._relay(client, upstream)
                else:
                    print(f"  [proxy] CONNECT failed: {resp[:200]}")
                    client.sendall(b"HTTP/1.1 502 Bad Gateway\r\nContent-Length: 0\r\n\r\n")
                    upstream.close(); client.close()
            else:
                hdr, _, body = buf.partition(b"\r\n\r\n")
                lines = hdr.decode(errors="replace").split("\r\n")
                lines.insert(1, self._get_auth())
                upstream.sendall(("\r\n".join(lines) + "\r\n\r\n").encode() + body)
                self._relay(upstream, client)

        except Exception as e:
            print(f"  [proxy] Handler error: {e}")
            try: client.close()
            except Exception: pass


_forwarder = None  # started in main only if user chooses proxy


def _block_resources(browser):
    """Block images, fonts, media and analytics via CDP to cut proxy bandwidth."""
    try:
        browser.run_cdp("Network.enable")
        browser.run_cdp("Network.setBlockedURLs", urls=_BLOCKED_PATTERNS)
    except Exception:
        pass


def _launch_browser(use_proxy=False):
    """Launch a stealth Chrome instance, optionally routed through the proxy."""
    co = ChromiumOptions()
    co.set_browser_path(_CHROME_PATH)
    co.auto_port()
    if use_proxy:
        co.set_argument(f"--proxy-server=127.0.0.1:{_LOCAL_PORT}")
    co.set_argument("--blink-settings=imagesEnabled=false")
    co.set_argument("--disable-blink-features=AutomationControlled")
    co.set_argument("--disable-infobars")
    co.set_argument("--no-sandbox")
    co.set_argument("--window-size=1920,1080")
    browser = ChromiumPage(co)
    if use_proxy:
        _block_resources(browser)
    return browser


BROWSER_REFRESH_EVERY = 30  # relaunch Chrome after this many URLs


def _warmup(browser, use_proxy=False):
    """Visit homepage; verify proxy IP first if proxy is enabled."""
    if use_proxy:
        print("  [proxy] Verifying proxy IP...")
        try:
            browser.get("https://api.ipify.org?format=json")
            time.sleep(2)
            print(f"  [proxy] IP: {browser.html}")
        except Exception as e:
            print(f"  [proxy] Verification failed: {e}")

    print("  [warmup] Visiting homepage...")
    browser.get("https://www.opentable.com/")
    time.sleep(3)
    print("  [warmup] Session ready.\n")


def _scrape_details(all_restaurants, use_proxy=False):
    """Scrape detail pages sequentially, relaunching Chrome every BROWSER_REFRESH_EVERY URLs."""
    total = len(all_restaurants)
    results = [None] * total

    browser = _launch_browser(use_proxy)
    _warmup(browser, use_proxy)
    scraped_since_refresh = 0
    cooldown_counter = 0
    next_cooldown_at = random.randint(20, 25)

    try:
        for i, r in enumerate(all_restaurants):
            base = flatten_restaurant(r)
            profile_url = base.get("profileLink")
            name = base.get("name", "")

            if not profile_url:
                results[i] = {**base}
                continue

            if use_proxy and scraped_since_refresh > 0 and scraped_since_refresh % _SESSION_ROTATE_EVERY == 0:
                _forwarder.rotate_session()

            # Relaunch browser every BROWSER_REFRESH_EVERY URLs to get a fresh
            # Akamai session and avoid the session being flagged over time.
            if scraped_since_refresh > 0 and scraped_since_refresh % BROWSER_REFRESH_EVERY == 0:
                print(f"\n  [refresh] {scraped_since_refresh} URLs done — relaunching browser...\n")
                try:
                    browser.quit()
                except Exception:
                    pass
                browser = _launch_browser(use_proxy)
                _warmup(browser, use_proxy)

            print(f"  [{i + 1}/{total}] Scraping: {name}")
            details = {}

            for attempt in range(1, 4):
                try:
                    browser.get(profile_url)
                    time.sleep(random.uniform(1.5, 3.5))

                    page_html = browser.html
                    page_title = browser.title or ""

                    if "Access Denied" in page_html or "Access Denied" in page_title:
                        wait_s = attempt * random.uniform(4, 8)
                        print(f"  [blocked] {name} (attempt {attempt}/3) — waiting {wait_s:.1f}s")
                        time.sleep(wait_s)
                        continue

                    details = _parse_details_from_html(page_html)
                    print(f"  OK  [{len(details)} fields] {profile_url}")
                    break

                except Exception as e:
                    print(f"  [Error] {profile_url}: {e} (attempt {attempt}/3)")
                    time.sleep(random.uniform(1.5, 3.5))

            scraped_since_refresh += 1
            cooldown_counter += 1

            if cooldown_counter >= next_cooldown_at:
                pause = random.uniform(15, 45)
                print(f"\n  [cooldown] Pausing {pause:.1f}s after {cooldown_counter} URLs (server throttle prevention)...\n")
                time.sleep(pause)
                cooldown_counter = 0
                next_cooldown_at = random.randint(20, 25)

            for field in DETAIL_FIELDS:
                details.setdefault(field, "")
            catering = details.get("catering", "")
            m = re.search(r"[a-zA-Z0-9._%+\-]+@[a-zA-Z0-9.\-]+\.[a-zA-Z]{2,}", catering)
            details["catering_email"] = m.group(0) if m else ""
            results[i] = {**base, **details}

    finally:
        try:
            browser.quit()
        except Exception:
            pass

    return results

def _parse_details_from_html(html_text):
    """Shared lxml detail extraction — same selectors used across all scraping paths."""
    tree = html.fromstring(html_text)
    details = {}
    items = tree.xpath(
        '//section[@data-test="restaurant-details"]'
        '//li[.//*[@data-test="restaurant-detail-title"]]'
    )
    for item in items:
        title = item.xpath('.//*[@data-test="restaurant-detail-title"]/text()')
        values = item.xpath(
            './/*[@data-test="restaurant-detail-title"]/following-sibling::div//text()')
        if not title:
            continue
        key = (title[0].strip().lower()
               .replace(' ', '_').replace('/', '_')
               .replace('&', 'and').replace('__', '_'))
        if key == 'neighborhood':
            key = 'neighborhood_detail'
        details[key] = ' '.join(v.strip() for v in values if v.strip())
    return details

def fetch_reviews(restaurant_id, cookies, csrf_token):
    """Fetch all review pages for a restaurant via the GraphQL reviews API"""
    _p = _random_profile()
    review_headers = {
        'accept': '*/*',
        'accept-language': _random_lang(),
        'content-type': 'application/json',
        'origin': 'https://www.opentable.com',
        'ot-page-group': 'rest-profile',
        'ot-page-type': 'restprofilepage',
        'priority': 'u=1, i',
        'sec-ch-ua': _p['sec_ch_ua'],
        'sec-ch-ua-mobile': _p['sec_ch_ua_mobile'],
        'sec-ch-ua-platform': _p['sec_ch_ua_platform'],
        'sec-fetch-dest': 'empty',
        'sec-fetch-mode': 'cors',
        'sec-fetch-site': 'same-origin',
        'user-agent': _p['user_agent'],
        'x-csrf-token': csrf_token,
        'x-query-timeout': '150',
    }
    params = {'optype': 'query', 'opname': 'ReviewSearchResults'}
    all_reviews = []
    page = 1
    page_size = 10

    while True:
        json_payload = {
            'operationName': 'ReviewSearchResults',
            'variables': {
                'prioritiseUserLanguage': False,
                'gpid': 0,
                'restaurantId': restaurant_id,
                'page': page,
                'pageSize': page_size,
                'sortBy': 'newestReview',
                'searchTerm': '',
                'highlightFormat': 'index',
            },
            'extensions': {
                'persistedQuery': {
                    'version': 1,
                    'sha256Hash': hashes.get('ReviewSearchResults', 'a544a8bb7070a1aa6c5e50b3f9bb239ba44f442eb9ac628f30b57bd3ae098b27'),
                },
            },
        }
        try:
            resp = requests.post(
                'https://www.opentable.com/dapi/fe/gql',
                params=params,
                cookies=cookies,
                headers=review_headers,
                json=json_payload,
                timeout=15,
            )
            if resp.status_code != 200:
                print(f"  [Reviews] HTTP {resp.status_code} for restaurant {restaurant_id}, page {page}")
                break
            body = resp.json()

            # Handle array-wrapped GraphQL responses (e.g. [{data: ...}])
            if isinstance(body, list):
                body = body[0] if body else {}

            if 'errors' in body and 'data' not in body:
                print(f"  [Reviews] GraphQL errors for restaurant {restaurant_id}: {body['errors']}")
                break

            data_node = body.get('data') or {}

            # Try known paths to the reviews list
            if 'restaurant' in data_node:
                reviews = ((data_node['restaurant'] or {}).get('reviewSearchResults') or {}).get('reviews') or []
            elif 'reviewSearch' in data_node:
                reviews = (data_node['reviewSearch'] or {}).get('reviews') or []
            elif 'reviews' in data_node:
                reviews = data_node['reviews'] or []
            else:
                print(f"  [Reviews] Unknown response shape for restaurant {restaurant_id}: keys={list(data_node.keys())}")
                print(f"  [Reviews] Full response (truncated): {str(body)[:300]}")
                break
        except Exception as e:
            print(f"  [Reviews] Error for restaurant {restaurant_id}, page {page}: {e}")
            break

        all_reviews.extend(reviews[:10])
        break  # only fetch first 10 reviews per restaurant

    return all_reviews


def flatten_review(review, restaurant_id, restaurant_name):
    """Flatten a single review dict into a CSV row"""
    rating = review.get('rating') or {}
    user = review.get('user') or {}
    metro = (user.get('metro') or {})
    return {
        'restaurantId':      restaurant_id,
        'restaurantName':    restaurant_name,
        'reviewId':          review.get('reviewId'),
        'text':              review.get('text', ''),
        'rating_overall':    rating.get('overall'),
        'rating_food':       rating.get('food'),
        'rating_service':    rating.get('service'),
        'rating_ambience':   rating.get('ambience'),
        'rating_value':      rating.get('value'),
        'rating_noise':      rating.get('noise'),
        'reviewer_nickname': user.get('nickname'),
        'reviewer_metro':    metro.get('displayName'),
        'submitted_date':    review.get('submittedDateTime'),
        'dined_date':        review.get('dinedDateTime'),
        'review_type':       review.get('type'),
    }


def flatten_restaurant(r):
    """Flatten nested restaurant dict into a flat row for CSV"""
    photos = ','.join(
        thumb['url']
        for photo in ((r.get('photos') or {}).get('gallery') or {}).get('photos') or []
        for thumb in photo.get('thumbnails') or []
    )
    awards = ','.join(
        a.get('name', '') for a in (r.get('awards') or [])
    )
    return {
        'restaurantId':             r.get('restaurantId'),
        'name':                     r.get('name'),
        'type':                     r.get('type'),
        'profileLink':              (r.get('urls') or {}).get('profileLink', {}).get('link'),
        'priceBand':                (r.get('priceBand') or {}).get('name'),
        'neighborhood':             (r.get('neighborhood') or {}).get('name'),
        'primaryCuisine':           (r.get('primaryCuisine') or {}).get('name'),
        'overallRating':            (r.get('statistics') or {}).get('reviews', {}).get('ratings', {}).get('overall', {}).get('rating'),
        'reviewCount':              (r.get('statistics') or {}).get('reviews', {}).get('allTimeTextReviewCount'),
        'recentReservationCount':   (r.get('statistics') or {}).get('recentReservationCount'),
        'isPromoted':               r.get('isPromoted'),
        'isInstantBookable':        r.get('isInstantBookable'),
        'isPinned':                 r.get('isPinned'),
        'bar':                      (r.get('features') or {}).get('bar'),
        'outdoor':                  (r.get('features') or {}).get('outdoor'),
        'counter':                  (r.get('features') or {}).get('counter'),
        'highTop':                  (r.get('features') or {}).get('highTop'),
        'reservationMaxPartySize':  (r.get('features') or {}).get('reservationMaxPartySize'),
        'hasPrivateDining':         (r.get('privateDining') or {}).get('hasPrivateDining'),
        'awards':                   awards,
        'photos':                   photos,
    }

# ── Startup ──────────────────────────────────────────────────────────────────
keywords, date_str, time_str, party_size, max_pages, use_proxy = get_user_inputs()

refresh_cookies()
cookies = load_cookies()
hashes  = load_hashes()
csrf_token = cookies.get('OT-Interactive-SessionId', '')

if use_proxy:
    _forwarder = _ProxyForwarder()
    _forwarder.start()

params = {'optype': 'query', 'opname': 'MultiSearchResults'}
PAGE_SIZE = 50

# ── Per-keyword loop ──────────────────────────────────────────────────────────
for keyword in keywords:
    print(f"\n{'='*60}")
    print(f"  Keyword: {keyword}")
    print(f"{'='*60}\n")

    # Geocode via real Chrome browser
    url_geo, intent_term = _get_geo_from_browser(keyword)
    geo = url_geo or geocode_location(keyword, cookies, hashes)
    if not geo:
        print(f"  ERROR: Could not resolve coordinates for '{keyword}'. Skipping.\n")
        continue

    lat, lon, *_, metro_id = geo
    print(f"  [geo] lat={lat}, lon={lon}, metroId={metro_id}\n")

    _search_profile = _random_profile()
    headers = {
        'accept': '*/*',
        'accept-language': _random_lang(),
        'content-type': 'application/json',
        'origin': 'https://www.opentable.com',
        'ot-page-group': 'search',
        'ot-page-type': 'multi-search',
        'priority': 'u=1, i',
        'referer': (
            f'https://www.opentable.com/s?dateTime={date_str}T{time_str}%3A00'
            f'&covers={party_size}&term={quote_plus(keyword)}'
            f'&originalTerm={quote_plus(keyword)}&sortBy=web_conversion'
        ),
        'sec-ch-ua': _search_profile['sec_ch_ua'],
        'sec-ch-ua-mobile': _search_profile['sec_ch_ua_mobile'],
        'sec-ch-ua-platform': _search_profile['sec_ch_ua_platform'],
        'sec-fetch-dest': 'empty',
        'sec-fetch-mode': 'cors',
        'sec-fetch-site': 'same-origin',
        'user-agent': _search_profile['user_agent'],
        'x-csrf-token': csrf_token,
        'x-query-timeout': '11779',
    }

    json_data = {
        'operationName': 'MultiSearchResults',
        'variables': {
            'backwardMinutes': 180,
            'diningType': 'ALL',
            'forwardMinutes': 180,
            'groupsRids': False,
            'isAffiliateSearch': False,
            'isRestrefRequest': False,
            'maxCarouselResults': 3,
            'maxSearchResults': 50,
            'onlyChaseRestaurants': False,
            'onlyChaseOrVisaRestaurants': False,
            'onlyJustAdded': False,
            'onlyVisaRestaurants': False,
            'onlyWithOffers': False,
            'requestRandomContextualPrompts': False,
            'skipCarouselResults': 3,
            'skipSearchResults': 0,
            'sortBy': 'WEB_CONVERSION',
            'withAnytimeAvailability': True,
            'withCarouselResults': True,
            'withFallbackToListingMode': False,
            'shouldShowHighlights': True,
            'latitude':  lat,
            'longitude': lon,
            'additionalDetailIds': [],
            'cuisineIds': [],
            'contextualSearchPromptIds': [],
            'dinersChoice': [],
            'date': date_str,
            'debug': False,
            'device': 'desktop',
            'awardTags': [],
            'experienceTypeIds': [],
            'intentModifiedTerm': intent_term,
            'legacyHoodIds': [],
            'loyaltyRedemptionTiers': [],
            'macroIds': [],
            'metroId': metro_id or 0,
            'metroIds': [],
            'onlyNonEnterpriseCustomers': False,
            'onlyPop': False,
            'originalTerm': keyword,
            'partySize': party_size,
            'pinnedRid': None,
            'prices': [],
            'shouldIncludeDeliveryDetails': True,
            'shouldIncludeTakeoutDetails': True,
            'suppressPromotion': False,
            'tableCategories': [],
            'tagIds': [],
            'time': time_str,
            'tld': 'com',
            'userLatitude':  lat,
            'userLongitude': lon,
            'withFacets': False,
            'withPointRedemptionRewards': False,
            'countryCode': 'US',
        },
        'extensions': {
            'persistedQuery': {
                'version': 1,
                'sha256Hash': hashes.get(
                    'MultiSearchResults',
                    '3a7543436786a9d7bfd6e0f8952451ffcb0515c93c0f1cf8dc6d13bf236b21b9',
                ),
            },
        },
    }

    # ── Paginate search results ───────────────────────────────────────────────
    all_restaurants = []
    page = 1

    while True:
        print(f"\n  Fetching page {page} (skip={json_data['variables']['skipSearchResults']})...")

        _page_profile = _random_profile()
        headers['user-agent']        = _page_profile['user_agent']
        headers['sec-ch-ua']         = _page_profile['sec_ch_ua']
        headers['sec-ch-ua-mobile']  = _page_profile['sec_ch_ua_mobile']
        headers['sec-ch-ua-platform']= _page_profile['sec_ch_ua_platform']
        headers['accept-language']   = _random_lang()

        response = curl_requests.post(
            'https://www.opentable.com/dapi/fe/gql',
            params=params,
            cookies=cookies,
            headers=headers,
            json=json_data,
            impersonate=_page_profile['impersonate'],
            timeout=30,
        )

        print(f"  Status: {response.status_code}")
        if response.status_code != 200:
            print("  Request failed, stopping.")
            break

        data = response.json()

        try:
            results = data['data']['restaurantSearchV2']['searchResults']['restaurants']
        except (KeyError, TypeError):
            print("  Could not parse results, stopping.")
            break

        if not results:
            print("  No more results.")
            break

        all_restaurants.extend(results)
        print(f"  Page {page}: got {len(results)} restaurants (total: {len(all_restaurants)})")

        if len(results) < PAGE_SIZE:
            break
        if max_pages is not None and page >= max_pages:
            print(f"  Reached page limit of {max_pages}.")
            break

        page += 1
        json_data['variables']['skipSearchResults'] += PAGE_SIZE
        time.sleep(random.uniform(1.0, 3.0))

    print(f"\n  Done. Total restaurants for '{keyword}': {len(all_restaurants)}")

    if not all_restaurants:
        continue

    total = len(all_restaurants)

    # ── Pass 1: detail pages ──────────────────────────────────────────────────
    rows = _scrape_details(all_restaurants, use_proxy)
    print()

    # ── Pass 2: reviews ───────────────────────────────────────────────────────
    print_lock = threading.Lock()

    def fetch_reviews_for(index):
        r = all_restaurants[index]
        base = flatten_restaurant(r)
        restaurant_id = base.get('restaurantId')
        name = base.get('name', '')
        if not restaurant_id:
            return index, {}
        with print_lock:
            print(f"  [{index + 1}/{total}] Fetching reviews: {name}")
        raw_reviews = fetch_reviews(restaurant_id, cookies, csrf_token)
        with print_lock:
            print(f"  [{index + 1}/{total}] Got {len(raw_reviews)} review(s): {name}")
        review_columns = {}
        for j, rv in enumerate(raw_reviews, start=1):
            rating    = rv.get('rating') or {}
            reviewer  = (rv.get('user') or {}).get('nickname') or 'Anonymous'
            text      = (rv.get('text') or '').replace('\n', ' ').strip()
            user      = rv.get('user') or {}
            metro     = (user.get('metro') or {}).get('displayName', '')
            num_revs  = user.get('numOfApprovedReviews', '')
            review_columns[f'review_{j}'] = (
                f"Reviewer: {reviewer} | Location: {metro} | Approved Reviews: {num_revs} | "
                f"Dined: {rv.get('dinedDateTime', '')} | Review Text: {text} | "
                f"Overall: {rating.get('overall', '')}/5 | Food: {rating.get('food', '')}/5 | "
                f"Service: {rating.get('service', '')}/5 | Ambience: {rating.get('ambience', '')}/5 | "
                f"Noise: {rating.get('noise', '')}"
            )
        return index, review_columns

    with ThreadPoolExecutor(max_workers=5) as executor:
        futures = {executor.submit(fetch_reviews_for, i): i for i in range(total)}
        for future in as_completed(futures):
            idx, review_cols = future.result()
            if rows[idx] is not None:
                rows[idx].update(review_cols)

    # ── Write CSV ─────────────────────────────────────────────────────────────
    safe_keyword = re.sub(r'[^\w\s-]', '', keyword).strip().replace(' ', '_')
    output_file  = f"restaurants_{safe_keyword}_{date_str}.csv"
    all_keys     = list(dict.fromkeys(k for row in rows if row for k in row.keys()))
    with open(output_file, 'w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=all_keys, extrasaction='ignore', restval='')
        writer.writeheader()
        writer.writerows(r for r in rows if r)
    print(f"\n  Saved {total} restaurants to {output_file}")

# ── Cleanup ───────────────────────────────────────────────────────────────────
if use_proxy and _forwarder:
    _forwarder.stop()