const fs = require("fs");
const path = require("path");

const BLOCKED_COOKIE_NAMES = new Set([
  "cf_clearance",
  "__cf_bm",
  "__cfruid",
  "_abck",
  "bm_sz",
  "bm_sv",
  "ak_bmsc",
]);

function readJsonFile(filePath) {
  return JSON.parse(fs.readFileSync(filePath, "utf8"));
}

function readJsonFromCwd(relativePath) {
  return readJsonFile(path.resolve(process.cwd(), relativePath));
}

function buildSearchUrl({ date_str, time_str, party_size, location }) {
  const params = new URLSearchParams({
    dateTime: `${date_str}T${time_str}:00`,
    covers: String(party_size),
    term: location,
    sortBy: "web_conversion",
  });
  return `https://www.opentable.com/s?${params.toString()}`;
}

function normalizeCookieMap(cookieMap) {
  return Object.entries(cookieMap)
    .filter(
      ([name]) => !BLOCKED_COOKIE_NAMES.has(name) && !name.startsWith("cf_"),
    )
    .map(([name, value]) => ({
      name,
      value,
      domain: ".opentable.com",
      path: "/",
    }));
}

module.exports = {
  BLOCKED_COOKIE_NAMES,
  buildSearchUrl,
  normalizeCookieMap,
  readJsonFile,
  readJsonFromCwd,
};
