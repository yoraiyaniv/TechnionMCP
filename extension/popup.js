const $ = (id) => document.getElementById(id);
const say = (text, err) => { $("msg").textContent = text; $("msg").className = err ? "err" : ""; };

// Runs inside the cheesefork.cf tab, where the signed-in Firebase session lives.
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

function showLink(url) {
  $("link").textContent = url; $("link").hidden = false; $("copy").hidden = false;
  say("Connected. Add this link in Claude: Settings → Connectors → Add custom connector.");
  $("copy").onclick = async () => { await navigator.clipboard.writeText(url); say("Copied."); };
}

async function connect() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (!tab || !tab.url || new URL(tab.url).origin !== "https://cheesefork.cf") {
    return say("Open https://cheesefork.cf, sign in, then click this button there.", true);
  }
  const [{ result: token }] = await chrome.scripting.executeScript({ target: { tabId: tab.id }, func: readToken });
  if (!token) return say("You are not signed in to CheeseFork. Sign in, then try again.", true);

  const start = await (await fetch(`${SERVER_URL}/api/start`, { method: "POST" })).json();
  const up = await fetch(`${SERVER_URL}/api/token`, {
    method: "POST",
    body: JSON.stringify({ key: start.upload_key, ...token }),
  });
  if (!up.ok) return say(`Server refused the login (${up.status}).`, true);
  await chrome.storage.local.set({ connectorUrl: start.connector_url });
  showLink(start.connector_url);
}

(async () => {
  const { connectorUrl } = await chrome.storage.local.get("connectorUrl");
  if (connectorUrl) { showLink(connectorUrl); $("go").textContent = "Reconnect"; }
  $("go").onclick = () => connect().catch((e) => say("Failed: " + e.message, true));
})();
