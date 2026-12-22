// Shared by popup.js and background.js. Needs config.js (SERVER_URL) loaded first.

// Injected into the cheesefork.cf tab (where the signed-in Firebase session lives); must be self-contained.
async function readToken() {
  const db = await new Promise((res, rej) => {
    let created = false;
    const q = indexedDB.open("firebaseLocalStorageDb");
    q.onupgradeneeded = () => { created = true; };
    q.onsuccess = () => { q.result._created = created; res(q.result); };
    q.onerror = () => rej(q.error);
  });
  if (db._created || !db.objectStoreNames.contains("firebaseLocalStorage")) {
    db.close();
    if (db._created) indexedDB.deleteDatabase("firebaseLocalStorageDb");
    return null;
  }
  const all = await new Promise((res, rej) => {
    const q = db.transaction("firebaseLocalStorage").objectStore("firebaseLocalStorage").getAll();
    q.onsuccess = () => res(q.result); q.onerror = () => rej(q.error);
  });
  const u = all.map((x) => x.value).find((v) => v && v.uid && v.stsTokenManager);
  return u ? { uid: u.uid, refreshToken: u.stsTokenManager.refreshToken } : null;
}

// Returns {ok: true, connectorUrl} or {ok: false, message}.
async function connectAccount() {
  const tabs = await chrome.tabs.query({ url: "https://cheesefork.cf/*" });
  if (!tabs.length) {
    await chrome.tabs.create({ url: "https://cheesefork.cf/" });
    return { ok: false, message: "Opened cheesefork.cf. Sign in there, then press Connect again." };
  }
  const [{ result: token }] = await chrome.scripting.executeScript({ target: { tabId: tabs[0].id }, func: readToken });
  if (!token) {
    await chrome.tabs.update(tabs[0].id, { active: true });
    return { ok: false, message: "You are not signed in to CheeseFork. Sign in in the cheesefork.cf tab, then press Connect again." };
  }
  // Reconnecting: refresh the login behind the link we already have, so the link stays the same.
  const { connectorUrl } = await chrome.storage.local.get("connectorUrl");
  if (connectorUrl) {
    const refresh = await fetch(`${SERVER_URL}/api/token`, {
      method: "POST",
      body: JSON.stringify({ connector: connectorUrl.split("/").pop(), ...token }),
    });
    if (refresh.ok) {
      await chrome.storage.local.set({ cheeseforkConnected: true });
      return { ok: true, connectorUrl, reused: true };
    }
    // The server no longer knows this link (deleted or reset): fall through and make a new one.
  }
  const start = await (await fetch(`${SERVER_URL}/api/start`, { method: "POST" })).json();
  const up = await fetch(`${SERVER_URL}/api/token`, {
    method: "POST",
    body: JSON.stringify({ key: start.upload_key, ...token }),
  });
  if (!up.ok) return { ok: false, message: `Server refused the login (${up.status}).` };
  await chrome.storage.local.set({ connectorUrl: start.connector_url, cheeseforkConnected: true });
  return { ok: true, connectorUrl: start.connector_url };
}

// The link everything hangs off: reuse ours, or ask the server for a new one (also used before the first Moodle login).
async function ensureAccount() {
  const { connectorUrl } = await chrome.storage.local.get("connectorUrl");
  if (connectorUrl) return connectorUrl;
  const start = await (await fetch(`${SERVER_URL}/api/start`, { method: "POST" })).json();
  await chrome.storage.local.set({ connectorUrl: start.connector_url });
  return start.connector_url;
}

const FORGET_KEYS = ["connectorUrl", "cheeseforkConnected", "moodleConnected", "moodleError", "pendingMoodleTab"];

// Deletes this user's data on the server and forgets the link here. Returns {ok, message}.
async function deleteAccount() {
  const { connectorUrl } = await chrome.storage.local.get("connectorUrl");
  if (!connectorUrl) return { ok: true, message: "Nothing to delete." };
  const r = await fetch(`${SERVER_URL}/delete`, { method: "POST", body: new URLSearchParams({ connector: connectorUrl }) });
  if (r.status !== 200 && r.status !== 404) return { ok: false, message: `Server error (${r.status}). Nothing was changed.` };
  await chrome.storage.local.remove(FORGET_KEYS);
  return { ok: true, message: r.status === 200 ? "Deleted. Your login was removed from the server." : "The server had no data for this link. Cleared it here." };
}
