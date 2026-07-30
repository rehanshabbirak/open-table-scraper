const { fetchCookiesAndHashes } = require("./scraper/cookieFetcher");
const { scrapeDetails } = require("./scraper/detailScraper");

async function main() {
  const mode = process.argv[2] || "details";

  if (mode === "cookies") {
    await fetchCookiesAndHashes();
    return;
  }

  if (mode === "details") {
    await scrapeDetails();
    return;
  }

  console.error("Unknown mode. Use: node src/main.js cookies | details");
  process.exitCode = 1;
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
