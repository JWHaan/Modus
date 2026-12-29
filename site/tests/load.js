/* Loads the page's scripts into Node, in the order of index.html, without the view. */
const fs = require("fs");
const path = require("path");
const vm = require("vm");
const site = path.resolve(__dirname, "..");
const scripts = fs.readFileSync(path.join(site, "index.html"), "utf8").match(/<script src="[^"]+"/g).map((s) => s.slice(13, -1));
for (const name of scripts) {
  if (/view|app/.test(name)) continue;
  const file = path.join(site, name);
  if (fs.existsSync(file)) vm.runInThisContext(fs.readFileSync(file, "utf8"), { filename: file });
}
module.exports = globalThis.Modus;
