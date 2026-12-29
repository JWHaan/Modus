/* The two pictures: the pins over time, and the program memory over time. Both draw the same `range` {from, span} in cycles. */
(function () {
  "use strict";
  const Modus = globalThis.Modus;
  const US = 60; // cycles in a microsecond, from Modus.CLOCK_HZ
  const time = (cycles) => (cycles < 60 * US ? `${(cycles / US).toFixed(2)} µs` : cycles < 60000 ? `${(cycles / US).toFixed(1)} µs` : `${(cycles / 60000).toFixed(2)} ms`);

  let colours = {};
  function readColours() {
    const style = getComputedStyle(document.documentElement);
    for (const name of ["paper", "ink", "soft", "rule", "band", "t0", "t1", "t2", "t3", "outside", "bad", "label"]) colours[name] = style.getPropertyValue(`--${name}`).trim();
  }

  class Picture {
    constructor(canvas) {
      this.canvas = canvas;
      this.pen = canvas.getContext("2d");
      this.width = this.height = 0;
    }
    /** Sets the size and clears. Returns false if the canvas is not visible. */
    begin(height) {
      const width = this.canvas.clientWidth, ratio = window.devicePixelRatio || 1;
      if (!width) return false;
      if (this.canvas.style.height !== `${height}px`) this.canvas.style.height = `${height}px`;
      const [w, h] = [Math.round(width * ratio), Math.round(height * ratio)];
      if (this.canvas.width !== w || this.canvas.height !== h) [this.canvas.width, this.canvas.height] = [w, h];
      this.width = width;
      this.height = height;
      this.gutter = width < 560 ? 66 : 132;
      this.pen.setTransform(ratio, 0, 0, ratio, 0, 0);
      this.pen.clearRect(0, 0, width, height);
      this.pen.textBaseline = "alphabetic";
      return true;
    }
    x(cycle, range) { return this.gutter + ((cycle - range.from) / range.span) * (this.width - this.gutter); }
    cycle(x, range) { return Math.round(range.from + ((x - this.gutter) / (this.width - this.gutter)) * range.span); }
    text(text, x, y, colour, font = "12px system-ui, sans-serif") {
      this.pen.font = font;
      this.pen.fillStyle = colour;
      this.pen.fillText(text, x, y);
    }
    box(x, y, w, h, colour, alpha = 1) {
      this.pen.globalAlpha = alpha;
      this.pen.fillStyle = colour;
      this.pen.fillRect(x, y, w, h);
      this.pen.globalAlpha = 1;
    }
    cursor(range, cycle, top) {
      const x = this.x(cycle, range);
      if (x < this.gutter || x > this.width) return;
      this.box(Math.round(x), top, 1, this.height - top, colours.ink, 0.75);
    }
  }

  const AXIS = 22, GROUP = 24, ROW = 40, WAVE = 15;

  class Waves extends Picture {
    /** groups: [{title, begin, end, rows: [{name, pin, line, thread, both, items}]}] */
    draw(trace, groups, range, cursor) {
      const height = AXIS + groups.reduce((sum, g) => sum + GROUP + ROW * g.rows.length, 0) + 4;
      if (!this.begin(Math.max(height, 160))) return;
      const { pen, gutter, width } = this;
      this.axis(range);
      let y = AXIS;
      this.places = [];
      for (const group of groups) {
        this.box(0, y, width, GROUP - 4, colours.band);
        this.text(group.title, 8, y + 14, colours.ink, "600 12px system-ui, sans-serif");
        y += GROUP;
        for (const row of group.rows) {
          const small = gutter < 100;
          this.text(row.name, 8, y + 14, colours.ink, "600 12px ui-monospace, Menlo, Consolas, monospace");
          this.text(small ? row.pin : `${row.pin}, ${row.who}`, 8, y + 28, colours.soft, "11px system-ui, sans-serif");
          pen.save();
          pen.beginPath();
          pen.rect(gutter, y, width - gutter, ROW);
          pen.clip();
          this.wave(trace, row, range, y + 3, group);
          this.labels(row.items, range, y + WAVE + 7);
          pen.restore();
          this.places.push({ y, row });
          y += ROW;
        }
      }
      this.cursor(range, cursor, AXIS - 4);
    }

    axis(range) {
      const { gutter, width } = this, room = width - gutter;
      const wish = (range.span / room) * 90;
      let step = 1;
      for (const s of [6, 30, 60, 120, 300, 600, 1200, 3000, 6000, 12000, 30000, 60000, 120000, 300000, 600000, 1200000, 3000000, 6000000]) if ((step = s) >= wish) break;
      const digits = step >= 60 ? 0 : 1;
      for (let c = Math.ceil(range.from / step) * step; c <= range.from + range.span; c += step) {
        const x = this.x(c, range);
        this.box(Math.round(x), AXIS - 6, 1, this.height - AXIS + 6, colours.rule, 0.7);
        if (x < width - 40) this.text(`${(c / US).toFixed(digits)}`, x + 3, 12, colours.soft, "11px system-ui, sans-serif");
      }
      this.text("µs", 8, 12, colours.soft, "11px system-ui, sans-serif");
    }

    wave(trace, row, range, top, group) {
      if (trace.now < 0) return;
      const { pen, gutter, width } = this;
      const first = Math.max(range.from, 0), last = Math.min(range.from + range.span, trace.now + 1);
      if (last <= first) return;
      const edges = trace.edges[row.line], enable = row.both ? row.line + 8 : null; // the enables of uio follow its levels
      const level = (v) => top + (v ? 1 : WAVE - 1);
      const colour = (at) => {
        let asked = null; // a thread that did not get the pin does not drive it
        for (const claim of row.asked || []) if (!asked || claim[0] <= at) asked = claim;
        const own = row.thread !== null && (!asked || asked[1]) && at >= group.begin && at < group.end && (enable === null || trace.level(enable, at) === 1);
        return own ? colours[`t${row.thread}`] : colours.outside;
      };
      const strokes = new Map(); // colour: [x0, y0, x1, y1, ...]
      const line = (c, dim, ...points) => {
        const key = `${c} ${dim ? 0.35 : 1}`;
        if (!strokes.has(key)) strokes.set(key, []);
        strokes.get(key).push(points);
      };
      let i = trace.index(row.line, first), at = first, x = this.x(first, range), old = trace.level(row.line, first), busy = null;
      const next = () => (2 * (i + 1) < edges.length ? edges[2 * (i + 1)] : Infinity);
      const parts = enable === null ? null : trace.edges[enable];
      while (at < last) {
        let end = Math.min(next(), last);
        // a level that is held in turn by the chip and by the other side changes its colour in between
        let stop = end;
        for (const border of [group.begin, group.end, ...(row.asked || []).map(([cycle]) => cycle)]) if (border > at && border < stop) stop = border;
        if (parts) {
          const j = trace.index(enable, at) + 1;
          if (2 * j < parts.length && parts[2 * j] < stop) stop = parts[2 * j];
        }
        const to = this.x(stop, range), dim = at < group.begin || at >= group.end;
        if (stop === end && end < last && to - x < 1.2) { // more than one edge in a pixel: fill it
          const c = colour(at);
          if (busy === null) busy = x;
          i++;
          old = edges[2 * i + 1];
          at = end;
          x = to;
          if (x - busy > 1) {
            this.box(busy, top + 1, x - busy + 0.5, WAVE - 2, c, dim ? 0.18 : 0.5);
            busy = null;
          }
          continue;
        }
        if (busy !== null) this.box(busy, top + 1, Math.max(1, x - busy), WAVE - 2, colour(at), dim ? 0.18 : 0.5);
        busy = null;
        line(colour(at), dim, x, level(old), to, level(old));
        if (stop === end && end < last) {
          i++;
          old = edges[2 * i + 1];
          line(colour(end), dim, to, level(0), to, level(1));
        }
        at = stop;
        x = to;
      }
      if (busy !== null) this.box(busy, top + 1, Math.max(1, x - busy), WAVE - 2, colour(last - 1), 0.5);
      pen.lineWidth = 1.5;
      for (const [key, lines] of strokes) {
        const cut = key.lastIndexOf(" ");
        pen.strokeStyle = key.slice(0, cut);
        pen.globalAlpha = Number(key.slice(cut + 1));
        pen.beginPath();
        for (const [x0, y0, x1, y1] of lines) {
          pen.moveTo(x0, y0);
          pen.lineTo(x1, y1);
        }
        pen.stroke();
      }
      pen.globalAlpha = 1;
    }

    labels(items, range, top) {
      const { pen } = this, end = range.from + range.span;
      pen.font = "11px ui-monospace, Menlo, Consolas, monospace";
      for (const item of items) {
        if (item.end < range.from || item.begin > end || !item.short) continue;
        const x0 = this.x(item.begin, range), x1 = Math.max(this.x(item.end, range), x0 + 1), w = x1 - x0;
        this.box(x0, top, Math.max(1, w - 1), 14, item.bad ? colours.bad : colours.label, item.bad ? 0.25 : 1);
        const seen0 = Math.max(x0, this.gutter), seen1 = Math.min(x1, this.width), text = item.short, room = pen.measureText(text).width;
        if (seen1 - seen0 > room + 4) this.text(text, seen0 + (seen1 - seen0 - room) / 2, top + 11, colours.ink, pen.font);
        else if (item.end === item.begin) this.text(text, x0 + 3, top + 11, colours.ink, pen.font);
      }
    }
  }

  /** Program memory over time: address downwards, time to the right. One block for each program that was in the chip. */
  class Memory extends Picture {
    draw(stages, range, now, view, cursor) {
      const H = 104, top = 6, size = 80;
      if (!this.begin(H)) return;
      const { pen, gutter, width } = this;
      const y = (address) => top + (address / 256) * size;
      this.box(gutter, top, width - gutter, size, colours.band);
      this.text(gutter < 100 ? "0" : "word 0", 8, top + 10, colours.soft, "11px system-ui, sans-serif");
      this.text(gutter < 100 ? "255" : "word 255", 8, top + size, colours.soft, "11px system-ui, sans-serif");
      for (const s of stages) {
        if (!s.load) continue; // its words were never sent
        const [from, loaded] = s.load;
        if (now <= from) continue;
        const threads = [...s.image.entries.keys()], colour = colours[`t${threads[threads.length - 1]}`];
        const y0 = y(s.image.base), h = (s.image.words.length / 256) * size;
        const x0 = this.x(from, range), x1 = this.x(Math.min(loaded, now), range), x2 = this.x(Math.min(s.gone, now), range);
        // While the host writes, word after word: a wedge.
        pen.globalAlpha = 0.45;
        pen.fillStyle = colour;
        pen.beginPath();
        pen.moveTo(x0, y0);
        pen.lineTo(x1, y0);
        pen.lineTo(x1, y0 + h * Math.min(1, (now - from) / Math.max(1, loaded - from)));
        pen.fill();
        pen.globalAlpha = 1;
        if (now <= loaded || s.gone <= loaded) continue;
        this.box(x1, y0, x2 - x1, h, colour, 0.28);
        this.box(x1, y0, 2, h, colour);
        pen.save();
        pen.beginPath();
        pen.rect(Math.max(x1, gutter), y0, Math.max(0, x2 - Math.max(x1, gutter)), h);
        pen.clip();
        this.text(s.image.label, Math.max(x1, gutter) + 7, y0 + Math.min(h - 6, 17), colours.ink, "600 12px system-ui, sans-serif");
        pen.restore();
      }
      const a = Math.max(gutter, this.x(view.from, range)), b = Math.min(width - 1, this.x(view.from + view.span, range));
      if (now > 0 && b > a) {
        pen.strokeStyle = colours.ink;
        pen.lineWidth = 1;
        pen.strokeRect(a + 0.5, top - 3.5, Math.max(3, b - a - 1), size + 7);
      }
      this.cursor(range, cursor, top);
      if (now > 0) {
        this.text("time", 8, H - 3, colours.soft, "11px system-ui, sans-serif");
        this.text("0", gutter, H - 3, colours.soft, "11px system-ui, sans-serif");
        const end = time(range.span);
        pen.font = "11px system-ui, sans-serif";
        this.text(end, width - pen.measureText(end).width, H - 3, colours.soft, "11px system-ui, sans-serif");
      }
    }
  }

  Modus.view = { Waves, Memory, readColours, time };
})();
