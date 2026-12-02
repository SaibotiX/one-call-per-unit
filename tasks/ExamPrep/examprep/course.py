"""Course: the settings of one course workflow (course.json), its format registry and extension points, and the
command line that dispatches to a job (lecture or past exams) or to a course-level command (deck, print, jobs)."""

from __future__ import annotations

import argparse
import inspect
import json
import sys
from pathlib import Path
from typing import Any, Callable

from .common import safe
from .formats import BUILTIN, STANDARD, Format
from unitpipe import Round, list_jobs, pick_job

DEFAULTS: dict[str, Any] = {
    # course.json (course workflow settings, committed); job.json may override any key for one job
    "course": "",                    # display name (default: the folder name)
    "deck": "",                      # Anki deck name of the course deck (default: course)
    "language": "English",           # language of the generated material (summaries, questions, answers)
    "expert": "a lecturer in this subject",   # who the model is
    "audience": "students",
    "material": "a PDF document",    # per job: what the document is, one sentence for the model
    "page_word": "page",             # "slide" for slide decks (prompts say "slide" and are localized to this word)
    "summary_focus": "",             # extra guidance for the summaries (e.g. "understand relationships, not details")
    "exam_style": "",                # how this course's exam looks (bullets); "" = a generic exam style
    "exam_info": "",                 # path(s) rel. to the course dir: information about the exam (text into the prompt)
    "past_exams": "",                # path(s) rel. to the course dir: past exam questions (exam_ref check)
    "formats": None,                 # allowed formats: list of names or {name: {weight, guidance, options, correct,
    #                                  items, points, points_doc, title, tag, hint}}; None = open, sc, mc, order
    "formats_extra": None,           # (job) formats added to / settings merged into `formats` (e.g. label in one job)
    "max_questions": 4,              # per page
    "figures": [],                   # textbook figure types for which a question may show the page image ([] = off)
    "summaries": True,               # summary rounds on (false: generate runs without summaries)
    "quiz": True,                    # quiz rounds on
    "quiz_skip_kinds": ["title", "organisational"],   # summary kinds that get no generate call
    "past_exam_catalogue": False,    # put the past exam catalogue (jobs of kind past_exams) into the generate prompt
    "max_questions_pages": {},       # {page selector: n}: other maximum for these pages
    "parts": [],                     # past exams: exam parts/lecturers; a cluster without one gets it from its refs' job tags
    "part_aliases": {},              # past exams: other part/lecturer names -> part ({"Alice": "Part A"})
    # job.json only
    "kind": "lecture",               # lecture | past_exams
    "title": "",                     # document title (default: the PDF file name)
    "anki_id": "",                   # stable base of Anki guids and shuffle seeds (default: <CourseDir>-<Job>)
    "tags": [],                      # Anki tags for every note of the job (e.g. the exam part "Part A")
    "skip_pages": [],                # page selectors: pages left out completely
    "quiz_skip_pages": [],           # page selectors: summarized, but no questions
    "page_tags": {},                 # {tag: page selectors}: tags on those pages' questions, Test_<tag>.pdf
    "chapters": [],                  # [{id, title, pages}] for course pipelines (job.chapters)
    "page_units": True,              # false (with summaries and quiz false): pages are read (text) but are no units
}


class Course:
    """One course workflow: `Course(__file__)` in <Course>/pipeline.py, then extensions, then `course.main()`."""

    def __init__(self, pipeline_file: str | Path, **overrides: Any):
        self.dir = Path(pipeline_file).resolve().parent
        p = self.dir / "course.json"
        own = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
        self.cfg: dict[str, Any] = {**DEFAULTS, "course": self.dir.name, **own, **overrides}
        self.cfg["deck"] = self.cfg["deck"] or self.cfg["course"]
        self._registry: dict[str, Format] = dict(BUILTIN)      # the formats as registered (no job settings)
        self.formats: dict[str, Format] = dict(BUILTIN)        # the registry with the last opened job's settings
        self._rounds: list[dict[str, Any]] = []
        self._commands: dict[str, tuple[Callable[..., None], str]] = {}
        self._hooks: dict[str, list[tuple[Callable[..., Any], str]]] = {
            "build": [], "notes": [], "units": [], "pages": [], "max_questions": [], "test_pages": []}
        self._question_views: list[tuple[Callable[..., Any], str, str]] = []
        self._deck_notes: list[tuple[Callable[["Course"], tuple[list[Any], list[str]]], str]] = []
        self._print: dict[str, list[str]] = {"Test": ["PastExamCatalogue.pdf", "Test.pdf"],
                                             "Summaries": ["Summary.pdf"]}
        self._course_commands: dict[str, Callable[["Course", argparse.Namespace], None]] = {
            "deck": cmd_deck, "print": cmd_print, "jobs": cmd_jobs}

    # -- extension points (use these in the course's pipeline.py; never edit examprep for one course) -------------------
    def add_format(self, fmt: Format) -> None:
        """Register a question format (allow it in course.json "formats" to use it)."""
        self._registry[fmt.name] = fmt
        self.formats[fmt.name] = fmt

    def add_round(self, round: Round | Callable[[Any], Round], after: str | None = None, kind: str = "lecture",
                  primer: str | Callable[[Any], str] = "summary",
                  index: Callable[[Any], Callable[[Any], str]] | None = None, in_full: bool = True) -> None:
        """An extra round. `round` is a Round or a factory `fn(job) -> Round` (gets the job: cfg, pages, helpers).
        after = the step of `full` it follows (a round name, "overview"/"dedup", past exams: "extract"/"merge"/
        "answer"; default: last; several rounds after the same step keep their order); primer = "summary" | "quiz" |
        own text | fn(job) -> text; index = `fn(job) -> (fn(project) -> str)` for the system prompt."""
        self._rounds.append({"round": round, "after": after, "kind": kind, "primer": primer, "index": index,
                             "in_full": in_full})

    def add_command(self, name: str, fn: Callable[..., None], kind: str = "lecture") -> None:
        """A job command `fn(job, project, args, client)`; its docstring is the --help text."""
        self._commands[name] = (fn, kind)

    def add_course_command(self, name: str, fn: Callable[["Course", argparse.Namespace], None]) -> None:
        """A course-level command `fn(course, args)` (run without --job)."""
        self._course_commands[name] = fn

    def on_build(self, fn: Callable[[Any, Any], None], kind: str = "lecture") -> None:
        """`fn(job, project)` runs after the standard build (write extra files into project.output_dir)."""
        self._hooks["build"].append((fn, kind))

    def add_notes(self, fn: Callable[[Any, Any], tuple[list[Any], list[str]]], kind: str = "lecture") -> None:
        """`fn(job, project) -> (genanki notes, media paths)`: extra Anki notes for the job deck and the course deck."""
        self._hooks["notes"].append((fn, kind))

    def on_pages(self, fn: Callable[[Any], None], kind: str = "lecture") -> None:
        """`fn(job)` runs after the pages are loaded and before the rounds are built: may rewrite page data (text,
        extra keys) and job.cfg (e.g. the exam style of one kind of job)."""
        self._hooks["pages"].append((fn, kind))

    def add_max_questions(self, fn: Callable[[Any, Any], Any], kind: str = "lecture") -> None:
        """`fn(job, unit) -> n | (n, note for the model) | None`: other maximum of questions for some pages."""
        self._hooks["max_questions"].append((fn, kind))

    def add_deck_notes(self, fn: Callable[["Course"], tuple[list[Any], list[str]]], subdeck: str) -> None:
        """`fn(course) -> (notes, media)`: course-level notes, a subdeck <deck>::<subdeck> of the course deck."""
        self._deck_notes.append((fn, subdeck))

    def add_print(self, name: str, files: list[str]) -> None:
        """`print` also combines these job output files into <Course>_<name>.pdf (an existing name is extended)."""
        self._print.setdefault(name, [])
        self._print[name] += [f for f in files if f not in self._print[name]]

    def add_units(self, fn: Callable[[Any], list[Any]], kind: str = "lecture") -> None:
        """`fn(job) -> [Unit]`: extra units (e.g. chapters) for extra rounds; standard rounds keep to the pages."""
        self._hooks["units"].append((fn, kind))

    def add_test_pages(self, fn: Callable[[Any, Any, str | None], list[Any]], kind: str = "lecture") -> None:
        """`fn(job, project, tag) -> [flowables and/or PDF paths]`: appended to Test.pdf (tag None) and to
        Test_<tag>.pdf (tag = a page tag of the job), also when the job has no questions ([]/None = nothing)."""
        self._hooks["test_pages"].append((fn, kind))

    def add_question_views(self, fn: Callable[[Any, Any], list[dict[str, Any]]], place: str = "end",
                           kind: str = "lecture") -> None:
        """`fn(job, project) -> [view]` (build them with job.question_view): course questions that examprep puts into
        Test.pdf, Test_<tag>.pdf (view tags), questions.jsonl, Quiz.md and the job/course deck, like the page
        questions. place = "end" (after the pages) | "pages" (each view after the last of its `pages`)."""
        if place not in ("end", "pages"):
            raise ValueError("add_question_views: place is 'end' or 'pages'")
        self._question_views.append((fn, kind, place))

    # -- used by the jobs -------------------------------------------------------------------------------------------
    def extra_rounds(self, kind: str) -> list[dict[str, Any]]:
        return [r for r in self._rounds if r["kind"] == kind]

    def job_commands(self, kind: str) -> dict[str, Callable[..., None]]:
        return {n: fn for n, (fn, k) in self._commands.items() if k == kind}

    def hooks(self, what: str, kind: str) -> list[Callable[..., Any]]:
        return [fn for fn, k in self._hooks[what] if k == kind]

    def question_view_hooks(self, kind: str) -> list[tuple[Callable[..., Any], str]]:
        return [(fn, place) for fn, k, place in self._question_views if k == kind]

    def job_config(self, job: Path) -> dict[str, Any]:
        p = job / "job.json"
        own = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
        return {**self.cfg, **own}

    def allowed_formats(self, cfg: dict[str, Any]) -> tuple[list[Format], dict[str, float], dict[str, str]]:
        """The job's formats (cfg "formats", plus "formats_extra" merged per format) configured from the registry.
        course.formats becomes the registry with these settings (for the renderers and hooks of this job); the next
        job starts again from the registry, so one job's settings never leak into another (`deck` opens them all)."""
        spec = cfg.get("formats") or STANDARD
        items = {n: {} for n in spec} if isinstance(spec, list) else {n: dict(s or {}) for n, s in spec.items()}
        extra = cfg.get("formats_extra") or {}
        for n, s in ({n: {} for n in extra} if isinstance(extra, list) else extra).items():
            items[n] = {**items.get(n, {}), **(s or {})}
        unknown = [n for n in items if n not in self._registry]
        if unknown:
            raise SystemExit(f"unknown format(s) {unknown} in course.json (known: {', '.join(self._registry)}); "
                             "register own formats with course.add_format() before course.main()")
        fmts = [self._registry[n].configured(s or {}) for n, s in items.items()]
        self.formats = {**self._registry, **{f.name: f for f in fmts}}  # renderers see the configured version
        weights = {n: float(s["weight"]) for n, s in items.items() if s and "weight" in s}
        guidance = {n: s["guidance"] for n, s in items.items() if s and s.get("guidance")}
        return fmts, weights, guidance

    def jobs(self, kind: str | None = None, archived: bool = False) -> list[Path]:
        out = []
        for name in list_jobs(self.dir / "jobs"):
            if not archived and any(part.startswith("_") for part in name.split("/")):
                continue
            job = self.dir / "jobs" / name
            if kind is None or self.job_config(job).get("kind", "lecture") == kind:
                out.append(job)
        return out

    def open_job(self, job: Path) -> Any:
        kind = self.job_config(job).get("kind", "lecture")
        if kind == "past_exams":
            from .past_exams import PastExamsJob
            return PastExamsJob(self, job)
        if kind != "lecture":
            raise SystemExit(f"job {job.name}: kind {kind!r} cannot be run (lecture | past_exams; archive = kept as data)")
        from .lecture import LectureJob
        return LectureJob(self, job)

    def catalogue(self) -> dict[str, str]:
        """Past exam catalogue of this course: cluster id -> canonical question (from jobs of kind past_exams)."""
        from .past_exams import stored_clusters
        out: dict[str, str] = {}
        for job in self.jobs("past_exams"):
            out.update({c["id"]: c["canonical"] for c in stored_clusters(job)})
        return out

    # -- command line ---------------------------------------------------------------------------------------------
    def main(self, argv: list[str] | None = None) -> None:
        argv = list(sys.argv[1:] if argv is None else argv)
        has_job = any(a in ("--job", "--new-job") or a.startswith("--job=") for a in argv)
        if not has_job and any(a in self._course_commands for a in argv):
            ap = argparse.ArgumentParser(description=f"{self.cfg['course']}: course-level commands")
            global_options(ap)
            ap.add_argument("cmd", choices=list(self._course_commands))
            args = ap.parse_args(argv)
            fn = self._course_commands[args.cmd]
            if len(inspect.signature(fn).parameters) >= 3:        # fn(course, args, client)
                return fn(self, args, None if args.dry_run else LazyClient(lambda: self.client(args)))
            return fn(self, args)
        job, rest = pick_job(self.dir, argv)
        j = self.open_job(job)
        p = j.project()
        p.cli(rest, extra_commands=j.commands())


    def client(self, args: argparse.Namespace) -> Any:
        """An API client (or the claude.ai CLI backend) for a course-level command, as the jobs' commands get one."""
        if args.backend == "cli":
            from claude_cli import ClaudeCLIClient
            return ClaudeCLIClient()
        import anthropic
        from unitpipe import resolve_api_key
        key = resolve_api_key(args.api_key, self.dir)
        return anthropic.Anthropic(api_key=key, max_retries=5) if key else anthropic.Anthropic(max_retries=5)


class LazyClient:
    """Creates the client on first use, so course commands that need none (stored result, dry run) ask for no key."""

    def __init__(self, make: Callable[[], Any]):
        self._make, self._client = make, None

    def __getattr__(self, name: str) -> Any:
        if self._client is None:
            self._client = self._make()
        return getattr(self._client, name)


def global_options(ap: argparse.ArgumentParser) -> None:
    """The global options of a job command line (core/unitpipe.py Project.cli), for course-level commands."""
    from unitpipe import DEFAULT_EFFORT
    ap.add_argument("--model", default="")
    ap.add_argument("--effort", default=DEFAULT_EFFORT, choices=["low", "medium", "high", "xhigh", "max"])
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--limit", type=int, default=0)
    ap.add_argument("--id", action="append", default=[])
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--stale", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--api-key", default=None)
    ap.add_argument("--backend", default="api", choices=["api", "cli"])
    ap.add_argument("--no-fallback", action="store_true")
    ap.add_argument("--with", dest="with_rounds", action="append", default=[])


# ---------------------------------------------------------------------------------------------------------------------
# Course-level commands: everything below is rebuilt from the jobs' stored results (no API calls)
# ---------------------------------------------------------------------------------------------------------------------
def _rel(course: Course, job: Path) -> str:
    return job.relative_to(course.dir / "jobs").as_posix()


def cmd_deck(course: Course, args: argparse.Namespace) -> None:
    """one Anki deck for the whole course: a subdeck per job (<deck>::<title>) and the past exam questions"""
    from .render_anki import write_apkg
    decks, media = [], []
    for job in course.jobs():
        j = course.open_job(job)
        j.dry_run = bool(args.dry_run)                    # no media written into cache/anki in a dry run
        p = j.project()
        notes, m = j.deck_notes(p)
        if not notes:
            print(f"  {_rel(course, job)}: no notes yet")
            continue
        rel = _rel(course, job)
        name = (f"{course.cfg['deck']}::Past exams" if j.kind == "past_exams"
                else "::".join(x for x in [course.cfg["deck"], *rel.split("/")[:-1], j.title()] if x))
        decks.append((name, f"ExamPrep deck {course.dir.name} {rel}", notes))
        media += m
        print(f"  {rel}: {len(notes)} notes -> {name}")
    for fn, sub in course._deck_notes:
        notes, m = fn(course)
        if notes:
            decks.append((f"{course.cfg['deck']}::{sub}", f"ExamPrep deck {course.dir.name} course {sub}", notes))
            media += m
            print(f"  course: {len(notes)} notes -> {course.cfg['deck']}::{sub}")
    if not decks:
        print("no job has questions yet - nothing written")
        return
    path = course.dir / "output" / f"{safe(course.cfg['course'])}.apkg"
    if args.dry_run:
        print(f"dry run: would write {path} ({sum(len(d[2]) for d in decks)} notes)")
        return
    n = write_apkg(path, decks, media)
    print(f"deck: {n} notes in {len(decks)} subdecks -> {path}")


def cmd_print(course: Course, args: argparse.Namespace) -> None:
    """combined PDFs from the jobs' built outputs: <Course>_Test.pdf, _Summaries.pdf (+ course.add_print)"""
    import pymupdf
    out = course.dir / "output"
    for name, files in course._print.items():
        doc, toc = pymupdf.open(), []
        for job in course.jobs():
            for f in files:
                pdf = job / "output" / f
                if pdf.exists():
                    toc.append([1, f"{_rel(course, job)} · {f[:-4]}", doc.page_count + 1])
                    doc.insert_pdf(pymupdf.open(pdf))
        if not doc.page_count:
            print(f"{name}: no job output yet (run build in the jobs first)")
            continue
        path = out / f"{safe(course.cfg['course'])}_{name}.pdf"
        if args.dry_run:
            print(f"dry run: would write {path} ({doc.page_count} pages from {len(toc)} files)")
            continue
        out.mkdir(parents=True, exist_ok=True)
        doc.set_toc(toc)
        doc.save(path)
        print(f"{name}: {doc.page_count} pages from {len(toc)} file(s) -> {path}")


def cmd_jobs(course: Course, args: argparse.Namespace) -> None:
    """the jobs of this course with their stored results (no API calls)"""
    from unitpipe import Store
    for job in course.jobs(archived=True):
        kind = course.job_config(job).get("kind", "lecture")
        res = job / "results"
        counts = ", ".join(f"{f.stem} {len(Store(f))}" for f in sorted(res.glob("*.jsonl"))) if res.exists() else "-"
        outs = ", ".join(sorted(f.name for f in (job / "output").glob("*.*"))) if (job / "output").exists() else "-"
        skip = " (not in deck/print)" if any(x.startswith("_") for x in _rel(course, job).split("/")) else ""
        print(f"{_rel(course, job):<28} {kind:<10} results: {counts or '-'}\n{'':<39}output: {outs}{skip}")
