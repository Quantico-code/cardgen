#!/usr/bin/env python3
"""cardgen - turn notes into Anki flashcards, offline.

Reads Markdown, text, CSV or PDF notes and writes a file that Anki imports
directly. Uses a local Ollama model when one is running, and a built-in
rule-based extractor when it is not.
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import List, Optional, Sequence

DEFAULT_MODEL = "qwen3:4b"
DEFAULT_HOST = "http://127.0.0.1:11434"
DEFAULT_MAX = 100
MAX_FRONT_CHARS = 120
CHUNK_CHARS = 3000

TSV_HEADER = ["#separator:tab", "#html:false", "#tags column:3"]

_STOP_SUBJECTS = {
    "it", "this", "that", "there", "these", "those", "they",
    "he", "she", "we", "you", "i", "which", "what", "who",
}

_HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
_BULLET_RE = re.compile(r"^\s{0,3}(?:[-*+]|\d{1,2}[.)])\s+(.*)$")
_BOLD_ANY_RE = re.compile(r"\*\*(?P<term>[^*]{2,80})\*\*")
_BOLD_COLON_RE = re.compile(
    r"^\*\*(?P<term>[^*]{2,80})\*\*\s*[-:\u2014]\s*(?P<def>.{5,400})$"
)
_BOLD_IS_RE = re.compile(
    r"^\*\*(?P<term>[^*]{2,80})\*\*\s+(?:is|are|means|refers to)\s+(?P<def>.{5,400})$"
)
_COLON_RE = re.compile(r"^(?P<term>[^:]{2,60}):\s+(?P<def>.{8,400})$")
_IS_RE = re.compile(
    r"^(?P<subj>[A-Z][^.!?;:]{2,60}?)\s+"
    r"(?:is|are|means|refers to|describes|denotes)\s+"
    r"(?P<rest>[^.!?]{10,300})[.!?]?$"
)


class UsageError(Exception):
    """A problem with the input or the environment, not a bug."""


@dataclass
class Card:
    front: str
    back: str
    tags: List[str] = field(default_factory=list)
    cloze: bool = False


@dataclass
class Block:
    kind: str  # "para" or "bullet"
    text: str
    heading: str


# --------------------------------------------------------------------------
# Text helpers
# --------------------------------------------------------------------------

def clean_inline(s: str) -> str:
    """Strip light Markdown and collapse whitespace."""
    s = re.sub(r"!\[([^\]]*)\]\([^)]*\)", r"\1", s)
    s = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", s)
    s = re.sub(r"`([^`]+)`", r"\1", s)
    s = re.sub(r"\*\*([^*]+)\*\*", r"\1", s)
    s = re.sub(r"(?<!\*)\*([^*]+)\*(?!\*)", r"\1", s)
    s = re.sub(r"__([^_]+)__", r"\1", s)
    s = re.sub(r"\s+", " ", s)
    return s.strip()


def flatten(s: str) -> str:
    """Make a string safe for one TSV or CSV field."""
    return re.sub(r"\s+", " ", s.replace("\t", " ")).strip()


def tagify(tag: str) -> str:
    """Turn a heading into one Anki tag. Spaces are not allowed in tags."""
    t = re.sub(r"\s+", "_", tag.strip())
    t = re.sub(r"[^\w:._-]", "", t)
    t = re.sub(r"_+", "_", t)
    return t.strip("_")


def first_sentence(text: str) -> str:
    m = re.search(r"[.!?](?:\s|$)", text)
    if m:
        return text[: m.start() + 1].strip()
    return text.strip()


def _good_term(term: str) -> bool:
    t = term.strip()
    if not t or len(t) > MAX_FRONT_CHARS:
        return False
    words = t.split()
    if not (1 <= len(words) <= 8):
        return False
    if words[0].lower() in _STOP_SUBJECTS:
        return False
    if t.endswith((",", ";", ":")):
        return False
    return True


def _tags(heading: str, extra: Optional[str] = None) -> List[str]:
    tags: List[str] = []
    if heading:
        parts = [p for p in heading.split(" / ") if p]
        if parts:
            tags.append(tagify("::".join(parts)))
    if extra:
        tags.append(extra)
    return tags


# --------------------------------------------------------------------------
# Block parsing
# --------------------------------------------------------------------------

def split_blocks(text: str) -> List[Block]:
    """Split Markdown into paragraphs and bullets, with their heading path."""
    blocks: List[Block] = []
    headings: List[str] = []
    buf: List[str] = []
    kind = "para"

    def flush() -> None:
        nonlocal buf, kind
        if buf:
            joined = " ".join(x.strip() for x in buf).strip()
            if joined:
                blocks.append(Block(kind, joined, " / ".join(headings[-2:])))
        buf = []
        kind = "para"

    for raw in text.splitlines():
        line = raw.rstrip()
        if not line.strip():
            flush()
            continue
        m = _HEADING_RE.match(line)
        if m:
            flush()
            level = len(m.group(1))
            title = clean_inline(m.group(2))
            headings = headings[: level - 1]
            while len(headings) < level - 1:
                headings.append("")
            headings.append(title)
            continue
        m = _BULLET_RE.match(line)
        if m:
            flush()
            kind = "bullet"
            buf.append(m.group(1))
            continue
        if kind == "bullet" and buf and (line.startswith("  ") or line.startswith("\t")):
            buf.append(line.strip())
            continue
        buf.append(line)
    flush()
    return blocks


# --------------------------------------------------------------------------
# Rule-based extractor
# --------------------------------------------------------------------------

def _cards_from_bullet(block: Block) -> List[Card]:
    text = block.text.strip()
    m = _BOLD_ANY_RE.search(text)
    if m:
        term = clean_inline(m.group("term"))
        rest = clean_inline(text[: m.start()] + " " + text[m.end():])
        if not term:
            return []
        front = "{{c1::%s}}%s" % (term, (" " + rest) if rest else "")
        return [Card(
            front=front,
            back=block.heading or "cloze",
            tags=_tags(block.heading, "cloze"),
            cloze=True,
        )]
    m = _COLON_RE.match(text)
    if m:
        term = clean_inline(m.group("term"))
        definition = clean_inline(m.group("def"))
        if _good_term(term) and len(definition) >= 8:
            return [Card(front=term, back=definition, tags=_tags(block.heading))]
    return []


def _cards_from_paragraph(block: Block) -> List[Card]:
    text = block.text.strip()
    m = _BOLD_COLON_RE.match(text) or _BOLD_IS_RE.match(text)
    if m:
        term = clean_inline(m.group("term"))
        definition = clean_inline(m.group("def"))
        if _good_term(term) and len(definition) >= 5:
            return [Card(front=term, back=definition, tags=_tags(block.heading))]
    sentence = first_sentence(text)
    m = _IS_RE.match(sentence)
    if m:
        subj = clean_inline(m.group("subj"))
        rest = clean_inline(m.group("rest"))
        if _good_term(subj) and len(rest) >= 10:
            return [Card(
                front=subj,
                back=clean_inline(sentence),
                tags=_tags(block.heading),
            )]
    return []


def heuristic_cards(text: str, max_cards: int = DEFAULT_MAX) -> List[Card]:
    """Extract cards with plain rules. No model, no network."""
    cards: List[Card] = []
    for block in split_blocks(text):
        if len(cards) >= max_cards:
            break
        if block.kind == "bullet":
            cards.extend(_cards_from_bullet(block))
        else:
            cards.extend(_cards_from_paragraph(block))
    return cards[:max_cards]


# --------------------------------------------------------------------------
# Model extractor
# --------------------------------------------------------------------------

PROMPT = """You write Anki flashcards from study notes.

Rules:
- One fact per card. Front is a short question or term. Back is the answer.
- Use the words of the notes. Do not invent facts.
- 3 to 8 cards per chunk.
- Return ONLY a JSON array. No prose, no code fence.
- Each item: {{"front": "...", "back": "...", "tags": "tag1,tag2"}}

Notes:
{chunk}
"""


def chunk_text(text: str, limit: int = CHUNK_CHARS) -> List[str]:
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    chunks: List[str] = []
    cur = ""
    for p in paras:
        if cur and len(cur) + len(p) + 2 > limit:
            chunks.append(cur)
            cur = p
        else:
            cur = (cur + "\n\n" + p).strip() if cur else p
    if cur:
        chunks.append(cur)
    return chunks


def build_prompt(chunk: str) -> str:
    return PROMPT.format(chunk=chunk)


def extract_json_array(raw: Optional[str]) -> List[object]:
    """Find the first JSON array in a model reply, fences and prose included."""
    if not raw:
        return []
    s = raw.strip()
    s = re.sub(r"^```[a-zA-Z]*\s*", "", s)
    s = re.sub(r"\s*```$", "", s)
    start = s.find("[")
    end = s.rfind("]")
    if start == -1 or end == -1 or end <= start:
        return []
    try:
        data = json.loads(s[start: end + 1])
    except (json.JSONDecodeError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    return data


def cards_from_model(raw: Optional[str]) -> List[Card]:
    cards: List[Card] = []
    for item in extract_json_array(raw):
        if not isinstance(item, dict):
            continue
        front = item.get("front")
        back = item.get("back")
        if not isinstance(front, str) or not isinstance(back, str):
            continue
        front = clean_inline(front)
        back = clean_inline(back)
        if not front or not back:
            continue
        tags_raw = item.get("tags", "")
        if isinstance(tags_raw, list):
            tags = [tagify(str(t)) for t in tags_raw]
        else:
            tags = [tagify(t) for t in str(tags_raw).split(",")]
        tags = [t for t in tags if t]
        cards.append(Card(front=front, back=back, tags=tags))
    return cards


def ollama_available(host: str, timeout: float = 1.5) -> bool:
    try:
        url = host.rstrip("/") + "/api/tags"
        with urllib.request.urlopen(url, timeout=timeout) as r:
            return r.status == 200
    except (urllib.error.URLError, OSError, ValueError):
        return False


THINK_RE = re.compile(r"<think\b.*?</think>", re.DOTALL | re.IGNORECASE)


def strip_thinking(text: str) -> str:
    """Remove a reasoning model's think block from its answer."""
    if not text:
        return ""
    cleaned = THINK_RE.sub("", text)
    lowered = cleaned.lower()
    if "<think" in lowered:
        cleaned = cleaned[: lowered.find("<think")]
    return cleaned.strip()


def ollama_generate(prompt: str, model: str = DEFAULT_MODEL,
                    host: str = DEFAULT_HOST, timeout: int = 180) -> Optional[str]:
    body = json.dumps({"model": model, "prompt": prompt, "stream": False}).encode()
    req = urllib.request.Request(
        host.rstrip("/") + "/api/generate",
        data=body,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return strip_thinking(json.loads(r.read().decode())["response"])
    except (urllib.error.URLError, OSError, KeyError, ValueError):
        return None


def model_cards(text: str, model: str, host: str) -> Optional[List[Card]]:
    cards: List[Card] = []
    for chunk in chunk_text(text):
        raw = ollama_generate(build_prompt(chunk), model=model, host=host)
        if raw is None:
            return None
        cards.extend(cards_from_model(raw))
    return cards


# --------------------------------------------------------------------------
# Output
# --------------------------------------------------------------------------

def normalize_front(s: str) -> str:
    s = s.lower()
    s = re.sub(r"\{\{c\d+::(.*?)\}\}", r"\1", s)
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def dedupe(cards: Sequence[Card]) -> List[Card]:
    seen = set()
    out: List[Card] = []
    for c in cards:
        key = normalize_front(c.front)
        if key in seen:
            continue
        seen.add(key)
        out.append(c)
    return out


def split_cards(cards: Sequence[Card]) -> tuple:
    basic = [c for c in cards if not c.cloze]
    cloze = [c for c in cards if c.cloze]
    return basic, cloze


def format_tsv(cards: Sequence[Card]) -> str:
    lines = list(TSV_HEADER)
    for c in cards:
        lines.append("\t".join([
            flatten(c.front),
            flatten(c.back),
            " ".join(tagify(t) for t in c.tags),
        ]))
    return "\n".join(lines) + "\n"


def format_csv(cards: Sequence[Card]) -> str:
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(["front", "back", "tags"])
    for c in cards:
        w.writerow([
            flatten(c.front),
            flatten(c.back),
            " ".join(tagify(t) for t in c.tags),
        ])
    return buf.getvalue()


def format_md(cards: Sequence[Card]) -> str:
    out: List[str] = []
    for c in cards:
        out.append("## " + flatten(c.front))
        out.append("")
        out.append(flatten(c.back))
        if c.tags:
            out.append("")
            out.append("Tags: " + " ".join(c.tags))
        out.append("")
    return "\n".join(out).rstrip() + "\n"


def write_outputs(cards: Sequence[Card], out_path: str, fmt: str) -> List[str]:
    """Write the cards. Cloze cards go to a second file, because Anki uses
    one note type per import."""
    if fmt == "md":
        with open(out_path, "w", encoding="utf-8") as f:
            f.write(format_md(cards))
        return [out_path]

    formatter = format_tsv if fmt == "tsv" else format_csv
    basic, cloze = split_cards(cards)
    written: List[str] = []

    def write(path: str, group: Sequence[Card]) -> None:
        with open(path, "w", encoding="utf-8") as f:
            f.write(formatter(group))
        written.append(path)

    if basic:
        write(out_path, basic)
    if cloze:
        if basic:
            stem, ext = os.path.splitext(out_path)
            write(stem + "-cloze" + ext, cloze)
        else:
            write(out_path, cloze)
    return written


# --------------------------------------------------------------------------
# Input
# --------------------------------------------------------------------------

def read_pdf(path: str) -> str:
    exe = shutil.which("pdftotext")
    if not exe:
        raise UsageError(
            "pdftotext not found. Install poppler first: "
            "brew install poppler (macOS) or apt install poppler-utils (Linux)"
        )
    try:
        proc = subprocess.run(
            [exe, "-layout", path, "-"],
            capture_output=True, text=True, timeout=120,
        )
    except (OSError, subprocess.SubprocessError) as e:
        raise UsageError("pdftotext failed: %s" % e)
    if proc.returncode != 0:
        raise UsageError("pdftotext failed: %s" % proc.stderr.strip()[:200])
    return proc.stdout


def read_input(path: str, force_pdf: bool = False) -> str:
    if not os.path.exists(path):
        raise UsageError("file not found: %s" % path)
    ext = os.path.splitext(path)[1].lower()
    if ext == ".pdf" or force_pdf:
        return read_pdf(path)
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError as e:
        raise UsageError("cannot read %s: %s" % (path, e))


def read_csv_cards(path: str) -> List[Card]:
    try:
        with open(path, newline="", encoding="utf-8", errors="replace") as f:
            rows = list(csv.reader(f))
    except OSError as e:
        raise UsageError("cannot read %s: %s" % (path, e))
    if not rows:
        return []
    header = [h.strip().lower() for h in rows[0]]
    if "front" in header and "back" in header:
        fi, bi = header.index("front"), header.index("back")
        body = rows[1:]
    elif "question" in header and "answer" in header:
        fi, bi = header.index("question"), header.index("answer")
        body = rows[1:]
    else:
        fi, bi = 0, 1
        body = rows
    ti = header.index("tags") if "tags" in header else None
    cards: List[Card] = []
    for row in body:
        if len(row) <= max(fi, bi):
            continue
        front = clean_inline(row[fi])
        back = clean_inline(row[bi])
        if not front or not back:
            continue
        tags: List[str] = []
        if ti is not None and len(row) > ti:
            tags = [tagify(t) for t in row[ti].split(",") if t.strip()]
        cards.append(Card(front=front, back=back, tags=tags))
    return cards


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="cardgen",
        description="Turn notes into Anki flashcards, offline.",
    )
    p.add_argument("inputs", nargs="+", help="notes files (.md, .txt, .csv, .pdf)")
    p.add_argument("--out", default=None, help="output file (default: deck.tsv)")
    p.add_argument("--format", choices=["tsv", "csv", "md"], default="tsv")
    p.add_argument("--max", type=int, default=DEFAULT_MAX,
                   help="maximum cards (default: 100)")
    p.add_argument("--model", default=DEFAULT_MODEL, help="Ollama model name")
    p.add_argument("--host", default=DEFAULT_HOST, help="Ollama base URL")
    p.add_argument("--no-llm", action="store_true",
                   help="use the built-in rule extractor only")
    p.add_argument("--pdf", action="store_true",
                   help="treat every input as a PDF")
    p.add_argument("--dedupe", action="store_true",
                   help="drop cards with the same front")
    p.add_argument("--dry-run", action="store_true",
                   help="print the cards and write nothing")
    return p


def _run(args: argparse.Namespace) -> int:
    if args.max < 1:
        raise UsageError("--max must be 1 or more")

    cards: List[Card] = []
    text_parts: List[str] = []
    for path in args.inputs:
        ext = os.path.splitext(path)[1].lower()
        if ext == ".csv" and not args.pdf:
            cards.extend(read_csv_cards(path))
        else:
            text_parts.append(read_input(path, force_pdf=args.pdf))
    text = "\n\n".join(text_parts).strip()

    if text:
        use_model = not args.no_llm
        if use_model and not ollama_available(args.host):
            print("note: no Ollama at %s, using the built-in extractor" % args.host,
                  file=sys.stderr)
            print("      to use a model: install Ollama from https://ollama.com "
                  "then run: ollama pull %s" % args.model, file=sys.stderr)
            use_model = False
        if use_model:
            generated = model_cards(text, args.model, args.host)
            if generated is None:
                print("note: the model call failed, using the built-in extractor",
                      file=sys.stderr)
                generated = heuristic_cards(text, args.max)
            elif not generated:
                print("note: the model returned no cards, using the built-in extractor",
                      file=sys.stderr)
                generated = heuristic_cards(text, args.max)
            cards.extend(generated)
        else:
            cards.extend(heuristic_cards(text, args.max))

    if args.dedupe:
        cards = dedupe(cards)
    cards = cards[: args.max]

    if not cards:
        print("error: no cards found in the input", file=sys.stderr)
        return 2

    if args.dry_run:
        for i, c in enumerate(cards, 1):
            print("%d. [%s] %s" % (i, "cloze" if c.cloze else "basic",
                                   flatten(c.front)))
            print("   -> %s" % flatten(c.back))
        print("")
        print("%d cards (dry run, nothing written)" % len(cards))
        return 0

    out = args.out or ("deck." + args.format)
    written = write_outputs(cards, out, args.format)
    for path in written:
        print("wrote %s" % path)
    print("%d cards" % len(cards))
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return _run(args)
    except UsageError as e:
        print("error: %s" % e, file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
