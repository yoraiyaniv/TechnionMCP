// Run with: node --test extension/test
const test = require("node:test");
const assert = require("node:assert");
const { findCallback } = require("../moodle.js");

test("finds the moodlemobile redirect in a Location header, any header casing", () => {
  const headers = [
    { name: "Content-Type", value: "text/html" },
    { name: "location", value: "moodlemobile://token=abc123==" },
  ];
  assert.strictEqual(findCallback(headers), "moodlemobile://token=abc123==");
});

test("ignores ordinary redirects such as the bounce to the login page", () => {
  assert.strictEqual(findCallback([{ name: "Location", value: "https://moodle.test/login/index.php" }]), null);
});

test("ignores responses with no Location header, or no headers at all", () => {
  assert.strictEqual(findCallback([{ name: "Content-Type", value: "text/html" }]), null);
  assert.strictEqual(findCallback(undefined), null);
});
