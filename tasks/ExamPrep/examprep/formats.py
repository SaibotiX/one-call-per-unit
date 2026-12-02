"""Question formats: the registry, the question JSON schema, the prompt text that documents the fields, and the code
checks of every question.

A format = name (schema enum value) + display title + one of five interactive behaviours, which decide how the
question is answered on the Anki front, scored on the back, printed in Test.pdf and checked:

    single  tap exactly one option          (sc)       multi  tap several options, -1 per wrong tick (mc)
    order   tap items in sequence           (order)    typed  type an answer, tick grading points (open, label)
    cloze   fill numbered blanks [[1]] ...  (cloze)

A course adds its own format in its pipeline.py with `course.add_format(Format(...))`, restricts and tunes formats
in course.json ("formats": {"sc": {"options": [3, 4]}, ...}). See examprep/README.md.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace
from typing import Any, Callable

from .common import BOOL, INT, STR, arr, norm, obj

BEHAVIOURS = {"single": "sc", "multi": "mc", "order": "order", "typed": "open", "cloze": "cloze"}   # -> Anki code
DEFAULT_USES = {"single": ("options",), "multi": ("options",), "order": ("order_items",), "typed": ("grading",),
                "cloze": ("blanks",)}
OPTIONAL_FIELDS = ("options", "order_items", "grading", "blanks", "labels")   # filled only by the formats that use them

OPTION = obj({"text": STR, "correct": BOOL, "why": STR})
BLANK = obj({"answer": STR, "alternatives": arr(STR)})
LABEL = obj({"label": STR, "explanation": STR})
FIELD_SCHEMA: dict[str, dict[str, Any]] = {"options": arr(OPTION), "order_items": arr(STR), "grading": arr(STR),
                                           "blanks": arr(BLANK), "labels": arr(LABEL)}
DEFAULT_HINT = {
    "single": "{title} · exactly one answer is correct · tap it",
    "multi": "{title} · several answers are correct · every wrong tick −1 point · tap them",
    "order": "{title} · tap the items in the right order (tap again = remove)",
    "typed": "{title} · {{p}} points · type your answer, then flip",
    "cloze": "{title} · {{p}} points · fill the gaps, then flip",
}

# What the student sees must never point at the slide (they do not see it). Formats with image_ok and questions with
# figure=true may name the figure/drawing they ask about, but still never the slide. The patterns know English words;
# a course whose material is in another language adds its own words with a format `check` (README "Formats").
SLIDE_REF = re.compile(r"\b(slides?|slide ?deck|fig\.|figures? \d+|sub-?figures?|photos?|photographs?|captions?|"
                       r"(in|on|from) the (shown |pictured |given )?(figure|diagram|chart|graph|schema|image|picture|map)|"
                       r"the (figure|diagram|chart|graph|image|picture|map) shows)(?!\w)", re.I)
SLIDE_REF_RELAXED = re.compile(r"\b(slides?|slide ?deck|lecture slides?)(?!\w)", re.I)
FIGURE_NUMBER = re.compile(r"\b(Fig|Figure)\.?\s*\d", re.I)
BANNED = ("all of the above", "none of the above", "all of these", "none of these", "all the above", "none of the options",
          "all answers", "no answer")
GIVEAWAY_RATIO, GIVEAWAY_CHARS = 1.4, 20   # a correct option this much longer than every wrong one betrays itself
CLOZE_MARK = re.compile(r"\[\[(\d+)\]\]")


def rng(r: tuple[int, int], word: str = "") -> str:
    """(4, 4) -> 'exactly 4', (5, 6) -> '5 or 6', (2, 4) -> '2-4'."""
    a, b = r
    s = f"exactly {a}" if a == b else (f"{a} or {b}" if b == a + 1 else f"{a}-{b}")
    return f"{s} {word}".strip()


@dataclass
class Format:
    name: str                                  # value in the schema enum and in questions.jsonl ("calc_mc")
    title: str                                 # display name ("Calculation (MC)")
    behaviour: str                             # single | multi | order | typed | cloze (see module doc)
    doc: str                                   # prompt text: what the format is and how its fields are filled;
    #                                            placeholders {options} {correct} {items} {points} are filled in
    tag: str = ""                              # short label in Test.pdf ("SC"), default: title
    hint: str = ""                             # Anki front hint ("{p}" = points), default per behaviour
    options: tuple[int, int] = (0, 0)          # single/multi: number of options (min, max)
    correct: tuple[int, int] = (1, 1)          # multi: number of correct options (single is always 1)
    items: tuple[int, int] = (3, 6)            # order_items / blanks / labels count
    points: tuple[int, int] = (1, 7)           # allowed points (code check)
    points_doc: str = ""                       # how points are given, for the prompt (default: the range)
    uses: tuple[str, ...] = ()                 # which OPTIONAL_FIELDS it fills (default by behaviour)
    fields: dict[str, tuple[dict[str, Any], str]] = field(default_factory=dict)   # extra fields: name -> (schema, doc)
    check: Callable[[dict[str, Any]], list[str]] | None = None   # extra code check of one question -> problems
    image_ok: bool = False                     # the question may name the figure/drawing it is about (never the slide)
    show_page: bool = False                    # the answer key in Test.pdf shows the page image
    render_md: Callable[[dict[str, Any]], list[str]] | None = None     # extra lines for Quiz.md
    render_html: Callable[[dict[str, Any]], str] | None = None         # extra HTML on the Anki back
    render_front_html: Callable[[dict[str, Any]], str] | None = None   # HTML above the task on the Anki front
    render_front_pdf: Callable[[dict[str, Any], float], list[Any]] | None = None   # flowables below the question
    #                                                  in Test.pdf and the past exam catalogue (q, available width)
    vary: bool = False                         # generate message names a seeded option/correct count per page
    render_pdf: Callable[[dict[str, Any]], list[str]] | None = None    # extra lines in the Test.pdf answer key

    def __post_init__(self) -> None:
        if self.behaviour not in BEHAVIOURS:
            raise ValueError(f"format {self.name}: behaviour must be one of {', '.join(BEHAVIOURS)}")
        if not re.fullmatch(r"[a-z][a-z0-9_]*", self.name):
            raise ValueError(f"format name {self.name!r}: lower-case letters, digits, _")
        self.uses = tuple(self.uses) or DEFAULT_USES[self.behaviour]
        self.tag = self.tag or self.title
        self.hint = self.hint or DEFAULT_HINT[self.behaviour].format(title=self.title)
        if self.behaviour == "single":
            self.correct = (1, 1)
        self.options, self.correct = tuple(self.options), tuple(self.correct)
        self.items, self.points = tuple(self.items), tuple(self.points)

    @property
    def code(self) -> str:
        """Interactive behaviour code used by the Anki templates (sc, mc, order, open, cloze)."""
        return BEHAVIOURS[self.behaviour]

    def describe(self) -> str:
        pts = self.points_doc or rng(self.points)
        return self.doc.format(options=rng(self.options), correct=rng(self.correct), items=rng(self.items),
                               points=pts)

    def configured(self, cfg: dict[str, Any]) -> "Format":
        """This format with course.json overrides (options, correct, items, points, points_doc, title, tag, hint)."""
        kw = {k: (tuple(v) if isinstance(v, list) else v) for k, v in cfg.items()
              if k in ("options", "correct", "items", "points", "points_doc", "title", "tag", "hint", "vary")}
        if "points" in kw and "points_doc" not in kw:
            kw["points_doc"] = ""
        if "title" in kw and kw["title"] != self.title:       # a default hint/tag follows the new title
            if "hint" not in kw and self.hint == DEFAULT_HINT[self.behaviour].format(title=self.title):
                kw["hint"] = ""
            if "tag" not in kw and self.tag == self.title:
                kw["tag"] = ""
        return replace(self, **kw) if kw else self


BUILTIN: dict[str, Format] = {f.name: f for f in [
    Format("open", "Open question", "typed", tag="open", points_doc="1-7 (a definition usually 2, \"Name 3 ...\" 3)",
           doc='Open question: definition ("What is meant by ...?"), explanation ("Why ...?"), enumeration '
               '("Name 3 ..."); points {points}; grading required.'),
    Format("sc", "Single choice", "single", tag="SC", options=(4, 4), points_doc="1",
           doc='Single choice: {options} options, exactly 1 correct; points {points}. Often a short scenario -> '
               'technical term. The stem may be in the singular and contain "NOT" (in capitals) '
               '("Which of these is NOT ...?").'),
    Format("mc", "Multiple choice", "multi", tag="MC · every wrong tick −1", options=(5, 6), correct=(2, 4),
           points_doc="= number of correct options",
           doc="Multiple choice: {options} options, {correct} of them correct; every wrongly ticked option −1 point; "
               "points {points}."),
    Format("order", "Ordering", "order", items=(3, 6), points_doc="2",
           doc='Ordering: order_items with {items} items in the RIGHT order (code shuffles them for display); '
               'the stem names the ordering criterion ("Order ... from ... to ..."); points {points}.'),
    Format("cloze", "Cloze", "cloze", tag="Cloze", items=(1, 6), points=(1, 8),
           points_doc="= number of gaps",
           doc="Cloze: question = a short instruction + one sentence or short paragraph with numbered gaps [[1]], "
               "[[2]] ... (each number exactly once, {items} gaps; each gap one unambiguous technical term, value or "
               "short phrase that does not appear elsewhere in the text); blanks = one per gap, in order; answer = the "
               "complete text with the solutions filled in; points {points}."),
    Format("label", "Label/draw", "typed", tag="Label", uses=("labels",), items=(2, 10),
           points=(1, 10), points_doc="= number of expected labels", image_ok=True, show_page=True,
           doc='Label/draw: the question asks to draw and/or label a structure ("Draw a plant cell and label the nucleus, '
               'the cell wall and the chloroplasts.", "Label the parts of a simple electric circuit."); '
               "it may refer to the structure to be drawn or labelled, never to the slide. "
               "labels = {items} expected labels; answer = 1-2 sentences on the structure; points {points}. Only "
               "when this slide shows such a structure and the exam asks for this kind of task."),
]}

STANDARD = ["open", "sc", "mc", "order"]          # allowed when course.json names no formats


def is_numeric(text: str) -> bool:
    """An option that is a number (with unit), e.g. '9.81 m/s^2', '12.5 °C', '≈ 3 kJ/mol'."""
    return bool(re.search(r"\d", text)) and len(re.findall(r"[^\W\d_]", text)) <= 10


def giveaway_options(opts: list[dict[str, Any]]) -> list[str]:
    """Correct options that are much longer than the longest wrong option (a give-away a review would flag).
    Not applied when all options are numbers (a longer number is no give-away)."""
    if opts and all(is_numeric(o["text"]) for o in opts):
        return []
    longest_wrong = max((len(o["text"].strip()) for o in opts if not o["correct"]), default=0)
    return [o["text"] for o in opts if o["correct"] and longest_wrong
            and len(o["text"].strip()) >= longest_wrong * GIVEAWAY_RATIO
            and len(o["text"].strip()) - longest_wrong >= GIVEAWAY_CHARS]


def arrange(q: dict[str, Any], seed_base: str) -> dict[str, Any]:
    """Deterministic display order of one question (the model's order would leak the answer): q["shuffled"] (options)
    and q["order_shown"] (order items, never already in the right order). Seed = f"{seed_base}/{qid}/{question}";
    seed_base is the job's anki_id. Every examprep view uses this; course views get it as `job.arrange(q)`."""
    import random
    rnd = random.Random(f"{seed_base}/{q['qid']}/{q['question']}")
    q["shuffled"] = rnd.sample(q["options"], len(q["options"]))
    items = list(q["order_items"])
    shown = rnd.sample(items, len(items))
    for _ in range(10):                      # never show an ordering task already in the right order
        if shown != items or len(items) < 2:
            break
        shown = rnd.sample(items, len(items))
    q["order_shown"] = shown
    return q


ENUM_PREFIX = re.compile(r"^\s*(\d+[.)]|[-•*–]|[a-z]\))\s*")


def text_lines(text: str) -> set[str]:
    """Normalized lines of a text without leading enumerators ("1.", "-", "a)")."""
    return {n for line in text.splitlines() if (n := norm(ENUM_PREFIX.sub("", line)))}


NAME_FILLERS = {"prof", "dr", "phd", "msc", "bsc", "mr", "mrs", "ms", "and"}   # titles and joiners around part
#                                                       names: "Prof. Dr. Alice:", "Alice and Bob", "Alice/ Bob"


def only_names(r: str, banned: set[str] | frozenset) -> bool:
    """Is the normalized text `r` made only of names in `banned` (normalized part/lecturer names, possibly several
    words), titles and joiners (NAME_FILLERS)? "prof alice", "alice bob" (from "Alice/ Bob:") -> True."""
    if not banned:
        return False
    toks = [t for t in r.split() if t not in NAME_FILLERS]
    names = {tuple(b.split()) for b in banned}
    ok = [True] + [False] * len(toks)                 # ok[i]: toks[:i] splits into names
    for i in range(len(toks)):
        if ok[i]:
            for nm in names:
                if tuple(toks[i:i + len(nm)]) == nm:
                    ok[i + len(nm)] = True
    return bool(toks) and ok[-1]


def verbatim(ref: str, text_norm: str, lines: set[str], line_words: int = 2, banned: set[str] | frozenset = frozenset(),
             also: set[str] | frozenset = frozenset()) -> bool:
    """Is `ref` a verbatim piece of a text: 3+ words inside it, or a whole line of `line_words`+ words, or one of
    `also` (normalized pieces already checked, e.g. the extracted quotes of a past exam cluster) - never a piece made
    only of names in `banned` (normalized part/lecturer names with titles/joiners: a line "Alice" or "Prof. Alice:"
    or "Alice/ Bob:" is no question). One rule for exam_ref (generate, answer) and the extract quote, so a
    quote extract accepts is one answer accepts."""
    r = norm(ref)
    if not r or only_names(r, banned):
        return False
    if r in also:
        return True
    n = len(r.split())
    return (n >= 3 and r in text_norm) or (n >= line_words and r in lines)


def _visible_strings(v: Any) -> list[str]:
    if isinstance(v, str):
        return [v]
    if isinstance(v, list):
        return [s for x in v for s in _visible_strings(x)]
    if isinstance(v, dict):
        return [s for k, x in v.items() if k != "correct" for s in _visible_strings(x)]
    return []


class QuestionSpec:
    """The question schema, its prompt documentation and its checks for one job (allowed formats + course settings).

    formats: allowed formats in display order; weights/guidance: course.json per format; exams: the past-exam text
    (exam_ref must be a verbatim piece of it); figures: textbook figure types for which a question may show the page
    image on the front ([] = off); catalogue: past exam catalogue cluster ids that exam_ref may name ("#c1a2b3")."""

    def __init__(self, formats: list[Format], weights: dict[str, float] | None = None,
                 guidance: dict[str, str] | None = None, exams: str = "", figures: list[str] | None = None,
                 catalogue: dict[str, str] | None = None, field_docs: dict[str, str] | None = None,
                 banned_refs: list[str] | None = None):
        """field_docs: {field: text} replaces the default doc line of these fields in doc() (e.g. a course round with
        its own rules for answer/grading/basis); banned_refs: names that are never an exam_ref on their own (the
        course's parts/lecturers: a line "Alice" in the collection is a heading, not a question)."""
        if not formats:
            raise SystemExit("no question format allowed - check course.json 'formats'")
        self.formats = {f.name: f for f in formats}
        self.weights, self.guidance = weights or {}, guidance or {}
        self.field_docs = dict(field_docs or {})
        self.exams, self.exams_norm = exams, norm(exams)
        self.exam_lines = text_lines(exams)
        self.banned_refs = {norm(x) for x in banned_refs or [] if norm(x)}
        self.figures = list(figures or [])
        self.catalogue = catalogue or {}
        used = {u for f in formats for u in f.uses}
        self.optional = [k for k in OPTIONAL_FIELDS if k in ("options", "order_items", "grading") or k in used]
        self.extra = {k: v for f in formats for k, v in f.fields.items()}
        props: dict[str, Any] = {"format": {"type": "string", "enum": list(self.formats)}, "question": STR,
                                 "points": INT}
        props.update({k: FIELD_SCHEMA[k] for k in self.optional if k != "grading"})
        props.update({k: s for k, (s, _) in self.extra.items()})
        props.update({"answer": STR, "grading": FIELD_SCHEMA["grading"], "explanation": STR, "exam_ref": STR,
                      "basis": STR, "calc": BOOL})
        if self.figures:
            props["figure"] = BOOL
        self.props = props
        self.schema = obj(props)

    # -- prompt ---------------------------------------------------------------------------------------------------
    def names(self, field_name: str) -> str:
        return ", ".join(f.name for f in self.formats.values() if field_name in f.uses)

    def doc(self, field_docs: dict[str, str] | None = None) -> str:
        """The prompt text that documents the question fields. field_docs (or the spec's own field_docs) replaces
        the doc of single fields: {"answer": "3-6 sentences ...", "basis": "the ids of the slides ..."}; "" drops a line."""
        over = {**self.field_docs, **(field_docs or {})}
        lines = self._doc_lines()
        if not over:
            return "\n".join(text for _, text in lines)
        out, done = [], set()
        for k, text in lines:
            if k in over:
                if k not in done and over[k]:
                    out.append(f"- {k}: {over[k]}")
                done.add(k)
            else:
                out.append(text)
        out += [f"- {k}: {d}" for k, d in over.items() if k not in done and d]
        return "\n".join(out)

    def _doc_lines(self) -> list[tuple[str, str]]:
        """(field, text) per doc line; the field is "" for lines that document no single field."""
        fl = list(self.formats.values())
        lines: list[tuple[str, str]] = [("", 'One question (fields; leave unused fields empty: [] or ""):')]

        def add(k: str, text: str) -> None:
            lines.append((k, text))
        if len(fl) == 1:
            add('format', f'- format: always "{fl[0].name}" ({fl[0].describe()})')
        else:
            add('format', "- format: one of this course's formats:")
            for f in fl:
                g = f" {self.guidance[f.name]}" if self.guidance.get(f.name) else ""
                add('format', f'  - "{f.name}" = {f.describe()}{g}')
            if self.weights and len({self.weights.get(f.name, 1) for f in fl}) > 1:
                tot = sum(self.weights.get(f.name, 1) for f in fl)
                add('format', "  Rough distribution over the whole lecture: " + ", ".join(
                    f"{f.name} {round(100 * self.weights.get(f.name, 1) / tot)} %" for f in fl) + ".")
        if len(fl) == 1 and self.guidance.get(fl[0].name):
            add('format', f"  {self.guidance[fl[0].name]}")
        add('question', "- question: the question stem in exam style, short, general, without reference to the slide.")
        add('points', "- points: points as in the exam (see format).")
        if n := self.names("options"):
            add('options', f"""- options (only {n}): each text (short, max. ~20 words), correct, why (1 sentence of technical reasoning).
  Number of options and of correct options: see format.
  Wrong options are typical confusions (neighbouring terms, reversed direction, cause/effect) but clearly wrong.
  No "all/none of the above". Order does not matter (code shuffles it).
  Nothing may give the answer away: all options about the same length and built alike (the correct one is never the
  longest or most detailed; code checks this); no wrong option that is just the literal opposite of the correct one
  ("the pressure rises" vs. "the pressure falls"); no two wrong options that mean the same; no absolute words ("only", "always",
  "never") in the wrong options alone; wrong options plausible enough that no two of them drop out at once.""")
        if n := self.names("order_items"):
            add('order_items', f"- order_items (only {n}): the items in the RIGHT order (code shuffles them for display).")
        if n := self.names("blanks"):
            add('blanks', f"- blanks (only {n}): one per gap [[n]], in order: answer = the expected entry, "
                         "alternatives = equivalent spellings/synonyms that also count as correct ([] if none).")
        if n := self.names("labels"):
            add('labels', f"- labels (only {n}): the expected labels, each label (technical term) and explanation "
                         "(function or feature, one short sentence).")
        for k, (_, d) in self.extra.items():
            add(k, f"- {k}: {d}")
        add('answer', """- answer: model answer. Open formats: what full marks would look like (2-5 sentences or a list).
  Choice/ordering formats: one sentence that sums up the solution.""")
        if n := self.names("grading"):
            add('grading', f"""- grading (only {n}): the marking points, one short point each (about as many as points). For "Name 3 ..." /
  "Name examples/causes ..." one point per correctly named item; when the question allows any items, do not
  prescribe particular ones. ONE entry is enough for that, e.g. "1 point per correctly named cause (e.g. drought,
  disease, habitat loss; other correct ones count too), max. 3" - do not split it into single lines.""")
        add('explanation', "- explanation: 1-2 sentences of study text: the understanding the question tests.")
        if self.exams:
            cat = (' If the past exam question is in the past exam catalogue (below), exam_ref may be its id instead (e.g. "#c1a2b3c4d5e").'
                   if self.catalogue else "")
            add('exam_ref', f"""- exam_ref: if the question matches a past exam question, a VERBATIM piece of that question from the collection
  (5-15 words, exactly as written there, typos included; if the past question is shorter, the whole line); else "".{cat}
  Check this for EVERY question against the collection: if a question tests the same knowledge as a past exam
  question (also worded differently or as a scenario), exam_ref is required; a matching past question without
  exam_ref is an error.""")
        else:
            add('exam_ref', '- exam_ref: always "" (no past exam collection).')
        add('basis', '- basis: which content of the slide (text passage or part of a figure) the question rests on; internal only, "Fig." is allowed here.')
        add('calc', "- calc: true if the question asks for a calculation (insert values, compute a result), else false.")
        if self.figures:
            add('figure', f"""- figure: true = the question shows the student the image of this slide (as an exam shows a figure).
  Only for these recurring textbook figure types: {'; '.join(self.figures)}. The question stays general
  ("Which curve shows ...?", "Name the marked phases of the cell cycle."), never "on the slide"; only when the
  image does not already give the answer away (visible label = solution -> figure=false). Else false.""")
        return lines

    def target(self, seed: str) -> str:
        """Seeded per-page target for formats with `vary` (one call per page otherwise always picks the same count,
        e.g. 3 of 6): '' when no allowed format varies."""
        import random
        rnd = random.Random(seed)
        parts = []
        for f in self.formats.values():
            if not f.vary or f.behaviour not in ("single", "multi"):
                continue
            n = rnd.randint(*f.options)
            k = rnd.randint(max(f.correct[0], 1), min(f.correct[1], n - 1)) if f.behaviour == "multi" else 1
            parts.append(f'a "{f.name}" question, give it {n} options' + (f", {k} of them correct" if f.behaviour == "multi" else ""))
        return ("Target for this slide (so the counts vary across the lecture and give nothing away): if you ask "
                + "; if you ask ".join(parts) + ".") if parts else ""

    # -- checks ---------------------------------------------------------------------------------------------------
    def check_exam_ref(self, ref: str, also: set[str] | frozenset = frozenset()) -> bool:
        """A catalogue id ("#c..."), or a verbatim piece of the collection (formats.verbatim: 3+ words, or a whole
        line of 2+ words), or one of `also` (normalized, e.g. a cluster's checked quotes); never only part names."""
        if ref.strip().startswith("#"):
            return ref.strip()[1:] in self.catalogue
        return verbatim(ref, self.exams_norm, self.exam_lines, 2, self.banned_refs, also)

    def check(self, q: dict[str, Any], label: str, also: set[str] | frozenset = frozenset()) -> list[str]:
        """Problems of one question (empty = ok); `also` = further accepted exam_refs (normalized)."""
        pr: list[str] = []
        f = self.formats.get(q.get("format", ""))
        if f is None:
            return [f"{label}: format {q.get('format')!r} is not allowed here (allowed: {', '.join(self.formats)})"]
        n = f.name
        opts, items = q.get("options", []), q.get("order_items", [])
        n_ok = sum(bool(o["correct"]) for o in opts)
        if not q["question"].strip():
            pr.append(f"{label}: question is empty")
        if not q["answer"].strip() or not q["explanation"].strip():
            pr.append(f"{label}: answer and explanation must not be empty")
        if not f.points[0] <= q["points"] <= f.points[1]:
            pr.append(f"{label}: points {q['points']} outside {f.points[0]}-{f.points[1]}")
        if f.behaviour in ("single", "multi"):
            lo, hi = f.options
            clo, chi = f.correct
            if not (lo <= len(opts) <= hi and clo <= n_ok <= chi):
                pr.append(f"{label}: {n} needs {rng(f.options)} options with {rng(f.correct)} correct "
                          f"(has {len(opts)} / {n_ok} correct)")
            texts = [o["text"].strip().lower() for o in opts]
            if len(set(texts)) != len(texts):
                pr.append(f"{label}: two options have the same text")
            for o in opts:
                if not o["text"].strip() or not o["why"].strip():
                    pr.append(f"{label}: every option needs text and why")
                if any(b in o["text"].lower() for b in BANNED):
                    pr.append(f"{label}: option {o['text']!r} is an 'all/none of the above' option - not allowed")
            for t in giveaway_options(opts):
                pr.append(f"{label}: correct option {t[:40]!r}... is much longer than every wrong option and gives the "
                          "answer away - shorten it or make the wrong options as long and as specific")
        if f.behaviour == "order":
            if not f.items[0] <= len(items) <= f.items[1]:
                pr.append(f"{label}: order needs {f.items[0]}-{f.items[1]} order_items (has {len(items)})")
            if len(set(items)) != len(items):
                pr.append(f"{label}: order_items contain duplicates")
        if "grading" in f.uses and not q.get("grading"):
            pr.append(f"{label}: {n} question needs grading points")
        if f.behaviour == "cloze":
            pr += self._check_cloze(q, f, label)
        if "labels" in f.uses:
            labs = q.get("labels", [])
            if not f.items[0] <= len(labs) <= f.items[1]:
                pr.append(f"{label}: {n} needs {f.items[0]}-{f.items[1]} labels (has {len(labs)})")
            names = [x["label"].strip().lower() for x in labs]
            if len(set(names)) != len(names) or not all(names):
                pr.append(f"{label}: labels must be non-empty and unique")
        for k in self.optional:
            if k not in f.uses and q.get(k):
                pr.append(f"{label}: format {n} must leave {k} empty ([])")
        if f.check:
            pr += [f"{label}: {x}" for x in f.check(q)]
        pr += self._check_visible(q, f, label)
        if q.get("exam_ref", "").strip() and not self.check_exam_ref(q["exam_ref"], also):
            pr.append(f"{label}: exam_ref {q['exam_ref']!r} is not a verbatim piece (3+ words, or a whole line) of the "
                      "past-exam collection (a single word or a lecturer's name is not enough)"
                      + (" nor a catalogue id" if self.catalogue else "")
                      + " - copy it exactly or leave it empty")
        if q.get("figure") and not self.figures:
            pr.append(f"{label}: figure=true is not enabled for this course")
        return pr

    def _check_cloze(self, q: dict[str, Any], f: Format, label: str) -> list[str]:
        pr = []
        marks = [int(m) for m in CLOZE_MARK.findall(q["question"])]
        blanks = q.get("blanks", [])
        if not f.items[0] <= len(blanks) <= f.items[1]:
            pr.append(f"{label}: cloze needs {f.items[0]}-{f.items[1]} blanks (has {len(blanks)})")
        if sorted(marks) != list(range(1, len(blanks) + 1)):
            pr.append(f"{label}: the question must contain the markers [[1]] .. [[{len(blanks)}]] exactly once each, "
                      f"one per blank (found {marks})")
        rest = norm(CLOZE_MARK.sub(" ", q["question"]))
        for i, b in enumerate(blanks, 1):
            if not b["answer"].strip():
                pr.append(f"{label}: blank {i} has no answer")
            elif len(norm(b["answer"])) >= 4 and f" {norm(b['answer'])} " in f" {rest} ":
                pr.append(f"{label}: blank {i} answer {b['answer']!r} also appears in the text and gives itself away")
        return pr

    def _check_visible(self, q: dict[str, Any], f: Format, label: str) -> list[str]:
        relaxed = f.image_ok or bool(q.get("figure"))
        rx = SLIDE_REF_RELAXED if relaxed else SLIDE_REF
        visible = {k: v for k, v in q.items() if k in self.props and k not in ("format", "points", "exam_ref", "basis",
                                                                                  "calc", "figure")}
        for where, v in visible.items():
            for t in _visible_strings(v):
                if m := rx.search(t):
                    return [f"{label}: {where} refers to the slide/figure ({m.group(0)!r}) - the student does not see "
                            "the slide; ask about the content in general terms"]
                if relaxed and (m := FIGURE_NUMBER.search(t)):
                    return [f"{label}: {where} names a figure number ({m.group(0)!r}) - describe the structure instead"]
        return []

    def check_set(self, qs: list[dict[str, Any]]) -> list[str]:
        pr = []
        if len(self.formats) > 1 and len(qs) >= 3 and len({q["format"] for q in qs}) == 1:
            pr.append(f"all {len(qs)} questions use format {qs[0]['format']} - mix the formats")
        stems = [q["question"].strip().lower() for q in qs]
        if len(set(stems)) != len(stems):
            pr.append("two questions have the same stem")
        return pr


def normalize(q: dict[str, Any]) -> dict[str, Any]:
    """A stored question with every field present (the schema has only the fields of the allowed formats)."""
    return {"options": [], "order_items": [], "grading": [], "blanks": [], "labels": [], "calc": False,
            "figure": False, "exam_ref": "", "basis": "", **q}
