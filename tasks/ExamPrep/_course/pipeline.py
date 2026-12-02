#!/usr/bin/env python3
"""<Course>: summaries, exam questions, past exam catalogue, course deck.
Settings: course.json; state and decisions: CLAUDE.md here; API: tasks/ExamPrep/examprep/README.md.

  python pipeline.py --job Lecture01 --new-job status   # then put the lecture PDF into jobs/Lecture01/input/
  python pipeline.py --job Lecture01 full               # summarize, context, overview, generate, dedup, build
  python pipeline.py --job Lecture01 status | build
  mkdir -p jobs/PastExams && echo '{"kind": "past_exams"}' > jobs/PastExams/job.json   # reads course.json past_exams
  python pipeline.py --job PastExams full               # extract, merge, answer, build
  python pipeline.py deck | print | jobs                # course level (no --job)
"""
import sys
from pathlib import Path

# examprep lives in tasks/ExamPrep/, the parent of this course folder: walk up until a folder contains it
sys.path.insert(0, str(next(p for p in Path(__file__).resolve().parents if (p / "examprep").is_dir())))
from examprep import Course  # noqa: E402  (also: Format, Round, Unit, OPUS - see examprep/README.md)

course = Course(__file__)
# Course-specific formats, rounds, commands and build hooks go here (examprep/README.md "Extension points"), e.g.
# course.add_question_views(fn) for own questions in Test.pdf/Quiz.md/deck, course.add_test_pages(fn) for own pages.

if __name__ == "__main__":
    course.main()
