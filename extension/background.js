importScripts("config.js", "core.js", "moodle.js");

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
  } else if (msg.type === "connect-moodle") {
    startMoodle().then(send, (e) => send({ ok: false, message: "Failed: " + e.message }));
  } else if (msg.type === "forget") {
    chrome.storage.local.remove(FORGET_KEYS).then(() => send({ ok: true }));
  }
  return true; // reply asynchronously
});

// ---- Moodle login. Runs here because the popup closes as soon as the login tab opens. ----
const local = chrome.storage.local;
const connectorOf = (url) => url.split("/").pop();

async function postJson(path, body) {
  const res = await fetch(`${SERVER_URL}${path}`, { method: "POST", body: JSON.stringify(body) });
  const data = await res.json().catch(() => ({}));
  return { ok: res.ok, status: res.status, data };
}

// Returns {ok: true, connectorUrl} once the login tab is open; the rest finishes in finishMoodle().
async function startMoodle() {
  let connectorUrl = await ensureAccount();
  let res = await postJson("/api/moodle/start", { connector: connectorOf(connectorUrl) });
  if (res.status === 403) {  // the server no longer knows this link (deleted or reset): make a new one
    await local.remove("connectorUrl");
    connectorUrl = await ensureAccount();
    res = await postJson("/api/moodle/start", { connector: connectorOf(connectorUrl) });
  }
  if (!res.ok) return { ok: false, message: res.data.error || `Server answered ${res.status}.` };
  await local.remove("moodleError");
  const tab = await chrome.tabs.create({ url: res.data.launch_url });
  await local.set({ pendingMoodleTab: tab.id });
  return { ok: true, connectorUrl };
}

async function finishMoodle(tabId, callback) {
  const { pendingMoodleTab, connectorUrl } = await local.get(["pendingMoodleTab", "connectorUrl"]);
  if (!pendingMoodleTab || pendingMoodleTab !== tabId) return;  // not a login we started
  await local.remove("pendingMoodleTab");
  const res = await postJson("/api/moodle/token", { connector: connectorOf(connectorUrl), callback }).catch((e) => ({ ok: false, data: { error: e.message } }));
  if (res.ok) {
    await local.set({ moodleConnected: true });
    await local.remove("moodleError");
    chrome.action.setBadgeText({ text: "\u2713" });
  } else {
    await local.set({ moodleError: res.data.error || `Server answered ${res.status}.` });
    chrome.action.setBadgeText({ text: "!" });
  }
  chrome.tabs.remove(tabId).catch(() => {});
}

// Observe (not block) the launch.php response; its Location header carries the token.
chrome.webRequest.onHeadersReceived.addListener(
  (details) => {
    const callback = findCallback(details.responseHeaders);
    if (callback) finishMoodle(details.tabId, callback);
  },
  { urls: [`${MOODLE_SITE}/admin/tool/mobile/launch.php*`], types: ["main_frame"] },
  ["responseHeaders"],
);
