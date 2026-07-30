const { fetchCookiesAndHashes } = require("./src/scraper/cookieFetcher");

fetchCookiesAndHashes().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
