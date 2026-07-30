const path = require("path");
const fs = require("fs");
const puppeteer = require("puppeteer-extra");
const StealthPlugin = require("puppeteer-extra-plugin-stealth");
const {
  buildSearchUrl,
  readJsonFile,
  normalizeCookieMap,
} = require("../config");

puppeteer.use(StealthPlugin());

const CONCURRENCY = 2;
const MAX_RETRIES = 3;
const CONSECUTIVE_FAIL_LIMIT = 5;
const CHROME_PATH =
  "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe";
const ROOT_DIR = path.resolve(__dirname, "../..");
const COOKIES_FILE = path.join(ROOT_DIR, "cookies.json");
const DETAILS_FILE = path.join(ROOT_DIR, "details.json");

const USER_AGENTS = [
  "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/146.0.0.0 Safari/537.36",
  "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/145.0.0.0 Safari/537.36",
  "Mozilla/5.0 (Windows NT 11.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/146.0.0.0 Safari/537.36",
];

const BROWSER_ARGS = [
  "--disable-blink-features=AutomationControlled",
  "--disable-infobars",
  "--disable-dev-shm-usage",
  "--no-sandbox",
  "--window-size=1920,1080",
];

function randomInt(min, max) {
  return Math.floor(Math.random() * (max - min + 1)) + min;
}

function randomDelay(min = 500, max = 1500) {
  return new Promise((resolve) => setTimeout(resolve, randomInt(min, max)));
}

function pickRandom(items) {
  return items[randomInt(0, items.length - 1)];
}

function loadCookieList() {
  const cookieMap = readJsonFile(COOKIES_FILE);
  return normalizeCookieMap(cookieMap);
}

function refreshCookies() {
  const { execFileSync } = require("child_process");
  console.log("[cookie refresh] Running cookie fetcher...");
  execFileSync(
    process.execPath,
    [path.join(ROOT_DIR, "src", "scraper", "cookieFetcher.js")],
    {
      stdio: "inherit",
      cwd: ROOT_DIR,
    },
  );
  console.log("[cookie refresh] Done.\n");
}

async function applyFingerprint(page) {
  await page.evaluateOnNewDocument(() => {
    Object.defineProperty(navigator, "language", { get: () => "en-US" });
    Object.defineProperty(navigator, "languages", {
      get: () => ["en-US", "en"],
    });
    Object.defineProperty(navigator, "platform", { get: () => "Win32" });
    Object.defineProperty(navigator, "hardwareConcurrency", { get: () => 8 });
    Object.defineProperty(navigator, "deviceMemory", { get: () => 8 });
    Object.defineProperty(navigator, "maxTouchPoints", { get: () => 0 });
    Object.defineProperty(navigator, "webdriver", { get: () => undefined });
    Object.defineProperty(navigator, "plugins", {
      get: () => [
        { name: "Chrome PDF Plugin" },
        { name: "Chrome PDF Viewer" },
        { name: "Native Client" },
      ],
    });
  });
}

async function setupPage(browser) {
  const page = await browser.newPage();
  await page.setUserAgent(pickRandom(USER_AGENTS));
  await page.setViewport({ width: 1920, height: 1080 });
  await page.emulateTimezone("America/Los_Angeles");
  await applyFingerprint(page);
  return page;
}

async function humanMouse(page) {
  const moves = randomInt(3, 6);
  for (let i = 0; i < moves; i++) {
    await page.mouse.move(randomInt(200, 1700), randomInt(200, 800), {
      steps: randomInt(10, 20),
    });
    await randomDelay(80, 250);
  }
}

async function humanScroll(page) {
  await page.evaluate(async () => {
    await new Promise((resolve) => {
      let scrolled = 0;
      const total = 300 + Math.random() * 400;
      const step = () => {
        window.scrollBy(0, 50 + Math.random() * 80);
        scrolled += 60;
        if (scrolled < total) requestAnimationFrame(step);
        else resolve();
      };
      requestAnimationFrame(step);
    });
  });
}

function extractFromApi(data) {
  if (!data) return null;
  const details = {};
  const safe = (fn) => {
    try {
      return fn();
    } catch {
      return undefined;
    }
  };

  const addr = safe(() => data.address || data.location?.address);
  if (addr) {
    details.location = [addr.line1, addr.line2, addr.city, addr.state, addr.zip]
      .filter(Boolean)
      .join(", ");
  }

  const phone = safe(() => data.phoneNumber || data.contact?.phoneNumber);
  if (phone) details.phone_number = phone;

  const website = safe(() => data.website || data.externalUrl);
  if (website) details.website = website;

  const hours = safe(() =>
    (data.hours || data.operatingHours || [])
      .map(
        (item) => `${item.label || item.day}: ${item.hours || item.timeRange}`,
      )
      .join("; "),
  );
  if (hours) details.hours_of_operation = hours;

  const price = safe(() => data.priceBand?.name || data.price?.description);
  if (price) details.price = price;

  const dressCode = safe(() => data.dressCode?.name || data.dressCode);
  if (dressCode) details.dress_code = dressCode;

  const parking = safe(() => data.parkingDetails || data.parking);
  if (parking) details.parking_details = parking;

  const chef = safe(() => data.executiveChef || data.chefName);
  if (chef) details.executive_chef = chef;

  const cuisines = safe(() =>
    (data.cuisines || data.additionalCuisines || [])
      .map((item) => item.name)
      .join(", "),
  );
  if (cuisines) details.cuisines = cuisines;

  const payment = safe(() =>
    (data.paymentMethods || data.acceptedPayments || []).join(", "),
  );
  if (payment) details.payment_options = payment;

  const dining = safe(() => data.diningStyle?.name || data.diningStyle);
  if (dining) details.dining_style = dining;

  const cross = safe(() => data.crossStreet);
  if (cross) details.cross_street = cross;

  const neighborhood = safe(
    () => data.neighborhoodName || data.neighborhood?.name,
  );
  if (neighborhood) details.neighborhood_detail = neighborhood;

  return Object.keys(details).length > 0 ? details : null;
}

function extractFromHtml(document) {
  const result = {};
  document
    .querySelectorAll('section[data-test="restaurant-details"] li')
    .forEach((item) => {
      const titleEl = item.querySelector(
        '[data-test="restaurant-detail-title"]',
      );
      if (!titleEl) return;
      const title = titleEl.textContent.trim();
      const valueEl = titleEl.nextElementSibling;
      const value = valueEl
        ? valueEl.innerText.trim().replace(/\s+/g, " ")
        : "";
      let key = title
        .toLowerCase()
        .replace(/ /g, "_")
        .replace(/\//g, "_")
        .replace(/&/g, "and")
        .replace(/__+/g, "_");
      if (key === "neighborhood") key = "neighborhood_detail";
      result[key] = value;
    });
  return result;
}

async function scrapeUrl(browser, url, searchReferer) {
  for (let attempt = 1; attempt <= MAX_RETRIES; attempt++) {
    const page = await setupPage(browser);
    let apiData = null;

    page.on("response", async (response) => {
      if (!response.url().includes("/dapi/fe/gql")) return;
      if (response.request().method() !== "POST") return;
      try {
        const json = await response.json();
        const data = json?.data;
        if (!data) return;
        const restaurant =
          data.restaurant ||
          data.restaurantProfile ||
          data.restaurantDetails ||
          data.restaurantBySlug ||
          data.restaurantProfileV2;
        if (restaurant && !apiData) apiData = restaurant;
      } catch {
        // ignore parse errors
      }
    });

    try {
      await randomDelay(400, 900);
      await page.setExtraHTTPHeaders({ Referer: searchReferer });

      const response = await page.goto(url, {
        waitUntil: "networkidle2",
        timeout: 30000,
      });
      const status = response ? response.status() : 0;

      if (status === 403 || status === 429) {
        const wait = attempt * 5000 + randomInt(1000, 3000);
        console.warn(
          `WARN [${status} attempt ${attempt}/${MAX_RETRIES}] ${url} — retrying in ${wait}ms`,
        );
        await page.close();
        await new Promise((resolve) => setTimeout(resolve, wait));
        continue;
      }

      const bodyText = await page.evaluate(
        () => document.body?.innerText || "",
      );
      if (
        bodyText.includes("Access Denied") &&
        bodyText.includes("permission to access")
      ) {
        const wait = attempt * 5000 + randomInt(2000, 4000);
        console.warn(
          `WARN [Akamai blocked attempt ${attempt}/${MAX_RETRIES}] ${url} — retrying in ${wait}ms`,
        );
        await page.close();
        await new Promise((resolve) => setTimeout(resolve, wait));
        continue;
      }

      if (apiData) {
        const details = extractFromApi(apiData);
        if (details) {
          await page.close();
          console.log(
            `OK  [${Object.keys(details).length} fields, API] ${url}`,
          );
          return details;
        }
      }

      try {
        await page.waitForSelector('section[data-test="restaurant-details"]', {
          timeout: 8000,
        });
      } catch {
        console.warn(`WARN [no details section] ${url}`);
        await page.close();
        return {};
      }

      await humanMouse(page);
      await humanScroll(page);
      await randomDelay(300, 600);

      const details = await page.evaluate(extractFromHtml);
      await page.close();
      console.log(`OK  [${Object.keys(details).length} fields, HTML] ${url}`);
      return details;
    } catch (error) {
      await page.close();
      console.error(`ERR [attempt ${attempt}] ${url}: ${error.message}`);
      if (attempt < MAX_RETRIES) await randomDelay(3000, 5000);
    }
  }

  console.error(`FAILED [all ${MAX_RETRIES} attempts] ${url}`);
  return {};
}

async function launchBrowser(cookieList, searchUrl) {
  const browser = await puppeteer.launch({
    headless: false,
    executablePath: CHROME_PATH,
    args: BROWSER_ARGS,
    defaultViewport: null,
    ignoreDefaultArgs: ["--enable-automation"],
  });

  const warmPage = await browser.newPage();
  await warmPage.setUserAgent(pickRandom(USER_AGENTS));
  await applyFingerprint(warmPage);

  if (cookieList.length) await warmPage.setCookie(...cookieList);

  console.log("[warmup] Step 1/2 — visiting homepage...");
  await warmPage.goto("https://www.opentable.com/", {
    waitUntil: "networkidle2",
    timeout: 30000,
  });
  await humanMouse(warmPage);
  await randomDelay(2000, 3500);

  console.log("[warmup] Step 2/2 — visiting search results page...");
  await warmPage.goto(searchUrl, { waitUntil: "networkidle2", timeout: 30000 });
  await humanMouse(warmPage);
  await randomDelay(2000, 3500);

  await warmPage.close();
  console.log("[warmup] Session ready.\n");
  return browser;
}

async function scrapeDetails() {
  const baseData = readJsonFile(path.join(ROOT_DIR, "base_data.json"));
  const params = readJsonFile(path.join(ROOT_DIR, "search_params.json"));
  let cookieList = loadCookieList();

  const searchUrl = buildSearchUrl({
    date_str: params.date_str,
    time_str: params.time_str,
    party_size: params.party_size,
    location: params.location,
  });

  const urls = baseData
    .map((restaurant) => restaurant.profileLink)
    .filter(Boolean);
  console.log(
    `Scraping details for ${urls.length} restaurants (concurrency=${CONCURRENCY})...\n`,
  );

  let browser = null;
  try {
    browser = await launchBrowser(cookieList, searchUrl);
    const detailsMap = {};
    let consecutiveFails = 0;

    for (let index = 0; index < urls.length; index += CONCURRENCY) {
      const batch = urls.slice(index, index + CONCURRENCY);
      const results = await Promise.all(
        batch.map((url) => scrapeUrl(browser, url, searchUrl)),
      );

      batch.forEach((url, itemIndex) => {
        const result = results[itemIndex];
        detailsMap[url] = result;
        consecutiveFails =
          Object.keys(result).length === 0 ? consecutiveFails + 1 : 0;
      });

      if (consecutiveFails >= CONSECUTIVE_FAIL_LIMIT) {
        console.warn(
          `\n[!] ${consecutiveFails} consecutive failures — refreshing cookies and relaunching...`,
        );
        await browser.close();
        refreshCookies();
        cookieList = loadCookieList();
        consecutiveFails = 0;
        await randomDelay(10000, 15000);
        browser = await launchBrowser(cookieList, searchUrl);
      }

      console.log(
        `Progress: ${Math.min(index + CONCURRENCY, urls.length)}/${urls.length}`,
      );
      if (index + CONCURRENCY < urls.length) await randomDelay(1000, 2000);
    }

    fs.writeFileSync(DETAILS_FILE, JSON.stringify(detailsMap, null, 2));
    console.log(
      `\nDone. Saved details for ${Object.keys(detailsMap).length} restaurants.`,
    );
  } finally {
    if (browser) await browser.close();
  }
}

module.exports = {
  scrapeDetails,
};
