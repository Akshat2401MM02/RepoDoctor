const assert = require("assert");
const slug = require("./index");
assert.strictEqual(slug("Hello World"), "hello-world");
console.log("ok");
