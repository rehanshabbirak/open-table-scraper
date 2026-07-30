const { scrapeDetails } = require("./src/scraper/detailScraper");

scrapeDetails().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
