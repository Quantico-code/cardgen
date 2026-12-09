# cardgen

Turn your notes into Anki flashcards, offline. One file, no account, no API key.

You wrote the notes. You still have to make the cards. This tool reads your
Markdown, text, CSV or PDF notes and writes a file that Anki imports in one
step. The rules work with no model. A local model makes better cards when you
have one.

## Contents

- [The problem](#the-problem)
- [Requirements](#requirements)
- [Install](#install)
- [Quick start](#quick-start)
- [Import into Anki](#import-into-anki)
- [Examples](#examples)
- [The two engines](#the-two-engines)
- [Options](#options)
- [How it works](#how-it-works)
- [Limits](#limits)
- [Troubleshooting](#troubleshooting)
- [Tests](#tests)
- [Project layout](#project-layout)
- [Licence](#licence)
- [Credits](#credits)

## The problem

Making cards by hand is slow, and it is the step people skip. A cloud tool can
do it, but your notes are your work. They should not leave the machine.

This tool reads the structure you already use: headings, bold terms, and
"X is Y" sentences. It writes a tab-separated file. Anki imports that file
directly.

## Requirements

- Python 3.9 or newer. No packages to install.
- Optional: [Ollama](https://ollama.com) with a model, for better cards.
- Optional: `pdftotext` from poppler, for PDF input.

## Install

**1. Clone and run:**

```bash
git clone https://github.com/Quantico-code/cardgen
cd cardgen
python3 cardgen.py examples/notes.md --dry-run
```

**2. One file, no install:**

```bash
curl -fsSL https://raw.githubusercontent.com/Quantico-code/cardgen/main/cardgen.py -o cardgen.py
python3 cardgen.py notes.md --dry-run
```

**3. Install as a command:**

```bash
pipx install git+https://github.com/Quantico-code/cardgen
cardgen notes.md
```

## Quick start

```bash
python3 cardgen.py examples/notes.md --dry-run
```

Happy with the cards? Write them:

```bash
python3 cardgen.py examples/notes.md
```

That writes `deck.tsv` and, if there are cloze cards, `deck-cloze.tsv`.

## Import into Anki

1. Open Anki and choose **File > Import**.
2. Pick `deck.tsv`.
3. Set **Field separator** to **Tab**.
4. Set **Tags column** to **3**.
5. Set **Note type** to **Basic**. Click Import.

For `deck-cloze.tsv`, repeat the steps and set **Note type** to **Cloze**.

Anki needs two imports because one import uses one note type. The tool keeps
the two kinds apart so you do not have to edit the file.

## Examples

**Rules only, no model:**

```bash
python3 cardgen.py notes.md --no-llm
```

**A local model, for cards the rules cannot see:**

```bash
ollama pull qwen3:4b
python3 cardgen.py notes.md
```

**Several files into one deck:**

```bash
python3 cardgen.py chapter-1.md chapter-2.md chapter-3.md --out course.tsv
```

**A PDF, with `pdftotext` installed:**

```bash
python3 cardgen.py paper.pdf --pdf
```

**Cap the count and drop repeats:**

```bash
python3 cardgen.py notes.md --max 50 --dedupe
```

**Markdown output, for reading:**

```bash
python3 cardgen.py notes.md --format md --out cards.md
```

### Example

Input, from `examples/notes.md`:

```markdown
## Freshness

**Cache-Control** - the header that tells a cache how long a response stays fresh.

An ETag is a short fingerprint of one version of a resource.
```

Output, from `python3 cardgen.py examples/notes.md --no-llm`:

```
$ python3 cardgen.py examples/notes.md --no-llm
wrote deck.tsv
wrote deck-cloze.tsv
5 cards
```

`deck.tsv` has three basic cards:

```
#separator:tab
#html:false
#tags column:3
Cache-Control	the header that tells a cache how long a response stays fresh.	HTTP_caching::Freshness
A response	A response is fresh while its age is less than the lifetime in max-age.	HTTP_caching::Freshness
An ETag	An ETag is a short fingerprint of one version of a resource.	HTTP_caching::Validation
```

`deck-cloze.tsv` has two cloze cards:

```
#separator:tab
#html:false
#tags column:3
{{c1::Vary}} lists the request headers that change the response.	HTTP caching / Shared caches	HTTP_caching::Shared_caches cloze
{{c1::stale-while-revalidate}} lets a cache serve an old copy while it fetches a new one.	HTTP caching / Shared caches	HTTP_caching::Shared_caches cloze
```

The three `#` lines are Anki import settings. Anki reads them and sets the
separator and the tags column for you.

## The two engines

**Rules (always on).** No model needed. It reads the structure of your notes:

| Pattern in your notes | Card |
|---|---|
| `**Term** - definition` | Front: Term, back: definition |
| `Term is a ...` | Front: Term, back: the sentence |
| `- **Term** does X` | Cloze: `{{c1::Term}} does X` |
| `- Term: definition` | Front: Term, back: definition |

Headings become tags. `# Biology` then `## Cells` gives the tag
`Biology::Cells`, which Anki shows as a nested tag.

**Model (optional).** If Ollama answers on `127.0.0.1:11434`, the notes are
split into chunks and each chunk is sent with a prompt that asks for a JSON
array of `{front, back, tags}`. The reply is parsed defensively: code fences
and prose around the array are ignored, and malformed items are dropped. If the
call fails, the tool falls back to the rules and says so.

Use `--no-llm` to skip the model, `--model` to pick another one, and `--host`
for a remote Ollama.

## Options

| Flag | Default | Meaning |
|---|---|---|
| `inputs` | required | `.md`, `.txt`, `.csv` or `.pdf` files |
| `--out PATH` | `deck.tsv` | output file |
| `--format tsv\|csv\|md` | `tsv` | output shape |
| `--max N` | `100` | maximum cards |
| `--model NAME` | `qwen3:4b` | Ollama model |
| `--host URL` | `http://127.0.0.1:11434` | Ollama base URL |
| `--no-llm` | off | rules only |
| `--pdf` | off | treat every input as a PDF |
| `--dedupe` | off | drop cards with the same front |
| `--dry-run` | off | print the cards, write nothing |

## How it works

1. Each input is read as text. A PDF goes through `pdftotext -layout`.
2. The text is split into blocks by heading. Each block keeps its heading path
   as a tag.
3. The rule engine matches the four patterns above and builds cards.
4. If a model is available and `--no-llm` is not set, each chunk goes to
   `/api/generate` with `format: json`. The answer is parsed, and bad items are
   dropped.
5. Cards are deduplicated by front, capped at `--max`, and split into basic and
   cloze lists.
6. The writer escapes tabs and newlines, because the import format is one line
   per card.

## Limits

- It does not write `.apkg` files. It writes text that Anki imports.
- Cloze cards need a separate import with the Cloze note type.
- The rule engine reads structure. Notes with no headings, bold terms or
  "X is Y" sentences give few cards. Use the model for those.
- Tabs and newlines inside a field become spaces, because the import format is
  one line per card.
- A model can write a card that is wrong. Read the deck before you study it.

## Troubleshooting

**`pdftotext not found`** — install poppler: `brew install poppler` on macOS,
`sudo apt install poppler-utils` on Debian and Ubuntu. Without it, `.pdf` input
exits with code 2 and a clear message. Everything else still works.

**No cards from my notes.** The rules need structure. Add headings, bold terms,
or sentences of the form "X is Y". Or run with a model.

**Ollama is not running.** The tool prints a note and uses the rules. That is
normal. Start Ollama if you want the model cards.

**The model is slow.** A 4B model on a laptop takes a few seconds per chunk.
Use `--no-llm` for a fast pass, or a smaller model with `--model`.

**Anki shows one column.** The field separator was not set to Tab. Import
again and set it.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

25 tests. No network needed.

## Project layout

```
cardgen/
  cardgen.py              the whole tool
  examples/notes.md       sample notes
  tests/test_cardgen.py
  README.md
  LICENSE
  pyproject.toml
```

## Licence

The No-Selling Licence v1.0. Copyright (c) 2026 Quanti. Founded by Lucas Owen.
Free to use, not free to sell. See `LICENSE`.
Commercial use needs a written licence and the credit terms in section 4.

## Credits

- Python standard library only. No runtime dependencies.
- [Ollama](https://github.com/ollama/ollama) (MIT), optional, for the model engine.
- [poppler](https://poppler.freedesktop.org/) `pdftotext` (GPL-2.0), optional, for PDF input.

This tool is not affiliated with Anki, Ollama or poppler.
