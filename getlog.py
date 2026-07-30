import json
import time
from urllib.parse import urlparse, parse_qs
from DrissionPage import ChromiumPage, ChromiumOptions

_CHROME_PATH = "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe"


def get_search_params(query):
    co = ChromiumOptions()
    co.set_browser_path(_CHROME_PATH)
    co.auto_port()
    co.set_argument("--disable-blink-features=AutomationControlled")
    co.set_argument("--disable-infobars")
    co.set_argument("--no-sandbox")
    co.set_argument("--window-size=1920,1080")

    browser = ChromiumPage(co)
    browser.get(f"https://www.opentable.com/s?term={query}")

    # Wait for OpenTable to geocode the query and update the URL with lat/lon
    captured_url = None
    deadline = time.time() + 20
    while time.time() < deadline:
        current_url = browser.url
        if 'latitude=' in current_url and 'longitude=' in current_url:
            captured_url = current_url
            print(f"  [url] {captured_url}")
            break
        time.sleep(0.5)

    browser.quit()

    if not captured_url:
        print("  [error] URL never updated with coordinates.")
        return None

    qs = parse_qs(urlparse(captured_url).query)

    def get(key, default=None):
        v = qs.get(key)
        return v[0] if v else default

    result = {
        'latitude':     float(get('latitude', 0)),
        'longitude':    float(get('longitude', 0)),
        'metroId':      int(get('metroId', 0)) if get('metroId') else None,
        'term':         get('term', query),
        'originalTerm': get('originalTerm', query),
        'dateTime':     get('dateTime'),
        'covers':       int(get('covers', 2)),
    }
    return result


data = get_search_params("California Central Coast")
print("\n--- Result ---")
print(json.dumps(data, indent=2) if data else "None")
