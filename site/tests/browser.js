/* Opens the page in Chrome without a window and uses it: from a file, or from a server in a subfolder.
 *
 *     node site/tests/browser.js CHROME [FOLDER FOR PICTURES]
 *
 * It fails on an error of the page, on a request to another host, on a wrong answer, and on a page that is wider than the screen. */
const { spawn } = require("child_process");
const fs = require("fs");
const http = require("http");
const path = require("path");

const [chrome, pictures] = process.argv.slice(2);
const site = path.resolve(__dirname, "..");
const scratch = path.resolve(site, "../.factory/tmp");
fs.mkdirSync(scratch, { recursive: true });
const work = fs.mkdtempSync(path.join(scratch, "chrome-"));
const wait = (ms) => new Promise((done) => setTimeout(done, ms));
let failed = 0, passed = 0;
const check = (what, good, seen = "") => {
  good ? passed++ : failed++;
  console.log(`${good ? "ok    " : "FAILED"} ${what}${good ? "" : `: ${JSON.stringify(seen)}`}`);
};

const TYPES = { ".html": "text/html", ".js": "text/javascript", ".css": "text/css" };
const server = http.createServer((request, response) => { // the page under /modus/play/, nothing else
  const name = decodeURIComponent(request.url.split("?")[0]).replace(/^\/modus\/play\//, "").replace(/^$/, "index.html");
  const file = path.join(site, name);
  if (!request.url.startsWith("/modus/play/") || !file.startsWith(site) || !fs.existsSync(file)) return response.writeHead(404).end();
  response.writeHead(200, { "content-type": TYPES[path.extname(file)] || "text/plain" }).end(fs.readFileSync(file));
});

async function main() {
  await new Promise((done) => server.listen(0, "127.0.0.1", done));
  const process_ = spawn(chrome, ["--headless=new", "--remote-debugging-port=0", `--user-data-dir=${work}`, "--no-first-run", "--disable-background-networking", "--hide-scrollbars", "about:blank"], { stdio: ["ignore", "ignore", "pipe"] });
  const address = await new Promise((done, fail) => {
    let text = "";
    process_.stderr.on("data", (d) => { const m = /ws:\/\/\S+/.exec((text += d)); if (m) done(m[0]); });
    process_.on("exit", () => fail(new Error(text)));
  });
  try {
    const socket = new WebSocket(address);
    await new Promise((done) => (socket.onopen = done));
    let last = 0;
    const open = new Map(), errors = [], requests = [];
    socket.onmessage = ({ data }) => {
      const m = JSON.parse(data);
      if (m.id) return open.get(m.id)(m);
      if (m.method === "Runtime.exceptionThrown") errors.push(m.params.exceptionDetails.exception?.description || m.params.exceptionDetails.text);
      if (m.method === "Log.entryAdded" && m.params.entry.level === "error") errors.push(m.params.entry.text);
      if (m.method === "Network.requestWillBeSent") requests.push(m.params.request.url);
    };
    let sessionId;
    const send = (method, params = {}) => new Promise((done, fail) => {
      open.set(++last, (m) => (m.error ? fail(new Error(`${method}: ${m.error.message}`)) : done(m.result)));
      socket.send(JSON.stringify({ id: last, method, params, sessionId }));
    });
    const { targetInfos } = await send("Target.getTargets");
    ({ sessionId } = await send("Target.attachToTarget", { targetId: targetInfos.find((t) => t.type === "page").targetId, flatten: true }));
    for (const domain of ["Page", "Runtime", "Log", "Network"]) await send(`${domain}.enable`);
    const run = async (expression) => {
      const { result, exceptionDetails } = await send("Runtime.evaluate", { expression, awaitPromise: true, returnByValue: true });
      if (exceptionDetails) throw new Error(exceptionDetails.exception?.description || exceptionDetails.text);
      return result.value;
    };
    const until = async (expression, seconds = 20) => {
      for (let i = 0; i < seconds * 20; i++) {
        if (await run(expression)) return true;
        await wait(50);
      }
      return false;
    };
    const look = async (width, height, scheme, motion = "no-preference") => {
      await send("Emulation.setDeviceMetricsOverride", { width, height, deviceScaleFactor: 1, mobile: width < 600 });
      await send("Emulation.setEmulatedMedia", { features: [{ name: "prefers-color-scheme", value: scheme }, { name: "prefers-reduced-motion", value: motion }] });
    };
    const picture = async (name, whole) => {
      await wait(350);
      if (!pictures) return;
      const { data } = await send("Page.captureScreenshot", { format: "png", captureBeyondViewport: Boolean(whole) });
      fs.writeFileSync(path.join(pictures, `${name}.png`), Buffer.from(data, "base64"));
    };
    const go = async (url) => {
      await send("Page.navigate", { url });
      return until("globalThis.Modus && Modus.page && !document.querySelector('#tour').disabled");
    };
    const click = (selector) => run(`document.querySelector(${JSON.stringify(selector)}).click()`);
    const named = (text) => run(`[...document.querySelectorAll("button")].find((b) => b.textContent === ${JSON.stringify(text)}).click()`);
    // The button works from the first picture after a load on. Then two more pictures, so that the words belong to the end of the run.
    const finish = async () => {
      const ended = "(Modus.page.session.bench.cycle > 0 && Modus.page.session.bench.cycle >= Modus.page.session.end)";
      await until(`!document.querySelector("#finish").disabled || ${ended}`);
      await click("#finish");
      await until(ended);
      await run("new Promise((done) => requestAnimationFrame(() => requestAnimationFrame(() => done(true))))");
    };
    const said = () => run("document.querySelector('#words').innerText.replace(/\\n/g, ' ')");
    const narrow = async (what) => check(`${what}: nothing is wider than the screen`, await run("document.documentElement.scrollWidth <= innerWidth"), await run("[document.documentElement.scrollWidth, innerWidth]"));

    for (const [place, url] of [["file", `file://${path.join(site, "index.html")}`], ["subfolder", `http://127.0.0.1:${server.address().port}/modus/play/`]]) {
      await look(1360, 900, "light");
      check(`${place}: the page starts`, await go(url));
      await picture(`${place}-empty`);
      await click("#tour");
      await until("Modus.page.session.bench.cycle > 85000");
      await picture(`${place}-playing`, place === "file");
      check(`${place}: it plays`, await run("Modus.page.playing"));
      await finish();
      const words = await said();
      for (const text of ['the chip sent back "Hi Modus"', "the chip sent identifier 123 with 11 22 33: checksum right, acknowledged", "the chip answers as terminal 5: status 2800, data 0001 8000"]) check(`${place}: the pins say ${text}`, words.includes(text), words.slice(0, 300));
      check(`${place}: one chip for all three`, await run("Modus.page.session.stages.length === 3 && Modus.page.session.bench.late.length === 0"));
      await picture(`${place}-tour`, true);
    }

    await run("[...document.querySelectorAll('#words button')].find((b) => b.innerText.includes('status 2800, data')).click()");
    await picture("item");
    check("the program shows a line for the cursor", /line \d+/.test(await run("document.querySelector('#threads').innerText")));

    await run("document.querySelector('#waves').focus()");
    const key = async (name, modifiers = 0) => {
      for (const type of ["rawKeyDown", "keyUp"]) await send("Input.dispatchKeyEvent", { type, key: name, code: name, modifiers, windowsVirtualKeyCode: { ArrowRight: 39, Tab: 9 }[name] });
      await wait(60);
    };
    const where = () => run("document.querySelector('#where').textContent");
    const before = await where();
    await key("ArrowRight", 8);
    const [a, b] = [before, await where()].map((t) => Number(/cycle ([\d,]+)/.exec(t)[1].replace(/,/g, "")));
    check("Shift and the right arrow move the cursor by one cycle", b === a + 1, [a, b]);
    await key("Tab");
    check("Tab leaves the picture", (await run("document.activeElement.id")) !== "waves");

    await named("CAN sender: One instruction too slow");
    check("the slow CAN program is refused", await until("document.querySelector('#answer pre')"));
    const refusal = await run("document.querySelector('#answer pre').textContent");
    check("with the message of the assembler", refusal.startsWith("103: SET can start 4 cycles too late (lag 2, at most -2 is allowed)"), refusal);
    await run("document.querySelector('#h-change').scrollIntoView()");
    await picture("refused");
    await click("#load");
    await wait(300);
    await finish();
    check("loaded anyway, the chip reports it", (await run("Modus.page.session.bench.late.length")) > 0 && (await said()).includes("faults: LATE"), await said());
    await picture("late");

    await click("#reset");
    await named("UART: 1 Mbaud instead of 115,200");
    check("the fast UART is accepted", await until("!document.querySelector('#load').hidden"));
    await run("document.querySelector('#text').value = 'It works'");
    await click("#load");
    await wait(200);
    await finish();
    check("and it answers at the new rate", (await said()).includes('the chip sent back "It works"'), await said());

    for (const name of await run("Modus.episodes.order.map((k) => Modus.episodes.episodes[k].name)")) {
      await click("#reset");
      await named(name);
      await wait(100);
      await finish();
      const text = await said();
      check(`${name} runs, with words from its pins and no fault`, text.includes(name) && !text.includes("faults:") && (await run("Modus.page.session.bench.late.length === 0")), text.slice(0, 300));
    }

    // Programs that interrupt each other's load, by the buttons, at the fastest speed
    const quick = [["MIL-STD-1553", "CAN sender", "SWD"], ["CAN sender", "MIL-STD-1553", "DALI"], ["SPI", "I2C", "CAN sender"], ["UART", "CAN sender", "UART"]];
    for (const [names, pause] of quick.flatMap((q) => [[q, 0], [q, 30], [q, 250]])) {
      await click("#reset");
      await run("document.querySelector('#speed').value = '1000'");
      for (const name of names) {
        await named(name);
        await wait(pause);
      }
      await finish();
      const text = await said(), last = names[names.length - 1];
      const good = await run(`document.querySelector("#error").hidden && Modus.page.session.bench.cycle >= Modus.page.session.end && Modus.page.session.present().some((s) => s.image.label === ${JSON.stringify(last)})`);
      check(`${names.join(", then ")}, ${pause} ms apart: the last one runs`, good && text.includes(last), text.slice(-300));
    }

    await click("#reset");
    await run("document.querySelector('#text').value = ''");
    await named("UART");
    await finish();
    check("without a text the page shows the one that is sent", (await run("document.querySelector('#text').value")) === "Hi Modus" && (await said()).includes('sent back "Hi Modus"'),
      await run("JSON.stringify([document.querySelector('#text').value, document.querySelector('#words').innerText, document.querySelector('#state').textContent, document.querySelector('#error').textContent, Modus.page.session.bench.cycle, Modus.page.session.end])"));

    const thrown = errors.length;
    await click("#reset");
    await named("UART");
    await run("Modus.page.session.bench.step = () => { throw new Error('planted'); }");
    check("an error in the simulation is shown", await until("!document.querySelector('#error').hidden && document.querySelector('#error').textContent.includes('planted') && !Modus.page.playing", 5));
    await picture("error");
    await named("CAN sender");
    await finish();
    check("and the next program runs in a new chip", (await run("document.querySelector('#error').hidden")) && (await said()).includes("identifier 123"), await said());
    check("the page caught it", errors.length === thrown, errors);

    check("the licences of the Rust library are there", (await (await fetch(`http://127.0.0.1:${server.address().port}/modus/play/${await run("document.querySelector('a[href^=gen]').getAttribute('href')")}`)).text()).includes("The Rust Standard Library"));

    await named("Empty start");
    await click("#assemble");
    await until("!document.querySelector('#load').hidden");
    await click("#load");
    await wait(200);
    await finish();
    await picture("own", true);

    const write = async (text) => {
      await run(`(() => { const box = document.querySelector("#edit"); box.value = ${text}; box.dispatchEvent(new Event("input")); })()`);
      await click("#assemble");
      await until("document.querySelector('#answer strong')");
    };
    await click("#reset");
    await named("Empty start");
    await write("Modus.episodes.own.source.replace(/\\buo0\\b/g, 'uo4')"); // the UART holds uo4
    const promise = await run("document.querySelector('#answer').innerText");
    check("the exact cycle is promised with its conditions", promise.includes("as long as the host does not stop the program and it gets its pins"), promise);
    await click("#load");
    await wait(200);
    await finish();
    check("a pin that another program holds is reported", (await said()).includes("thread 2 does not get uo4, which another thread holds. The chip sets the fault PIN"), await said());
    const asked = await run("Modus.page.session.stages.map((s) => [...s.image.entries.keys()].flatMap((t) => Modus.page.session.asked(s, t, 4).map((a) => a[1])))");
    check("and only its holder drives it", JSON.stringify(asked) === "[[true],[false]]", asked);
    await run("document.querySelector('#h-memory').scrollIntoView()");
    await picture("pin", true);

    await write("Modus.episodes.own.source + '\\n        .thread 3\\n        CFG  OUT0, uo0\\nstop:   JMP  stop\\n'");
    const other = await run("document.querySelector('#answer').innerText");
    check("a refusal for another reason does not speak of lateness", other.includes("claims uo0, which thread") && other.includes("Refused by the timing check") && !/late/i.test(other), other);

    for (const [width, scheme] of [[1360, "dark"], [390, "light"], [390, "dark"], [320, "light"], [820, "light"]]) {
      await look(width, 844, scheme, "reduce");
      await go(`file://${path.join(site, "index.html")}`);
      await click("#tour");
      await wait(500);
      check(`${width} ${scheme}: without motion the run is complete at once`, await run("!Modus.page.playing && Modus.page.session.stages.length === 3"));
      await narrow(`${width} ${scheme}`);
      await picture(`${width}-${scheme}`, true);
    }
    check("no error in the page", errors.length === 0, errors);
    const away = requests.filter((r) => !/^(file:|blob:|data:|about:|http:\/\/127\.0\.0\.1:)/.test(r));
    check(`no request to another host (${requests.length} seen)`, away.length === 0, away);
  } finally {
    process_.kill();
    await new Promise((done) => process_.on("exit", done));
    server.close();
    fs.rmSync(work, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 });
  }
  console.log(`browser: ${passed} checks passed, ${failed} failed`);
  process.exitCode = failed ? 1 : 0;
}
main();
