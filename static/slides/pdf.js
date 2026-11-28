/* Salow Slides PDF: builds a PDF from the deck, in the browser. Nothing leaves the device.
 * One 960 x 540 point page (13.33 x 7.5 in, 16:9) per slide. Rectangles, ellipses and text are drawn as vector shapes and
 * text in Helvetica (a standard PDF font, so the file embeds no font). Line breaks use the same estimate as the screen
 * (SalowSlides.wrapLines), so they match the editor, not a measurement of Helvetica. Speaker notes are not written. Master items are drawn under each slide that shows the master.
 * Characters Helvetica's encoding cannot draw are refused before any file is made: nothing is dropped silently. */
(function (root) {
  "use strict";
  function rgbOf(L, hex) { return L.rgb(parseInt(hex.substr(1, 2), 16) / 255, parseInt(hex.substr(3, 2), 16) / 255, parseInt(hex.substr(5, 2), 16) / 255); }
  // Every item with text the font cannot encode: [{ slide, item, chars }] (1-based), chars as a de-duplicated list.
  function unsupported(font, deck) {
    // encodeText quietly turns an unknown character into "?", so membership in the font's own character set is the test.
    var bad = [], set = Object.create(null);
    font.getCharacterSet().forEach(function (cp) { set[cp] = true; });
    function can(ch) { return set[ch.codePointAt(0)] === true; }
    function scan(els, label) {
      els.forEach(function (e, j) {
        var txt = e.type === "table" ? e.cells.map(function (r) { return r.join(" "); }).join(" ") : e.type === "chart" ? [e.title].concat(e.cats).join(" ") : e.text;
        if (!txt || e.type === "image") return;
        var seen = [];
        Array.from(txt).forEach(function (ch) { if (!/\s/.test(ch) && !can(ch) && seen.indexOf(ch) < 0) seen.push(ch); });
        if (seen.length) bad.push({ slide: label, item: j + 1, chars: seen });
      });
    }
    if (deck.master) scan(deck.master.elements, 0);
    deck.slides.forEach(function (s, i) { scan(s.elements, i + 1); });
    return bad;
  }
  function refusal(bad) {
    var parts = bad.slice(0, 5).map(function (b) { return (b.slide === 0 ? "the master" : "slide " + b.slide) + " item " + b.item + " (" + b.chars.slice(0, 6).join(" ") + (b.chars.length > 6 ? " ..." : "") + ")"; });
    return "The PDF fonts cannot draw some characters, so no PDF was made: " + parts.join(", ") + (bad.length > 5 ? ", and " + (bad.length - 5) + " more items" : "") + ". Change or remove them and try again.";
  }
  // L is the pdf-lib global, S the SalowSlides model. Returns Promise<Uint8Array>, or rejects with an Error whose code is "chars".
  function build(L, S, deck, pics, info) {
    // Decoding a picture to embed it costs memory in proportion to its pixels (measured: about 25 MB held per 12 million pixel PNG), so the pictures are embedded one at a time and a deck over info.maxPixels is refused with a message, never partly exported.
    pics = pics || {}; info = info || {}; info.missing = []; info.failed = [];
    var embedded = Object.create(null);
    return L.PDFDocument.create().then(function (doc) {
      var SF = L.StandardFonts;
      // Regular plus the three styled standard fonts (no font file is embedded); all four share one character set.
      return Promise.all([doc.embedFont(SF.Helvetica), doc.embedFont(SF.HelveticaBold), doc.embedFont(SF.HelveticaOblique), doc.embedFont(SF.HelveticaBoldOblique)]).then(function (fs) {
        var font = fs[0], fontFor = function (e) { return e.b && e.i ? fs[3] : e.b ? fs[1] : e.i ? fs[2] : fs[0]; };
        var hashes = []; deck.slides.forEach(function (s) { s.elements.forEach(function (e) { if (e.type === "image" && hashes.indexOf(e.img) < 0) hashes.push(e.img); }); });
        var px = 0; hashes.forEach(function (h) { var r = pics[h]; if (r && r.bytes && r.w && r.h) px += r.w * r.h; });
        if (info.maxPixels && px > info.maxPixels) { var perr = new Error("The pictures in this deck add up to " + Math.round(px / 1e6) + " million pixels, over the " + Math.round(info.maxPixels / 1e6) + " million the PDF maker can handle at once, so no PDF was made. Remove or replace a large picture and try again."); perr.code = "pixels"; throw perr; }
        return hashes.reduce(function (chain, h) {
          return chain.then(function () {
            var rec = pics[h]; if (!rec || !rec.bytes) return;
            var f = rec.type === "image/png" ? doc.embedPng(rec.bytes) : rec.type === "image/jpeg" ? doc.embedJpg(rec.bytes) : Promise.reject(new Error("type"));
            return f.then(function (img) { rec.pending = img; }, function () { rec.pending = null; });
          });
        }, Promise.resolve()).then(function () {
        var bad = unsupported(font, deck);
        if (bad.length) { var err = new Error(refusal(bad)); err.code = "chars"; err.items = bad; throw err; }
        var th = S.THEMES[deck.theme], W = S.W, H = S.H;
        doc.setTitle("Salow Slides deck"); doc.setProducer("Salow Slides"); doc.setCreator("Salow Slides");
        // A picture is fitted inside its box without stretching (the editor does the same). When the bytes are absent or the PDF library
        // cannot read them, a grey box that says so is drawn, and the item is listed in info.missing or info.failed: never a silent gap.
        function placeholder(pg, e, why) {
          pg.drawRectangle({ x: e.x, y: H - e.y - e.h, width: e.w, height: e.h, color: L.rgb(0.91, 0.91, 0.91), borderColor: L.rgb(0.5, 0.5, 0.5), borderWidth: 1 });
          var msg = why, sz = Math.max(8, Math.min(18, e.h / 3)), tw = font.widthOfTextAtSize(msg, sz);
          while (tw > e.w - 4 && sz > 6) { sz -= 1; tw = font.widthOfTextAtSize(msg, sz); }
          pg.drawText(msg, { x: e.x + (e.w - tw) / 2, y: H - e.y - e.h / 2 - sz / 3, size: sz, font: font, color: L.rgb(0.2, 0.2, 0.2) });
        }
        function drawPicture(pg, e) {
          var rec = pics[e.img];
          if (!rec || !rec.bytes) { if (info.missing.indexOf(e.img) < 0) info.missing.push(e.img); placeholder(pg, e, "Picture missing"); return; }
          var p = embedded[e.img];
          if (p === undefined) { p = embedded[e.img] = rec.pending; }
          if (!p) { if (info.failed.indexOf(e.img) < 0) info.failed.push(e.img); placeholder(pg, e, "Picture unreadable"); return; }
          var sc = Math.min(e.w / p.width, e.h / p.height), dw = p.width * sc, dh = p.height * sc;
          pg.drawImage(p, { x: e.x + (e.w - dw) / 2, y: H - e.y - (e.h - dh) / 2 - dh, width: dw, height: dh });
        }
        // A table: a header row in the item's colour (when on), every cell outlined in the theme text colour, text as laid out by the model.
        function drawTable(pg, e, si) {
          var lay = S.tableLayout(e), hc = S.color(deck, e), hcol = rgbOf(L, hc), tcol = rgbOf(L, S.onFill(S.bgOf(deck, si))), ef = font, hfont = fontFor({ b: true });
          lay.cells.forEach(function (c) {
            pg.drawRectangle({ x: c.x, y: H - c.y - c.h, width: c.w, height: c.h, color: c.head ? hcol : undefined, borderColor: tcol, borderWidth: 1 });
            var col = c.head ? rgbOf(L, S.onFill(hc)) : tcol, f = c.head ? hfont : ef;
            c.lines.forEach(function (ln, k) { pg.drawText(ln, { x: c.x + 4, y: H - (c.y + 3 + lay.fs + k * lay.lh), size: lay.fs, font: f, color: col }); });
          });
        }
        // A chart: axis and zero line, bars (filled in the item's colour, outlined) or a polyline with square marks, tick numbers, one label per point and the title, as laid out by the model.
        function drawChart(pg, e, si) {
          var lay = S.chartLayout(e), tcol = rgbOf(L, S.onFill(S.bgOf(deck, si))), fcol = rgbOf(L, S.color(deck, e)), fs = lay.fs, P = lay.plot;
          function tx(t, x, y, size, anchor) { var w = font.widthOfTextAtSize(t, size); pg.drawText(t, { x: anchor === "mid" ? x - w / 2 : anchor === "end" ? x - w : x, y: H - y, size: size, font: font, color: tcol }); }
          if (e.kind !== "pie") {
            pg.drawLine({ start: { x: P.x, y: H - P.y }, end: { x: P.x, y: H - (P.y + P.h) }, thickness: 1, color: tcol });
            pg.drawLine({ start: { x: P.x, y: H - lay.y0 }, end: { x: P.x + P.w, y: H - lay.y0 }, thickness: 1, color: tcol });
          }
          lay.ticks.forEach(function (t) { tx(t.text, P.x - 4, t.y + fs * 0.3, fs, "end"); });
          if (lay.title) tx(lay.title.text, lay.title.x, lay.title.y, fs * 1.2, "mid");
          lay.labels.forEach(function (l) { tx(l.text, l.x, l.y, fs, "mid"); });
          if (e.kind === "pie") {
            lay.slices.forEach(function (q) {
              var pc = rgbOf(L, q.color);
              if (q.full) pg.drawCircle({ x: lay.cx, y: H - lay.cy, size: lay.r, color: pc, borderColor: tcol, borderWidth: 1 }); else pg.drawSvgPath(q.d, { x: 0, y: H, color: pc, borderColor: tcol, borderWidth: 1 });
              tx(q.label.text, q.label.x, q.label.y, fs, q.label.anchor === "start" ? "start" : "end");
            });
            if (lay.none) tx("No value above zero to draw", lay.cx, lay.cy, fs, "mid");
            if (lay.note) tx(lay.note.text, lay.note.x, lay.note.y, fs, "mid"); if (lay.note) tx(lay.note.pre, lay.note.x, lay.note.preY, fs, "mid");
            return;
          }
          if (e.kind === "area" && lay.area) pg.drawSvgPath("M" + lay.area.map(function (q) { return q[0] + " " + q[1]; }).join(" L") + " Z", { x: 0, y: H, color: fcol, opacity: 0.5, borderWidth: 0 });
          if (e.kind === "bar") lay.bars.forEach(function (b) { if (b.h > 0) pg.drawRectangle({ x: b.x, y: H - b.y - b.h, width: b.w, height: b.h, color: fcol, borderColor: tcol, borderWidth: 1 }); });
          else {
            // The line is drawn twice, a wider one in the text colour under the item colour, so it stays visible on any slide background.
            [[4, tcol], [2, fcol]].forEach(function (w) { for (var k = 1; k < lay.pts.length; k++) pg.drawLine({ start: { x: lay.pts[k - 1].x, y: H - lay.pts[k - 1].y }, end: { x: lay.pts[k].x, y: H - lay.pts[k].y }, thickness: w[0], color: w[1] }); });
            lay.pts.forEach(function (q) { pg.drawRectangle({ x: q.x - 3, y: H - q.y - 3, width: 6, height: 6, color: fcol, borderColor: tcol, borderWidth: 1 }); });
          }
        }
        deck.slides.forEach(function (s) {
          var pg = doc.addPage([W, H]);
          pg.drawRectangle({ x: 0, y: 0, width: W, height: H, color: rgbOf(L, S.bgOf(deck, deck.slides.indexOf(s))) });
          S.masterOf(deck, deck.slides.indexOf(s)).concat(s.elements).forEach(function (e) {
            if (e.type === "image") return drawPicture(pg, e);
            if (e.type === "table") return drawTable(pg, e, deck.slides.indexOf(s));
            if (e.type === "chart") return drawChart(pg, e, deck.slides.indexOf(s));
            var c = S.color(deck, e);
            if (e.type === "rect") pg.drawRectangle({ x: e.x, y: H - e.y - e.h, width: e.w, height: e.h, color: rgbOf(L, c) });
            else if (e.type === "ellipse") pg.drawEllipse({ x: e.x + e.w / 2, y: H - e.y - e.h / 2, xScale: e.w / 2, yScale: e.h / 2, color: rgbOf(L, c) });
            if (!e.text) return;
            var shape = e.type !== "text", lines = S.wrapLines(e.text, e.size, shape ? e.w - 8 : e.w, e.b === true), lh = e.size * 1.2, ef = fontFor(e), al = e.al || (shape ? "center" : "left");
            var top = shape ? e.y + e.h / 2 - (lines.length * lh) / 2 : e.y, col = rgbOf(L, S.textColor(deck, e));
            lines.forEach(function (ln, k) {
              var lw = ef.widthOfTextAtSize(ln, e.size), inset = shape ? 4 : 0;
              var x = al === "center" ? e.x + e.w / 2 - lw / 2 : al === "right" ? e.x + e.w - inset - lw : e.x + inset;
              pg.drawText(ln, { x: x, y: H - (top + e.size + k * lh), size: e.size, font: ef, color: col });
              if (e.u && ln !== "") { var uy = H - (top + e.size + k * lh) - e.size * 0.12; pg.drawLine({ start: { x: x, y: uy }, end: { x: x + lw, y: uy }, thickness: Math.max(0.5, e.size / 16), color: col }); }
            });
          });
        });
        return doc.save();
        });
      });
    });
  }
  var api = { build: build, unsupported: unsupported, refusal: refusal };
  if (typeof module !== "undefined" && module.exports) module.exports = api; else root.SalowSlidesPdf = api;
})(typeof self !== "undefined" ? self : this);
