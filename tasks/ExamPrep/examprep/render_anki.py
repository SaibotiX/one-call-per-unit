"""Anki (.apkg): one interactive note per question.

Front: tap options (single: one, multi: several), tap ordering items in sequence, fill cloze gaps, or type an answer;
       a question with figure=true shows the page image above the task. Options and order items come in a new order
       every time the card is shown (the build's seeded order without JavaScript; order items never right at the start).
Back:  the solution in the front's order and letters, compared with what was chosen (score as in the exam: MC −1 per
       wrong tick, min 0), cloze gaps auto-checked (synonyms: judge yourself), typed answers next to the model answer
       with tick boxes for self-grading (grading points or expected labels), explanation, past exam quote, page image.
The choice travels front -> back via a window global (desktop keeps the page), sessionStorage and localStorage
(mobile clients reload it); the front clears it first. Without JavaScript the card still works as a plain card.
The note type's id, name and fields are constants: keep them, so imported notes update in place on a re-import
(guid = job's anki_id + question id); changing them makes Anki create a second note type.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

import genanki

from .common import LETTERS
from .formats import CLOZE_MARK, Format


def _id(s: str) -> int:
    return int(hashlib.sha1(s.encode()).hexdigest()[:8], 16) | (1 << 30)   # stable deck/model ids


def e(s: Any) -> str:
    return escape(str(s or ""), {'"': "&quot;"})


CSS = """
.card { font-family: system-ui, sans-serif; font-size: 18px; line-height: 1.45;
        color: #1d2329; background: #fff; text-align: left; max-width: 760px; margin: 0 auto; padding: 8px; }
.nightMode.card, .night_mode .card { color: #e6e8ea; background: #1e2227; }
.hint { font-size: 13px; color: #6b7680; margin-bottom: 8px; }
.alt { display: inline-block; font-size: 12px; font-weight: 700; color: #8a5a00; background: rgba(230,160,0,.16);
       border-radius: 4px; padding: 1px 6px; margin-left: 6px; }
.q { font-weight: 600; margin-bottom: 12px; }
.opt { display: flex; gap: 10px; align-items: flex-start; padding: 8px 10px; margin: 6px 0;
       border: 1px solid #ccd3d9; border-radius: 8px; }
.pick { cursor: pointer; user-select: none; -webkit-user-select: none; -webkit-tap-highlight-color: transparent; }
.pick.sel { border-color: #2563eb; background: rgba(37,99,235,.13); box-shadow: inset 0 0 0 1px #2563eb; }
.box { display: inline-flex; align-items: center; justify-content: center; min-width: 1.3em; height: 1.3em;
       border: 2px solid #8a949c; border-radius: 4px; font-size: 14px; font-weight: 700; flex: none; }
.sc .box { border-radius: 50%; }
.sel .box { border-color: #2563eb; background: #2563eb; color: #fff; }
.L { font-weight: 700; min-width: 1.4em; flex: none; }
.t { flex: 1; }
.ok  { border-color: #2e8b57; background: rgba(46,139,87,.12); }
.bad { border-color: #c0392b; background: rgba(192,57,43,.06); }
.mark { font-weight: 700; min-width: 1.2em; flex: none; }
.ok .mark { color: #2e8b57; } .bad .mark { color: #c0392b; }
.why { font-size: 14px; color: #5b6670; margin-top: 2px; }
.nightMode .why, .night_mode .why { color: #a9b3bc; }
.you { display: inline-block; font-size: 12px; font-weight: 700; border-radius: 4px; padding: 1px 6px; margin-top: 4px; }
.you.hit   { background: #2e8b57; color: #fff; }
.you.miss  { background: #e6a000; color: #1d2329; }
.you.wrong { background: #c0392b; color: #fff; }
.you.fine  { background: rgba(127,127,127,.18); }
.result { margin: 8px 0 10px; padding: 10px 12px; border-radius: 8px; font-weight: 700;
          background: rgba(37,99,235,.10); border: 1px solid #2563eb; }
.result.full { background: rgba(46,139,87,.14); border-color: #2e8b57; }
.result.zero { background: rgba(192,57,43,.10); border-color: #c0392b; }
.result small { display: block; font-weight: 400; font-size: 14px; margin-top: 2px; }
.key { margin: 12px 0 6px; font-weight: 700; }
.ans { padding: 10px 12px; border: 1px solid #2e8b57; border-radius: 8px; background: rgba(46,139,87,.08); }
.mine { padding: 10px 12px; border: 1px solid #2563eb; border-radius: 8px; background: rgba(37,99,235,.08);
        white-space: pre-wrap; margin-bottom: 8px; }
.grade { display: flex; gap: 8px; align-items: flex-start; margin: 4px 0; cursor: pointer; font-size: 16px; }
.grade input { margin-top: 4px; transform: scale(1.2); }
textarea.pq-text { width: 100%; box-sizing: border-box; min-height: 7em; font: inherit; font-size: 16px; padding: 8px;
                   border: 1px solid #8a949c; border-radius: 8px; background: transparent; color: inherit; }
.seq { margin: 6px 0; }
.seq span { display: inline-block; margin: 2px 4px 2px 0; padding: 2px 8px; border-radius: 6px; font-size: 15px; }
.seq .y { background: rgba(46,139,87,.16); } .seq .n { background: rgba(192,57,43,.14); }
.expl { margin-top: 12px; padding: 10px 12px; border-left: 4px solid #1f6f43; background: rgba(31,111,67,.08); }
.slide img { max-width: 100%; margin-top: 14px; border: 1px solid #ccd3d9; border-radius: 6px; }
.src { font-size: 12px; color: #8a949c; margin-top: 6px; }
.gap { font-weight: 700; color: #2563eb; white-space: nowrap; }
.gaprow { display: flex; gap: 10px; align-items: center; margin: 6px 0; }
input.gapin { flex: 1; font: inherit; font-size: 16px; padding: 6px 8px; border: 1px solid #8a949c; border-radius: 8px;
              background: transparent; color: inherit; }
.fig img { max-width: 100%; margin: 4px 0 10px; border: 1px solid #ccd3d9; border-radius: 6px; }
"""

# Shared storage helpers (front and back are separate documents on mobile, the same page on desktop).
JS_STORE = r"""
function pqSave(k, v) { var s = JSON.stringify(v); window.__examprep = window.__examprep || {}; window.__examprep[k] = s;
  try { sessionStorage.setItem(k, s); } catch (e) {} try { localStorage.setItem(k, s); } catch (e) {} }
function pqLoad(k) { var s = (window.__examprep || {})[k];
  if (!s) { try { s = sessionStorage.getItem(k); } catch (e) {} }
  if (!s) { try { s = localStorage.getItem(k); } catch (e) {} }
  try { return s ? JSON.parse(s) : null; } catch (e) { return null; } }
// Puts the rows a (one contiguous group, end = the node after it) in this order and letters them A, B, ...
function pqPlace(a, end) { for (var i = 0; i < a.length; i++) { a[i].parentNode.insertBefore(a[i], end);
  var L = a[i].querySelector('.L'); if (L) L.textContent = 'ABCDEFGH'.charAt(i); } }
"""

JS_FRONT = JS_STORE + r"""
(function () {
  var root = document.getElementById('pq'); if (!root) return;
  var K = 'examprep:' + root.getAttribute('data-qid'), fmt = root.getAttribute('data-fmt');
  var st = {fmt: fmt, sel: [], order: [], text: '', gaps: []};
  var items = root.querySelectorAll('.pick');
  // New order on every showing (the build's seeded order is the fallback without JavaScript); the back reads st.perm
  // (data-i in display order). An order question never starts in the right order (data-r = right position).
  if (items.length > 1) {
    var a = Array.prototype.slice.call(items), end = items[items.length - 1].nextSibling;
    var ranked = a.every(function (el) { return el.hasAttribute('data-r'); });
    for (var t = 0; t < 50; t++) {
      for (var i = a.length - 1; i > 0; i--) { var j = Math.floor(Math.random() * (i + 1)), x = a[i]; a[i] = a[j]; a[j] = x; }
      if (fmt !== 'order' || !ranked || !a.every(function (el, k) { return +el.getAttribute('data-r') === k; })) break;
    }
    pqPlace(a, end);
    st.perm = a.map(function (el) { return +el.getAttribute('data-i'); });
  }
  pqSave(K, st);
  function paint() {
    for (var i = 0; i < items.length; i++) {
      var el = items[i], idx = +el.getAttribute('data-i'), b = el.querySelector('.box');
      var on = fmt === 'order' ? st.order.indexOf(idx) >= 0 : st.sel.indexOf(idx) >= 0;
      el.className = 'opt pick' + (on ? ' sel' : '');
      if (b) b.textContent = fmt === 'order' ? (on ? st.order.indexOf(idx) + 1 : '') : (on ? '✓' : '');
    }
  }
  for (var i = 0; i < items.length; i++) items[i].addEventListener('click', function (ev) {
    var idx = +this.getAttribute('data-i'), list = fmt === 'order' ? st.order : st.sel, p = list.indexOf(idx);
    if (p >= 0) list.splice(p, 1);
    else { if (fmt === 'sc') list.length = 0; list.push(idx); }
    pqSave(K, st); paint(); ev.stopPropagation();
  });
  var ta = root.querySelector('textarea');
  if (ta) {
    ta.addEventListener('input', function () { st.text = ta.value; pqSave(K, st); });
    ta.addEventListener('keydown', function (ev) { ev.stopPropagation(); });
    ta.addEventListener('keyup', function (ev) { ev.stopPropagation(); });
  }
  var gi = root.querySelectorAll('input.gapin');
  for (var g = 0; g < gi.length; g++) {
    gi[g].addEventListener('input', function () { st.gaps[+this.getAttribute('data-i')] = this.value; pqSave(K, st); });
    gi[g].addEventListener('keydown', function (ev) { ev.stopPropagation(); });
    gi[g].addEventListener('keyup', function (ev) { ev.stopPropagation(); });
  }
  paint();
})();
"""

JS_BACK = JS_STORE + r"""
(function () {
  var root = document.getElementById('pqb'); if (!root) return;
  var K = 'examprep:' + root.getAttribute('data-qid'), fmt = root.getAttribute('data-fmt');
  var st = pqLoad(K), out = document.getElementById('pq-result');
  function banner(pts, max, detail) {
    var c = pts >= max ? ' full' : (pts <= 0 ? ' zero' : '');
    out.innerHTML = '<div class="result' + c + '">Your score: ' + pts + ' of ' + max + ' point' + (max === 1 ? '' : 's')
      + '<small>' + detail + '</small></div>';
  }
  function tag(el, cls, txt) { var s = document.createElement('div'); s.className = 'you ' + cls; s.textContent = txt;
    (el.querySelector('.t') || el).appendChild(s); }
  if (fmt === 'sc' || fmt === 'mc') {
    var sols = root.querySelectorAll('.sol'), sel = st ? st.sel : [], hit = 0, miss = 0, wrong = 0, n = 0;
    var perm = st && st.perm, byI = {};          // the front's display order: same rows, same letters
    for (var i = 0; i < sols.length; i++) byI[sols[i].getAttribute('data-i')] = sols[i];
    if (perm && perm.length === sols.length && perm.every(function (p, k) { return byI[p] && perm.indexOf(p) === k; })) {
      var rows = perm.map(function (p) { return byI[p]; }), right = [], head = root.firstElementChild;
      pqPlace(rows, sols[sols.length - 1].nextSibling);
      rows.forEach(function (el, k) { if (el.getAttribute('data-c') === '1') right.push('ABCDEFGH'.charAt(k)); });
      var rb = head && !head.classList.contains('sol') ? head.querySelector('b') : null;   // "Correct: <b>A, C</b>"
      if (rb) rb.textContent = right.join(', ');
    }
    if (!st || !sel.length) { out.innerHTML = '<div class="result zero">Nothing tapped.<small>On the front, tap the answers you think are correct.</small></div>'; }
    for (var i = 0; i < sols.length; i++) {
      var el = sols[i], idx = +el.getAttribute('data-i'), ok = el.getAttribute('data-c') === '1', on = sel.indexOf(idx) >= 0;
      if (ok) n++;
      if (!sel.length) continue;
      if (on && ok) { hit++; tag(el, 'hit', 'Your choice ✓ correct'); }
      else if (on && !ok) { wrong++; tag(el, 'wrong', 'Your choice ✗ wrong'); }
      else if (!on && ok) { miss++; tag(el, 'miss', 'Not ticked – would be correct'); }
      else tag(el, 'fine', 'Rightly left out');
    }
    if (sel.length) {
      if (fmt === 'sc') banner(hit, 1, hit ? 'Correct choice.' : 'Wrong answer chosen.');
      else banner(Math.max(0, hit - wrong), n, hit + ' of ' + n + ' correct ones ticked' + (miss ? ', ' + miss + ' missed' : '')
        + (wrong ? ', ' + wrong + ' wrongly ticked (−1 each)' : ''));
    }
  } else if (fmt === 'order') {
    var corr = root.getAttribute('data-correct').split(',').map(Number), mine = st ? st.order : [];
    var names = JSON.parse(root.getAttribute('data-names')), right = 0, html = '';
    if (!mine.length) { out.innerHTML = '<div class="result zero">No order tapped.</div>'; }
    else {
      for (var j = 0; j < corr.length; j++) {
        var y = mine[j] === corr[j]; if (y) right++;
        html += '<span class="' + (y ? 'y' : 'n') + '">' + (j + 1) + '. ' + (mine[j] === undefined ? '–' : names[mine[j]]) + (y ? ' ✓' : ' ✗') + '</span>';
      }
      var max = +root.getAttribute('data-points');
      banner(right === corr.length ? max : 0, max, right + ' of ' + corr.length + ' positions correct');
      out.firstChild.insertAdjacentHTML('beforeend', '<div class="seq">Your order: ' + html + '</div>');
    }
  } else if (fmt === 'cloze') {
    var gaps = root.querySelectorAll('.blank'), mine = st && st.gaps ? st.gaps : [], ok = 0, pm = +root.getAttribute('data-points');
    function nz(s) { return String(s || '').toLowerCase().replace(/[\s.,;:!?()"'\u2018-\u201f\u00ab\u00bb\u2013\u2014-]+/g, ' ').trim(); }
    for (var b = 0; b < gaps.length; b++) {
      var el = gaps[b], acc = JSON.parse(el.getAttribute('data-a')), v = mine[+el.getAttribute('data-i')] || '';
      var y = false; for (var a = 0; a < acc.length; a++) if (nz(acc[a]) === nz(v) && nz(v)) y = true;
      if (y) ok++;
      el.className = 'opt blank ' + (y ? 'ok' : 'bad');
      tag(el, y ? 'hit' : (v.trim() ? 'wrong' : 'miss'), v.trim() ? 'Your entry: ' + v.trim() + (y ? ' ✓' : ' ✗ (check yourself: a synonym?)') : 'Nothing entered');
    }
    banner(gaps.length ? Math.round(ok * pm / gaps.length * 2) / 2 : 0, pm, ok + ' of ' + gaps.length + ' gaps correct');
  } else {
    var txt = st && st.text ? st.text.trim() : '', box = document.createElement('div');
    box.className = 'mine'; box.textContent = txt || '(no answer typed)';
    out.innerHTML = '<div class="key">Your answer</div>'; out.appendChild(box);
    var gs = root.querySelectorAll('.grade input'), pmax = +root.getAttribute('data-points'), sum = document.getElementById('pq-self');
    function upd() { var c = 0; for (var i = 0; i < gs.length; i++) if (gs[i].checked) c++;
      var p = gs.length ? Math.round(c * pmax / gs.length * 2) / 2 : 0;
      sum.textContent = 'Self-assessment: ' + c + ' of ' + gs.length + ' points covered ≈ ' + p + ' / ' + pmax + ' pts'; }
    for (var g = 0; g < gs.length; g++) gs[g].addEventListener('change', upd);
    upd();
  }
})();
"""

FRONT = """<div class="hint">{{Format}}{{#PastExam}}<span class="alt">past exam</span>{{/PastExam}}</div>
<div class="q">{{Question}}</div>
<div id="pq" class="{{Type}}" data-qid="{{QID}}" data-fmt="{{Type}}">{{Task}}</div>
<script>""" + JS_FRONT + """</script>"""

BACK = """<div class="hint">{{Format}}{{#PastExam}}<span class="alt">past exam</span>{{/PastExam}}</div>
<div class="q">{{Question}}</div>
<div id="pq-result"></div>
<div class="key">Solution</div>
{{Solution}}
<div class="expl">{{Explanation}}</div>
{{#PastExam}}<div class="src">Past exam: “{{PastExam}}”</div>{{/PastExam}}
<div class="slide">{{Page}}</div>
<div class="src">{{Source}}</div>
<script>""" + JS_BACK + """</script>"""

FIELDS = ["QID", "Type", "Format", "Question", "Task", "Solution", "Explanation", "PastExam", "Page", "Source"]


MODEL = genanki.Model(
    _id("ExamPrep exam question model (interactive)"), "ExamPrep exam question (interactive)",
    fields=[{"name": f} for f in FIELDS],
    templates=[{"name": "Card", "qfmt": FRONT, "afmt": BACK}], css=CSS, sort_field_index=0)


def jpeg(png: Path, out: Path, width: int = 1100) -> None:
    import pymupdf
    pix = pymupdf.Pixmap(str(png))
    if pix.alpha:
        pix = pymupdf.Pixmap(pix, 0)
    f = max(1, round(pix.width / width))
    if f > 1:
        pix.shrink(f.bit_length() - 1)
    out.parent.mkdir(parents=True, exist_ok=True)
    pix.save(str(out), jpg_quality=80)


def media_for(png: Path, cache: Path, name: str) -> Path:
    """JPEG copy of a page image for Anki (cache/anki/<name>), refreshed when the PNG is newer."""
    p = cache / name
    if not p.exists() or p.stat().st_mtime < Path(png).stat().st_mtime:
        jpeg(Path(png), p)
    return p


def question_html(q: dict[str, Any], F: Format) -> str:
    if F.behaviour == "cloze":
        return CLOZE_MARK.sub(lambda m: f'<span class="gap">({m.group(1)}) ______</span>', e(q["question"]))
    return e(q["question"])


def front_task(q: dict[str, Any], F: Format) -> str:
    if F.behaviour in ("single", "multi"):
        return "".join(f'<div class="opt pick" data-i="{i}"><span class="box"></span><span class="L">{L}</span>'
                       f'<span class="t">{e(o["text"])}</span></div>'
                       for i, (L, o) in enumerate(zip(LETTERS, q["shuffled"])))
    if F.behaviour == "order":
        return "".join(f'<div class="opt pick" data-i="{i}" data-r="{q["order_items"].index(t)}"><span class="box"></span>'
                       f'<span class="t">{e(t)}</span></div>' for i, t in enumerate(q["order_shown"]))
    if F.behaviour == "cloze":
        return "".join(f'<div class="gaprow"><span class="L">({i})</span><input class="gapin" data-i="{i - 1}" '
                       f'autocomplete="off" placeholder="gap {i}"></div>' for i in range(1, len(q["blanks"]) + 1))
    return '<textarea class="pq-text" placeholder="Your answer …"></textarea>'


def solution(q: dict[str, Any], F: Format) -> str:
    head = f'<div id="pqb" data-qid="{e(q["qid"])}" data-fmt="{F.code}" data-points="{q["points"]}"'
    extra = F.render_html(q) if F.render_html else ""
    if F.behaviour in ("single", "multi"):
        right = ", ".join(L for L, o in zip(LETTERS, q["shuffled"]) if o["correct"])
        rows = "".join(
            f'<div class="opt sol {"ok" if o["correct"] else "bad"}" data-i="{i}" data-c="{1 if o["correct"] else 0}">'
            f'<span class="mark">{"✓" if o["correct"] else "✗"}</span><span class="L">{L}</span>'
            f'<span class="t">{e(o["text"])}<div class="why">{e(o["why"])}</div></span></div>'
            for i, (L, o) in enumerate(zip(LETTERS, q["shuffled"])))
        return f'{head}><div>Correct: <b>{right}</b></div>{rows}{extra}</div>'
    if F.behaviour == "order":
        shown = q["order_shown"]
        corr = ",".join(str(shown.index(t)) for t in q["order_items"])
        names = e(json.dumps(shown, ensure_ascii=False))
        seq = " → ".join(e(t) for t in q["order_items"])
        return (f'{head} data-correct="{corr}" data-names="{names}"><div class="ans"><b>{seq}</b>'
                f'<div class="why">{e(q["answer"])}</div></div>{extra}</div>')
    if F.behaviour == "cloze":
        rows = "".join(
            f'<div class="opt blank" data-i="{i - 1}" data-a="{e(json.dumps([b["answer"], *b["alternatives"]], ensure_ascii=False))}">'
            f'<span class="L">({i})</span><span class="t"><b>{e(b["answer"])}</b>'
            + (f'<div class="why">also: {e(", ".join(b["alternatives"]))}</div>' if b["alternatives"] else "")
            + "</span></div>" for i, b in enumerate(q["blanks"], 1))
        return f'{head}>{rows}<div class="why">{e(q["answer"])}</div>{extra}</div>'
    items = ([f"{x['label']}: {x['explanation']}" for x in q["labels"]] if "labels" in F.uses else []) + list(q["grading"])
    grades = "".join(f'<label class="grade"><input type="checkbox"><span>{e(g)}</span></label>' for g in items)
    what = "Expected labels" if "labels" in F.uses else "Marking points"
    return (f'{head}><div class="ans">{e(q["answer"])}</div>'
            f'<div class="key">{what} – tick what your answer contains</div>{grades}'
            f'<div class="why" id="pq-self"></div>{extra}</div>')


def question_notes(views: list[dict[str, Any]], job_key: str, source: str, word: str, formats: dict[str, Format],
                   cache: Path, tags: list[str] | None = None,
                   write_media: bool = True) -> tuple[list[genanki.Note], list[str]]:
    """Notes for every question of the views (+ the page images as media). job_key = the job's anki_id (guid base).
    write_media=False (dry runs): the media paths are listed but no JPEG is written into the cache."""
    notes, media = [], []
    for v in views:
        if not v["questions"]:
            continue
        img = f"examprep_{job_key}_{v['id']}.jpg"           # unique media name in the Anki collection
        if v.get("png"):
            media.append(str(media_for(Path(v["png"]), cache, img) if write_media else cache / img))
        page_tag = v.get("page_tag") or (f"{word}_{v['page']:02d}" if not v.get("doc")
                                         else f"{v['doc']}_{word}_{v['page']:02d}")
        ref = v.get("ref") or f"{word} {v['page']}"
        for q in v["questions"]:
            F = formats.get(q["format"]) or Format(q["format"], q["format"], "typed", "")
            task = (F.render_front_html(q) if F.render_front_html else "") + front_task(q, F)
            if q.get("figure") and v.get("png"):
                task = f'<div class="fig"><img src="{img}"></div>' + task
            t = [page_tag, q["format"]] + (["past_exam"] if q["exam_ref"] else []) + (["calculation"] if q.get("calc") else [])
            t += [x for x in (tags or []) + v.get("tags", []) + q.get("tags", []) if x not in t]
            notes.append(genanki.Note(
                model=MODEL, guid=q.get("guid") or genanki.guid_for(job_key, q["qid"]),
                fields=[q["qid"], F.code, e(F.hint.format(p=q["points"])), question_html(q, F),
                        task, solution(q, F), e(q["explanation"]), e(q["exam_ref"]),
                        f'<img src="{img}">' if v.get("png") else "",
                        e(v.get("source_line") or f"{v['title']} · {ref} · {source}")],
                tags=[x.replace(" ", "_") for x in t]))
    return notes, media


def write_apkg(path: Path, decks: list[tuple[str, str, list[genanki.Note]]], media: list[str]) -> int:
    """decks: (deck name, deck id key, notes); "A::B" names make subdecks. Returns the number of notes."""
    pkg_decks = []
    for name, key, notes in decks:
        d = genanki.Deck(_id(key), name)
        for n in notes:
            d.add_note(n)
        pkg_decks.append(d)
    pkg = genanki.Package(pkg_decks)
    pkg.media_files = sorted(set(media))
    path.parent.mkdir(parents=True, exist_ok=True)
    pkg.write_to_file(str(path))
    return sum(len(d.notes) for d in pkg_decks)
