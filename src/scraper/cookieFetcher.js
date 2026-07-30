const path = require("path");
const fs = require("fs");
const puppeteer = require("puppeteer-extra");
const StealthPlugin = require("puppeteer-extra-plugin-stealth");

puppeteer.use(StealthPlugin());

const ROOT_DIR = path.resolve(__dirname, "../..");
const COOKIES_FILE = path.join(ROOT_DIR, "cookies.json");
const HASHES_FILE = path.join(ROOT_DIR, "hashes.json");
const CHROME_PATH =
  "C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe";

async function fetchCookiesAndHashes() {
  const browser = await puppeteer.launch({
    headless: true,
    executablePath: CHROME_PATH,
    args: [
      "--disable-blink-features=AutomationControlled",
      "--disable-infobars",
      "--disable-dev-shm-usage",
      "--no-sandbox",
    ],
    ignoreDefaultArgs: ["--enable-automation"],
  });

  try {
    const page = await browser.newPage();
    await page.setUserAgent(
      "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    );
    await page.setViewport({ width: 1920, height: 1080 });
    await page.emulateTimezone("America/New_York");
    await page.evaluateOnNewDocument(() => {
      Object.defineProperty(navigator, "language", { get: () => "en-US" });
      Object.defineProperty(navigator, "languages", {
        get: () => ["en-US", "en"],
      });
    });

    const hashes = {};
    const operationNames = ["MultiSearchResults", "ReviewSearchResults"];

    page.on("response", async (response) => {
      const url = response.url();
      if (
        url.includes(".js") &&
        response.status() === 200 &&
        (url.includes("chunk") ||
          url.includes("bundle") ||
          url.includes("app") ||
          url.includes("_next"))
      ) {
        try {
          const text = await response.text();
          for (const opName of operationNames) {
            if (hashes[opName]) continue;
            const patterns = [
              new RegExp(
                `operationName:"${opName}"[^}]*sha256Hash:"([a-f0-9]{64})"`,
                "s",
              ),
              new RegExp(
                `"${opName}"[\\s\\S]{0,500}sha256Hash:"([a-f0-9]{64})"`,
                "s",
              ),
              new RegExp(
                `sha256Hash:"([a-f0-9]{64})"[\\s\\S]{0,500}"${opName}"`,
                "s",
              ),
            ];
            for (const pattern of patterns) {
              const match = text.match(pattern);
              if (match) {
                hashes[opName] = match[1];
                console.log(`Found hash for ${opName}: ${match[1]}`);
                break;
              }
            }
          }
        } catch {
          // ignore response parsing issues
        }
      }
    });

    await page.goto("https://www.opentable.com/", {
      waitUntil: "networkidle2",
      timeout: 60000,
    });

    await new Promise((resolve) => setTimeout(resolve, 5000));

    if (!hashes.MultiSearchResults) {
      console.log(
        "Hashes not found in bundles, triggering a search to intercept...",
      );
      const allFound = () => operationNames.every((name) => hashes[name]);
      const gqlPromise = new Promise((resolve) => {
        const timeout = setTimeout(() => resolve(null), 25000);
        page.on("request", (request) => {
          if (
            request.url().includes("/dapi/fe/gql") &&
            request.method() === "POST"
          ) {
            try {
              const data = JSON.parse(request.postData());
              const items = Array.isArray(data) ? data : [data];
              for (const item of items) {
                const opName = item.operationName;
                const hash = item?.extensions?.persistedQuery?.sha256Hash;
                if (
                  opName &&
                  hash &&
                  operationNames.includes(opName) &&
                  !hashes[opName]
                ) {
                  hashes[opName] = hash;
                  console.log(`Intercepted hash for ${opName}: ${hash}`);
                }
              }
            } catch {
              // ignore malformed payloads
            }
            if (allFound()) {
              clearTimeout(timeout);
              resolve(null);
            }
          }
        });
      });

      const inputSelectors = [
        'input[data-test="search-autocomplete-input"]',
        "#search-autocomplete-input",
        'input[aria-label*="Location"]',
        'input[placeholder*="Location"]',
        'input[aria-label*="location"]',
        'input[placeholder*="location"]',
        'input[aria-label*="City"]',
        'input[placeholder*="City"]',
        'input[type="search"]',
      ];

      let searchInput = null;
      for (const selector of inputSelectors) {
        try {
          searchInput = await page.$(selector);
          if (searchInput) {
            console.log(`Found search input with: ${selector}`);
            break;
          }
        } catch {
          // ignore selector issues
        }
      }

      if (searchInput) {
        await searchInput.click();
        await searchInput.type("New York", { delay: 60 });
        await new Promise((resolve) => setTimeout(resolve, 1500));

        try {
          const suggestionSelectors = [
            '[data-test="autocomplete-option"]',
            '[class*="autocomplete"] li',
            '[role="option"]',
            '[role="listbox"] li',
          ];
          let suggestion = null;
          for (const selector of suggestionSelectors) {
            suggestion = await page.$(selector);
            if (suggestion) break;
          }
          if (suggestion) {
            await suggestion.click();
          } else {
            await page.keyboard.press("ArrowDown");
            await new Promise((resolve) => setTimeout(resolve, 300));
            await page.keyboard.press("Enter");
          }
        } catch {
          await page.keyboard.press("Enter");
        }

        try {
          await page.waitForNavigation({
            waitUntil: "networkidle2",
            timeout: 15000,
          });
        } catch {
          // navigation not required
        }

        await gqlPromise;
        await new Promise((resolve) => setTimeout(resolve, 2000));
      } else {
        console.log(
          "Search input not found — waiting for any organic GQL request",
        );
        await gqlPromise;
      }
    }

    const cookies = await page.cookies();
    const cookieMap = Object.fromEntries(
      cookies.map((cookie) => [cookie.name, cookie.value]),
    );

    fs.writeFileSync(COOKIES_FILE, JSON.stringify(cookieMap, null, 2));
    fs.writeFileSync(HASHES_FILE, JSON.stringify(hashes, null, 2));

    return { cookies: cookieMap, hashes };
  } finally {
    await browser.close();
  }
}

module.exports = {
  fetchCookiesAndHashes,
};
