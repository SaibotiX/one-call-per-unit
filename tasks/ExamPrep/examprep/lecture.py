"""A lecture job: one lecture (one PDF, or several PDFs) -> summaries + exam questions -> Summary.pdf, Test.pdf,
Anki deck. Summary and quiz rounds share one Project (one results/ folder)."""

from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable

from .common import LETTERS, paths_of, read_text, safe
from .formats import CLOZE_MARK, Format, arrange, normalize
from .pages import load_page_units, select_pages
from .quiz import QuizPart
from .summary import CONTENT_KEYS, SummaryPart
from unitpipe import DEFAULT_MODEL, Project, Round, Unit, job_id, short_hash, write_changelog
from pdfpages import page_blocks as _page_blocks

if TYPE_CHECKING:
    from .course import Course

FULL = ["summarize", "context", "review_summary", "overview", "generate", "review_quiz", "dedup"]
ONE_CALL = ("overview", "dedup")
QUESTION_KEYS = ["format", "question", "points", "options", "order_items", "grading", "blanks", "labels", "answer",
                 "explanation", "exam_ref", "basis", "calc", "figure"]      # questions.jsonl fields of course views


def with_force(args: Any) -> Any:
    """A copy of the command-line args with force=True (for one step, without forcing the steps after it)."""
    return argparse.Namespace(**{**vars(args), "force": True})


class ExamProject(Project):
    """A Project whose rounds may have their own primer and index (summary rounds vs quiz rounds), and whose status
    also reports the one-call commands (overview, dedup, merge).

    versions = {round: stable_index}: the prompt version of these rounds hashes primer, task, schema, model and only
    the stable part of the index (page ids, PDF titles, exam text, catalogue ids - not the summary titles that change
    with every summarize run; None = no index)."""

    def __init__(self, *a: Any, parts: dict[str, tuple[str, Callable[[Project], str] | None]] | None = None,
                 singles: list[str] | None = None,
                 versions: dict[str, Callable[[Project], str] | None] | None = None,
                 **kw: Any):
        super().__init__(*a, **kw)
        self.parts = parts or {}
        self.singles = singles or []
        self.versions = versions or {}
        self.job: Any = None

    def prompt_version(self, name: str, model: str = "") -> str:
        if name not in self.versions:
            return super().prompt_version(name, model)
        r = self.rounds[name]
        primer = self.parts.get(name, (self.primer, None))[0]
        stable = self.versions[name]
        return short_hash("\n".join(["examprep prompt", primer.strip(), r.task.strip(),
                                     stable(self).strip() if r.with_index and stable else "",
                                     json.dumps(r.schema, sort_keys=True, ensure_ascii=False),
                                     model or r.model or DEFAULT_MODEL]))

    def stale(self, name: str, model: str = "") -> list[str]:
        if name not in self.versions:
            return super().stale(name, model)
        version = self.prompt_version(name, model)
        st = self.stores[name]
        return [u for u in st.data if u in self.units
                and (st.data[u].get("prompt") != version or self.dep_changed(name, u) is not False)]

    def system_prompt(self, r: Round) -> str:
        primer, index = self.parts.get(r.name, (self.primer, self._index))
        out = [primer.strip(), r.task.strip()]
        if r.with_index and index:
            out.append(index(self).strip())
        return "\n\n".join(x for x in out if x)

    def status(self) -> None:
        super().status()
        from unitpipe import Store
        for name in self.singles:
            st = Store(self.results_dir / f"{name}.jsonl")
            state = self.job.single_state(self, name) if self.job and hasattr(self.job, "single_state") else None
            msg = state[1] if state else ("stored" if "ALL" in st else "not run yet")
            print(f"  {name:<20} {msg}   (results/{name}.jsonl, one call)")
        if self.job and hasattr(self.job, "status_extra"):
            self.job.status_extra(self)


class LectureJob:
    kind = "lecture"

    def __init__(self, course: "Course", job: Path):
        self.course, self.dir = course, job
        self.cfg = course.job_config(job)
        cfg = self.cfg
        self.word = cfg["page_word"]
        self.id = job_id(job)
        self.anki_id = cfg.get("anki_id") or f"{course.dir.name}-{self.id}"
        self.dry_run = False                                         # set by `deck --dry-run`: write no media
        self.page_units = cfg.get("page_units", True) is not False
        if not self.page_units and (cfg.get("summaries", True) or cfg.get("quiz", True)):
            raise SystemExit(f"job {self.id}: page_units false needs summaries false and quiz false (the shared rounds "
                             "work on the pages)")
        all_pages = load_page_units(job, self.word, render=self.page_units)
        skip = set(select_pages(cfg.get("skip_pages") or [], all_pages))
        self.pages = [u for u in all_pages if u.id not in skip]
        self.page_ids = [u.id for u in self.pages]
        self.multi = any(u.data["doc"] for u in all_pages)          # several PDFs: ids <slug>-p01
        self.quiz_skip = set(select_pages(cfg.get("quiz_skip_pages") or [], self.pages))
        self.page_tags: dict[str, list[str]] = {}
        for tag, sel in (cfg.get("page_tags") or {}).items():
            for uid in select_pages(sel, self.pages):
                self.page_tags.setdefault(uid, []).append(tag)
        self.chapters = [{**c, "pages": select_pages(c.get("pages", []), self.pages)} for c in cfg.get("chapters") or []]
        self.tags = list(cfg.get("tags") or [])
        # formats allowed in this course (course.json "formats"), with the course's overrides
        self.formats, self.format_weights, self.format_guidance = course.allowed_formats(cfg)
        self.format_registry = dict(course.formats)                 # every format, this job's settings applied
        self.exams = "\n".join(t for p in paths_of(cfg.get("past_exams"), course.dir) if (t := read_text(p))).strip()
        self.exam_info = "\n".join(t for p in paths_of(cfg.get("exam_info"), course.dir) if (t := read_text(p))).strip()
        fig = cfg.get("figures") or []
        self.figure_types = list(fig.get("types", []) if isinstance(fig, dict) else fig)
        self.catalogue = course.catalogue() if cfg.get("past_exam_catalogue") else {}
        for fn in course.hooks("pages", self.kind):     # rewrite page data / job.cfg before the rounds are built
            fn(self)
        self.extra_units = [u for fn in course.hooks("units", self.kind) for u in fn(self)]
        self._max_pages: dict[str, int] = {}
        for sel, n in (cfg.get("max_questions_pages") or {}).items():
            self._max_pages.update({uid: int(n) for uid in select_pages(sel, self.pages)})
        self.summary = SummaryPart(self) if cfg.get("summaries", True) else None
        self.quiz = QuizPart(self) if cfg.get("quiz", True) else None
        self.summary_primer = self.summary.primer if self.summary else ""
        self.quiz_primer = self.quiz.primer if self.quiz else ""

    # -- helpers for rounds (also for course pipelines) -----------------------------------------------------------------
    def localize(self, s: str) -> str:
        """Prompts are written with 'slide'; jobs on other documents say their page_word (default 'page') instead,
        'Slide' capitalized. Texts from course.json/job.json (`material`, `exam_info`, `exam_style`, `expert`, ...)
        keep their own wording ("two slides per page")."""
        if self.word == "slide":
            return s
        own = (self.cfg.get(k) for k in ("material", "expert", "audience", "summary_focus", "exam_style"))
        keep = [t for t in (*own, getattr(self, "exam_info", "")) if isinstance(t, str) and t and "lide" in t]
        for i, t in enumerate(sorted(keep, key=len, reverse=True)):
            s = s.replace(t, f"\x00{i}\x00")
        s = s.replace("slide", self.word).replace("Slide", self.word[:1].upper() + self.word[1:])
        for i, t in enumerate(sorted(keep, key=len, reverse=True)):
            s = s.replace(f"\x00{i}\x00", t)
        return s

    def part_names(self) -> list[str]:
        """Exam parts/lecturers and their aliases (never an exam_ref on their own)."""
        alias = self.cfg.get("part_aliases") or {}
        return [*(self.cfg.get("parts") or []), *alias, *alias.values()]

    def arrange(self, q: dict[str, Any]) -> dict[str, Any]:
        """Display order of a question (q needs qid, question, options, order_items): the same seeded shuffle as the
        job's own questions (formats.arrange with this job's anki_id). Returns q."""
        return arrange(q, self.anki_id)

    def question_view(self, vid: str, title: str, questions: list[dict[str, Any]], *, ref: str = "", page: int = 0,
                      tags: list[str] | None = None, png: str | None = None, source_line: str = "",
                      pages: list[str] | None = None, page_tag: str = "", **extra: Any) -> dict[str, Any]:
        """A view in the shape examprep's renderers expect (Test.pdf, Quiz.md, questions.jsonl, Anki), for
        course.add_question_views. questions: stored answer questions; each gets every field (normalize), qid
        "<vid>-q<n>" unless it has one, and the display order (arrange); vid must not end in -q<n> nor be a page id
        when qids come from it (and never a page id for Anki views). pages: the page ids it belongs to
        (place="pages" puts it after the last of them); page_tag: the Anki page tag (default vid)."""
        if re.search(r"-q\d+$", vid) or (vid in self.page_ids and not all(q.get("qid") for q in questions)):
            raise SystemExit(f"job {self.id}: question_view id {vid!r} ends in -q<n> or is a page id while questions "
                             "get their qids from it - qids (Anki guids) would collide with the page questions; use "
                             "another id (e.g. 'ch-' + id)")
        qs = [self.arrange({**normalize(q), "qid": q.get("qid") or f"{vid}-q{i}"}) for i, q in enumerate(questions, 1)]
        v = {"id": vid, "page": page, "ref": ref or title, "doc": "", "label": title, "png": png, "title": title,
             "tags": list(tags or []), "questions": qs, "changes": [], "dropped": [], "generated": True,
             "reviewed": False, "source_line": source_line or f"{title} · {self.source()}", "pages": list(pages or []),
             "page_tag": page_tag or vid}
        v.update(extra)
        return v

    def max_questions(self, u: Unit, default: int) -> tuple[int, str]:
        """(maximum, note for the model) of one page: course hook (add_max_questions) > max_questions_pages > default."""
        for fn in self.course.hooks("max_questions", self.kind):
            r = fn(self, u)
            if r is not None:
                return (int(r), "") if isinstance(r, int) else (int(r[0]), str(r[1]))
        return self._max_pages.get(u.id, default), ""

    def page_select(self, p: Project) -> list[str]:
        return list(self.page_ids)

    def unit_head(self, u: Unit) -> str:
        return f"{u.data['ref']} ({u.id})"

    def page_blocks(self, u: Unit, heading: str) -> list[dict[str, Any]]:
        return _page_blocks(u, heading)

    def neighbour_text(self, p: Project, u: Unit) -> str:
        ids = [x for x in self.page_ids if p.units[x].data["doc"] == u.data["doc"]]
        i = ids.index(u.id)
        parts = []
        for j, name in ((i - 1, "previous"), (i + 1, "next")):
            if 0 <= j < len(ids):
                n = p.units[ids[j]]
                parts.append(f"Text of the {name} {self.word} ({n.id}): {' '.join(n.data['text'].split())[:600] or '(no text)'}")
        return "\n".join(parts)

    def page_title(self, p: Project, uid: str) -> str:
        if self.summary:
            t = self.summary.view(p, uid).get("title")
            if t:
                return t
        return p.units[uid].data["title"]

    def title(self) -> str:
        if self.cfg.get("title"):
            return self.cfg["title"]
        files = sorted({u.data["file"] for u in self.pages})
        return Path(files[0]).stem if len(files) == 1 else self.dir.name

    def source(self) -> str:
        files = sorted({u.data["file"] for u in self.pages})
        return files[0] if len(files) == 1 else f"{len(files)} PDF files"

    # -- project --------------------------------------------------------------------------------------------------------
    def project(self) -> ExamProject:
        rounds: list[Round] = []
        parts: dict[str, tuple[str, Any]] = {}
        if self.summary:
            rounds += self.summary.rounds
            parts.update({r.name: (self.summary.primer, self.summary.index) for r in self.summary.rounds})
        if self.quiz:
            rounds += self.quiz.rounds
            parts.update({r.name: (self.quiz.primer, self.quiz.index) for r in self.quiz.rounds})
        self.full = [s for s in FULL if s in {r.name for r in rounds}
                     or (s == "overview" and self.summary) or (s == "dedup" and self.quiz)]
        versions: dict[str, Any] = {}
        if self.summary:
            versions.update({r.name: self.summary.index for r in self.summary.rounds})
        if self.quiz:
            versions.update({r.name: self.quiz.version_index for r in self.quiz.rounds})
        last: dict[Any, str] = {}                         # anchor -> round inserted after it last (keeps add order)
        for spec in self.course.extra_rounds(self.kind):
            r = spec["round"](self) if not isinstance(spec["round"], Round) else spec["round"]
            if r is None:                                 # the factory says: not in this job
                continue
            rounds.append(r)
            parts[r.name] = (self.extra_primer(spec["primer"]), spec["index"](self) if spec["index"] else None)
            if spec["in_full"]:
                after = spec["after"]
                anchor = last.get(after, after)
                self.full.insert(self.full.index(anchor) + 1 if anchor in self.full else len(self.full), r.name)
                last[after] = r.name
        singles = (["overview"] if self.summary else []) + (["dedup"] if self.quiz else [])
        units = (self.pages if self.page_units else []) + self.extra_units
        p = ExamProject(self.dir, units, self.summary_primer or self.quiz_primer, rounds,
                        build=self.build, description=f"{self.course.cfg['course']} · {self.id} (lecture job)",
                        parts=parts, singles=singles, versions=versions)
        p.job = self
        self.p = p
        return p

    def extra_primer(self, primer: Any) -> str:
        """add_round(primer=...): "summary" | "quiz" | own text | fn(job) -> text."""
        if callable(primer):
            return primer(self)
        return {"summary": self.summary_primer, "quiz": self.quiz_primer}.get(primer, primer)

    def commands(self) -> dict[str, Callable[..., None]]:
        cmds: dict[str, Callable[..., None]] = {"full": self.cmd_full, "all": self.cmd_full}
        if self.summary:
            cmds["overview"] = self.summary.cmd_overview
        if self.quiz:
            cmds["dedup"] = self.quiz.cmd_dedup
        for name, fn in self.course.job_commands(self.kind).items():
            cmds[name] = (lambda f: (lambda p, a, c: f(self, p, a, c)))(fn)
            cmds[name].__doc__ = fn.__doc__
        return cmds

    def cmd_full(self, p: Project, args: Any, client: Any) -> None:
        """summarize -> context -> overview -> generate -> dedup (optional reviews with --with) -> build"""
        cmds = self.commands()
        failed = 0

        def single(step: str, a: Any) -> None:
            """A one-call step or course command; when it fails (e.g. the whole lecture is too long for one call) the
            steps after it and the build still run, and `full` ends with exit status 1."""
            try:
                cmds[step](p, a, client)
            except Exception as e:  # noqa: BLE001 - report, go on with what does not need this step
                p.failed += 1
                print(f"\nFAILED  {step}: {' '.join(str(e).split())[:300]}\n"
                      f"        the other steps go on; retry with `{step}` or `full`", flush=True)

        for step in self.full:
            if step in p.rounds:
                if p.rounds[step].optional and step not in args.with_rounds:
                    continue
                failed += p.run_round(step, args, client)
            elif failed:
                print(f"\n{failed} unit(s) failed or were not run - re-run `full` to retry them. {step} skipped."
                      + ("" if p.stopped else " (A page that fails every time: `skip_pages` or `quiz_skip_pages` in "
                         "job.json takes it out.)"))
            elif step in ONE_CALL:
                if args.limit or args.id:             # a one-call step over part of the job would pass as complete
                    print(f"\n{step} skipped: --limit/--id ran only part of the job (run `full` without them)")
                    continue
                state, msg = self.single_state(p, step)
                if state == "changed" and not args.force:
                    print(f"\n{step}: {msg} - redoing it")
                    single(step, with_force(args))
                else:
                    single(step, args)
            else:
                single(step, args)
        if not args.dry_run:
            p.build()
            if p.failed:
                print(f"\nNOT COMPLETE: {p.failed} unit(s)/step(s) failed or were not run"
                      + (f" ({p.stopped})" if p.stopped else "") + " - the outputs above are partial; re-run `full`.")

    def single_state(self, p: Project, name: str) -> tuple[str, str] | None:
        """State of a one-call step: ("missing" | "ok" | "changed", message)."""
        if name == "overview" and self.summary:
            return self.summary.overview_state(p)
        if name == "dedup" and self.quiz:
            return self.quiz.dedup_state(p)
        return None

    def status_extra(self, p: Project) -> None:
        if self.quiz:
            from unitpipe import Store
            d = Store(p.results_dir / "dedup.jsonl").result("ALL")
            if d:
                views = [self.quiz.view(p, u) for u in self.page_ids]
                byid = {q["qid"]: q["question"] for v in views for q in v["questions"]}
                stale = [q for g in d["groups"] for q in [g["keep"], *g["drop"]] if byid.get(q) != d["stems"].get(q)]
                if stale:
                    print(f"  dedup: {len(stale)} entr(y/ies) no longer match the questions - re-run `dedup --force`")
            refs = sorted({q["exam_ref"] for u in self.page_ids for q in self.quiz.view(p, u)["questions"]
                           if q["exam_ref"].strip().startswith("#")})
            if refs:
                print(f"  exam_ref: {len(refs)} catalogue id(s) not in the past exam catalogue: {', '.join(refs[:8])} "
                      "(merge changed? re-run generate on those pages)")
        if self.quiz_skip or self.page_tags or len(self.pages) != len(self.page_ids):
            print(f"  quiz_skip_pages: {len(self.quiz_skip)}; page tags: "
                  + ", ".join(f"{t} ({sum(t in v for v in self.page_tags.values())} p.)"
                              for t in sorted({t for v in self.page_tags.values() for t in v})))

    # -- build ----------------------------------------------------------------------------------------------------------
    def course_views(self, p: Project) -> list[tuple[dict[str, Any], str]]:
        """(view, place) of the course's question views (course.add_question_views)."""
        return [(v, place) for fn, place in self.course.question_view_hooks(self.kind) for v in (fn(self, p) or [])]

    @staticmethod
    def place_views(views: list[dict[str, Any]], extra: list[tuple[dict[str, Any], str]]) -> list[dict[str, Any]]:
        """Page views with the course views placed: "pages" = right after the last of the view's pages, "end"."""
        out: list[dict[str, Any]] = []
        after: dict[str, list[dict[str, Any]]] = {}
        order = {v["id"]: i for i, v in enumerate(views)}
        end = []
        for v, place in extra:
            known = [x for x in v.get("pages") or [] if x in order]
            if place == "pages" and known:
                after.setdefault(max(known, key=order.get), []).append(v)
            else:
                end.append(v)
        for v in views:
            out += [v] + after.get(v["id"], [])
        return out + end

    def test_pages(self, p: Project, tag: str | None) -> list[Any]:
        """Flowables / PDF paths of course.add_test_pages for Test.pdf (tag None) or Test_<tag>.pdf."""
        return [x for fn in self.course.hooks("test_pages", self.kind) for x in (fn(self, p, tag) or [])]

    def build(self, p: Project) -> None:
        out = p.output_dir
        changes: list[dict[str, Any]] = []
        msg = []
        if self.summary:
            from unitpipe import Store
            sviews = [self.summary.view(p, u) for u in self.page_ids]
            for v in sviews:
                v["context_label"] = self.context_label(p, v["context_pages"])
            overview = Store(p.results_dir / "overview.jsonl").result("ALL")
            with (out / "results.jsonl").open("w", encoding="utf-8") as f:
                for v in sviews:
                    f.write(json.dumps({k: v.get(k) for k in ["id", "page", *CONTENT_KEYS, "context_pages"]},
                                       ensure_ascii=False) + "\n")
            done = sum(1 for v in sviews if v.get("summary"))
            if done:
                (out / "Summary.md").write_text(self.summary_md(sviews, overview), encoding="utf-8")
                from .render_summary import make_pdf
                make_pdf(out / "Summary.pdf", sviews, overview, self.source(), self.title(), self.word)
            else:                                          # nothing summarized yet: no empty Summary
                for f in ("Summary.md", "Summary.pdf"):
                    (out / f).unlink(missing_ok=True)
            changes += [c for v in sviews for c in v["changes"]]
            msg.append(f"summary: {done}/{len(sviews)} pages, {sum(1 for v in sviews if v['context_pages'])} with context, "
                       f"{sum(1 for v in sviews if v['reviewed'])} reviewed ({sum(1 for v in sviews if v['issues'])} edited), "
                       f"overview: {'yes' if overview else 'no'}" + ("" if done else " - no Summary written"))
            if overview and (st := self.summary.overview_state(p))[0] == "changed":
                msg.append(f"overview: {st[1]}")
        fm = self.format_registry
        extra = self.course_views(p)
        has_gen = bool(self.quiz and any(p.result("generate", u) for u in self.page_ids))
        has_extra = any(v["questions"] for v, _ in extra)
        notes: list[Any] = []
        if has_gen or has_extra:
            views, dedup_changes = self.quiz.final_views(p) if has_gen else ([], [])
            allq = [q for v in views for q in v["questions"]]
            placed = self.place_views(views, extra)
            seen: dict[str, str] = {}
            for v in placed:
                for q in v["questions"]:
                    if q["qid"] in seen:
                        raise SystemExit(f"job {self.id}: question id {q['qid']!r} occurs twice (views {seen[q['qid']]!r} "
                                         f"and {v['id']!r}) - qids are the Anki guids; give the course view other qids")
                    seen[q["qid"]] = v["id"]
            props = list(self.quiz.spec.props) if self.quiz else QUESTION_KEYS
            with (out / "questions.jsonl").open("w", encoding="utf-8") as f:
                for v in placed:
                    for q in v["questions"]:
                        row = {"qid": q["qid"], "page": v.get("page", 0), "ref": v.get("ref", ""), "topic": v["title"],
                               "tags": v.get("tags", [])}
                        row.update({k: q.get(k) for k in v.get("props") or props})
                        row["format"] = q["format"]
                        row["options"] = q["shuffled"]
                        if q.get("exam_ref_id"):                 # exam_ref named a catalogue cluster ("#c...")
                            row["exam_ref_id"] = q["exam_ref_id"]
                        f.write(json.dumps(row, ensure_ascii=False) + "\n")
            (out / "Quiz.md").write_text(self.quiz_md(placed), encoding="utf-8")
            from .render_test import make_test_pdf
            notes, media = self.deck_notes(p, views, extra=[v for v, _ in extra])
            if notes:
                self.write_apkg(out, notes, media)
            make_test_pdf(out / "Test.pdf", placed, self.title(), self.source(), self.word, fm,
                          has_exams=bool(self.exams), extra=self.test_pages(p, None))
            tags = sorted({t for v in placed for t in v.get("tags", [])} | set(self.tag_names()))
            for tag in tags:
                tv = [v for v in placed if tag in v.get("tags", [])]
                more = self.test_pages(p, tag)
                if tv or more:
                    make_test_pdf(out / f"Test_{safe(tag)}.pdf", tv, f"{self.title()} ({tag})", self.source(), self.word,
                                  fm, has_exams=bool(self.exams), extra=more)
            changes += [c for v in views for c in v["changes"]] + dedup_changes
            if has_gen:
                gen = sum(v["generated"] for v in views)
                skipped = sum(1 for v in views if v["generated"] and not p.result("generate", v["id"])["questions"])
                counts: dict[str, int] = {}
                for q in allq:
                    counts[q["format"]] = counts.get(q["format"], 0) + 1
                msg.append(f"quiz: {gen}/{len(views)} pages processed, {skipped} without questions, "
                           f"{sum(v['reviewed'] for v in views)} reviewed; {len(allq)} questions "
                           f"({', '.join(f'{k} {n}' for k, n in counts.items())}; {sum(bool(q['exam_ref']) for q in allq)} "
                           f"past exam; {sum(1 for q in allq if q.get('edited'))} edited, "
                           f"{sum(len(v['dropped']) for v in views)} dropped by review, {len(dedup_changes)} by dedup); "
                           f"{len(notes)} Anki notes")
                if (st := self.quiz.dedup_state(p))[0] == "changed":
                    msg.append(f"dedup: {st[1]}")
            if extra:
                msg.append(f"course views: {len(extra)} with {sum(len(v['questions']) for v, _ in extra)} questions "
                           "(Test.pdf, Quiz.md, questions.jsonl, Anki)")
        else:
            notes, media = self.deck_notes(p)              # no questions, but notes from add_notes hooks
            if notes:
                self.write_apkg(out, notes, media)
                msg.append(f"anki: {len(notes)} notes from course hooks")
            pages_main = self.test_pages(p, None)
            if pages_main:                                 # e.g. labelling figures of a job without questions
                from .render_test import make_test_pdf
                make_test_pdf(out / "Test.pdf", [], self.title(), self.source(), self.word, fm,
                              has_exams=bool(self.exams), extra=pages_main)
                msg.append(f"Test.pdf: {len(pages_main)} course item(s), no questions")
            for tag in self.tag_names():
                if more := self.test_pages(p, tag):
                    from .render_test import make_test_pdf
                    make_test_pdf(out / f"Test_{safe(tag)}.pdf", [], f"{self.title()} ({tag})", self.source(), self.word,
                                  fm, has_exams=bool(self.exams), extra=more)
        if not notes:                                      # a deck from an earlier build would no longer be reproducible
            stale = out / f"{safe(self.title())}_Quiz.apkg"
            if stale.exists():
                stale.unlink()
                msg.append(f"removed {stale.name} (the job has no notes)")
        write_changelog(out / "changelog.md", changes)
        for fn in self.course.hooks("build", self.kind):
            fn(self, p)
        print("build: " + "\n       ".join(msg) + f"\n       {len(changes)} change(s) -> {out}/")

    def tag_names(self) -> list[str]:
        """The job's page tag names (job.json page_tags)."""
        return sorted({t for v in self.page_tags.values() for t in v})

    def write_apkg(self, out: Path, notes: list[Any], media: list[str]) -> None:
        from .render_anki import write_apkg
        write_apkg(out / f"{safe(self.title())}_Quiz.apkg",
                   [(f"{self.title()} - exam questions", f"ExamPrep deck {self.anki_id}", notes)], media)

    def deck_notes(self, p: Project, views: list[dict[str, Any]] | None = None,
                   extra: list[dict[str, Any]] | None = None) -> tuple[list[Any], list[str]]:
        """Anki notes of this job (questions, course views, notes from course hooks) and their media files."""
        from .render_anki import question_notes
        notes, media = [], []
        if self.quiz and any(p.result("generate", u) for u in self.page_ids):
            views = views if views is not None else self.quiz.final_views(p, quiet=True)[0]
            notes, media = question_notes(views, self.anki_id, self.source(), self.word, self.format_registry,
                                          self.dir / "cache" / "anki", self.tags, write_media=not self.dry_run)
        extra = extra if extra is not None else [v for v, _ in self.course_views(p)]
        clash = sorted({v["id"] for v in extra} & set(self.page_ids))
        if clash:                                     # Anki media are named after the view id
            raise SystemExit(f"job {self.id}: course question view id(s) {clash} are page ids - their Anki media would "
                             "overwrite the page's; give the views other ids")
        if extra:
            n, m = question_notes(extra, self.anki_id, self.source(), self.word, self.format_registry,
                                  self.dir / "cache" / "anki", self.tags, write_media=not self.dry_run)
            notes += n
            media += m
        for fn in self.course.hooks("notes", self.kind):
            n, m = fn(self, p)
            notes += n
            media += m
        return notes, media

    def context_label(self, p: Project, ids: list[str]) -> str:
        if not ids:
            return ""
        if not self.multi:
            return f"{self.word}s " + ", ".join(str(p.units[c].data["page"]) for c in ids if c in p.units)
        return "; ".join(p.units[c].data["ref"] for c in ids if c in p.units)

    def summary_md(self, views: list[dict[str, Any]], ov: dict[str, Any] | None) -> str:
        md = [f"# Summary: {self.title()}", ""]
        if ov:
            md += ["## Overview", "", ov["big_picture"], "", "### Likely exam points", ""]
            md += [f"- {x}" for x in ov["exam_points"]] + [""]
        for v in views:
            if not v.get("summary"):
                md += [f"## {v['ref']}", "", "*(not summarized yet)*", ""]
                continue
            md += [f"## {v['ref']}: {v['title']}", "", v["summary"], ""]
            md += [f"- {k}" for k in v["key_points"]] + ([""] if v["key_points"] else [])
            for f in v["figures"]:
                md += [f"**{f['label']}** ({f['type']}): {f['shows']} *Reading:* {f['reading']} **→ {f['takeaway']}**", ""]
            if v["terms"]:
                md += ["Terms: " + "; ".join(f"**{t['term']}**: {t['definition']}" for t in v["terms"]), ""]
            if v["context_pages"]:
                md += [f"*With context from {', '.join(v['context_pages'])}: {v['context_note']}*", ""]
        if ov:
            md += ["## Glossary", ""] + [f"- **{t['term']}**: {t['definition']}" for t in ov["glossary"]]
        return "\n".join(md) + "\n"

    def quiz_md(self, views: list[dict[str, Any]], heading: str = "Exam questions") -> str:
        md = [f"# {heading}: {self.title()}", ""]
        for v in views:
            if not v["questions"]:
                continue
            md += [f"## {v['title']} ({v['ref']})", ""]
            for q in v["questions"]:
                md += question_md(q, self.format_registry)
        return "\n".join(md) + "\n"


def question_md(q: dict[str, Any], formats: dict[str, Format]) -> list[str]:
    F = formats.get(q["format"]) or Format(q["format"], q["format"], "typed", "")
    tag = f"{F.title}, {q['points']} pts" + (" · past exam" if q["exam_ref"] else "") + (" · figure" if q.get("figure") else "")
    text = CLOZE_MARK.sub(lambda m: f"__({m.group(1)})__", q["question"])
    md = [f"**{q['qid']}** ({tag}) {text}", ""]
    for L, o in zip(LETTERS, q.get("shuffled", q["options"])):
        md.append(f"- {'[x]' if o['correct'] else '[ ]'} **{L}** {o['text']} - *{o['why']}*")
    if F.behaviour == "order":
        md.append("Order: " + " → ".join(q["order_items"]))
    if F.behaviour == "cloze":
        md += [f"- ({i}) {b['answer']}" + (f" (also: {', '.join(b['alternatives'])})" if b["alternatives"] else "")
               for i, b in enumerate(q["blanks"], 1)]
    md += ["", f"Answer: {q['answer']}"]
    md += [f"- **{x['label']}**: {x['explanation']}" for x in q.get("labels", [])]
    md += [f"- {g}" for g in q["grading"]]
    if F.render_md:
        md += F.render_md(q)
    md += ["", f"> {q['explanation']}"]
    if q["exam_ref"]:
        md.append(f"> Past exam: \"{q['exam_ref']}\"")
    md.append("")
    return md
