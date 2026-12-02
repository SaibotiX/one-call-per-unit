"""Summary rounds of a lecture job: summarize -> context [-> review_summary] + overview.

All rounds on Opus. The review is optional (--with review_summary): it changes few pages and mostly catches small
figure details; its lessons are rules in the primer (reasons in tasks/ExamPrep/CLAUDE.md)."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

from .common import arr, obj, short, STR
from unitpipe import OPUS, Caller, Project, Round, Store, Unit, pick_model, short_hash

if TYPE_CHECKING:
    from .lecture import LectureJob

FIELDS_DOC = """Fields:
- title: short, telling title of the slide (not just "Reading list" but e.g. "Reading list: the two course textbooks").
- kind: "content" (subject matter), "figure" (mainly a figure), "organisational" (dates, table of contents,
  reading list, access to materials), "title" (title or chapter slide).
- summary: 2-6 sentences of running text: what it is about, what the message is. For organisational/title: 1-2 sentences.
- key_points: 0-8 exam-relevant key statements, one short sentence each. Empty for purely organisational slides.
- figures: one entry per figure or group of sub-figures (photos, charts, maps, diagrams; NOT logos/decoration).
  label = name as on the slide ("Fig. 1a-c", "3.13") or a short description;
  type = kind (e.g. "diagram", "bar chart", "world map", "photo", "phase diagram", "line chart");
  shows = what is shown (axes, legend, elements, important values read off);
  reading = how to read it / what to look for (1-2 sentences);
  takeaway = the key message in one sentence.
  Empty list if the slide has no figure.
- terms: technical terms the slide defines or that are central to it, with a short definition in the slide's sense.
  If the slide does not define the term, give the common textbook definition (short, uncontroversial, e.g.
  "Osmosis: the diffusion of water across a semipermeable membrane") - terms is the only field where subject knowledge
  is allowed without marking it; summary, key_points and figures stay slide content. Else empty.
- context_needed / context_pages / context_reason: if this slide is NOT understandable on its own because it refers
  to another slide (continuation, the same figure in parts, the explanation is on another slide, "see above", a
  term defined elsewhere), set context_needed=true, give in context_pages the ids of the slides needed (max. 3,
  from the index, not this one) and say briefly why. Else false, [] and "".
  Do not request a slide just because a neighbouring slide is on a similar topic."""

CONTENT_FIELDS_DOC = FIELDS_DOC.split("- context_needed")[0].strip()

TASK_SUMMARIZE = f"""Task: summarize ONE slide, including all figures.
The text of the previous and the next slide is attached for orientation; summarize only the current slide.

{FIELDS_DOC}"""

TASK_CONTEXT = f"""Task: revise the summary of ONE slide with additional context.
A first round summarized this slide on its own and said that other slides are needed to understand it. Now you get
the slide, the summary so far, the reason, and the requested slides (image + text). Rewrite the summary of THIS
slide so that it is understandable and correct with the context. Take in content of the other slides only as far as
it explains this slide; mark such references ("cf. slide 11"). The other slides are summarized separately.

{CONTENT_FIELDS_DOC}
- what_changed: what changed through the context (1-2 sentences); "" if nothing.
- still_unclear: what stays unclear even with the context; "" if nothing."""

TASK_REVIEW = f"""Task: check the summary of ONE slide against the slide itself (image + text).
Criteria:
1. Correct: does everything match the slide? Values misread, wrong assignments (e.g. sub-figures a/b swapped),
   invented content, wrong names?
2. Complete: are important statements, figures or sub-figures, terms missing?
3. Figures: is it clear for every figure what it shows, how to read it and what its key message is?
4. Form: in the language the primer asks for, concise, exam-oriented, fields as described below.
References to other slides ("cf. slide 11") are allowed when they come from the attached context.

verdict "keep" if the summary is good - then return all fields UNCHANGED and issues = [].
verdict "edit" if something is wrong or something important is missing - then return the complete corrected version
of all fields and list every problem in issues (one sentence each). No cosmetic rewording.
reason: one sentence.

{CONTENT_FIELDS_DOC}"""

TASK_OVERVIEW = """Task: you get the summaries of ALL slides of the lecture.
Write an overview for exam preparation:
- big_picture: 4-8 sentences on what this lecture is about and how the topics connect.
- sections: the content sections of the lecture in order, each with its slide range (e.g. "p10-p12"), a title and
  2-5 key statements. Organisational slides as one section "Organisational".
- exam_points: 8-15 points that are likely to be asked in the exam (definitions, relationships, numbers/rules).
- glossary: all important technical terms of the lecture with a short definition, alphabetical.
Use only content from the summaries."""

FIGURE = obj({"label": STR, "type": STR, "shows": STR, "reading": STR, "takeaway": STR})
TERM = obj({"term": STR, "definition": STR})
CONTENT_PROPS: dict[str, Any] = {
    "title": STR,
    "kind": {"type": "string", "enum": ["content", "figure", "organisational", "title"]},
    "summary": STR,
    "key_points": arr(STR),
    "figures": arr(FIGURE),
    "terms": arr(TERM),
}
CONTENT_KEYS = list(CONTENT_PROPS)
CONTEXT_PROPS = {"context_needed": {"type": "boolean"}, "context_pages": arr(STR), "context_reason": STR}
SCHEMA_SUMMARIZE = obj({**CONTENT_PROPS, **CONTEXT_PROPS})
SCHEMA_CONTEXT = obj({**CONTENT_PROPS, "what_changed": STR, "still_unclear": STR})
SCHEMA_REVIEW = obj({"verdict": {"type": "string", "enum": ["keep", "edit"]}, "issues": arr(STR),
                     **CONTENT_PROPS, "reason": STR})
SCHEMA_OVERVIEW = obj({
    "big_picture": STR,
    "sections": arr(obj({"pages": STR, "title": STR, "points": arr(STR)})),
    "exam_points": arr(STR),
    "glossary": arr(TERM),
})


def content_json(v: dict[str, Any]) -> str:
    return json.dumps({k: v.get(k) for k in CONTENT_KEYS}, ensure_ascii=False, indent=1)


def summary_layers(s: dict[str, Any] | None, c_line: dict[str, Any] | None,
                   rv_line: dict[str, Any] | None) -> tuple[dict[str, Any] | None, dict[str, Any] | None, dict[str, Any]]:
    """Which stored answers make up a page's summary: (context answer or None, review answer or None, content
    before the review). The single rule for SummaryPart.view and the past exam lecture index: the context answer
    counts only if the page asked for context and it was made from the current summarize answer (its `dep`), the
    review only if it checked the current content (its `dep`)."""
    if not s:
        return None, None, {}
    cur = {k: s[k] for k in CONTENT_KEYS}
    c = None
    if s["context_needed"] and c_line and c_line.get("dep") == short_hash(s):
        c = c_line["result"]
        cur.update({k: c[k] for k in CONTENT_KEYS})
    rv = rv_line["result"] if rv_line and rv_line.get("dep") == short_hash(cur) else None
    return c, rv, cur


def layers_time(s_line: dict[str, Any] | None, c_line: dict[str, Any] | None,
                rv_line: dict[str, Any] | None) -> str:
    """Time of the newest stored line a page's summary view is made of (summary_layers: summarize, the context answer
    that counts, a review edit that is applied); "" without a summarize line. The past exam status uses it to flag
    covered answers whose reference pages were re-summarized after them."""
    if not s_line:
        return ""
    c, rv, _ = summary_layers(s_line["result"], c_line, rv_line)
    times = [s_line.get("time", "")] + ([c_line.get("time", "")] if c and c_line else []) + (
        [rv_line.get("time", "")] if rv and rv_line and rv["verdict"] == "edit" else [])
    return max(times)


def one_call_state(line: dict[str, Any], current: dict[str, str], what: str, cmd: str) -> tuple[str, str]:
    """State of a stored one-call answer (overview, dedup) against what it would be made from now: ("ok" | "changed",
    message). current = {key: hash/text} of today's inputs, compared exactly with the `inputs` stored in the answer."""
    old = line["result"].get("inputs") or {}
    if old == current:
        return "ok", f"up to date ({len(current)} {what})"
    added = [k for k in current if k not in old]
    gone = [k for k in old if k not in current]
    changed = [k for k in current if k in old and old[k] != current[k]]
    return "changed", (f"made from other {what}: {len(added)} new, {len(changed)} changed, {len(gone)} gone - "
                       f"`full` redoes it, or `{cmd} --force`")


def check_content(d: dict[str, Any]) -> list[str]:
    problems = []
    if not d["summary"].strip():
        problems.append("summary is empty")
    if d["kind"] == "figure" and not d["figures"]:
        problems.append("kind is 'figure' but figures is empty - describe the figure(s)")
    for f in d["figures"]:
        for k in ("shows", "takeaway"):
            if not f[k].strip():
                problems.append(f"figure {f['label']!r}: {k} is empty")
    if len(d["key_points"]) > 8:
        problems.append("more than 8 key_points")
    return problems


class SummaryPart:
    def __init__(self, job: "LectureJob"):
        self.job = job
        cfg, W = job.cfg, job.word
        ids_line = ("- Slides are called p01, p02 ... (= slide 1, 2 ...). The index of all slides is below."
                    if not job.multi else
                    "- This job has several PDF files; slides are called <file>-p01, <file>-p02 ... (= slide 1, 2 ... "
                    "of that file). The index of all slides is below.")
        focus = f"\n- Focus of this course: {cfg['summary_focus'].strip()}" if cfg.get("summary_focus", "").strip() else ""
        self.primer = job.localize(f"""You are {cfg['expert']} and write study summaries for {cfg['audience']}.
Material: {cfg['material']}
You always work on EXACTLY ONE slide; you see it as an image and as extracted text.

Conventions:
- Write in {cfg['language']}, factual, exam-oriented. Technical terms and names as on the slide.
{ids_line}
- Slide content only: write only what is on the slide or can be read off its figures. General subject knowledge may
  only serve to explain (e.g. how to read a log-scale chart) and is marked as your own explanation ("Explanation:
  ...", "Interpretation: ..."), never phrased as slide content. No term, example or qualification that is not on
  the slide without this marking (the only exception: the definitions in the field terms, see below).
- No statements about other slides ("slide 3 covers ...", "as defined on p28"): you do not know what another slide
  contains. Only references to slides attached to you as context are allowed ("cf. slide 11").
- Values read off figures, regions on maps, arrows/directions and source notes only when they are clearly legible;
  when in doubt, describe what is visible instead of interpreting it. Numbers only when they are on the slide or
  clearly legible.
- Lists in full: outlines/tables of contents, reading lists (authors, title, edition, year, ISBN) and figure sources
  are copied completely and verbatim, not summarized.
- Figures are central: from the summary the student should understand what the figure shows, how to read it and
  what its key message is.{focus}""")
        L = job.localize
        pages = job.page_select
        self.rounds = [
            # All Opus: Sonnet drafts missed clearly more points than Opus, and without a review round the summary
            # is what the student learns from.
            Round("summarize", L(TASK_SUMMARIZE), SCHEMA_SUMMARIZE, self.user_summarize, self.check_summarize,
                  model=OPUS, select=pages,
                  summary=lambda u, d: f"[{d['kind']}] {d['title']} · {len(d['figures'])} fig."
                  + (f" · needs {', '.join(d['context_pages'])}" if d["context_needed"] else "")),
            # depends: a re-run of summarize makes the page's context answer due again (it rewrote the old summary)
            Round("context", L(TASK_CONTEXT), SCHEMA_CONTEXT, self.user_context, lambda p, u, d, c: check_content(d),
                  select=self.select_context, model=OPUS, summary=lambda u, d: d["what_changed"] or "unchanged",
                  depends=lambda p, u: p.result("summarize", u.id)),
            # Optional: it changes few pages, mostly claims not on the slide (now a primer rule) and small figure
            # details, at a large share of the job cost. Worth it for a lecture that really matters.
            Round("review_summary", L(TASK_REVIEW), SCHEMA_REVIEW, self.user_review, self.check_review, model=OPUS,
                  optional=True, select=lambda p: [u for u in pages(p) if self.done(p, u)],
                  depends=lambda p, u: self.before_review(p, u.id),
                  summary=lambda u, d: d["verdict"] + ("" if d["verdict"] == "keep" else f": {'; '.join(d['issues'])}")),
        ]

    # -- view: page + stored summary results -------------------------------------------------------------------------
    def done(self, p: Project, uid: str) -> bool:
        """Summary finished (summarize stored, and the context round if the page asked for context)."""
        s = p.result("summarize", uid)
        return bool(s) and (not s["context_needed"] or (p.result("context", uid) is not None
                                                        and p.dep_changed("context", uid) is not True))

    def view(self, p: Project, uid: str, with_review: bool = True) -> dict[str, Any]:
        u = p.units[uid]
        out: dict[str, Any] = {"id": uid, "page": u.data["page"], "ref": u.data["ref"], "label": u.label,
                               "png": u.data["png"], "changes": [], "context_pages": [], "context_note": "",
                               "still_unclear": "", "issues": [], "reviewed": False}
        s = p.result("summarize", uid)
        if not s:
            return out
        c, rv, _ = summary_layers(s, p.stores["context"].data.get(uid),
                                  p.stores["review_summary"].data.get(uid) if with_review else None)
        out.update({k: s[k] for k in CONTENT_KEYS})
        out["context_requested"] = s["context_needed"]
        if c:
            out["context_pages"] = s["context_pages"]
            out["context_note"] = c["what_changed"]
            out["still_unclear"] = c["still_unclear"]
            out["changes"].append({"unit": uid, "label": u.data["ref"], "field": "summary", "old": s["summary"],
                                   "new": c["summary"], "source": "context " + ", ".join(s["context_pages"]),
                                   "reason": c["what_changed"] or s["context_reason"]})
            out.update({k: c[k] for k in CONTENT_KEYS})
        if rv and rv["verdict"] == "edit":
            for k in CONTENT_KEYS:
                if rv[k] != out.get(k):
                    out["changes"].append({"unit": uid, "label": u.data["ref"], "field": k, "old": short(out.get(k)),
                                           "new": short(rv[k]), "source": "review_summary",
                                           "reason": "; ".join(rv["issues"]) or rv["reason"]})
            out["issues"] = rv["issues"]
            out.update({k: rv[k] for k in CONTENT_KEYS})
        out["reviewed"] = rv is not None
        return out

    def before_review(self, p: Project, uid: str) -> dict[str, Any]:
        v = self.view(p, uid, with_review=False)
        return {k: v.get(k) for k in CONTENT_KEYS}

    # -- user messages and checks ------------------------------------------------------------------------------------
    def user_summarize(self, p: Project, u: Unit, ctx: dict[str, Any]) -> list[dict[str, Any]]:
        W = self.job.word
        hint = (f"Technical note: the {W} contains {u.data['n_images']} embedded image(s) and "
                f"{u.data['n_drawings']} vector elements.")
        return self.job.page_blocks(u, f"{self.job.unit_head(u)} - summarize this {W}:") + [
            {"type": "text", "text": f"{hint}\n\nOrientation (do not summarize):\n{self.job.neighbour_text(p, u)}"}]

    def check_summarize(self, p: Project, u: Unit, d: dict[str, Any], ctx: dict[str, Any]) -> list[str]:
        problems = check_content(d)
        bad = [x for x in d["context_pages"] if x not in self.job.page_ids or x == u.id]
        if bad:
            problems.append(f"context_pages {bad} are not valid other page ids (use ids like p05 from the index)")
        if d["context_needed"] and not d["context_pages"]:
            problems.append("context_needed is true but context_pages is empty")
        if not d["context_needed"] and d["context_pages"]:
            problems.append("context_pages given but context_needed is false")
        if len(d["context_pages"]) > 3:
            problems.append("at most 3 context_pages")
        return problems

    def select_context(self, p: Project) -> list[str]:
        return [u for u in self.job.page_select(p) if (s := p.result("summarize", u)) and s["context_needed"]]

    def user_context(self, p: Project, u: Unit, ctx: dict[str, Any]) -> list[dict[str, Any]]:
        W = self.job.word
        s = p.result("summarize", u.id)
        blocks = self.job.page_blocks(u, f"{self.job.unit_head(u)} - this {W} is summarized:")
        blocks.append({"type": "text", "text": f"Summary so far (without context):\n{content_json(s)}\n\n"
                                               f"Reason context is needed: {s['context_reason']}"})
        for cid in s["context_pages"]:
            blocks += self.job.page_blocks(p.units[cid], f"Context: {self.job.unit_head(p.units[cid])}:")
        return blocks

    def user_review(self, p: Project, u: Unit, ctx: dict[str, Any]) -> list[dict[str, Any]]:
        v = self.view(p, u.id, with_review=False)
        blocks = self.job.page_blocks(u, f"{self.job.unit_head(u)} - original:")
        # The context pages in full (image + text), exactly what the context round saw: with a text excerpt alone the
        # review deletes correct values as "not in the attached context".
        for cid in v["context_pages"]:
            blocks += self.job.page_blocks(p.units[cid], f"Context the summary used: "
                                                         f"{self.job.unit_head(p.units[cid])}:")
        blocks.append({"type": "text", "text": f"Summary to check:\n{content_json(v)}"})
        return blocks

    def check_review(self, p: Project, u: Unit, d: dict[str, Any], ctx: dict[str, Any]) -> list[str]:
        problems = check_content(d)
        before = self.before_review(p, u.id)
        same = all(d[k] == before[k] for k in CONTENT_KEYS)
        if d["verdict"] == "edit" and same:
            problems.append("verdict is 'edit' but nothing changed - return 'keep' or a real correction")
        if d["verdict"] == "edit" and not d["issues"]:
            problems.append("verdict is 'edit' but issues is empty - list what was wrong")
        if d["verdict"] == "keep" and not same:
            problems.append("verdict is 'keep' but fields were changed - return them unchanged or use 'edit'")
        return problems

    def index(self, p: Project) -> str:
        head = "Index of all slides (id · first text line · images):\n"
        return self.job.localize(head) + "\n".join(
            f"{u} · {p.units[u].data['title']}" + (f" · {p.units[u].data['n_images']} image(s)" if p.units[u].data['n_images'] else "")
            for u in self.job.page_ids)

    # -- overview: one call over all page summaries (stored as results/overview.jsonl, id "ALL") ----------------------
    def overview_inputs(self, p: Project) -> dict[str, str]:
        """What the overview is made from: page id -> hash of its final summary (summarized pages only)."""
        return {v["id"]: short_hash(content_json(v)) for u in self.job.page_ids if (v := self.view(p, u)).get("summary")}

    def overview_state(self, p: Project) -> tuple[str, str]:
        """("missing" | "ok" | "changed", message). The stored line holds its `inputs`: changed = a page summary was
        added, changed or removed since."""
        line = Store(p.results_dir / "overview.jsonl").data.get("ALL")
        if not line:
            return "missing", "not run yet"
        return one_call_state(line, self.overview_inputs(p), "page summar(y/ies)", "overview")

    def cmd_overview(self, p: Project, args: Any, client: Any) -> None:
        """one call: whole-lecture overview from all page summaries"""
        W = self.job.word
        store = Store(p.results_dir / "overview.jsonl")
        if "ALL" in store and not args.force:
            state, msg = self.overview_state(p)
            print(f"overview already stored ({msg}; use --force to redo)")
            return
        views = [self.view(p, u) for u in self.job.page_ids]
        missing = [v["id"] for v in views if not v.get("summary")]
        if missing:
            print(f"warning: {len(missing)} page(s) not summarized yet: {', '.join(missing)}")
        if "review_summary" in args.with_rounds and (unrev := [v["id"] for v in views if v.get("summary") and not v["reviewed"]]):
            print(f"warning: {len(unrev)} page(s) not reviewed yet: {', '.join(unrev)}")
        text = "\n\n".join(f"== {v['id']} ({v['ref']})\n{content_json(v)}" for v in views if v.get("summary"))
        system = self.job.localize(self.primer + "\n\n" + TASK_OVERVIEW)
        if args.dry_run:
            print(system, "\n", "=" * 70, "\n", text[:3000], f"\n... ({len(text)} chars)")
            return

        def check(d: dict[str, Any]) -> list[str]:
            return [] if d["sections"] and d["big_picture"].strip() else ["sections and big_picture must not be empty"]

        data, meta = Caller(client, pick_model(args, OPUS), args.effort, use_fallback=not args.no_fallback).run(
            system, text, SCHEMA_OVERVIEW, check, 64000)
        data["inputs"] = {v["id"]: short_hash(content_json(v)) for v in views if v.get("summary")}   # to detect staleness
        store.add("ALL", data, meta)
        print(f"overview: {len(data['sections'])} sections, {len(data['exam_points'])} exam points, "
              f"{len(data['glossary'])} terms; tokens {meta['tokens']}")
