# one-call-per-unit

A small Python framework for large document and data jobs with [Claude](https://www.anthropic.com/claude): the input is split into units (a PDF page, an [Anki](https://github.com/ankitects/anki) note, a row), each unit gets one checked API call per round, and the stored answers are built into files.

## What it does

- Splits an input into units with stable ids and asks one question per unit and round, with a cached system prompt shared by all units of a round.
- Requests every answer as JSON that follows a JSON Schema, checks it in code and sends it back with the problems found, up to three attempts.
- Stores answers per unit in `results/<round>.jsonl`. A re-run only redoes missing, failed or outdated units, so an interrupted job continues where it stopped.
- Builds the deliverable (PDF, Anki deck, dictionary, ...) from the stored answers without further API calls.
- Runs calls through the Anthropic API with an API key, or through a logged-in [Claude Code](https://github.com/anthropics/claude-code) CLI (`--backend cli`).

The repository holds the engine, the guides, a template and two example workflows:

| Path | Contents |
| --- | --- |
| `core/` | The engine (`unitpipe.py`), the Claude Code CLI backend and input loaders for PDFs and Anki packages. See [core/README.md](core/README.md). |
| `guides/` | How to design a workflow: scoping, prompts, validation, rounds, results and API settings. |
| `_template/` | A starting point for a new workflow, with a small example job. |
| `tasks/ExamPrep/` | Turns lecture PDFs into page summaries, practice exams and an Anki deck per course. See [tasks/ExamPrep/CLAUDE.md](tasks/ExamPrep/CLAUDE.md). |
| `tasks/AnkiStarDict/` | Turns a Japanese grammar or keigo Anki deck into a [StarDict](https://github.com/huzheng001/stardict-3) dictionary and a test book for [KOReader](https://github.com/koreader/koreader). See [tasks/AnkiStarDict/CLAUDE.md](tasks/AnkiStarDict/CLAUDE.md). |

## Requirements

- Python 3.10 or newer
- An Anthropic API key, or the Claude Code CLI (`claude` on `PATH`, logged in) for `--backend cli`
- For the PDFs of `tasks/ExamPrep`: the [DejaVu fonts](https://github.com/dejavu-fonts/dejavu-fonts) (optional; without them a built-in font with fewer characters is used)

## Install

```sh
git clone https://github.com/SaibotiX/one-call-per-unit.git
cd one-call-per-unit
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements.txt
```

## Usage

Create a workflow from the template, then run a job through it:

```sh
cp -r _template tasks/MyWorkflow                     # then fill in pipeline.py and CLAUDE.md
cd tasks/MyWorkflow
python pipeline.py --job Example status              # the example job from the template (jobs/Example/)
python pipeline.py --job Example --dry-run run process
python pipeline.py --job Example --limit 3 run process
python pipeline.py --job Example all                 # run all rounds, then build the output
```

A new input is a new job: `python pipeline.py --job Name --new-job status` creates `jobs/Name/`, then put the inputs into `jobs/Name/input/`. Each job lives in `jobs/<Job>/` with its own `input/`, `results/`, `output/`, `logs/` and `cache/` folders. Global options go before the command; `python pipeline.py --job Example --help` lists them. Inputs, results and outputs of jobs are ignored by Git (`.gitignore`); only the reusable workflow code is versioned.

`CLAUDE.md` holds instructions that Claude Code reads when it operates this repository; the Python code does not read it. Each workflow has its own `CLAUDE.md` with its rounds, decisions and jobs.

## Configuration

- API key, in this order: `--api-key`, the `ANTHROPIC_API_KEY` environment variable, the nearest `.api_key` file from the job folder up to the repository root (job, workflow, `tasks/`, root; ignored by Git), or a hidden prompt.
- `--backend cli` runs every call through the local `claude -p` on its login instead of the API key.
- `--model`, `--effort`, `--workers`, `--limit`, `--id`, `--force`, `--stale`, `--with`, `--no-fallback`: see [core/README.md](core/README.md).
- Per job settings: `jobs/<Job>/job.json`. Per course settings of `tasks/ExamPrep`: `course.json` (see [tasks/ExamPrep/examprep/README.md](tasks/ExamPrep/examprep/README.md)).
- `EXAMPREP_FONT_DIR`: folder with `DejaVuSans.ttf` and `DejaVuSans-Bold.ttf` for the ExamPrep PDFs (default `/usr/share/fonts/truetype/dejavu`).

## Third-party

| Name | Link | License |
| --- | --- | --- |
| Anki | https://github.com/ankitects/anki | AGPL-3.0-or-later |
| Anthropic Python SDK | https://github.com/anthropics/anthropic-sdk-python | Apache-2.0 |
| Claude | https://www.anthropic.com/claude | Proprietary (terms: https://www.anthropic.com/legal/commercial-terms; with a claude.ai login: https://www.anthropic.com/legal/consumer-terms) |
| Claude Code | https://github.com/anthropics/claude-code | Proprietary (terms: https://www.anthropic.com/legal/commercial-terms) |
| DejaVu fonts | https://github.com/dejavu-fonts/dejavu-fonts | Bitstream-Vera; Arev Fonts license (no SPDX identifier) for the glyphs taken from the Arev fonts; DejaVu changes public domain; not bundled, read from the system |
| genanki | https://github.com/kerrickstaley/genanki | MIT |
| KOReader | https://github.com/koreader/koreader | AGPL-3.0-only |
| PyMuPDF | https://github.com/pymupdf/PyMuPDF | AGPL-3.0-only |
| python-zstandard | https://github.com/indygreg/python-zstandard | BSD-3-Clause |
| ReportLab | https://www.reportlab.com | BSD-3-Clause |
| StarDict | https://github.com/huzheng001/stardict-3 | GPL-3.0-or-later; only the file format is written, no code is copied |

## AI-generated

Every line of code in this repository, except the third-party components listed above, was generated by AI.

## Disclaimer

This project is not maintained. Issues, pull requests and questions will not be answered, and no updates are planned.
It is provided as is, without warranty of any kind. You use it entirely at your own risk and are solely responsible for how you use it, including compliance with all laws, terms of service and licenses that apply to you. SaibotiX accepts no liability for any damage, loss or legal consequence arising from its use.
Names of third-party projects, products and services are used only to identify them. This project is not affiliated with or endorsed by any of them.

## License

MIT, see [LICENSE](LICENSE). Third-party components keep their own licenses as listed above.
