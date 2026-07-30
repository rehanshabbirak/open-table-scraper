const test = require("node:test");
const assert = require("node:assert/strict");
const {
  buildSearchUrl,
  normalizeCookieMap,
  readJsonFile,
} = require("../lib/config");

test("buildSearchUrl encodes query parameters", () => {
  const result = buildSearchUrl({
    date_str: "2026-04-23",
    time_str: "19:00",
    party_size: 2,
    location: "sushi in LA",
  });

  assert.match(result, /https:\/\/www\.opentable\.com\/s\?/);
  assert.match(result, /dateTime=2026-04-23T19%3A00/);
  assert.match(result, /covers=2/);
  assert.match(result, /term=sushi\+in\+LA/);
});

test("normalizeCookieMap ignores blocked cookies and keeps valid values", () => {
  const input = {
    OT_SESSION: "abc",
    cf_clearance: "blocked",
    __cf_bm: "blocked",
    ["__Host-OT"]: "host-cookie",
  };

  const result = normalizeCookieMap(input);
  assert.deepEqual(result, [
    { name: "OT_SESSION", value: "abc", domain: ".opentable.com", path: "/" },
    {
      name: "__Host-OT",
      value: "host-cookie",
      domain: ".opentable.com",
      path: "/",
    },
  ]);
});

test("readJsonFile returns parsed content for existing files", () => {
  const result = readJsonFile("package.json");
  assert.equal(result.name, "opentable-scraper");
});
