const $ = (id) => document.getElementById(id);
const say = (text, kind) => { $("msg").textContent = text; $("msg").className = "status " + (kind || ""); };
$("setup").href = SERVER_URL + "/";

function showLink(url) {
  $("link").textContent = url; $("link").hidden = false; $("copy").hidden = false; $("del").hidden = false;
  say("Connected. Paste this link into Claude: Settings → Connectors → Add custom connector.", "ok");
  $("copy").onclick = async () => { await navigator.clipboard.writeText(url); say("Copied to clipboard.", "ok"); };
}

function labels(s) {
  $("go").textContent = s.cheeseforkConnected ? "Reconnect CheeseFork" : "Connect CheeseFork";
  $("moodle").textContent = s.moodleConnected ? "Reconnect Moodle" : "Connect Moodle";
}

(async () => {
  const s = await chrome.storage.local.get(["connectorUrl", "cheeseforkConnected", "moodleConnected", "moodleError", "pendingMoodleTab"]);
  labels(s);
  chrome.action.setBadgeText({ text: "" });
  if (s.connectorUrl && (s.cheeseforkConnected || s.moodleConnected)) showLink(s.connectorUrl);
  if (s.pendingMoodleTab) say("Waiting for you to log in to Moodle in the other tab.");
  if (s.moodleError) say("Moodle login failed: " + s.moodleError, "err");

  // The Moodle login finishes in the background worker, possibly after this popup was closed and reopened.
  chrome.storage.onChanged.addListener(async (changes) => {
    if (changes.moodleConnected && changes.moodleConnected.newValue) {
      const now = await chrome.storage.local.get(["connectorUrl", "cheeseforkConnected", "moodleConnected"]);
      labels(now); showLink(now.connectorUrl); say("Moodle connected. Paste this link into Claude: Settings → Connectors → Add custom connector.", "ok");
    } else if (changes.moodleError && changes.moodleError.newValue) {
      say("Moodle login failed: " + changes.moodleError.newValue, "err");
    }
  });
  $("moodle").onclick = async () => {
    $("moodle").disabled = true; say("Opening the Moodle login…");
    try {
      const r = await chrome.runtime.sendMessage({ type: "connect-moodle" });
      say(r.ok ? "Log in to Moodle in the new tab. It closes by itself when you are connected." : r.message, r.ok ? "" : "err");
    } catch (e) { say("Failed: " + e.message, "err"); }
    $("moodle").disabled = false;
  };
  $("go").onclick = async () => {
    $("go").disabled = true; say("Connecting…");
    try {
      const r = await connectAccount();
      if (r.ok) { labels(await chrome.storage.local.get(["cheeseforkConnected", "moodleConnected"])); showLink(r.connectorUrl); if (r.reused) say("Reconnected. Your link is unchanged.", "ok"); }
      else say(r.message, "err");
    } catch (e) { say("Failed: " + e.message, "err"); }
    $("go").disabled = false;
  };
  let armed = false;
  $("del").onclick = async () => {
    if (!armed) { armed = true; $("del").textContent = "Click again to confirm"; return; }
    armed = false; $("del").textContent = "Disconnect and delete my data";
    try {
      const r = await deleteAccount();
      if (r.ok) {
        $("link").hidden = $("copy").hidden = $("del").hidden = true; labels({});
        say(r.message, "ok");
      } else say(r.message, "err");
    } catch (e) { say("Failed: " + e.message, "err"); }
  };
})();
