"""Quiz rounds of a lecture job: generate [-> review_quiz] + dedup.

Exam questions per page in the course's formats, as comprehension questions in general form (never "on the slide").
Past exam questions are in the cached system prompt; a page that covers one asks it first, marked with a verbatim
exam_ref. generate uses this job's own page summaries (help, not source). All rounds on Opus; the review is optional
(--with review_quiz): it edits few questions and rarely finds a factual error; its lessons are in the format docs and
in the code checks (tasks/ExamPrep/CLAUDE.md)."""

from __future__ import annotations

import json
import re
from typing import TYPE_CHECKING, Any

from .common import STR, arr, obj
from .formats import QuestionSpec, arrange, normalize
from .summary import one_call_state
from unitpipe import OPUS, Caller, Project, Round, Store, Unit, pick_model

if TYPE_CHECKING:
    from .lecture import LectureJob

GENERIC_EXAM_STYLE = """The questions should look like those of a typical written exam in this course:
- Short, direct questions in general technical form, never referring to slides or figures.
- They test understanding: definitions in your own words, causes ("Why ..."), assigning a new example to a term,
  relationships, consequences ("What would happen if ...").
- No memorized base figures, no figure numbers, no authors."""

TASK_DEDUP = """Task: you get ALL exam questions of one lecture (generated slide by slide). Find repetitions across
slides: questions that test the same knowledge (the same term asked, the same definition, the same explanation, only
another example/scenario). For each such group: keep = the best question (prefer a past exam question in its original
format, else the clearest), drop = the others, reason = one sentence.
NOT a duplicate: different facts on the same topic (e.g. the cause of one disease vs. the cause of another, both past
exam questions), the same thing in a clearly different direction of thought (definition vs. cause vs. consequence),
questions that are merely similar. When in doubt, keep. No groups without drop. groups = [] if there are no
repetitions."""

SCHEMA_DEDUP = obj({"groups": arr(obj({"keep": STR, "drop": arr(STR), "reason": STR}))})


def topic(title: str) -> str:
    """Heading for the test: the slide title without figure/paper references ("(Fig. 5.24)", "(Alice et al.)")."""
    t = re.sub(r"\s*\((?:Fig|Figure)\.?[^)]*\)", "", title)
    return re.sub(r"\s*\([^)]*et al\.[^)]*\)", "", t).strip()


class QuizPart:
    def __init__(self, job: "LectureJob"):
        self.job = job
        cfg = job.cfg
        self.maxq = int(cfg["max_questions"])
        self.spec = QuestionSpec(job.formats, weights=job.format_weights, guidance=job.format_guidance,
                                 exams=job.exams, figures=job.figure_types, catalogue=job.catalogue,
                                 banned_refs=job.part_names())
        multi = len(self.spec.formats) > 1
        style = (cfg.get("exam_style") or "").strip() or GENERIC_EXAM_STYLE
        if job.exam_info:
            style += "\n\nInformation about the exam (from the students/the course):\n" + job.exam_info
        if not job.exams:
            style += ("\n- There is NO past exam collection for this course: exam_ref is always \"\", instructions about "
                      "past exam questions do not apply.")
        pic = ("Never \"on the slide\", \"according to the slide\", \"Fig.\", \"photo\",\n  \"caption\", \"in the diagram\", "
               "\"the map shows\"" + (" (exceptions only as described for figure and for the formats that may name a "
                                        "figure/structure)" if job.figure_types or any(
                                            f.image_ok for f in job.formats) else "") + ".")
        self.primer = job.localize(f"""You are {cfg['expert']} and write exam questions for {cfg['audience']}.
Material: {cfg['material']}
You always work on EXACTLY ONE slide; you see it as an image and as extracted text, plus (if there is one) a study
summary of the slide as help for understanding it.

{style}

General rules:
- The students do NOT see the slide. {pic} Right: "How is an isotope defined?",
  wrong: "How is an isotope defined on the slide?".
- The slide decides WHICH topic is tested. What counts as correct must agree with the slide AND with established
  subject knowledge.
- Write in {cfg['language']}, technical terms as in the lecture. Slides are called {"p01, p02 ..." if not job.multi else "<file>-p01 ..."} (index below).""")
        alt = ("""- FIRST the past exam questions: if the content of this slide answers a question from the past exam collection, that
  question belongs here, in the format it was asked in (if allowed here, else in the best fitting allowed format),
  with exam_ref. Only past questions whose answer really is on this slide or follows from it.
- Then new questions in the same style on what else the slide teaches (what an examiner would ask here).
""" if job.exams else "- Questions in the style of the exam on what the slide teaches (what an examiner would ask here).\n")
        mix = "- Mix the formats to fit the content; with 3+ questions not all in the same format.\n" if multi else ""
        self.page_max = {u.id: job.max_questions(u, self.maxq) for u in job.pages}    # uid -> (n, note)
        other = ("- Some slides have another maximum; the message for that slide then says so.\n"
                 if any(n != self.maxq or note for n, note in self.page_max.values()) else "")
        self.task_generate = f"""Task: write exam questions on the content of ONE slide.
- 0 to {self.maxq} questions. Better 1-2 good ones than filler questions.
{other}{alt}{mix}- No questions on organisational matters (dates, reading list, access to materials, lecturers, table of contents,
  title/chapter slides), no trivia. For such slides: has_questions=false, questions=[], skip_reason.
- Questions on the same slide do not overlap. Otherwise has_questions=true, skip_reason="".

{self.spec.doc()}"""
        self.task_review = f"""Task: check the exam questions on ONE slide against the slide (image + text) and the past exam collection.
One entry in items for EACH question (in the given order):
- verdict "keep": the question is correct and good -> return question UNCHANGED, issue "".
- verdict "edit": something is wrong or weak -> return the complete corrected question, issue = what was wrong.
- verdict "drop": beyond saving (topic not on the slide, trivia/organisational, duplicate of another question on
  this slide, ambiguous) -> return question unchanged, issue = reason.
Check in particular:
1. Correct: is every option/order/model answer marked as right actually right (per the slide and established
   subject knowledge)? Is every wrong option clearly wrong? Would experts agree?
2. Exam style: short, general, like the past exam questions; format and points fit. Does the question test
   understanding (definition, cause, assignment, consequence) rather than memory of the slide?
3. NO reference to the slide, figure, photo, map, caption in question, options, answer, grading, explanation,
   order_items (only basis may do that; exceptions as described for the formats).
4. exam_ref: does the question really match that past exam question? Is the mark missing although it is one? If a
   past exam question that this slide answers is not asked at all, turn the weakest question into it ("edit").
5. Open questions: does the model answer cover all marking points, are the points realistic? A single entry
   "1 point per ... (max. N)" is a complete marking scheme, not a flaw.
6. Wrong options plausible, no telltale wording (length, "always/never", repeated words)?
No cosmetic rewording; "keep" is the normal answer for a good question. reason: one sentence on the whole slide.

{self.spec.doc()}"""
        Q = self.spec.schema
        self.schema_generate = obj({"has_questions": {"type": "boolean"}, "skip_reason": STR, "questions": arr(Q)})
        self.schema_review = obj({"items": arr(obj({"verdict": {"type": "string", "enum": ["keep", "edit", "drop"]},
                                                     "issue": STR, "question": Q})), "reason": STR})
        L = job.localize
        self.rounds = [
            # Opus: exam style and past exam matching are the hard part, and without a review the questions go
            # straight to the student.
            # depends: the page's summary as the model saw it (a re-summarized page's questions are due again)
            Round("generate", L(self.task_generate), self.schema_generate, self.user_generate, self.check_generate,
                  model=OPUS, select=self.select_generate, summary=self.gen_summary,
                  depends=lambda p, u: self.summary_text(p, u.id)),
            # Optional: it edits few questions (give-away options, a missing exam_ref) and rarely finds a factual
            # error, at about half the job cost. Its lessons are in the format docs and the checks.
            Round("review_quiz", L(self.task_review), self.schema_review, self.user_review, self.check_review,
                  select=self.select_review, model=OPUS, optional=True, summary=self.review_summary,
                  depends=lambda p, u: [p.result("generate", u.id), self.summary_text(p, u.id)]),
        ]

    # -- index (system prompt): page list + past exams -----------------------------------------------------------------
    def index(self, p: Project) -> str:
        head = "Index of all slides (id · title):\n"
        out = self.job.localize(head) + "\n".join(
            f"{u} · {self.job.page_title(p, u)}" for u in self.job.page_ids)
        if self.job.exams:
            out += ("\n\nPast exam collection (past papers or recollections of past exams, possibly several "
                    "lecturers; use only questions on the content of the slide at hand):\n<<<\n" + self.job.exams + "\n>>>")
        if self.job.catalogue:
            out += "\n\nPast exam catalogue (id · question):\n" + "\n".join(f"#{k} · {v}" for k, v in self.job.catalogue.items())
        return out

    def version_index(self, p: Project) -> str:
        """The part of the index a stored answer's prompt version depends on: page ids, PDF titles, past exams and
        catalogue ids. The summary titles in the index change with every summarize/context run (a pilot's answers would
        go stale once the other pages are summarized), the catalogue texts with every merge - not the task."""
        return "\n".join([*(f"{u} · {p.units[u].data['title']}" for u in self.job.page_ids), self.job.exams,
                          *sorted(self.job.catalogue)])

    # -- view: page + stored questions after review ---------------------------------------------------------------------
    def view(self, p: Project, uid: str) -> dict[str, Any]:
        u = p.units[uid]
        out: dict[str, Any] = {"id": uid, "page": u.data["page"], "ref": u.data["ref"], "doc": u.data.get("doc", ""),
                               "label": u.label,
                               "png": u.data["png"], "title": topic(self.job.page_title(p, uid)),
                               "tags": self.job.page_tags.get(uid, []),
                               "questions": [], "changes": [], "dropped": [], "generated": False, "reviewed": False}
        g = p.result("generate", uid)
        if not g:
            return out
        out.update(generated=True, skip_reason=g["skip_reason"])
        qs = g["questions"]
        rv = p.result("review_quiz", uid)
        if rv and p.dep_changed("review_quiz", uid):
            rv = None                                    # reviewed an older generate answer: not applied
        numbered = list(enumerate(qs, 1))
        if rv:
            out["reviewed"] = True
            final = []
            for i, (q, it) in enumerate(zip(qs, rv["items"]), 1):
                if it["verdict"] == "drop":
                    out["dropped"].append({"n": i, "question": q["question"], "issue": it["issue"]})
                    out["changes"].append({"unit": f"{uid}-g{i}", "field": "question", "old": q["question"],
                                           "new": "(dropped)", "source": "review_quiz", "reason": it["issue"]})
                    continue
                if it["verdict"] == "edit":
                    out["changes"].append({"unit": f"{uid}-g{i}", "field": "question",
                                           "old": json.dumps(q, ensure_ascii=False),
                                           "new": json.dumps(it["question"], ensure_ascii=False),
                                           "source": "review_quiz", "reason": it["issue"]})
                    final.append((i, {**it["question"], "edited": it["issue"]}))
                else:
                    final.append((i, dict(q)))
            numbered = final
        # qid = number in the generate answer (also after a review drop): it is the Anki guid, the shuffle seed and
        # the dedup key, so a drop of q1 must not turn q2 into "q1" (it would overwrite q1's note in Anki)
        out["questions"] = [self.resolve_ref({**normalize(q), "qid": f"{uid}-q{i}"}) for i, q in numbered]
        return out

    def resolve_ref(self, q: dict[str, Any]) -> dict[str, Any]:
        """An exam_ref that names a catalogue cluster ("#c...") shows the cluster's question; the id stays in
        exam_ref_id. Unknown ids stay as they are (status lists them)."""
        ref = q.get("exam_ref", "").strip()
        if ref.startswith("#") and ref[1:] in self.job.catalogue:
            q["exam_ref_id"] = ref[1:]
            q["exam_ref"] = self.job.catalogue[ref[1:]]
        return q

    def arrange(self, q: dict[str, Any]) -> None:
        """Deterministic display order per question (the model's order would leak the answer): formats.arrange."""
        arrange(q, self.job.anki_id)

    # -- user messages and checks ---------------------------------------------------------------------------------------
    def select_generate(self, p: Project) -> list[str]:
        out = []
        for u in self.job.page_select(p):
            if u in self.job.quiz_skip:
                continue
            if self.job.summary:
                if not self.job.summary.done(p, u):
                    continue
                if self.job.summary.view(p, u).get("kind") in self.job.cfg["quiz_skip_kinds"] and u not in p.stores["generate"]:
                    continue
            out.append(u)
        return out

    def summary_text(self, p: Project, uid: str) -> str:
        if not self.job.summary:
            return "(no summary available)"
        s = self.job.summary.view(p, uid)
        if not s.get("summary"):
            return "(no summary available)"
        keep = {k: s.get(k) for k in ("title", "kind", "summary", "key_points", "figures", "terms") if s.get(k)}
        return json.dumps(keep, ensure_ascii=False, indent=1)

    def user_generate(self, p: Project, u: Unit, ctx: dict[str, Any]) -> list[dict[str, Any]]:
        W = self.job.word
        blocks = self.job.page_blocks(u, f"{self.job.unit_head(u)} - exam questions on this {W}:") + [
            {"type": "text", "text": f"Study summary of this {W} (help, not source):\n{self.summary_text(p, u.id)}"}]
        n, note = self.page_max.get(u.id, (self.maxq, ""))
        extra = []
        if n != self.maxq or note:
            extra.append(note or self.job.localize(f"For this slide: up to {n} questions."))
        if target := self.spec.target(f"{self.job.anki_id}/{u.id}"):
            extra.append(self.job.localize(target))
        return blocks + ([{"type": "text", "text": "\n".join(extra)}] if extra else [])

    def check_generate(self, p: Project, u: Unit, d: dict[str, Any], ctx: dict[str, Any]) -> list[str]:
        pr = []
        qs = d["questions"]
        if d["has_questions"] and not qs:
            pr.append("has_questions is true but questions is empty")
        if not d["has_questions"] and qs:
            pr.append("has_questions is false but questions were given")
        if not d["has_questions"] and not d["skip_reason"].strip():
            pr.append("has_questions is false - give a skip_reason")
        n = self.page_max.get(u.id, (self.maxq, ""))[0]
        if len(qs) > n:
            pr.append(f"{len(qs)} questions, at most {n}" + (" on this page" if n != self.maxq else ""))
        for i, q in enumerate(qs, 1):
            pr += self.spec.check(q, f"question {i}")
        return pr + self.spec.check_set(qs)

    def select_review(self, p: Project) -> list[str]:
        return [u for u in self.job.page_select(p) if (g := p.result("generate", u)) and g["questions"]]

    def user_review(self, p: Project, u: Unit, ctx: dict[str, Any]) -> list[dict[str, Any]]:
        qs = p.result("generate", u.id)["questions"]
        listing = "\n\n".join(f"Question {i}:\n{json.dumps(q, ensure_ascii=False, indent=1)}" for i, q in enumerate(qs, 1))
        return self.job.page_blocks(u, f"{self.job.unit_head(u)} - original:") + [
            {"type": "text", "text": f"Study summary (help):\n{self.summary_text(p, u.id)}"},
            {"type": "text", "text": f"Questions to check ({len(qs)}), items in exactly this order:\n\n{listing}"}]

    def check_review(self, p: Project, u: Unit, d: dict[str, Any], ctx: dict[str, Any]) -> list[str]:
        qs = p.result("generate", u.id)["questions"]
        items = d["items"]
        if len(items) != len(qs):
            return [f"items has {len(items)} entries, there are {len(qs)} questions - one item per question, in order"]
        pr = []
        for i, (q, it) in enumerate(zip(qs, items), 1):
            same = it["question"] == q
            if it["verdict"] == "keep" and not same:
                pr.append(f"item {i}: verdict 'keep' but the question was changed - return it unchanged or use 'edit'")
            if it["verdict"] == "edit":
                if same:
                    pr.append(f"item {i}: verdict 'edit' but nothing changed - use 'keep' or make the correction")
                pr += self.spec.check(it["question"], f"item {i}")
            if it["verdict"] != "keep" and not it["issue"].strip():
                pr.append(f"item {i}: verdict '{it['verdict']}' needs an issue")
        final = [it["question"] for it in items if it["verdict"] != "drop"]
        return pr + [x for x in self.spec.check_set(final) if "same stem" in x]

    @staticmethod
    def review_summary(u: Unit, d: dict[str, Any]) -> str:
        v = [it["verdict"] for it in d["items"]]
        issues = [it["issue"] for it in d["items"] if it["verdict"] != "keep"]
        return " ".join(v) + (f" · {'; '.join(issues)}" if issues else "")

    @staticmethod
    def gen_summary(u: Unit, d: dict[str, Any]) -> str:
        if not d["questions"]:
            return f"none ({d['skip_reason']})"
        return f"{len(d['questions'])}: " + " | ".join(
            f"[{q['format']}{'*' if q['exam_ref'] else ''}] {q['question'][:45]}" for q in d["questions"])

    # -- dedup: one call over all questions (results/dedup.jsonl, id "ALL"); code applies the drops in build ------------
    @staticmethod
    def question_line(q: dict[str, Any]) -> str:
        alt = " [past exam]" if q["exam_ref"] else ""
        return f"{q['qid']} ({q['format']}{alt}): {q['question']} -> {q['answer'][:160]}"

    def dedup_inputs(self, p: Project) -> dict[str, str]:
        """What dedup is made from: qid -> stem of every question after review, before dedup."""
        return {q["qid"]: q["question"] for u in self.job.page_ids if u not in self.job.quiz_skip
                for q in self.view(p, u)["questions"]}

    def dedup_state(self, p: Project) -> tuple[str, str]:
        """("missing" | "ok" | "changed", message); see summary.one_call_state."""
        line = Store(p.results_dir / "dedup.jsonl").data.get("ALL")
        if not line:
            return "missing", "not run yet"
        return one_call_state(line, self.dedup_inputs(p), "questions", "dedup")

    def cmd_dedup(self, p: Project, args: Any, client: Any) -> None:
        """one call: drop questions that repeat another page's question"""
        store = Store(p.results_dir / "dedup.jsonl")
        if "ALL" in store and not args.force:
            state, msg = self.dedup_state(p)
            print(f"dedup already stored ({msg}; use --force to redo)")
            return
        allq = [q for u in self.job.page_ids if u not in self.job.quiz_skip for q in self.view(p, u)["questions"]]
        stems = {q["qid"]: q["question"] for q in allq}
        text = f"{len(allq)} questions:\n" + "\n".join(self.question_line(q) for q in allq)
        system = self.job.localize(self.primer + "\n\n" + TASK_DEDUP)
        if args.dry_run:
            print(system, "\n", "=" * 70, "\n", text)
            return

        def check(d: dict[str, Any]) -> list[str]:
            pr, seen = [], set()
            for g in d["groups"]:
                ids = [g["keep"], *g["drop"]]
                bad = [i for i in ids if i not in stems]
                if bad:
                    pr.append(f"unknown question ids {bad}")
                if not g["drop"] or g["keep"] in g["drop"]:
                    pr.append(f"group keep={g['keep']}: drop must be non-empty and must not contain keep")
                if seen & set(ids):
                    pr.append(f"ids {sorted(seen & set(ids))} appear in more than one group - merge the groups")
                seen |= set(ids)
            return pr

        data, meta = Caller(client, pick_model(args, OPUS), args.effort, use_fallback=not args.no_fallback).run(
            system, text, SCHEMA_DEDUP, check, 64000)
        data["stems"] = {i: stems[i] for g in data["groups"] for i in [g["keep"], *g["drop"]]}   # to detect stale ids
        data["inputs"] = stems                                                    # to detect a stale dedup
        store.add("ALL", data, meta)
        n = sum(len(g["drop"]) for g in data["groups"])
        print(f"dedup: {len(data['groups'])} group(s), {n} question(s) dropped; tokens {meta['tokens']}")
        for g in data["groups"]:
            print(f"  keep {g['keep']}, drop {', '.join(g['drop'])}: {g['reason']}")

    def apply_dedup(self, p: Project, views: list[dict[str, Any]], quiet: bool = False) -> list[dict[str, Any]]:
        d = Store(p.results_dir / "dedup.jsonl").result("ALL")
        if not d:
            return []
        byid = {q["qid"]: (v, q) for v in views for q in v["questions"]}
        changes = []
        for g in d["groups"]:
            keep = g["keep"]
            if keep not in byid or byid[keep][1]["question"] != d["stems"].get(keep):
                if not quiet:                         # the kept version is gone or changed: keep all of the group
                    print(f"warning: dedup group keep={keep} is stale (its kept question changed) - re-run `dedup --force`")
                continue
            for qid in g["drop"]:
                if qid not in byid or byid[qid][1]["question"] != d["stems"].get(qid):
                    if not quiet:
                        print(f"warning: dedup entry {qid} is stale (questions changed) - re-run `dedup --force`")
                    continue
                v, q = byid[qid]
                v["questions"].remove(q)
                changes.append({"unit": qid, "field": "question", "old": q["question"], "new": "(dropped, duplicate)",
                                "source": f"dedup (kept: {g['keep']})", "reason": g["reason"]})
        return changes

    def final_views(self, p: Project, quiet: bool = False) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Question views after review and dedup, with display order; plus the dedup changes."""
        views = [self.view(p, u) for u in self.job.page_ids]
        hidden = [(v["id"], len(v["questions"])) for v in views if v["id"] in self.job.quiz_skip and v["questions"]]
        for v in views:
            if v["id"] in self.job.quiz_skip:         # quiz_skip_pages: "summarized, but no questions" - also stored ones
                v["questions"] = []
        if hidden and not quiet:
            print(f"note: quiz_skip_pages hides {sum(n for _, n in hidden)} stored question(s) on "
                  f"{', '.join(u for u, _ in hidden)}")
        dedup_changes = self.apply_dedup(p, views, quiet)
        for v in views:
            for q in v["questions"]:
                self.arrange(q)
        return views, dedup_changes
