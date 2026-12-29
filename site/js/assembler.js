/* The project's assembler, tools/asm, as WebAssembly. gen/assembler.js holds it as text, because a page that was opened
 * from a file may not fetch another file. Its messages and certificates are those of the command line tool: site/tests/
 * compares them. */
(function () {
  "use strict";
  const Modus = globalThis.Modus;

  /** Makes the function assemble(source, quick). It must not use anything from outside: it also runs in a worker, from its text. */
  async function start(base64) {
    const bytes = Uint8Array.from(atob(base64), (c) => c.charCodeAt(0));
    const { instance } = await WebAssembly.instantiate(bytes, {});
    const { memory, room, assemble, done } = instance.exports;
    const numbers = (text, base) => (text ? text.split(" ").map((x) => parseInt(x, base)) : []);

    /** {kind: "ok" | "late" | "error", ...}. `late` has the words that the command line tool would not write, and why. */
    function read([kind, ...rest]) {
      if (kind === "ok") {
        const text = rest.slice(2).join("\n");
        return { kind, lines: numbers(rest[0], 10), words: numbers(rest[1], 16), text, certificate: text ? JSON.parse(text) : null };
      }
      const problem = { kind, line: Number(rest[0]), message: rest[1] };
      if (kind === "error") return problem;
      const [first, ...entries] = rest[4].split(" ");
      return { ...problem, lines: numbers(rest[2], 10), words: numbers(rest[3], 16), base: Number(first), entries: entries.map((e) => e.split(":").map(Number)) };
    }

    return (source, quick) => {
      const given = new TextEncoder().encode(source);
      const place = room(given.length);
      new Uint8Array(memory.buffer, place, given.length).set(given);
      const answer = assemble(place, given.length, quick ? 1 : 0);
      const length = new DataView(memory.buffer).getUint32(answer, true);
      const text = new TextDecoder().decode(new Uint8Array(memory.buffer, answer + 4, length));
      done(answer);
      return read(text.split("\n"));
    };
  }

  /** The assembler in this thread. */
  Modus.loadAssembler = () => start(Modus.assemblerFile.wasm);

  /** The assembler in a worker, because the least steps of a certificate can take seconds. Returns a function that gives a promise. */
  Modus.assemblerWorker = () => {
    let here = null;
    const local = async (source) => (await (here = here || Modus.loadAssembler()))(source, false);
    let worker;
    try {
      const code = `const ready = (${start})(${JSON.stringify(Modus.assemblerFile.wasm)});
        onmessage = async ({ data: [id, source] }) => { try { postMessage([id, (await ready)(source, false)]); } catch (e) { postMessage([id, null, String(e)]); } };`;
      worker = new Worker(URL.createObjectURL(new Blob([code], { type: "text/javascript" })));
    } catch {
      return local;
    }
    let last = 0;
    const open = new Map();
    worker.onmessage = ({ data: [id, result, problem] }) => {
      const { resolve, reject } = open.get(id);
      open.delete(id);
      if (result) resolve(result);
      else reject(new Error(problem));
    };
    worker.onerror = () => { // no workers here: do the open ones in this thread
      for (const [id, { source, resolve, reject }] of open) {
        open.delete(id);
        local(source).then(resolve, reject);
      }
      worker = null;
    };
    return (source) => worker ? new Promise((resolve, reject) => {
      open.set(++last, { source, resolve, reject });
      worker.postMessage([last, source]);
    }) : local(source);
  };
})();
