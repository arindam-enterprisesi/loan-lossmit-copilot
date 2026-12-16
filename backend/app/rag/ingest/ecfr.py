"""Regulation X from the eCFR: fetch a section, split it into passages, write a source file.

    uv run python -m app.rag.ingest.ecfr                      # latest eCFR date, five sections
    uv run python -m app.rag.ingest.ecfr --date 2026-12-07    # a pinned date
    uv run python -m app.rag.ingest.ecfr --from-dir ../saved  # saved s1024.41.xml ... instead

The text is copied exactly as the eCFR prints it, so a source made here is labelled
``authoritative`` with the date it is up to date as of. The eCFR is an unofficial copy of the
Code of Federal Regulations; confirm with the official edition before relying on it.

The eCFR gives each section as a flat list of paragraphs. The nesting is in the labels, so this
module rebuilds it: ``(c)`` then ``(1)`` then ``(i)`` then ``(A)`` then ``(1)`` again. A paragraph
whose labels run together ("(c) Evaluation...—(1) Complete application...") belongs to the last of
them, (c)(1), because that is the part it states. A paragraph that fits the passage limit with
everything under it is one passage. A longer one is split: each part under it becomes a passage of
its own, and text that belongs to no part stays with the paragraph. A passage's ID is its labels,
so ``(c)(2)(ii)`` is ``reg-x-1024-41.c.2.ii``, and a short paragraph such as (b) keeps the ID
``reg-x-1024-41.b`` that the rules cite. A paragraph that was split has no passage of its own, so
``reg-x-1024-41.c`` is now the group ``reg-x-1024-41.c.*``.

The downloaded file is untrusted data: nothing here runs it or parses it with an XML library. Only
the few tags the eCFR uses for a section are accepted, and any other tag stops the run so a person
looks at it.
"""

from __future__ import annotations

import argparse
import gzip
import html
import re
import sys
import urllib.request
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import yaml

from app.rag.lint import get_topics
from app.rag.sources import BACKEND_ROOT

API = "https://www.ecfr.gov/api/versioner/v1"
SECTIONS = ("1024.35", "1024.36", "1024.39", "1024.40", "1024.41")
PUBLISHER = "Consumer Financial Protection Bureau (eCFR)"
NOTICE = (
    "Text copied from the eCFR, an unofficial copy of the Code of Federal Regulations. "
    "Not legal advice; confirm with your compliance team."
)
MAX_DOWNLOAD_BYTES = 2_000_000

# The topic a section's passages carry (rag_topics.yaml). 1024.41 is told apart by its letter.
SECTION_TOPIC = {
    "1024.35": "regx.error_resolution",
    "1024.36": "regx.information_request",
    "1024.39": "regx.early_intervention",
    "1024.40": "regx.continuity_of_contact",
}
LETTER_TOPIC_41 = {
    "b": "regx.receipt",
    "c": "regx.evaluation",
    "d": "regx.denial",
    "e": "regx.borrower_response",
    "f": "regx.foreclosure_referral",
    "g": "regx.foreclosure_sale",
    "h": "regx.appeal",
    "i": "regx.duplicate_request",
}

_ALLOWED_TAGS = frozenset({"DIV8", "HEAD", "P", "I", "CITA"})
_TAG = re.compile(r"<\s*/?\s*([A-Za-z0-9]+)")
_PARAGRAPH = re.compile(r"<P>(.*?)</P>", re.DOTALL)
_HEAD = re.compile(r"<HEAD>(.*?)</HEAD>", re.DOTALL)
_LABEL = re.compile(r"\s*\(([A-Za-z0-9]{1,5})\)\s*")
_ITALIC = re.compile(r"<I>(.*?)</I>", re.DOTALL)
_DASH = re.compile(r"[\s—]*")
_ROMAN = ("i", "ii", "iii", "iv", "v", "vi", "vii", "viii", "ix", "x", "xi", "xii", "xiii", "xiv")


class IngestError(Exception):
    """The eCFR text is not in a form this module is willing to read."""


# ---------- the label ladder ----------
# Five levels: a letter, a number, a roman numeral, a capital letter, a number again.


def _levels_of(label: str) -> list[int]:
    out: list[int] = []
    if len(label) == 1 and label.islower():
        out.append(1)
    if label.isdigit():
        out += [2, 5]
    if label in _ROMAN:
        out.append(3)
    if len(label) == 1 and label.isupper():
        out.append(4)
    return out


def _first(level: int) -> str:
    return ("a", "1", "i", "A", "1")[level - 1]


def _next(level: int, label: str) -> str | None:
    if level in (1, 4):
        return chr(ord(label) + 1)
    if level in (2, 5):
        return str(int(label) + 1)
    index = _ROMAN.index(label) + 1
    return _ROMAN[index] if index < len(_ROMAN) else None


def place(stack: list[str], label: str) -> list[str] | None:
    """The stack after ``label`` follows it, or None when the label belongs to no level.

    The label continues the deepest open sequence it can (so "(3)" under "(A)" is the third item of
    that list, not the third paragraph of the section), and otherwise starts the next level down.
    """
    for level in range(len(stack), 0, -1):
        if level in _levels_of(label) and _next(level, stack[level - 1]) == label:
            return [*stack[: level - 1], label]
    child = len(stack) + 1
    if child <= 5 and label == _first(child) and child in _levels_of(label):
        return [*stack, label]
    return None


# ---------- reading a section ----------


@dataclass
class Node:
    path: tuple[str, ...]
    heading: str | None = None
    own: list[tuple[int, str]] = field(default_factory=list)  # (paragraph number, text)
    children: list[Node] = field(default_factory=list)

    def texts(self) -> list[tuple[int, str]]:
        found = list(self.own)
        for child in self.children:
            found += child.texts()
        return sorted(found)


@dataclass(frozen=True)
class Section:
    number: str  # "1024.41"
    title: str  # "Loss mitigation procedures"
    root: Node
    paragraph_count: int
    word_count: int


def _plain(raw: str) -> str:
    return " ".join(html.unescape(_ITALIC.sub(r"\1", raw)).split())


def parse_section(xml: str) -> Section:
    tags = {m.group(1) for m in _TAG.finditer(xml)}
    if not tags <= _ALLOWED_TAGS:
        raise IngestError(f"unexpected tags in the eCFR text: {sorted(tags - _ALLOWED_TAGS)}")
    head = _HEAD.search(xml)
    match = re.match(r"\s*§\s*(\d{4}\.\d+)\s+(.+?)\.?\s*$", _plain(head.group(1)) if head else "")
    if not match:
        raise IngestError("the section has no '§ number Title.' heading")
    number, title = match.group(1), match.group(2)

    root = Node(())
    nodes: dict[tuple[str, ...], Node] = {(): root}
    stack: list[str] = []
    paragraphs = _PARAGRAPH.findall(xml)
    words = 0
    for seq, raw in enumerate(paragraphs):
        text = _plain(raw)
        words += len(text.split())
        chain = _read_chain(raw, stack)
        if (
            not chain
        ):  # a paragraph with no label, or a label that fits nowhere: more of the last one
            nodes[tuple(stack)].own.append((seq, text))
            continue
        for label_path, heading in chain:
            node = _node(nodes, label_path)
            node.heading = node.heading or heading
        nodes[chain[-1][0]].own.append((seq, text))  # the text belongs to its finest label
        stack = list(chain[-1][0])
    return Section(number, title, root, len(paragraphs), words)


def _read_chain(raw: str, stack: list[str]) -> list[tuple[tuple[str, ...], str | None]]:
    """The labels at the start of a paragraph, each with its italic heading, as full paths."""
    chain: list[tuple[tuple[str, ...], str | None]] = []
    pos = 0
    current = list(stack)
    while True:
        m = _LABEL.match(raw, pos)
        if not m:
            break
        placed = place(current, m.group(1))
        if placed is None:
            break
        pos = m.end()
        heading = None
        italic = _ITALIC.match(raw, pos)
        if italic:
            heading = _plain(italic.group(1)).rstrip(".") or None
            pos = italic.end()
        pos = _DASH.match(raw, pos).end()  # type: ignore[union-attr]
        current = placed
        chain.append((tuple(placed), heading))
    return chain


def _node(nodes: dict[tuple[str, ...], Node], path: tuple[str, ...]) -> Node:
    if path in nodes:
        return nodes[path]
    node = Node(path)
    nodes[path] = node
    _node(nodes, path[:-1]).children.append(node)
    return node


# ---------- splitting into passages ----------


@dataclass
class Out:
    node_path: tuple[str, ...]
    id_suffix: str  # "c.2.ii"
    heading: str
    parent: str | None  # the suffix of the passage this one belongs to
    texts: list[str]
    refers_to: list[str] = field(default_factory=list)


def _label_path(path: tuple[str, ...]) -> str:
    return "".join(f"({label})" for label in path)


def build_passages(section: Section, max_words: int) -> list[Out]:
    out: list[Out] = []
    covering: dict[tuple[str, ...], str] = {}  # a node's text is in this passage
    headings: dict[tuple[str, ...], str | None] = {}

    def heading_for(node: Node) -> str:
        path, found = node.path, None
        while path and not found:
            found = headings.get(path)
            path = path[:-1]
        return f"{_label_path(node.path)} {found}".strip()

    def collect(node: Node) -> None:
        headings[node.path] = node.heading
        for child in node.children:
            collect(child)

    collect(section.root)

    def emit(node: Node, parent: str | None) -> None:
        subtree = node.texts()
        words = sum(len(t.split()) for _, t in subtree)
        merged = words <= max_words or not node.children
        own = subtree if merged else sorted(node.own)
        suffix = ".".join(node.path)
        mine: str | None = None
        if own:
            mine = suffix
            out.append(Out(node.path, suffix, heading_for(node), parent, [t for _, t in own]))
            _cover(node, covering, suffix, whole=merged)
        if not merged:
            for child in node.children:
                emit(child, mine or parent)

    for top in section.root.children:
        emit(top, None)
    _link_references(out, covering)
    return out


def _cover(node: Node, covering: dict[tuple[str, ...], str], suffix: str, *, whole: bool) -> None:
    covering[node.path] = suffix
    if whole:
        for child in node.children:
            _cover(child, covering, suffix, whole=True)


_REFERENCE = re.compile(
    r"paragraphs?\s+((?:\([A-Za-z0-9]+\))+(?:(?:,\s*(?:and\s+)?|\s+and\s+)(?:\([A-Za-z0-9]+\))+)*)"
    r"(?=\s+of this section)"
)
_TOKENS = re.compile(r"\(([A-Za-z0-9]+)\)")
_LIST_SPLIT = re.compile(r",\s*(?:and\s+)?|\s+and\s+")


def references_in(text: str) -> list[tuple[str, ...]]:
    """Paths named as "paragraph (b)(2)(i) of this section".

    In a list, a short later item is a sibling of the first: "paragraphs (c)(2)(ii), (iii), and
    (v)" names (c)(2)(ii), (c)(2)(iii) and (c)(2)(v); "paragraphs (c), (d), and (g)" names three
    top-level paragraphs.
    """
    found: list[tuple[str, ...]] = []
    for m in _REFERENCE.finditer(text):
        first: tuple[str, ...] = ()
        for item in _LIST_SPLIT.split(m.group(1)):
            tokens = tuple(_TOKENS.findall(item))
            if not tokens:
                continue
            if not first:
                first = tokens
            elif len(tokens) == 1:
                tokens = (*first[:-1], tokens[0])
            found.append(tokens)
    return found


def _link_references(out: list[Out], covering: dict[tuple[str, ...], str]) -> None:
    for passage in out:
        links: list[str] = []
        for text in passage.texts:
            for path in references_in(text):
                target = None
                probe = path
                while probe and target is None:
                    target = covering.get(probe)
                    probe = probe[:-1]
                if target and target != passage.id_suffix and target not in links:
                    links.append(target)
        passage.refers_to = links


# ---------- writing the source file ----------


def source_id(number: str) -> str:
    return "reg-x-" + number.replace(".", "-")


def render_source(section: Section, as_of: str, max_words: int) -> str:
    sid = source_id(section.number)
    meta = {
        "id": sid,
        "title": f"12 CFR {section.number}, {section.title}",
        "kind": "regulation",
        "label": "authoritative",
        "version": f"eCFR, up to date as of {as_of}",
        "publisher": PUBLISHER,
        "url": (
            "https://www.ecfr.gov/current/title-12/chapter-X/part-1024/subpart-C/"
            f"section-{section.number}"
        ),
        "notice": NOTICE,
    }
    lines = [
        "---",
        yaml.safe_dump(meta, sort_keys=False, allow_unicode=True, width=1000).strip(),
        "---",
        "",
    ]
    for p in build_passages(section, max_words):
        comment = [f"verified_on: {as_of}"]
        topic = SECTION_TOPIC.get(section.number) or LETTER_TOPIC_41.get(p.node_path[0])
        if topic:
            comment.insert(0, f"topics: {topic}")
        if p.parent:
            comment.append(f"parent: {sid}.{p.parent}")
        if p.refers_to:
            comment.append("refers_to: " + ", ".join(f"{sid}.{r}" for r in p.refers_to))
        lines += [f"## {p.id_suffix} | {p.heading}", f"<!-- {'; '.join(comment)} -->", ""]
        for text in p.texts:
            lines += [text, ""]
    return "\n".join(lines).rstrip() + "\n"


# ---------- fetching ----------


def _get(url: str) -> bytes:
    request = urllib.request.Request(
        url, headers={"Accept-Encoding": "gzip", "User-Agent": "corpus-ingest"}
    )
    with urllib.request.urlopen(request, timeout=60) as response:
        data: bytes = response.read(MAX_DOWNLOAD_BYTES + 1)
        if len(data) > MAX_DOWNLOAD_BYTES:
            raise IngestError("the download is larger than expected")
        if response.headers.get("Content-Encoding") == "gzip":
            data = gzip.decompress(data)
    return data


def latest_date() -> str:
    import json

    titles = json.loads(_get(f"{API}/titles.json"))["titles"]
    return str(next(t for t in titles if t["number"] == 12)["up_to_date_as_of"])


def fetch_section(number: str, as_of: str) -> str:
    if not re.fullmatch(r"\d{4}\.\d+", number):
        raise IngestError(f"not a section number: {number!r}")
    date.fromisoformat(as_of)
    part = number.split(".")[0]
    url = f"{API}/full/{as_of}/title-12.xml?part={part}&section={number}"
    return _get(url).decode("utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build Regulation X source files from the eCFR.")
    parser.add_argument("--date", help="the eCFR date to pin (default: its latest)")
    parser.add_argument("--from-dir", type=Path, help="read saved s<number>.xml files, no network")
    parser.add_argument("--out", type=Path, default=BACKEND_ROOT.parent / "data" / "sources")
    parser.add_argument("--sections", nargs="+", default=list(SECTIONS))
    args = parser.parse_args(argv)

    as_of = args.date or (latest_date() if not args.from_dir else None)
    if not as_of:
        parser.error("--date is needed with --from-dir")
    max_words = get_topics().max_passage_words
    for number in args.sections:
        xml = (
            (args.from_dir / f"s{number}.xml").read_text(encoding="utf-8")
            if args.from_dir
            else fetch_section(number, as_of)
        )
        section = parse_section(xml)
        if section.number != number:
            raise IngestError(f"asked for {number} but the file is {section.number}")
        target = args.out / f"regulation-x-{section.number.replace('.', '-')}.md"
        target.write_text(render_source(section, as_of, max_words), encoding="utf-8")
        print(f"{target.name}: {section.paragraph_count} paragraphs, {section.word_count} words")
    print(f"pinned to {as_of}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
