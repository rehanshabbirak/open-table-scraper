chrome.webRequest.onAuthRequired.addListener(
  function (details) {
    return {
      authCredentials: {
        username: "scrapeops",
        password: "cd5579dd-d8e9-4ab6-8b40-3eaf24574d37",
      },
    };
  },
  { urls: ["<all_urls>"] },
  ["blocking"],
);
