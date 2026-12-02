"""examprep - shared code of the ExamPrep course workflows (tasks/ExamPrep/<Course>/pipeline.py).

    import sys; from pathlib import Path
    sys.path.insert(0, str(next(p for p in Path(__file__).resolve().parents if (p / "examprep").is_dir())))
    from examprep import Course, Format, Round, Unit, OPUS

    course = Course(__file__)          # reads course.json next to pipeline.py
    # course.add_format(...), course.add_round(...), course.add_command(...), course.on_build(...), ...
    course.main()

Reference: examprep/README.md. Never edit examprep for one course: use the extension points.
"""

from .common import COLLECTION, ROOT  # noqa: F401  (puts core/ on sys.path first)
from unitpipe import HAIKU, OPUS, SONNET, Caller, Project, Round, Store, Unit, must_contain, pick_model  # noqa: F401,E402
from .formats import (BUILTIN, SLIDE_REF_RELAXED, SLIDE_REF, Format, QuestionSpec, arrange, giveaway_options,  # noqa: F401,E402
                      is_numeric, normalize, verbatim)
from .pages import page_png, select_pages  # noqa: F401,E402
from .course import DEFAULTS, Course  # noqa: F401,E402

__all__ = ["Course", "Format", "Round", "Unit", "Project", "Store", "Caller", "OPUS", "SONNET", "HAIKU", "pick_model",
           "must_contain", "BUILTIN", "SLIDE_REF", "SLIDE_REF_RELAXED", "QuestionSpec", "giveaway_options", "is_numeric",
           "page_png", "select_pages", "DEFAULTS", "arrange", "normalize", "verbatim"]
