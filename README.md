# cardgen

Turn your notes into Anki flashcards, offline. One file, no account, no API key.

## Quick start

```bash
git clone https://github.com/Quantico-code/cardgen
cd cardgen
python3 cardgen.py examples/notes.md --dry-run
```

Happy with the cards? Write them:

```bash
python3 cardgen.py examples/notes.md
```

That writes `deck.tsv` and, if there are cloze cards, `deck-cloze.tsv`.

## What it does

- Reads Markdown, plain text, CSV and PDF notes.
- Extracts cards with plain rules, with no model and no network.
- Uses a local Ollama model when one is running, for better cards.
- Writes a file that Anki imports directly.
- Keeps cloze cards in a second file, because Anki uses one note type per import.
- Dedupes, caps the count, and has a dry run that writes nothing.

## Import into Anki

1. Open Anki and choose **File > Import**.
2. Pick `deck.tsv`.
3. Set **Field separator** to **Tab**.
4. Set **Tags column** to **3**.
5. Set **Note type** to **Basic**. Click Import.

For `deck-cloze.tsv`, repeat the steps and set **Note type** to **Cloze**.

## Example

Input, from `examples/notes.md`:

```markdown
## Freshness

**Cache-Control** - the header that tells a cache how long a response stays fresh.

An ETag is a short fingerprint of one version of a resource.
```

Output, from `python3 cardgen.py examples/notes.md --no-llm`:

```
Cache-Control	the header that tells a cache how long a response stays fresh.	HTTP_caching::Freshness
An ETag	An ETag is a short fingerprint of one version of a resource.	HTTP_caching::Validation
{{c1::Vary}} lists the request headers that change the response.	HTTP caching / Shared caches	HTTP_caching::Shared_caches cloze
```

The first two go to `deck.tsv`. The third goes to `deck-cloze.tsv`.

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

```bash
ollama pull qwen3:4b
python3 cardgen.py notes.md
```

Use `--no-llm` to skip the model, `--model` to pick another one, and `--host`
for a remote Ollama.

## Options

```
--out PATH        output file (default: deck.tsv)
--format tsv|csv|md
--max N           maximum cards (default: 100)
--model NAME      Ollama model (default: qwen3:4b)
--host URL        Ollama base URL
--no-llm          rules only
--pdf             treat every input as a PDF
--dedupe          drop cards with the same front
--dry-run         print the cards, write nothing
```

## PDF input

PDF reading uses `pdftotext` from poppler. Install it first:

```bash
brew install poppler        # macOS
sudo apt install poppler-utils   # Debian and Ubuntu
```

Without it, `.pdf` input exits with code 2 and a clear message. Everything else
still works.

## Built on

- Python standard library only. No runtime dependencies.
- [Ollama](https://github.com/ollama/ollama) (MIT), optional, for the model engine.
- [poppler](https://poppler.freedesktop.org/) `pdftotext` (GPL-2.0), optional, for PDF input.

## Limits

- It does not write `.apkg` files. It writes text that Anki imports.
- Cloze cards need a separate import with the Cloze note type.
- The rule engine reads structure. Notes with no headings, bold terms or
  "X is Y" sentences give few cards. Use the model for those.
- Tabs and newlines inside a field become spaces, because the import format is
  one line per card.

## Tests

```bash
python3 -m unittest discover -s tests -v
```

25 tests. No network needed.

## Licence

The No-Selling Licence v1.0. Copyright (c) 2026 Quanti. Free to use, not
free to sell. See `LICENSE`.
Commercial use needs a written licence and the credit terms in section 4.
