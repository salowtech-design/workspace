// Node rows for the Slides table item (deck version 13). Run: node tests/js/slides_table.js
const path = require("path"), L = require(path.join(__dirname, "../../static/pdf/vendor/pdf-lib.min.js"));
const S = require("../../static/slides/model.js"), P = require("../../static/slides/pdf.js");
let n = 0, fails = 0;
function ok(name, cond) { n++; if (!cond) { fails++; console.log("FAIL " + name); } }
const clone = (x) => JSON.parse(JSON.stringify(x));
const tbl = (extra) => Object.assign({ id: "t1", type: "table", x: 80, y: 120, w: 800, h: 168, fill: "theme", text: "", size: 24, cells: [["A", "B"], ["1", "2"]] }, extra || {});
const deckWith = (els, v) => ({ v: v || 13, theme: "light", slides: [{ id: "s1", elements: els, notes: "" }] });
(async () => {
  let d = S.newDeck();
  ok("a new deck is version 1 and has no table", d.v === 1 && !d.slides[0].elements.some((e) => e.type === "table"));
  const a = S.ops.addTable(d, 0, 3, 4);
  const t = a.deck.slides[0].elements[0];
  ok("addTable makes a 3 by 4 table with a header row, empty cells, and the deck becomes version 13", a.deck.v === 13 && t.type === "table" && t.cells.length === 3 && t.cells[0].length === 4 && t.cells.every((r) => r.every((c) => c === "")) && t.hdr === true && t.text === "");
  ok("addTable refuses 0, 9, fractions, text and a missing slide", [[0, 3], [3, 0], [9, 3], [3, 9], [1.5, 2], ["2", 2]].every(([r, c]) => S.ops.addTable(d, 0, r, c) === null) && S.ops.addTable(d, 5, 2, 2) === null);
  ok("addTable at 8 by 8 works", S.ops.addTable(d, 0, 8, 8) !== null);
  ok("addTable refuses at the 30 item cap", (() => { let x = d; for (let i = 0; i < 30; i++) x = S.ops.addElement(x, 0, "rect").deck; return S.ops.addTable(x, 0, 2, 2) === null; })());
  ok("addElement does not make tables", S.ops.addElement(d, 0, "table") === null);
  // cells
  let e1 = S.ops.tableEdit(a.deck, 0, a.id, { op: "cell", r: 1, c: 2, text: "  hello\n  world  " });
  ok("setting a cell stores it with whitespace folded", e1 && e1.slides[0].elements[0].cells[1][2] === " hello world ");
  ok("a cell is cut at 60 characters, counting a two-part character once", S.ops.tableEdit(a.deck, 0, a.id, { op: "cell", r: 0, c: 0, text: "x".repeat(100) }).slides[0].elements[0].cells[0][0].length === 60 && Array.from(S.ops.tableEdit(a.deck, 0, a.id, { op: "cell", r: 0, c: 0, text: "\u{1F600}".repeat(100) }).slides[0].elements[0].cells[0][0]).length === 60);
  ok("cell edits out of range or with a non-string are refused", [{ r: 3, c: 0 }, { r: 0, c: 4 }, { r: -1, c: 0 }, { r: 0.5, c: 0 }].every((p) => S.ops.tableEdit(a.deck, 0, a.id, Object.assign({ op: "cell", text: "x" }, p)) === null) && S.ops.tableEdit(a.deck, 0, a.id, { op: "cell", r: 0, c: 0, text: 5 }) === null);
  // rows, columns, header
  ok("add row and add column grow the grid and keep the rectangle", (() => { const x = S.ops.tableEdit(S.ops.tableEdit(a.deck, 0, a.id, { op: "addRow" }), 0, a.id, { op: "addCol" }).slides[0].elements[0]; return x.cells.length === 4 && x.cells.every((r) => r.length === 5); })());
  ok("remove row and remove column shrink from the end and stop at 1", (() => { let x = S.ops.tableEdit(a.deck, 0, a.id, { op: "cell", r: 2, c: 3, text: "keep?" }); x = S.ops.tableEdit(x, 0, a.id, { op: "delRow" }); x = S.ops.tableEdit(x, 0, a.id, { op: "delCol" }); const y = x.slides[0].elements[0]; let z = S.ops.addTable(d, 0, 1, 1); return y.cells.length === 2 && y.cells[0].length === 3 && S.ops.tableEdit(z.deck, 0, z.id, { op: "delRow" }) === null && S.ops.tableEdit(z.deck, 0, z.id, { op: "delCol" }) === null; })());
  ok("rows and columns stop at 8", (() => { const q = S.ops.addTable(d, 0, 8, 8); return S.ops.tableEdit(q.deck, 0, q.id, { op: "addRow" }) === null && S.ops.tableEdit(q.deck, 0, q.id, { op: "addCol" }) === null; })());
  ok("header off removes the flag, on sets it, a non-boolean is refused", (() => { const off = S.ops.tableEdit(a.deck, 0, a.id, { op: "header", on: false }); return off.slides[0].elements[0].hdr === undefined && S.ops.tableEdit(off, 0, a.id, { op: "header", on: true }).slides[0].elements[0].hdr === true && S.ops.tableEdit(a.deck, 0, a.id, { op: "header", on: "yes" }) === null; })());
  ok("an unknown action, a missing action, and a non-table item are refused", S.ops.tableEdit(a.deck, 0, a.id, { op: "rotate" }) === null && S.ops.tableEdit(a.deck, 0, a.id, null) === null && (() => { const r = S.ops.addElement(d, 0, "rect"); return S.ops.tableEdit(r.deck, 0, r.id, { op: "addRow" }) === null; })());
  // validation of stored decks
  const good = deckWith([tbl()]);
  ok("a stored table deck validates and round trips unchanged", (() => { const v = S.validate(clone(good)); return v && v.v === 13 && JSON.stringify(S.validate(clone(v))) === JSON.stringify(v) && v.slides[0].elements[0].cells[1][1] === "2"; })());
  const bad = (mut) => { const x = clone(good); mut(x.slides[0].elements[0]); return S.validate(x); };
  ok("malformed tables are refused: no cells, ragged rows, a non-string cell, 9 rows, 9 columns, an empty first row, cells that are not a list", [(e) => delete e.cells, (e) => { e.cells = []; }, (e) => { e.cells = [["a", "b"], ["c"]]; }, (e) => { e.cells = [["a", 1]]; }, (e) => { e.cells = Array.from({ length: 9 }, () => ["a"]); }, (e) => { e.cells = [Array.from({ length: 9 }, () => "a")]; }, (e) => { e.cells = [[]]; }, (e) => { e.cells = "ab"; }, (e) => { e.cells = [null]; }].every((m) => bad(m) === null));
  ok("a table in the master is refused", (() => { const x = { v: 13, theme: "light", slides: [{ id: "s1", elements: [], notes: "" }], master: { elements: [tbl()] } }; return S.validate(x) === null; })());
  ok("text, bold, italic, underline and align on a table are dropped, and its text is empty", (() => { const x = clone(good); Object.assign(x.slides[0].elements[0], { text: "hi", b: true, i: true, u: true, al: "center" }); const e = S.validate(x).slides[0].elements[0]; return e.text === "" && !("b" in e) && !("i" in e) && !("u" in e) && !("al" in e); })());
  ok("updateElement keeps a table a table: a text patch changes nothing in the cells, a move works", (() => { const m = S.ops.updateElement(a.deck, 0, a.id, { text: "zzz", x: 10 }).slides[0].elements[0]; return m.text === "" && m.x === 10 && m.cells.length === 3; })());
  ok("a deck without a table stays at its old version (a styled deck stays 4, underline 12)", (() => { let x = S.newDeck(); const r = S.ops.addElement(x, 0, "text"); x = S.ops.updateElement(r.deck, 0, r.id, { u: true }); return x.v === 12 && S.validate(clone(x)).v === 12 && S.ops.deleteElement(a.deck, 0, a.id).v === 1; })());
  ok("version 13 with no table in it is still read (the stored number is not trusted)", S.validate({ v: 13, theme: "light", slides: [{ id: "s1", elements: [], notes: "" }] }).v === 1 && S.validate({ v: 16, theme: "light", slides: [{ id: "s1", elements: [], notes: "" }] }) === null && S.validate({ v: 14, theme: "light", slides: [{ id: "s1", elements: [], notes: "" }] }).v === 1);
  // copy, paste, duplicate, history
  ok("duplicate keeps the cells and the header, with a new id", (() => { const r = S.ops.duplicateElement(a.deck, 0, a.id); const els = r.deck.slides[0].elements; return els.length === 2 && els[1].id !== els[0].id && JSON.stringify(els[1].cells) === JSON.stringify(els[0].cells) && els[1].hdr === true; })());
  ok("paste of a table item into another deck works and makes it version 13", (() => { const item = clone(a.deck.slides[0].elements[0]); const r = S.ops.pasteElement(S.newDeck(), 0, item); return r && r.deck.v === 13 && r.deck.slides[0].elements.find((e) => e.type === "table").cells.length === 3; })());
  ok("Undo and Redo through History bring a table edit back and forth", (() => { const h = new S.History(a.deck, { save: () => true }); const ed = S.ops.tableEdit(h.deck, 0, a.id, { op: "cell", r: 0, c: 0, text: "X" }); h.change(ed, "cell"); const afterEdit = h.deck.slides[0].elements[0].cells[0][0]; h.undo(); const afterUndo = h.deck.slides[0].elements[0].cells[0][0]; h.redo(); return afterEdit === "X" && afterUndo === "" && h.deck.slides[0].elements[0].cells[0][0] === "X"; })());
  ok("a duplicated slide keeps its table", (() => { const r = S.ops.duplicateSlide(a.deck, 0); return r && r.slides.length === 2 && r.slides[1].elements[0].type === "table" && r.slides[1].elements[0].id !== r.slides[0].elements[0].id; })());
  ok("describeEls names a table with its size", S.describe(a.deck, 0)[0] === "1. Table, 3 by 4");
  // layout
  const lay = S.tableLayout(Object.assign(tbl({ w: 400, h: 100, size: 20, hdr: true, cells: [["Head", "x"], ["short", "a very very very long piece of text that cannot fit in one narrow cell row"]] })));
  ok("layout gives one rectangle per cell that tile the table exactly, and marks the header row", lay.cells.length === 4 && lay.cells[0].head && !lay.cells[2].head && Math.abs(lay.cells[3].x + lay.cells[3].w - 480) < 1e-6 && Math.abs(lay.cells[3].y + lay.cells[3].h - 220) < 1e-6);
  ok("a cell that does not fit shows only the lines that fit, ends with ..., and says it was cut; the stored text is whole", lay.cells[3].cut && lay.cells[3].lines.length === 1 && lay.cells[3].lines[0].endsWith("...") && !lay.cells[0].cut);
  ok("every shown line fits the cell width", (() => { const e = tbl({ w: 300, h: 400, size: 16, cells: [["a long sentence that wraps over several lines in its cell", "x y z"]] }); const l = S.tableLayout(e); return l.cells.every((c) => c.lines.every((s) => s.length * e.size * 0.55 <= c.w - 8 + e.size)) && l.cells[0].lines.length > 1; })());
  { const big = tbl({ size: 120, h: 80, w: 800, cells: [["aa", "bb"], ["cc", "dd"], ["ee", "ff"], ["gg", "hh"]] }); const l = S.tableLayout(big);
    ok("a huge font on short rows is drawn smaller so every line stays inside its own row", l.fs < 120 && l.shrunk && l.cells.every((c) => c.lines.length * l.lh + 3 <= c.h + 1e-6 || c.lines.length === 1 && 3 + l.fs <= c.h + 1e-6));
    ok("the stored size is not changed by the smaller drawing", S.validate(clone(deckWith([big]))).slides[0].elements[0].size === 120);
    const tight = tbl({ size: 30, h: 60, cells: [["one two three four five six seven eight nine ten one two three four five six seven eight nine ten one two three four five six seven eight nine ten", "b"], ["c", "d"], ["e", "f"]] }); const t = S.tableLayout(tight);
    ok("cutN counts the cells shown shortened", t.cutN === 1 && t.cutN === t.cells.filter((c) => c.cut).length);
    ok("a table that fits reports nothing cut and nothing shrunk", S.tableLayout(tbl()).cutN === 0 && !S.tableLayout(tbl()).shrunk);
  }
  { const raw = (cells) => ({ v: 13, theme: "light", slides: [{ id: "s1", notes: "", elements: [Object.assign(tbl(), { cells })] }] });
    const L61 = "x".repeat(61), L60 = "x".repeat(60);
    ok("import warning: a stored cell over 60 characters counts once, and validate cuts it to 60", S.countCut(raw([[L61, "b"], ["c", "d"]])) === 1 && S.validate(raw([[L61, "b"], ["c", "d"]])).slides[0].elements[0].cells[0][0].length === 60);
    ok("import warning: a cell of exactly 60 or whitespace that folds to under 60 counts as nothing", S.countCut(raw([[L60, "b"], ["c", "d"]])) === 0 && S.countCut(raw([["a" + " ".repeat(30) + "b".repeat(30), "b"], ["c", "d"]])) === 0);
    ok("import warning: several cells and a code-point count (emoji counted once)", S.countCut(raw([[L61, L61], ["\u{1F600}".repeat(60), "\u{1F600}".repeat(61)]])) === 3);
    ok("import warning: a malformed table does not crash the counter", S.countCut({ slides: [{ elements: [{ type: "table", cells: [5, [1, null]] }, { type: "table", cells: "x" }] }] }) === 0);
  }
  { const two = S.validate({ v: 13, theme: "light", slides: [{ id: "s1", notes: "", elements: [tbl({ id: "ta", cells: [["Apple", "b"], ["c", "apple"]] })] }, { id: "s2", notes: "", elements: [tbl({ id: "tb", cells: [["apple", "x"], ["y", "APPLE"]] })] }] });
    const e0 = S.replaceText(two, "apple", "", false);
    ok("an empty replacement empties the matching cells, the deck stays valid and keeps its version", e0.deck && e0.count === 4 && JSON.stringify(e0.deck.slides[0].elements[0].cells) === JSON.stringify([["", "b"], ["c", ""]]) && JSON.stringify(e0.deck.slides[1].elements[0].cells) === JSON.stringify([["", "x"], ["y", ""]]) && e0.deck.v === 13 && !e0.invalid);
    const here = S.replaceText(two, "apple", "pear", false, 1);
    ok("current-slide-only replace changes slide 2 cells and leaves slide 1 cells exactly as they were", here.deck && here.count === 2 && JSON.stringify(here.deck.slides[1].elements[0].cells) === JSON.stringify([["pear", "x"], ["y", "pear"]]) && JSON.stringify(here.deck.slides[0].elements[0].cells) === JSON.stringify([["Apple", "b"], ["c", "apple"]]));
    ok("current-slide-only find counts only that slide's cells", S.findText(two, "apple", false, 0).total === 2 && S.findText(two, "apple", false, 1).total === 2 && S.findText(two, "apple", false).total === 4);
    ok("an over-limit result on the other slide does not block a current-slide replace", (() => { const w = S.validate({ v: 13, theme: "light", slides: [{ id: "s1", notes: "", elements: [tbl({ id: "ta", cells: [["x".repeat(59), "b"]] })] }, { id: "s2", notes: "", elements: [tbl({ id: "tb", cells: [["x", "y"]] })] }] }); const r = S.replaceText(w, "x", "zz", true, 1); return r.deck && r.tooLong.length === 0 && r.deck.slides[1].elements[0].cells[0][0] === "zz" && r.deck.slides[0].elements[0].cells[0][0] === "x".repeat(59); })());
  }
  // PDF
  const noTbl = await P.build(L, S, deckWith([], 1));
  const pdfBytes = await P.build(L, S, S.validate(clone(good)));
  const doc = await L.PDFDocument.load(pdfBytes);
  ok("the PDF builds with a table: one page, larger than the empty deck's PDF", doc.getPageCount() === 1 && pdfBytes.length > noTbl.length);
  ok("the PDF refuses a table cell the font cannot draw, naming the item", (await (async () => { try { await P.build(L, S, S.validate(clone(deckWith([tbl({ cells: [["\u65e5\u672c", "b"], ["c", "d"]] })])))); return "built"; } catch (e) { return e.code + ":" + (e.items && e.items[0] && e.items[0].item); } })()) === "chars:1");
  // find and replace over cells
  { const fd = S.validate(clone(deckWith([tbl({ cells: [["Apple", "apple pie"], ["x", "APPLE"]] }), { id: "t2", type: "text", x: 0, y: 0, w: 300, h: 80, fill: "theme", text: "apple", size: 24 }])));
    ok("find counts matches inside table cells and in text items", S.findText(fd, "apple", false).total === 4 && S.findText(fd, "Apple", true).total === 1);
    const r = S.replaceText(fd, "apple", "pear", false);
    ok("replace changes every table cell match and the text item", r.count === 4 && r.deck && JSON.stringify(r.deck.slides[0].elements[0].cells) === JSON.stringify([["pear", "pear pie"], ["x", "pear"]]) && r.deck.slides[0].elements[1].text === "pear" && r.deck.v === 13);
    ok("replace leaves the original deck untouched", fd.slides[0].elements[0].cells[0][0] === "Apple");
    const long = S.replaceText(fd, "x", "y".repeat(61), true);
    ok("a replacement that would pass the cell limit changes nothing and names the slide", long.deck === null && long.tooLong.length === 1 && long.tooLong[0] === 1 && long.count > 0);
    const ws = S.replaceText(fd, "x", "a   b", true);
    ok("whitespace in a replacement is folded in a cell, as typing would", ws.deck && ws.deck.slides[0].elements[0].cells[1][0] === "a b");
    ok("a table cell is not matched when only the (empty) text field would be", S.findText(S.validate(clone(deckWith([tbl({ cells: [["q", "q"]] })]))), "zz", false).total === 0);
  }
  console.log(`${n - fails}/${n} slides table rows passed`);
  process.exit(fails ? 1 : 0);
})().catch((e) => { console.log("CRASH", e); process.exit(1); });
