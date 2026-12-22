const $ = (id) => document.getElementById(id);
const say = (text, kind) => { $("msg").textContent = text; $("msg").className = "status " + (kind || ""); };
$("setup").href = SERVER_URL + "/";

function showLink(url) {
  $("link").textContent = url; $("link").hidden = false; $("copy").hidden = false; $("del").hidden = false;
  $("go").textContent = "Reconnect";
  say("Connected. Paste this link into Claude: Settings → Connectors → Add custom connector.", "ok");
  $("copy").onclick = async () => { await navigator.clipboard.writeText(url); say("Copied to clipboard.", "ok"); };
}

(async () => {
  const { connectorUrl } = await chrome.storage.local.get("connectorUrl");
  if (connectorUrl) showLink(connectorUrl);
  $("go").onclick = async () => {
    $("go").disabled = true; say("Connecting…");
    try {
      const r = await connectAccount();
      if (r.ok) { showLink(r.connectorUrl); if (r.reused) say("Reconnected. Your link is unchanged.", "ok"); }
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
        $("link").hidden = $("copy").hidden = $("del").hidden = true; $("go").textContent = "Connect";
        say(r.message, "ok");
      } else say(r.message, "err");
    } catch (e) { say("Failed: " + e.message, "err"); }
  };
})();
