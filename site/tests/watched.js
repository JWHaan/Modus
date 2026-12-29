/* A session of the page that keeps what went into the chip, so that run.py can give the same to the golden model. */
const fs = require("fs");
const path = require("path");
const Modus = require("./load.js");

function watched() {
  const session = new Modus.Session(), chip = session.bench.chip, records = new Modus.Records();
  const actions = [], pins = [];
  const set = chip.host.set, cycle = chip.cycle;
  chip.host.set = function (at, action) {
    actions.push([at, action.kind, [...action.values]]);
    return set.call(this, at, action);
  };
  let last = -1;
  const sink = chip.sink;
  chip.sink = Object.fromEntries(["instruction", "pins", "host", "dropLoad", "lost"].map((name) => [name, (...a) => {
    if (records[name]) records[name](...a);
    if (sink[name]) sink[name](...a);
  }]));
  chip.cycle = function (ui, outside) {
    if ((ui | (outside << 8)) !== last) pins.push([session.bench.cycle, ui, outside]);
    last = ui | (outside << 8);
    cycle.call(this, ui, outside);
  };
  return { session, save(folder, name) {
    const c = session.bench.cycle;
    fs.writeFileSync(path.join(folder, `${name}.json`), JSON.stringify({ open: true, cycles: c, program: new Array(256).fill(0xffff), pins, actions }));
    return c;
  } };
}

module.exports = watched;
