// Pure helpers for the Moodle login, kept separate so they can be tested with node.
const CALLBACK_PREFIX = "moodlemobile://token=";

// Moodle ends SSO with a redirect whose Location header is moodlemobile://token=<base64>.
function findCallback(headers) {
  for (const h of headers || []) {
    if (h.name.toLowerCase() === "location" && h.value && h.value.startsWith(CALLBACK_PREFIX)) return h.value;
  }
  return null;
}

if (typeof module !== "undefined") module.exports = { findCallback, CALLBACK_PREFIX };
