// Runs only on the setup page. Lets that page ask the extension to connect.
document.documentElement.dataset.cheeseforkExt = "1";
document.dispatchEvent(new Event("cheesefork-ext-ready"));

window.addEventListener("message", async (e) => {
  if (e.source !== window || !e.data) return;
  if (e.data.type === "cf-connect") {
    const reply = await chrome.runtime.sendMessage({ type: "connect" });
    window.postMessage({ type: "cf-connect-result", ...reply }, location.origin);
  } else if (e.data.type === "cf-connect-moodle") {
    const reply = await chrome.runtime.sendMessage({ type: "connect-moodle" });
    window.postMessage({ type: "cf-connect-result", service: "moodle", ...reply }, location.origin);
  } else if (e.data.type === "cf-forget") {
    await chrome.runtime.sendMessage({ type: "forget" });
  }
});
