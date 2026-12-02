"""Past exam catalogue job (job.json "kind": "past_exams", e.g. jobs/PastExams).

Units: one exam report of the course's past exam collection (past papers or recollections of past exams; by
default a report starts with a line "Exam of/on/from <date>", course.json `split` changes that), id e<YYYY-MM-DD>[-n];
after `merge` also one unit per cluster (the stored cluster id).
Rounds: extract (report -> normalized questions, verbatim quote checked) -> `merge` (one call over all questions ->
clusters) -> answer (cluster -> answer as the exam expects, verified against the course's lecture summaries, with
references to job/page, code-checked; not covered by any lecture -> covered=false, general knowledge, `reanswer` later).
Output: PastExamCatalogue.pdf (by topic, most frequent first), PastExams.md, past_exams.jsonl, Anki deck."""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path
from typing import TYPE_CHECKING, Any

from .common import BOOL, INT, STR, arr, norm, obj, paths_of, read_text, safe
from .formats import NAME_FILLERS, QuestionSpec, arrange, normalize, text_lines, verbatim
from .lecture import ExamProject, question_md, with_force
from .summary import CONTENT_KEYS, layers_time, summary_layers
from unitpipe import OPUS, Caller, Project, Round, Store, Unit, job_id, pick_model, short_hash, write_changelog

if TYPE_CHECKING:
    from .course import Course

SPLIT = r"(?m)^[ \t]*Exam (?:of|on|from)\b"
PAGE_FOOTER = re.compile(r"(?m)^[ \t]*Page \d+[ \t]*\n?")
DATE_ISO = re.compile(r"(\d{4})-(\d{1,2})-(\d{1,2})")           # 2024-06-30
DATE_DMY = re.compile(r"(\d{1,2})[./]\s?(\d{1,2})[./]\s?(\d{4})")  # 30.6.2024, 30/06/2024


def stored_clusters(job: Path) -> list[dict[str, Any]]:
    """Clusters of a stored merge (id, topic, canonical, format, part, members), [] if not merged yet. A merge stores
    each cluster's id (assign_ids)."""
    m = Store(job / "results" / "merge.jsonl").result("ALL")
    return [dict(c) for c in m["clusters"]] if m else []


def assign_ids(clusters: list[dict[str, Any]], old: list[dict[str, Any]]) -> None:
    """Give every new cluster an id (in place): the id of the old cluster with the same canonical question or, else,
    with the largest member overlap (shared members / all members >= 0.5, each old id once), so a re-merge keeps the ids that exam_refs
    ("#c...") and Anki guids use; otherwise "c" + 10 hex digits of the canonical (unique within the merge)."""
    used: set[str] = set()
    by_canon = {norm(c["canonical"]): c["id"] for c in old}
    for c in clusters:
        cid = by_canon.get(norm(c["canonical"]))
        if cid and cid not in used:
            c["id"] = cid
            used.add(cid)
    pairs = []
    for i, c in enumerate(clusters):
        if c.get("id"):
            continue
        a = set(c["members"])
        for o in old:
            b = set(o["members"])
            j = len(a & b) / len(a | b) if a | b else 0.0
            if j >= 0.5:
                pairs.append((-j, i, o["id"]))
    for _, i, oid in sorted(pairs):
        if not clusters[i].get("id") and oid not in used:
            clusters[i]["id"] = oid
            used.add(oid)
    for c in clusters:
        if not c.get("id"):
            base = cid = "c" + short_hash(norm(c["canonical"]))
            n = 1
            while cid in used:
                n += 1
                cid = f"{base}-{n}"
            c["id"] = cid
            used.add(cid)


def split_reports(text: str, pattern: str) -> list[str]:
    text = PAGE_FOOTER.sub("", text)
    starts = [m.start() for m in re.finditer(pattern, text)]
    if not starts:
        return [text.strip()] if text.strip() else []
    return [r for r in (text[a:b].strip(" \t\n-") for a, b in zip(starts, starts[1:] + [len(text)])) if r]


TASK_EXTRACT = """Task: prepare ONE exam report: list every exam question it mentions, one by one.
- question: the question in clean, complete exam form (typos corrected, keywords for one question written out as a
  question: "mitosis/meiosis" -> "How do mitosis and meiosis differ?"). Invent nothing that is not meant.
- quote: the VERBATIM piece of the report the question comes from (exactly as there, typos included; at least 3
  words, or the whole line if it is shorter).
- format: how the question was asked ("open", "sc", "mc", "order", ... see the list below; "unknown" if not
  recognisable). "Tick the correct answers" with several correct = mc, with one correct = sc.
- points: points stated, else 0. n_options / n_correct: stated number of answer options / correct ones, else 0.
- options: answer options stated (verbatim), else []. marked_correct: the options or answers the report gives as
  correct (often wrong! only copy them, do not judge), else [].
- part: exam part/lecturer, if named ("Alice", "Part 2", "Block B"), else "". Section headings like "SC/MC
  questions" or "Open questions" are no part but decide the format (for "SC/MC" the more likely one).
- topic_only: true if only a topic is named, no question ("Plate tectonics", "questions on isotopes").
- notes: further hints about the question (e.g. "chart shown", "calculation"), else "".
Questions the report mentions only in general ("only old questions") are not invented. exam_date = date of the exam
as YYYY-MM-DD if recognisable, else "". No questions recognisable: questions = []."""

TASK_MERGE = """Task: you get ALL exam questions from all exam reports of the course (each with id, year, format, exam
part). Group questions that test the same knowledge (the same question, other wording, a keyword instead of a
question, a sub-question of the same task) into clusters.
- Every question id belongs to EXACTLY ONE cluster (single questions form a cluster with one member).
- canonical: the best, complete wording of the question in exam style. Different clusters have different canonicals.
- format: the format the question was mostly asked in (from the list below, "unknown" if unclear).
- topic: short topic keyword (2-4 words), consistent across all clusters so that the same topics stand together
  (e.g. "Basic terms", "Cell division", "Optics").
- part: exam part/lecturer, if the members name one, else "".
- members: the question ids.
NOT a cluster: different facts on the same topic (the cause of one revolution vs. the cause of another), a different
direction of thought (definition vs. cause). When in doubt, keep them apart."""

TASK_ANSWER = """Task: answer ONE past exam question (a cluster from several reports) the way the exam expects it, and
say where the material is in the lecture documents.
- The answers or marked options in the reports are often WRONG: never copy them unchecked. What counts are the
  lecture documents (index below) and established subject knowledge.
- question: the question as a complete exam question in the best fitting allowed format (preferably the exam's
  format). Keep known options and, where needed, add plausible wrong ones; if the format is unknown or not allowed,
  take the best fitting allowed one. exam_ref = one of the cluster's verbatim quotes.
- refs: the lecture pages that contain the answer (ids exactly as in the index, e.g. "Lecture01:p12"; 1-5, the most
  important first).
- covered: true if the lecture documents contain the answer; false if the topic is in none of the available
  lectures - then answer from established subject knowledge, refs = [] and coverage_note says what is missing
  (these questions are answered again once more lectures are summarized).
- coverage_note: briefly, what the documents say about it or what is missing; name contradictions to the answers in
  the reports."""


class PastExamsJob:
    kind = "past_exams"

    def __init__(self, course: "Course", job: Path):
        self.course, self.dir = course, job
        self.cfg = cfg = course.job_config(job)
        self.id = job_id(job)
        self.anki_id = cfg.get("anki_id") or f"{course.dir.name}-{self.id}"
        self.word = cfg["page_word"]
        paths = paths_of(cfg.get("collection") or cfg.get("past_exams"), course.dir)
        if not paths:
            raise SystemExit("past exams job: set past_exams in course.json or collection in job.json")
        self.collection = "\n".join(read_text(p) for p in paths).strip()
        self.reports = self.load_reports(cfg.get("split") or SPLIT)
        self.formats, self.format_weights, self.format_guidance = course.allowed_formats(cfg)
        self.format_registry = dict(course.formats)                 # every format, this job's settings applied
        self.spec = QuestionSpec(self.formats, guidance=self.format_guidance, exams=self.collection,
                                 banned_refs=self.part_names())
        self.clusters = stored_clusters(job)
        self.extract_formats = list(dict.fromkeys(list(self.format_registry) + ["unknown"]))
        self.lecture_index, self.refs = self.load_lecture_index()
        self.dry_run = False                                         # set by `deck --dry-run`: write no media
        for fn in course.hooks("pages", self.kind):     # on_pages(kind="past_exams"): after the reports are loaded
            fn(self)
        self.extra_units = [u for fn in course.hooks("units", self.kind) for u in fn(self)]

    def part_names(self) -> list[str]:
        """Exam parts/lecturers and their aliases (never an exam_ref or a quote on their own)."""
        alias = self.cfg.get("part_aliases") or {}
        return [*(self.cfg.get("parts") or []), *alias, *alias.values()]

    def arrange(self, q: dict[str, Any]) -> dict[str, Any]:
        """Display order of a question (formats.arrange with this job's anki_id). Returns q."""
        return arrange(q, self.anki_id)

    def title(self) -> str:
        return self.cfg.get("title") or f"Past exam questions {self.course.cfg['course']}"

    def load_reports(self, pattern: str) -> list[Unit]:
        units, seen = [], {}
        for i, text in enumerate(split_reports(self.collection, pattern), 1):
            head = text[:200]
            if m := DATE_ISO.search(head):
                y, mo, d = m.group(1), int(m.group(2)), int(m.group(3))
            elif m := DATE_DMY.search(head):
                y, mo, d = m.group(3), int(m.group(2)), int(m.group(1))
            base = f"e{y}-{mo:02d}-{d:02d}" if m else f"r{i:02d}"
            seen[base] = seen.get(base, 0) + 1
            uid = base if seen[base] == 1 else f"{base}-{seen[base]}"
            first = " ".join(text.splitlines()[0].split())[:70]
            units.append(Unit(uid, {"text": text, "year": int(y) if m else 0, "kind": "report"},
                              label=f"{uid}: {first}"))
        if not units:
            raise SystemExit("the past-exam collection is empty")
        return units

    def load_lecture_index(self) -> tuple[str, dict[str, dict[str, Any]]]:
        """Compact index of all page summaries of the course's lecture jobs (summary view: context/review applied)."""
        lines, refs = [], {}
        for job in self.course.jobs("lecture"):
            rel = job.relative_to(self.course.dir / "jobs").as_posix()
            word = self.course.job_config(job)["page_word"]
            s, c, rv = (Store(job / "results" / f"{n}.jsonl") for n in ("summarize", "context", "review_summary"))
            for uid in sorted(s.data, key=lambda x: (re.sub(r"-?p\d+$", "", x), int(re.findall(r"\d+", x)[-1]))):
                # the same rule as the lecture's own summary view (summary.summary_layers)
                _, r, v = summary_layers(s.result(uid), c.data.get(uid), rv.data.get(uid))
                if r and r["verdict"] == "edit":
                    v.update({k: r[k] for k in CONTENT_KEYS})
                if v.get("kind") in ("title", "organisational"):
                    continue
                ref = f"{rel}:{uid}"
                m = re.fullmatch(r"(?:(.+)-)?p(\d+)", uid)
                refs[ref] = {"job": job, "uid": uid, "human": f"{rel} {word} {int(m.group(2))}" if m else ref,
                             "title": v["title"], "time": layers_time(s.data[uid], c.data.get(uid), rv.data.get(uid))}
                kp = "; ".join(v.get("key_points", []))
                terms = ", ".join(t["term"] for t in v.get("terms", []))
                lines.append(f"{ref} · {v['title']} · {kp[:400]}" + (f" · terms: {terms[:200]}" if terms else ""))
        head = (f"Index of the lecture documents ({len(lines)} pages from "
                f"{len({r['job'] for r in refs.values()})} lecture(s); id · title · key points · terms):\n")
        return head + ("\n".join(lines) if lines else "(no lecture summarized yet)"), refs

    # -- project ----------------------------------------------------------------------------------------------------
    def project(self) -> ExamProject:
        cfg = self.cfg
        self.primer = (f"You are {cfg['expert']} and prepare the past exam questions of the course "
                       f"{self.course.cfg['course']} for {cfg['audience']}. The collection consists of past exam "
                       "papers or recollections of past exams (possibly incomplete or wrong, "
                       f"from different years and lecturers). Write in {cfg['language']}.")
        fmts = ", ".join(f'"{n}" ({f.title})' for n, f in self.format_registry.items())
        Q = self.spec.schema
        extract_schema = obj({"exam_date": STR, "questions": arr(obj({
            "question": STR, "quote": STR, "format": {"type": "string", "enum": self.extract_formats}, "points": INT,
            "n_options": INT, "n_correct": INT, "options": arr(STR), "marked_correct": arr(STR), "part": STR,
            "topic_only": BOOL, "notes": STR}))})
        self.answer_schema = obj({"covered": BOOL, "refs": arr(STR), "coverage_note": STR, "question": Q})
        cl_units = [Unit(c["id"], {"kind": "cluster", **c}, label=f"{c['id']}: {c['canonical'][:60]}")
                    for c in self.clusters]
        rounds = [
            # depends: the report text (report ids are positional; a newer collection shifts them)
            Round("extract", TASK_EXTRACT + f"\n\nFormats: {fmts}.", extract_schema, self.user_extract,
                  self.check_extract, model=OPUS, with_index=False, select=lambda p: [u.id for u in self.reports],
                  depends=lambda p, u: u.data["text"], summary=lambda u, d: f"{len(d['questions'])} questions"),
            Round("answer", TASK_ANSWER + "\n\n" + self.spec.doc(), self.answer_schema, self.user_answer,
                  self.check_answer, model=OPUS, select=lambda p: [c["id"] for c in self.clusters],
                  depends=lambda p, u: self.cluster_dep(u.id),
                  summary=lambda u, d: ("" if d["covered"] else "[not in the lectures] ")
                  + f"{d['question']['format']}: {d['question']['answer'][:60]} · {', '.join(d['refs'][:2])}"),
        ]
        index = (lambda p: self.lecture_index + self.catalogue_note())
        parts: dict[str, tuple[str, Any]] = {"answer": (self.primer, index)}
        self.full = ["extract", "merge", "answer"]
        last: dict[Any, str] = {}
        for spec in self.course.extra_rounds(self.kind):
            r = spec["round"](self) if not isinstance(spec["round"], Round) else spec["round"]
            if r is None:
                continue
            rounds.append(r)
            pr = spec["primer"]
            parts[r.name] = (pr(self) if callable(pr) else self.primer if pr in ("summary", "quiz") else pr,
                             spec["index"](self) if spec["index"] else None)
            if spec["in_full"]:
                anchor = last.get(spec["after"], spec["after"])
                self.full.insert(self.full.index(anchor) + 1 if anchor in self.full else len(self.full), r.name)
                last[spec["after"]] = r.name
        # answer's prompt version leaves out the lecture index (it grows with every summarized lecture; `reanswer`
        # redoes the clusters no lecture covered)
        p = ExamProject(self.dir, self.reports + cl_units + self.extra_units, self.primer, rounds, build=self.build,
                        description=f"{self.course.cfg['course']} · {self.id} (past exam catalogue)",
                        parts=parts, singles=["merge"], versions={"answer": None})
        p.job = self
        self.p = p
        return p

    def catalogue_note(self) -> str:
        return ""

    def commands(self) -> dict[str, Any]:
        cmds = {"merge": self.cmd_merge, "reanswer": self.cmd_reanswer, "full": self.cmd_full, "all": self.cmd_full}
        for name, fn in self.course.job_commands(self.kind).items():
            cmds[name] = (lambda f: (lambda p, a, c: f(self, p, a, c)))(fn)
            cmds[name].__doc__ = fn.__doc__
        return cmds

    # -- extract ----------------------------------------------------------------------------------------------------
    def user_extract(self, p: Project, u: Unit, ctx: dict[str, Any]) -> str:
        return f"Exam report {u.id}:\n<<<\n{u.data['text']}\n>>>"

    def check_extract(self, p: Project, u: Unit, d: dict[str, Any], ctx: dict[str, Any]) -> list[str]:
        pr, text = [], norm(u.data["text"])
        lines = text_lines(u.data["text"]) | {norm(x) for x in u.data["text"].splitlines()}
        banned = {norm(x) for x in self.part_names() if norm(x)}
        for i, q in enumerate(d["questions"], 1):
            if not q["question"].strip():
                pr.append(f"question {i}: question is empty")
            # the rule of the answer's exam_ref (formats.verbatim), here with 1-word lines (a topic "Isotopes")
            if not verbatim(q["quote"], text, lines, 1, banned):
                pr.append(f"question {i}: quote {q['quote']!r} is not a verbatim piece of the report (3+ words or a "
                          "whole line, not just a lecturer's name) - copy it exactly")
            bad = [x for x in q["marked_correct"] if q["options"] and x not in q["options"]]
            if bad:
                pr.append(f"question {i}: marked_correct {bad} must be among options (or options empty)")
        if d["exam_date"] and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", d["exam_date"]):
            pr.append("exam_date must be YYYY-MM-DD or empty")
        return pr

    def extracted(self, p: Project) -> dict[str, dict[str, Any]]:
        out = {}
        for u in self.reports:
            r = p.result("extract", u.id)
            for i, q in enumerate((r or {}).get("questions", []), 1):
                out[f"{u.id}-q{i}"] = {**q, "report": u.id, "year": u.data["year"]}
        return out

    # -- merge: one call over all extracted questions (results/merge.jsonl, id "ALL") --------------------------------
    def cmd_merge(self, p: Project, args: Any, client: Any) -> None:
        """one call: cluster all extracted questions (canonical question, topic, members)"""
        store = Store(p.results_dir / "merge.jsonl")
        if "ALL" in store and not args.force:
            print("merge already stored (use --force to redo)")
            return
        qs = self.extracted(p)
        missing = [u.id for u in self.reports if not p.result("extract", u.id)]
        if missing:
            print(f"warning: {len(missing)} report(s) not extracted yet: {', '.join(missing)}")
        fmts = ", ".join(f'"{n}"' for n in self.extract_formats)
        text = f"{len(qs)} questions (id [year] (format, part) question | options):\n" + "\n".join(
            f"{k} [{q['year']}] ({q['format']}{', ' + q['part'] if q['part'] else ''}) {q['question']}"
            + (f" | options: {'; '.join(q['options'])}" if q["options"] else "") for k, q in qs.items())
        system = self.primer + "\n\n" + TASK_MERGE + f"\n\nFormats: {fmts}."
        schema = obj({"clusters": arr(obj({"topic": STR, "canonical": STR, "format": {"type": "string",
                     "enum": self.extract_formats}, "part": STR, "members": arr(STR)}))})
        if args.dry_run:
            print(system, "\n", "=" * 70, "\n", text[:4000], f"\n... ({len(text)} chars)")
            return

        def check(d: dict[str, Any]) -> list[str]:
            pr, seen, canon = [], {}, set()
            for c in d["clusters"]:
                if not c["members"] or not c["canonical"].strip():
                    pr.append(f"cluster {c['canonical'][:40]!r}: needs canonical and members")
                if norm(c["canonical"]) in canon:
                    pr.append(f"two clusters have the canonical {c['canonical'][:60]!r} - merge them or reword one")
                canon.add(norm(c["canonical"]))
                for m in c["members"]:
                    if m not in qs:
                        pr.append(f"unknown question id {m}")
                    if m in seen:
                        pr.append(f"question {m} is in more than one cluster")
                    seen[m] = 1
            left = [k for k in qs if k not in seen]
            if left:
                pr.append(f"{len(left)} question id(s) in no cluster: {', '.join(left[:30])} - every id must be in one")
            return pr

        data, meta = Caller(client, pick_model(args, OPUS), args.effort, use_fallback=not args.no_fallback).run(
            system, text, schema, check, 64000)
        data["inputs"] = {k: q["question"] for k, q in qs.items()}                # to detect a stale merge
        assign_ids(data["clusters"], stored_clusters(self.dir))                    # stable ids across re-merges
        store.add("ALL", data, meta)
        print(f"merge: {len(qs)} questions -> {len(data['clusters'])} clusters; tokens {meta['tokens']}")
        print("run `run answer` next (re-open the job so the clusters become units)")

    # -- answer -----------------------------------------------------------------------------------------------------
    def members(self, p: Project, cid: str) -> list[dict[str, Any]]:
        qs = self.extracted(p)
        c = p.units[cid].data
        return [{**qs[m], "qid": m} for m in c["members"] if m in qs]

    def cluster_dep(self, cid: str) -> Any:
        c = self.p.units[cid].data
        return {"canonical": c["canonical"], "format": c["format"],
                "members": [(m["qid"], m["question"]) for m in self.members(self.p, cid)]}

    def user_answer(self, p: Project, u: Unit, ctx: dict[str, Any]) -> str:
        c = u.data
        ms = self.members(p, u.id)
        years = sorted({m["year"] for m in ms if m["year"]})
        var = "\n".join(
            f"- [{m['year']}{', ' + m['part'] if m['part'] else ''}; {m['format']}"
            + (f", {m['points']} pts" if m["points"] else "") + f"] {m['question']}  (quote: \"{m['quote']}\")"
            + (f"\n  options: {'; '.join(m['options'])}" if m["options"] else "")
            + (f"\n  given as correct in the report (unchecked): {'; '.join(m['marked_correct'])}" if m["marked_correct"] else "")
            + (f"\n  note: {m['notes']}" if m["notes"] else "") for m in ms)
        return (f"Past exam question (cluster {u.id}, asked {len({m['report'] for m in ms})}×, years {', '.join(map(str, years))}):\n"
                f"{c['canonical']}\nFormat in the exam: {c['format']}; topic: {c['topic']}\n\nVariants from the reports:\n{var}")

    def check_answer(self, p: Project, u: Unit, d: dict[str, Any], ctx: dict[str, Any]) -> list[str]:
        quotes = {norm(m["quote"]) for m in self.members(p, u.id) if norm(m["quote"])}   # checked by extract
        pr = self.spec.check(d["question"], "question", also=quotes)
        bad = [r for r in d["refs"] if r not in self.refs]
        if bad:
            pr.append(f"refs {bad} are not ids of the lecture index (copy them exactly, e.g. 'Lecture01:p12')")
        if d["covered"] and not d["refs"]:
            pr.append("covered is true but refs is empty - name the pages, or set covered=false")
        if not d["covered"] and not d["coverage_note"].strip():
            pr.append("covered is false - say in coverage_note what is missing")
        if len(d["refs"]) > 5:
            pr.append("at most 5 refs")
        return pr

    def cmd_reanswer(self, p: Project, args: Any, client: Any) -> None:
        """re-answer the clusters marked covered=false (after more lectures were summarized)"""
        ids = [c["id"] for c in self.clusters if (a := p.result("answer", c["id"])) and not a["covered"]]
        print(f"{len(ids)} cluster(s) not covered by the lectures so far")
        if ids:
            p.run_round("answer", args, client, ids=ids, force=True)

    def cmd_full(self, p: Project, args: Any, client: Any) -> None:
        """extract -> merge -> answer -> build (+ the course's past exam rounds)"""
        first = p                             # the project the command line holds: it sets the exit status
        failed = total = 0                    # failed extracts (they block the merge); everything that failed
        for step in self.full:
            if step == "merge":
                if failed:
                    print(f"{failed} unit(s) failed - re-run `full`; merge skipped")
                elif args.limit or args.id:           # a merge over part of the reports would pass as complete
                    print("merge skipped: --limit/--id ran only part of the reports (run `full` without them)")
                elif not self.clusters or args.force or self.merge_stale(p):
                    stored = "ALL" in Store(p.results_dir / "merge.jsonl")
                    if stored and not self.clusters and not args.force and not self.merge_stale(p):
                        print("merge stored with 0 clusters and the extracted questions did not change - nothing to merge")
                        continue
                    # no merge yet, or the extracted questions changed (also after an empty merge): merge again -
                    # forced for the merge only, not for answer (unchanged clusters keep their answers)
                    try:
                        self.cmd_merge(p, with_force(args) if stored else args, client)
                    except Exception as e:  # noqa: BLE001 - report; answer and build go on with the stored clusters
                        total += 1
                        print(f"\nFAILED  merge: {' '.join(str(e).split())[:300]}\n"
                              "        answer and build use the clusters stored so far; retry with `full`", flush=True)
                        continue
                    if not args.dry_run:
                        self.clusters = stored_clusters(self.dir)
                        total += p.failed
                        p = self.project()
            elif step in p.rounds:
                if p.rounds[step].optional and step not in args.with_rounds:
                    continue
                if step == "answer" and not self.clusters:
                    continue
                n = p.run_round(step, args, client)
                failed += n if step == "extract" else 0
        if not args.dry_run:
            p.build()
        total += p.failed
        if total and not args.dry_run:
            print(f"\nNOT COMPLETE: {total} unit(s)/step(s) failed or were not run"
                  + (f" ({p.stopped})" if p.stopped else "") + " - the catalogue is partial; re-run `full`.")
        first.failed = total

    def merge_stale(self, p: Project) -> bool:
        m = Store(p.results_dir / "merge.jsonl").result("ALL")
        return bool(m) and {k: q["question"] for k, q in self.extracted(p).items()} != m.get("inputs")

    def status_extra(self, p: Project) -> None:
        m = Store(p.results_dir / "merge.jsonl").result("ALL")
        if m:
            if self.merge_stale(p):
                print("  merge: the extracted questions changed since the merge - re-run `merge --force`")
            unc = sum(1 for c in self.clusters if (a := p.result("answer", c["id"])) and not a["covered"])
            print(f"  clusters: {len(self.clusters)}, answered {sum(1 for c in self.clusters if p.result('answer', c['id']))}, "
                  f"not covered by the lectures: {unc} (`reanswer` after more lectures are summarized)")
            old = self.resummarized(p)
            if old:
                print(f"  answer: {len(old)} covered answer(s) cite pages whose summary changed after the answer "
                      f"({', '.join(old[:8])}{' ...' if len(old) > 8 else ''}) - check them, or "
                      "`run answer --force --id <cluster>`")

    def resummarized(self, p: Project) -> list[str]:
        """Clusters whose covered answer cites a lecture page whose summary changed after the answer (only flagged in
        status: answer does not depend on the lecture summaries, which grow with every summarized lecture)."""
        out = []
        for c in self.clusters:
            a, line = p.result("answer", c["id"]), p.stores["answer"].data.get(c["id"], {})
            if a and a["covered"] and line.get("time") and any(
                    self.refs[r]["time"] > line["time"] for r in a["refs"] if r in self.refs):
                out.append(c["id"])
        return out

    # -- build ------------------------------------------------------------------------------------------------------
    def views(self, p: Project) -> list[dict[str, Any]]:
        out = []
        for c in self.clusters:
            ms = self.members(p, c["id"])
            a = p.result("answer", c["id"])
            if a and p.dep_changed("answer", c["id"]):
                a = None
            v = {"id": c["id"], "topic": c["topic"] or "Other", "canonical": c["canonical"], "format": c["format"],
                 "part": self.part(c, ms, a), "count": len({m["report"] for m in ms}),
                 "years": sorted({m["year"] for m in ms if m["year"]}),
                 "variants": list(dict.fromkeys(m["question"] for m in ms)), "answered": bool(a),
                 "covered": bool(a and a["covered"]), "coverage_note": a["coverage_note"] if a else "",
                 "refs": [self.refs[r] for r in (a["refs"] if a else []) if r in self.refs]}
            if a:
                q = {**normalize(a["question"]), "qid": c["id"]}
                self.arrange(q)
                v["question"] = q
            out.append(v)
        tot: dict[str, int] = {}
        for v in out:
            tot[v["topic"]] = tot.get(v["topic"], 0) + v["count"]
        out.sort(key=lambda v: (-tot[v["topic"]], v["topic"], -v["count"], v["canonical"]))
        return out

    def part_votes(self, name: str) -> list[str]:
        """Parts named by one extracted/merged part field, spelled as in course.json parts, aliases looked up
        case-insensitively (course.json part_aliases: "ALICE", "Alyce" ...). Split on "/" only when every piece is a
        part or alias ("Alice/ Bob:" -> Part A); otherwise the whole field is one vote ("Lab (Alice/Bob)",
        "Theory/Methods"). Each part counts once per field. A piece that is no part or alias as written is retried
        without leading/trailing titles and joiners (formats.NAME_FILLERS): "Prof. Alice:" -> Alice."""
        parts = self.cfg.get("parts") or []
        canon = {norm(x): x for x in parts}
        alias = {norm(k): v for k, v in (self.cfg.get("part_aliases") or {}).items()}

        def lookup(n: str) -> str | None:
            if n in alias:
                return canon.get(norm(alias[n])) or alias[n]
            return canon.get(n)

        def known(x: str) -> str | None:
            toks = norm(x).split()
            hit = lookup(" ".join(toks))
            if hit is None:
                while toks and toks[0] in NAME_FILLERS:
                    toks.pop(0)
                while toks and toks[-1] in NAME_FILLERS:
                    toks.pop()
                hit = lookup(" ".join(toks)) if toks else None
            return hit

        if not norm(name):
            return []
        whole = known(name)
        pieces = [x for x in name.split("/") if norm(x)]
        if whole is None and len(pieces) > 1 and all(known(x) is not None for x in pieces):
            return list(dict.fromkeys(known(x) for x in pieces))
        if whole is not None:
            return [whole]
        v = name.strip(" \t:;,.-")
        return [canon.get(norm(v), v)]

    def pick_part(self, votes: list[str]) -> str:
        """Most frequent; ties go to the earlier part in course.json parts, then alphabetical (deterministic)."""
        if not votes:
            return ""
        parts = self.cfg.get("parts") or []
        cnt = Counter(votes)
        best = max(cnt.values())
        return min((x for x in cnt if cnt[x] == best), key=lambda x: (parts.index(x) if x in parts else len(parts), x))

    def part(self, c: dict[str, Any], ms: list[dict[str, Any]], a: dict[str, Any] | None) -> str:
        """Exam part of a cluster: the named one (course.json part_aliases maps old names, e.g. Alice -> Part A), else
        from the job tags of the answer's refs (only tags listed in course.json `parts`, e.g. lecture jobs tagged
        "Part A")."""
        named = [v for x in [c.get("part", "")] + [m.get("part", "") for m in ms] if x for v in self.part_votes(x)]
        if named:
            return self.pick_part(named)
        parts = self.cfg.get("parts") or []
        if not parts or not a:
            return ""
        tags = [t for r in a["refs"] if r in self.refs
                for t in self.course.job_config(self.refs[r]["job"]).get("tags") or [] if t in parts]
        return self.pick_part(tags)

    def years_text(self, v: dict[str, Any]) -> str:
        y = v["years"]
        return "" if not y else (str(y[0]) if len(y) == 1 else f"{y[0]}–{y[-1]}")

    def card_views(self, views: list[dict[str, Any]]) -> list[dict[str, Any]]:
        from .pages import page_png
        out = []
        for v in views:
            if "question" not in v:
                continue
            png = None
            for r in v["refs"]:
                if (png := page_png(r["job"], r["uid"])):
                    break
            src = (f"Past exam · asked {v['count']}×" + (f" ({self.years_text(v)})" if v["years"] else "") + " · "
                   + ("; ".join(r["human"] for r in v["refs"]) if v["covered"] else "not in the lecture documents"))
            q = dict(v["question"])
            q["tags"] = ([f"{v['count']}x"] + ([] if v["covered"] else ["not_covered"])
                         + ([v["part"]] if v["part"] else []))
            out.append({"id": v["id"], "page": 0, "page_tag": "past_exams", "title": v["topic"],
                        "png": str(png) if png else "", "questions": [q], "source_line": src, "tags": []})
        return out

    def deck_notes(self, p: Project, views: list[dict[str, Any]] | None = None) -> tuple[list[Any], list[str]]:
        from .render_anki import question_notes
        cv = self.card_views(views if views is not None else self.views(p))
        notes, media = question_notes(cv, self.anki_id, self.title(), self.word, self.format_registry,
                                      self.dir / "cache" / "anki", list(self.cfg.get("tags") or []),
                                      write_media=not self.dry_run)
        for fn in self.course.hooks("notes", self.kind):
            n, m = fn(self, p)
            notes += n
            media += m
        return notes, media

    def build(self, p: Project) -> None:
        out = p.output_dir
        views = self.views(p)
        with (out / "past_exams.jsonl").open("w", encoding="utf-8") as f:
            for v in views:
                row = {k: v[k] for k in ("id", "topic", "canonical", "format", "part", "count", "years", "variants",
                                         "covered", "coverage_note")}
                row["refs"] = [r["human"] for r in v["refs"]]
                row["question"] = {k: v["question"].get(k) for k in self.spec.props} if "question" in v else None
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
        md = [f"# {self.title()}", ""]
        topic = None
        for v in views:
            if v["topic"] != topic:
                topic = v["topic"]
                md += [f"## {topic}", ""]
            md += [f"### {v['canonical']} ({v['count']}×{', ' + self.years_text(v) if v['years'] else ''})", ""]
            md += [f"- Variant: {x}" for x in v["variants"] if x != v["canonical"]] + [""]
            if "question" in v:
                md += question_md(v["question"], self.format_registry)
                md += ["Source: " + ("; ".join(r["human"] for r in v["refs"]) if v["covered"]
                                     else f"**not in the lecture documents** – {v['coverage_note']}"), ""]
        (out / "PastExams.md").write_text("\n".join(md) + "\n", encoding="utf-8")
        from .render_past_exams import make_catalogue_pdf
        make_catalogue_pdf(out / "PastExamCatalogue.pdf", views, self.title(), self.format_registry, self.years_text)
        from .render_anki import write_apkg
        cv = self.card_views(views)
        notes, media = self.deck_notes(p, views)
        apkg = out / f"{safe(self.title())}.apkg"
        if notes:
            write_apkg(apkg, [(self.title(), f"ExamPrep past_exams {self.anki_id}", notes)], media)
        elif apkg.exists():                                # from an earlier build: output/ must stay reproducible
            apkg.unlink()
            print(f"       removed {apkg.name} (no notes)")
        write_changelog(out / "changelog.md", [
            {"unit": v["id"], "label": v["canonical"][:60], "field": "covered", "old": None, "new": None,
             "source": "answer", "reason": f"not in the lecture documents: {v['coverage_note']}"}
            for v in views if v["answered"] and not v["covered"]], title="Past exam questions: open points")
        for fn in self.course.hooks("build", self.kind):
            fn(self, p)
        ext = sum(1 for u in self.reports if p.result("extract", u.id))
        print(f"build: {ext}/{len(self.reports)} reports extracted, {len(self.extracted(p))} questions, "
              f"{len(views)} clusters, {sum(v['answered'] for v in views)} answered "
              f"({sum(v['answered'] and not v['covered'] for v in views)} not covered by the lectures); "
              f"{len(cv)} Anki notes -> {out}/")
