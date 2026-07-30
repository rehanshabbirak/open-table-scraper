# OpenTable Scraper

A small OpenTable scraping utility for gathering cookie/hash payload data and restaurant detail responses.

## Overview

This repository contains Node.js scripts for:

- extracting OpenTable GraphQL persisted query hashes and session cookies (`src/scraper/cookieFetcher.js`)
- scraping restaurant detail data from OpenTable search pages (`src/scraper/detailScraper.js`)

It also includes supporting Python utilities for request handling and lookup workflows.

## Requirements

- Node.js 18+ (or compatible with `node --test` and Puppeteer)
- Google Chrome installed
- Windows path configured for Chrome, or update `CHROME_PATH` constants in `src/scraper/cookieFetcher.js` and `src/scraper/detailScraper.js`

## Installation

1. Install dependencies:

```bash
npm install
```

## Usage

### Refresh cookies and hashes

This step uses Puppeteer to open OpenTable, intercept bundle hashes, and save cookies.

```bash
npm run refresh-cookies
```

Generated files:

- `cookies.json`
- `hashes.json`

### Scrape restaurant details

This step reads `cookies.json`, scrapes restaurant details, and saves them to `details.json`.

```bash
npm start
```

### Run tests

```bash
npm test
```

## Project structure

- `package.json` - Node project metadata and scripts
- `src/main.js` - entrypoint for cookie/hash extraction and detail scraping
- `src/scraper/cookieFetcher.js` - Puppeteer-based cookie/hash fetcher
- `src/scraper/detailScraper.js` - restaurant detail scraping using cookies and hashes
- `src/config/index.js` - shared helper functions for URL building, JSON reads, and cookie normalization
- `lib/config.js` - legacy or alternate config helpers used by tests
- `tests/config.test.js` - unit tests for config utilities
- `getlog.py`, `request.py` - Python helper scripts for OpenTable request flow and geocoding
- `script.js` - alternate or older Puppeteer entrypoint referenced by Python helpers
- JSON/CSV output files - sample or generated data files

## Notes

- The scripts are configured to target OpenTable in a Windows environment using a hard-coded Chrome executable path.
- If you run on a different platform or have Chrome installed elsewhere, update the `CHROME_PATH` value in the scraper scripts.
- `cookies.json` must exist before scraping details with `npm start`.

## License

No license is specified for this repository.
