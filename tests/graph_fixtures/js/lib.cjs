const path = require("path");
const { helper } = require("./helper.js");

function main(argv) {
  const re = /[/]+(\d+)/; // a slash inside a class
  const half = argv.length / 2 / 1;
  return helper(path.join("a", "b"), re, half);
}

module.exports = { main };
