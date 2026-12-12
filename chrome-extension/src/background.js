// OpenMarkup PDF for Chrome. Copyright (C) 2026 Joe Caridi. AGPL-3.0-or-later.
// The toolbar button opens an empty reader tab where you can pick a local PDF.
chrome.action.onClicked.addListener(() => {
  chrome.tabs.create({ url: chrome.runtime.getURL("viewer.html") });
});
