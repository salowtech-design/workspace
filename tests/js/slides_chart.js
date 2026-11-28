// Node rows for the Slides chart item (deck version 14). Run: node tests/js/slides_chart.js
const path = require("path"), L = require(path.join(__dirname, "../../static/pdf/vendor/pdf-lib.min.js"));
const S = require("../../static/slides/model.js"), P = require("../../static/slides/pdf.js");
let n = 0, fails = 0;
function ok(name, cond) { n++; if (!cond) { fails++; console.log("FAIL " + name); } }
const clone = (x) => JSON.parse(JSON.stringify(x));
const ch = (extra) => Object.assign({ id: "c1", type: "chart", x: 100, y: 80, w: 700, h: 360, fill: "theme", text: "", size: 20, kind: "bar", cats: ["A", "B", "C"], vals: [3, 5, 2], title: "" }, extra || {});
const deckWith = (els, v) => ({ v: v || 14, theme: "light", slides: [{ id: "s1", elements: els, notes: "" }] });
const val = (e) => S.validate(clone(deckWith([e])));
const lay = (vals, extra) => S.chartLayout(Object.assign(ch({ cats: vals.map((_, i) => "k" + i), vals: vals }), extra || {}));
(async () => {
  const base = S.newDeck(); const a = S.ops.addChart(base, 0, "bar", 4);
  ok("addChart makes a bar chart with 4 values, empty title, and the deck becomes version 14", a && a.deck.v === 14 && a.deck.slides[0].elements[0].kind === "bar" && a.deck.slides[0].elements[0].vals.length === 4 && a.deck.slides[0].elements[0].title === "" && base.v === 1);
  ok("addChart refuses 0 or 9 values, an unknown kind and a non-integer count", [0, 9, 2.5, "3"].every((k) => S.ops.addChart(base, 0, "bar", k) === null) && S.ops.addChart(base, 0, "pie", 3) === null);
  ok("addElement does not make a chart (it has its own add)", S.ops.addElement(base, 0, "chart") === null);
  ok("describe names a chart with kind, count and title", S.describe(S.ops.chartEdit(a.deck, 0, a.id, { op: "title", text: "Sales" }), 0)[0] === "1. Bar chart, 4 values: Sales" && S.describe(S.ops.addChart(base, 0, "line", 1).deck, 0)[0] === "1. Line chart, 1 value");
  // validation
  const good = deckWith([ch({ title: "T", kind: "line" })]);
  ok("a stored chart validates and round trips unchanged, version 14", (() => { const v = S.validate(clone(good)); return v && v.v === 14 && JSON.stringify(S.validate(clone(v))) === JSON.stringify(v); })());
  const bad = (m) => val(ch(m)) === null;
  ok("malformed charts refuse the whole deck: unknown kind, no kind, missing or non-array data", bad({ kind: "pie" }) && bad({ kind: undefined }) && bad({ cats: undefined }) && bad({ vals: "1,2,3" }) && bad({ cats: "abc" }));
  ok("malformed charts: length mismatch, 0 points, 9 points", bad({ vals: [1, 2] }) && bad({ cats: [], vals: [] }) && bad({ cats: Array(9).fill("x"), vals: Array(9).fill(1) }));
  ok("malformed charts: a string number, null, NaN, Infinity, a non-string label are refused, not cut or fixed", bad({ vals: ["3", 5, 2] }) && bad({ vals: [null, 5, 2] }) && bad({ vals: [NaN, 5, 2] }) && bad({ vals: [Infinity, 5, 2] }) && bad({ cats: [1, "B", "C"] }));
  ok("number size limit is 1e9: 1e9 and -1e9 stay, above is refused", val(ch({ vals: [1e9, -1e9, 0] })) !== null && bad({ vals: [1e9 + 1, 0, 0] }) && bad({ vals: [-1e9 - 1, 0, 0] }));
  ok("numbers are kept exactly (no rounding), and -0 is stored as 0", (() => { const v = val(ch({ vals: [0.1 + 0.2, -0, 1e-7] })); return v.slides[0].elements[0].vals[0] === 0.1 + 0.2 && Object.is(v.slides[0].elements[0].vals[1], 0) && v.slides[0].elements[0].vals[2] === 1e-7; })());
  ok("labels are folded and cut at 30 code points, the title at 60 and trimmed; text is forced empty", (() => { const v = val(ch({ cats: ["a   b\n c", "\u{1F600}".repeat(40), "x".repeat(31)], title: "  " + "t".repeat(70) + "  ", text: "junk" })); const e = v.slides[0].elements[0]; return e.cats[0] === "a b c" && Array.from(e.cats[1]).length === 30 && e.cats[2].length === 30 && e.title.length === 60 && e.text === ""; })());
  ok("a chart in the master is refused", S.validate({ v: 14, theme: "light", master: { elements: [ch()] }, slides: [{ id: "s1", elements: [], notes: "" }] }) === null);
  ok("version: a chart deck is 14, a table-only deck stays 13, 15 is refused, a v13 file holding a chart is re-derived to 14", S.validate(clone(good)).v === 14 && S.validate(clone(deckWith([{ id: "t1", type: "table", x: 0, y: 0, w: 100, h: 50, fill: "theme", text: "", size: 12, cells: [["a"]] }], 13))).v === 13 && S.validate(clone(deckWith([ch()], 15))) === null && S.validate(clone(deckWith([ch()], 13))).v === 14);
  ok("loadDeck keeps a newer-than-known file unreadable with its text", (() => { const raw = JSON.stringify(deckWith([ch()], 15)); const r = S.loadDeck(raw); return r.unreadable && r.raw === raw; })());
  ok("a chart and a table together give 14", S.validate(clone(deckWith([ch(), { id: "t1", type: "table", x: 0, y: 0, w: 100, h: 50, fill: "theme", text: "", size: 12, cells: [["a"]] }]))).v === 14);
  // edits
  const e1 = (act) => S.ops.chartEdit(a.deck, 0, a.id, act);
  ok("chartEdit title, kind, label and number work and keep other data", (() => { let d = e1({ op: "title", text: "Hi" }); d = S.ops.chartEdit(d, 0, a.id, { op: "kind", kind: "line" }); d = S.ops.chartEdit(d, 0, a.id, { op: "cat", at: 1, text: "Feb" }); d = S.ops.chartEdit(d, 0, a.id, { op: "val", at: 2, num: -7.5 }); const e = d.slides[0].elements[0]; return e.title === "Hi" && e.kind === "line" && e.cats[1] === "Feb" && e.vals[2] === -7.5 && e.vals[0] === 3; })());
  ok("chartEdit refuses: bad index, non-number, NaN, too large, unknown op, wrong item id, unknown kind", [{ op: "val", at: 4, num: 1 }, { op: "val", at: -1, num: 1 }, { op: "val", at: 0, num: "5" }, { op: "val", at: 0, num: NaN }, { op: "val", at: 0, num: 2e9 }, { op: "cat", at: 0, text: 5 }, { op: "zap" }, { op: "kind", kind: "pie" }, { op: "val", at: 0.5, num: 1 }].every((x) => e1(x) === null) && S.ops.chartEdit(a.deck, 0, "nope", { op: "title", text: "x" }) === null);
  ok("addPoint and delPoint work at the end only and stop at 8 and 1", (() => { let d = a.deck; for (let i = 0; i < 4; i++) d = S.ops.chartEdit(d, 0, a.id, { op: "addPoint" }); const full = S.ops.chartEdit(d, 0, a.id, { op: "addPoint" }); const e = d.slides[0].elements[0]; let m = d; for (let i = 0; i < 7; i++) m = S.ops.chartEdit(m, 0, a.id, { op: "delPoint" }); return e.cats.length === 8 && full === null && e.vals[7] === 0 && e.cats[7] === "H" && m.slides[0].elements[0].cats.length === 1 && S.ops.chartEdit(m, 0, a.id, { op: "delPoint" }) === null && m.slides[0].elements[0].vals[0] === 3; })());
  ok("duplicate keeps the data with a new id; paste into another deck makes it 14; duplicateSlide keeps it", (() => { const r = S.ops.duplicateElement(a.deck, 0, a.id); const els = r.deck.slides[0].elements; const item = clone(a.deck.slides[0].elements[0]); const p = S.ops.pasteElement(S.newDeck(), 0, item); const ds = S.ops.duplicateSlide(a.deck, 0); return els.length === 2 && els[1].id !== els[0].id && JSON.stringify(els[1].vals) === JSON.stringify(els[0].vals) && p && p.deck.v === 14 && ds.slides[1].elements[0].type === "chart"; })());
  ok("Undo and Redo through History bring a chart edit back and forth", (() => { const h = new S.History(a.deck, { save: () => true }); h.change(S.ops.chartEdit(h.deck, 0, a.id, { op: "val", at: 0, num: 99 }), "v"); const x = h.deck.slides[0].elements[0].vals[0]; h.undo(); const y = h.deck.slides[0].elements[0].vals[0]; h.redo(); return x === 99 && y === 3 && h.deck.slides[0].elements[0].vals[0] === 99; })());
  // geometry
  const near = (x, y) => Math.abs(x - y) < 1e-6;
  { const l = lay([0, 0, 0]); ok("all-zero data uses 0 to 1: zero line at the bottom, no bars drawn, no NaN anywhere", l.lo === 0 && l.hi === 1 && near(l.y0, l.plot.y + l.plot.h) && l.bars.every((b) => b.h === 0) && [l.y0, l.plot.x, l.plot.y, l.plot.w, l.plot.h].concat(l.bars.map((b) => b.y + b.h + b.x + b.w), l.ticks.map((t) => t.y)).every(Number.isFinite) && l.ticks.map((t) => t.text).join() === "0,1"); }
  { const l = lay([5, 5, 5]); ok("constant positive data: bars from zero to the value, all the same height, reaching the top", l.lo === 0 && l.hi === 5 && l.bars.every((b) => near(b.h, l.plot.h) && near(b.y, l.plot.y))); }
  { const l = lay([-4, -4]); ok("constant negative data: zero line at the top, bars go down to the bottom", l.lo === -4 && l.hi === 0 && near(l.y0, l.plot.y) && l.bars.every((b) => near(b.y, l.y0) && near(b.h, l.plot.h))); }
  { const l = lay([10, -5, 0, 2.5]); const b = l.bars; ok("mixed signs: zero inside the plot, positive up and negative down from it, heights proportional, zero value has no height", l.lo === -5 && l.hi === 10 && l.y0 > l.plot.y && l.y0 < l.plot.y + l.plot.h && near(b[0].y + b[0].h, l.y0) && near(b[1].y, l.y0) && near(b[0].h / b[1].h, 2) && b[2].h === 0 && near(b[3].h / b[0].h, 0.25) && l.ticks.map((t) => t.text).join() === "-5,0,10"); }
  { const l = lay([1e9, 1]); ok("a tiny value next to a huge one still gets a 1 unit bar, not nothing", l.bars[1].h >= 1 && l.bars[1].h < 2); }
  { const l = lay([7]); ok("one value: one bar inside the plot, centred in its slot", l.bars.length === 1 && l.bars[0].x >= l.plot.x && l.bars[0].x + l.bars[0].w <= l.plot.x + l.plot.w && near(l.bars[0].x + l.bars[0].w / 2, l.plot.x + l.plot.w / 2)); }
  { const l = lay([3, -2, 8, 1, 5, 0, -6, 4]); ok("every bar stays inside the plot box (8 mixed values)", l.bars.every((b) => b.x >= l.plot.x - 1e-6 && b.x + b.w <= l.plot.x + l.plot.w + 1e-6 && b.y >= l.plot.y - 1e-6 && b.y + b.h <= l.plot.y + l.plot.h + 1e-6)); }
  { const l = lay([3, -2, 8], { kind: "line" }); ok("a line chart gives one point per value on the same scale, no bars", l.pts.length === 3 && l.bars.length === 0 && near(l.pts[2].y, l.plot.y) && near(l.pts[1].y, l.plot.y + l.plot.h)); }
  ok("number text: 6 significant digits, no -0, exponent form kept for tiny numbers", S.fmtNum(3.14159265) === "3.14159" && S.fmtNum(-0) === "0" && S.fmtNum(1e9) === "1000000000" && S.fmtNum(1e-7) === "1e-7" && S.fmtNum(0.1 + 0.2) === "0.3");
  { const mk = (w) => S.chartLayout(ch({ w: w, h: 300, size: 20, cats: ["a long label here", "b", "c", "d", "e", "f", "g", "h"], vals: [1, 2, 3, 4, 5, 6, 7, 8] })); const l = mk(500), t = mk(300);
    ok("labels that do not fit their slot are shortened with ... and counted; short ones are whole", l.labels[0].cut && l.labels[0].text.endsWith("...") && !l.labels[1].cut && l.cutN === 1);
    ok("in a very narrow slot a cut label still ends with a dot, never a silent cut", t.labels[0].cut && t.labels[0].text.endsWith(".") && t.labels[0].text.length <= 2 && t.cutN === 1); }
  { const l = S.chartLayout(ch({ w: 200, h: 60, size: 40, title: "Big title" })); ok("a small box with a big font draws smaller so the plot keeps a usable height; stored size untouched", l.fs < 40 && l.shrunk && l.plot.h >= 1 && val(ch({ size: 40, h: 60 })).slides[0].elements[0].size === 40); }
  { const l = lay([1, 2, 3], { title: "x".repeat(60), w: 200 }); ok("a title too wide is shortened and counted", l.title.text.endsWith("...") && l.cutN >= 1); }
  // find and replace
  const fd = S.validate(clone(deckWith([ch({ title: "Apple sales", cats: ["Apple", "pear", "APPLE"], vals: [1, 2, 3] })])));
  ok("find counts matches in the title and the labels, not in the numbers", S.findText(fd, "apple", false).total === 3 && S.findText(fd, "Apple", true).total === 2 && S.findText(fd, "1", false).total === 0);
  { const r = S.replaceText(fd, "apple", "plum", false); const e = r.deck.slides[0].elements[0]; ok("replace changes the title and the labels, keeps the numbers and version 14, leaves the old deck alone", r.count === 3 && e.title === "plum sales" && e.cats.join() === "plum,pear,plum" && e.vals.join() === "1,2,3" && r.deck.v === 14 && fd.slides[0].elements[0].cats[0] === "Apple"); }
  { const r = S.replaceText(fd, "pear", "x".repeat(31), false); ok("a label result over 30 changes nothing and names the slide", r.deck === null && r.tooLong.join() === "1"); }
  { const r = S.replaceText(fd, "sales", "y".repeat(61), false); ok("a title result over 60 changes nothing", r.deck === null && r.tooLong.join() === "1"); }
  { const r = S.replaceText(fd, "pear", "", false); ok("an empty replacement empties a label and the chart stays valid", r.deck && r.deck.slides[0].elements[0].cats[1] === ""); }
  { const two = S.validate(clone({ v: 14, theme: "light", slides: [{ id: "s1", notes: "", elements: [ch({ id: "ca", title: "Apple" })] }, { id: "s2", notes: "", elements: [ch({ id: "cb", title: "Apple" })] }] })); const r = S.replaceText(two, "Apple", "Pear", true, 1); ok("current-slide replace leaves the other slide's chart untouched", r.deck.slides[1].elements[0].title === "Pear" && r.deck.slides[0].elements[0].title === "Apple" && r.count === 1); }
  ok("countCut counts a stored title over 60 and each label over 30 once", S.countCut(deckWith([ch({ title: "t".repeat(61), cats: ["x".repeat(31), "ok", "y".repeat(40)] })])) === 3 && S.countCut(deckWith([ch({ title: "t".repeat(60), cats: ["x".repeat(30), "ok"], vals: [1, 2] })])) === 0 && S.countCut({ slides: [{ elements: [{ type: "chart", title: 5, cats: "no" }] }] }) === 0);
  // PDF
  const pdf = await P.build(L, S, S.validate(clone(good)));
  const doc = await L.PDFDocument.load(pdf); const empty = await P.build(L, S, S.newDeck());
  ok("the PDF builds with a chart: one page, larger than the empty deck's PDF; both kinds and a mixed sign data set", doc.getPageCount() === 1 && pdf.length > empty.length && (await P.build(L, S, S.validate(clone(deckWith([ch({ vals: [-3, 4, 0] })]))))).length > empty.length);
  const why = async (e) => { try { await P.build(L, S, S.validate(clone(deckWith([e])))); return "built"; } catch (x) { return x.code + ":" + (x.items && x.items[0] && x.items[0].item); } };
  ok("the PDF refuses a title or a label the font cannot draw, naming the item", (await why(ch({ title: "\u65e5\u672c" }))) === "chars:1" && (await why(ch({ cats: ["\u65e5", "b", "c"] }))) === "chars:1");
  console.log(`${n - fails}/${n} slides chart rows passed`);
  process.exit(fails ? 1 : 0);
})().catch((e) => { console.log("CRASH", e); process.exit(1); });
