importScripts("config.js", "core.js");

// After install, open the setup page. If it is already open, wake it up instead of opening a second copy.
chrome.runtime.onInstalled.addListener(async ({ reason }) => {
  if (reason !== "install") return;
  const open = await chrome.tabs.query({ url: `${SERVER_URL}/*` });
  if (open.length) {
    await chrome.scripting.executeScript({ target: { tabId: open[0].id }, files: ["bridge.js"] });
    await chrome.tabs.update(open[0].id, { active: true, url: `${SERVER_URL}/?welcome=1` });
  } else {
    await chrome.tabs.create({ url: `${SERVER_URL}/?welcome=1` });
  }
});

chrome.runtime.onMessage.addListener((msg, _sender, send) => {
  if (msg.type === "connect") {
    connectAccount().then(send, (e) => send({ ok: false, message: "Failed: " + e.message }));
  } else if (msg.type === "forget") {
    chrome.storage.local.remove("connectorUrl").then(() => send({ ok: true }));
  }
  return true; // reply asynchronously
});
