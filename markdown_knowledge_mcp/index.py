"""In-memory full-text index for an explicitly selected Markdown directory."""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
import os
from pathlib import Path
import re
import sqlite3
import stat
import threading
import time
from typing import Iterable, Iterator

from .extract import OFFICE, PDF, SUPPORTED, Unreadable, to_markdown

BINARY = OFFICE | PDF

MAX_FILE_BYTES = 1_048_576  # Markdown and other text files
MAX_DOCUMENT_BYTES = 32 * MAX_FILE_BYTES  # Word, PDF, Excel and PowerPoint files
MAX_CORPUS_BYTES = 64 * MAX_FILE_BYTES  # extracted text across the whole index
MAX_FILES = 5_000
MAX_ENTRIES = 20_000
MAX_DEPTH = 16
MAX_SECTIONS = 25_000
HEADING = re.compile(r"^\s{0,3}(#{1,6})[ \t]+(.+?)\s*$")
CLOSING_HASHES = re.compile(r"[ \t]+#+\s*$")
FENCE = re.compile(r"^\s{0,3}(`{3,}|~{3,})(.*)$")
WORD = re.compile(r"[^\W_]+", re.UNICODE)
GAP_MARKER = "<!-- knowledge-gap -->"
# Headings such as "Fee schedule (TBD)" or "Escalation [WIP]" name a topic the author
# has not written. They match questions almost word for word, so they are gaps, never content.
HEADING_GAP = re.compile(r"[(\[]\s*(?:tbd|todo|wip|not\s+ready|missing|coming\s+soon)\s*[)\]]\s*$", re.I)
GAP_KINDS = frozenset({"documented_gap", "empty_section"})


@dataclass(frozen=True)
class Section:
    section_id: str
    path: str
    heading: str
    start_line: int
    end_line: int
    text: str
    kind: str


def _section(path: str, trail: str, first: int, end: int, lines: list[str]) -> Section:
    raw = "\n".join(lines[first - 1 : end]).strip()
    identity = sha256(f"{path}\x00{first}\x00{trail}\x00{raw}".encode()).hexdigest()[:24]
    body = "\n".join(lines[first - 1 : end][1:]).strip() if trail != "(preamble)" else raw
    title = trail.rsplit(" / ", 1)[-1]
    if body == GAP_MARKER or (trail != "(preamble)" and HEADING_GAP.search(title)):
        kind = "documented_gap"
    elif not body:
        kind = "empty_section"
    else:
        kind = "source"
    return Section(identity, path, trail, first, end, raw, kind)


def split_markdown(path: str, text: str) -> Iterator[Section]:
    """Split ATX-heading sections, keeping one-based, inclusive source ranges.

    A heading with no text of its own is dropped when subsections follow it (their
    heading trail already names it) and kept as an ``empty_section`` gap otherwise,
    so a bare heading is never returned as if it were an answer.
    """
    sections = list(_split(path, text))
    for position, section in enumerate(sections):
        if section.kind == "empty_section":
            following = sections[position + 1] if position + 1 < len(sections) else None
            if following and following.path == section.path and following.heading.startswith(
                section.heading + " / "
            ):
                continue
        yield section


def _split(path: str, text: str) -> Iterator[Section]:
    lines = text.splitlines()
    stack: list[tuple[int, str]] = []
    first = 1
    trail = "(preamble)"
    fenced = ""
    for number, line in enumerate(lines, start=1):
        if marker := FENCE.match(line):
            run, tail = marker.groups()
            if not fenced:
                fenced = run
                continue
            if run[0] == fenced[0] and len(run) >= len(fenced) and not tail.strip():
                fenced = ""
                continue
        if fenced or not (match := HEADING.match(line)):
            continue
        if number > first:
            section = _section(path, trail, first, number - 1, lines)
            if section.text:
                yield section
        level = len(match.group(1))
        title = CLOSING_HASHES.sub("", match.group(2)).strip()
        while stack and stack[-1][0] >= level:
            stack.pop()
        stack.append((level, title))
        trail = " / ".join(label for _, label in stack)
        first = number
    if lines:
        section = _section(path, trail, first, len(lines), lines)
        if section.text:
            yield section


class Budget:
    def __init__(self) -> None:
        self.entries = 0
        self.files = 0
        self.bytes = 0
        self.limited = False


def _documents(directory: int, prefix: str, depth: int, budget: Budget) -> Iterator[tuple[str, str]]:
    """Traverse anchored directory descriptors; never follow a symlink."""
    # Sorting makes capped scans reproducible. Cap enumeration before sorting.
    with os.scandir(directory) as entries:
        names = []
        for entry in entries:
            budget.entries += 1
            if budget.entries > MAX_ENTRIES:
                budget.limited = True
                break
            if not entry.name.startswith("."):
                names.append(entry.name)
    for name in sorted(names):
        relative = f"{prefix}/{name}" if prefix else name
        try:
            relative.encode("utf-8")
            if any(ord(character) < 32 or ord(character) == 127 for character in relative):
                continue
        except UnicodeError:
            continue
        try:
            mode = os.stat(name, dir_fd=directory, follow_symlinks=False).st_mode
        except OSError:
            continue
        if stat.S_ISDIR(mode):
            if depth >= MAX_DEPTH or budget.entries >= MAX_ENTRIES:
                budget.limited = True
                continue
            try:
                child = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
            except OSError:
                continue
            try:
                yield from _documents(child, relative, depth + 1, budget)
            except OSError:
                continue
            finally:
                os.close(child)
        elif stat.S_ISREG(mode) and Path(name).suffix.lower() in SUPPORTED:
            if budget.files >= MAX_FILES or budget.bytes >= MAX_CORPUS_BYTES:
                budget.limited = True
                return
            suffix = Path(name).suffix.lower()
            cap = MAX_DOCUMENT_BYTES if suffix in BINARY else MAX_FILE_BYTES
            try:
                fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory)
            except OSError:
                continue
            try:
                metadata = os.fstat(fd)
                if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1:
                    continue
                if metadata.st_size > cap:
                    budget.limited = True
                    continue
                with os.fdopen(os.dup(fd), "rb") as buffer:
                    payload = buffer.read(cap + 1)
                if len(payload) > cap:
                    budget.limited = True
                    continue
                data = to_markdown(suffix, payload)
            except (OSError, Unreadable):
                continue
            finally:
                os.close(fd)
            size = len(data.encode("utf-8"))
            if budget.bytes + size > MAX_CORPUS_BYTES:
                budget.limited = True
                return
            budget.bytes += size
            budget.files += 1
            yield relative, data


@contextmanager
def _directory(path: Path) -> Iterator[int]:
    if os.name != "posix" or not hasattr(os, "O_NOFOLLOW"):
        raise ValueError("This server requires POSIX descriptor-relative file access.")
    # Walk every path component from /, rejecting symlinks even in ancestors.
    # macOS convenience spellings such as /tmp can be resolved by the operator
    # beforehand (e.g. realpath /tmp), never by following links during the crawl.
    root = Path(os.path.abspath(os.path.expanduser(path)))
    if root == Path("/"):
        raise ValueError("Choose a dedicated corpus directory, not the filesystem root.")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open("/", flags)
    try:
        for component in root.parts[1:]:
            new_fd = os.open(component, flags, dir_fd=fd)
            os.close(fd)
            fd = new_fd
        yield fd
    finally:
        os.close(fd)


def _labels(roots: list[Path]) -> list[str]:
    """Name each folder by its own name when several are shared, so paths stay unambiguous."""
    if len(roots) == 1:
        return [""]
    labels: list[str] = []
    for root in roots:
        base = root.name or "docs"
        label, n = base, 2
        while label in labels:
            label, n = f"{base}-{n}", n + 1
        labels.append(label)
    return labels


class KnowledgeIndex:
    def __init__(self, root: Path | str | Iterable[Path | str]):
        paths = [root] if isinstance(root, (str, os.PathLike)) else list(root)
        if not paths:
            raise ValueError("Name at least one folder to share.")
        self.roots = [Path(os.path.abspath(os.path.expanduser(p))) for p in paths]
        self.root = self.roots[0]
        self.lock = threading.RLock()
        self.refreshed_at = 0.0
        self.database = self._database()
        self.stats = {"documents": 0, "sections": 0, "limited": False}
        try:
            self.refresh()
        except BaseException:
            self.database.close()
            raise

    @staticmethod
    def _database() -> sqlite3.Connection:
        db = sqlite3.connect(":memory:", check_same_thread=False)
        db.row_factory = sqlite3.Row
        try:
            db.execute("PRAGMA temp_store = MEMORY")
            db.execute(
                "CREATE VIRTUAL TABLE sections USING fts5("
                "section_id UNINDEXED, path UNINDEXED, heading, body, "
                "start_line UNINDEXED, end_line UNINDEXED, kind UNINDEXED, tokenize = 'unicode61')"
            )
            db.execute("CREATE TABLE locator (section_id TEXT PRIMARY KEY, section_rowid INTEGER NOT NULL)")
        except sqlite3.OperationalError as error:
            db.close()
            if "fts5" in str(error).lower():
                raise RuntimeError("SQLite FTS5 is required.") from error
            raise
        return db

    def refresh(self) -> dict:
        with self.lock:
            db = self._database()
            budget = Budget()
            document_count = section_count = 0
            try:
                for folder, label in zip(self.roots, _labels(self.roots)):
                    with _directory(folder) as root:
                        for path, markdown in _documents(root, label, 0, budget):
                            document_count += 1
                            for part in split_markdown(path, markdown):
                                if section_count >= MAX_SECTIONS:
                                    budget.limited = True
                                    break
                                cursor = db.execute("INSERT INTO sections VALUES (?, ?, ?, ?, ?, ?, ?)", (
                                    part.section_id, part.path, part.heading[:500], part.text,
                                    part.start_line, part.end_line, part.kind,
                                ))
                                db.execute("INSERT INTO locator VALUES (?, ?)", (part.section_id, cursor.lastrowid))
                                section_count += 1
                            if section_count >= MAX_SECTIONS:
                                break
                db.commit()
            except BaseException:
                db.close()
                raise
            old, self.database = self.database, db
            old.close()
            self.stats = {"documents": document_count, "sections": section_count, "limited": budget.limited}
            self.refreshed_at = time.monotonic()
            return self.stats.copy()

    def refresh_if_older(self, seconds: float) -> None:
        """Pick up edits to the shared folders without a restart."""
        if seconds > 0 and time.monotonic() - self.refreshed_at >= seconds:
            with self.lock:
                if time.monotonic() - self.refreshed_at >= seconds:
                    self.refresh()

    @staticmethod
    def _citation(row: sqlite3.Row) -> dict:
        return {key: row[key] for key in ("section_id", "path", "heading", "start_line", "end_line", "kind")}

    def search(self, query: str, limit: int = 5) -> dict:
        if len(query) > 512:
            raise ValueError("Queries must contain at most 512 characters.")
        if not 1 <= limit <= 20:
            raise ValueError("Limit must be between 1 and 20.")
        terms = list(dict.fromkeys(term.lower() for term in WORD.findall(query)))[:32]
        if not terms:
            return {"status": "no_matches", "matches": []}
        expression = " AND ".join(f'"{term}"' for term in terms)
        with self.lock:
            rows = self.database.execute(
                "SELECT section_id, path, heading, start_line, end_line, kind, "
                "snippet(sections, 3, '', '', ' … ', 36) AS excerpt "
                "FROM sections WHERE sections MATCH ? "
                "ORDER BY bm25(sections, 0, 0, 3, 1), path, start_line LIMIT ?",
                (expression, limit),
            ).fetchall()
            matches = [
                {**self._citation(row), "excerpt": (
                    "" if row["kind"] in GAP_KINDS else (row["excerpt"] or "")[:640]
                )}
                for row in rows
            ]
        status = "no_matches"
        if matches:
            status = ("documented_gap" if all(item["kind"] in GAP_KINDS for item in matches)
                      else "matches")
        return {"status": status, "matches": matches}

    def read(self, section_id: str, offset: int = 0, max_chars: int = 8_000) -> dict:
        if not re.fullmatch(r"[a-f0-9]{24}", section_id):
            raise ValueError("Use a section_id returned by search_knowledge.")
        if offset < 0 or not 1 <= max_chars <= 12_000:
            raise ValueError("Offset must be nonnegative and max_chars must be between 1 and 12000.")
        with self.lock:
            row = self.database.execute(
                "SELECT sections.* FROM locator JOIN sections ON sections.rowid = locator.section_rowid "
                "WHERE locator.section_id = ?",
                (section_id,),
            ).fetchone()
        if row is None:
            return {"status": "not_found"}
        body = row["body"]
        stop = offset + max_chars
        return {
            "status": "found",
            **self._citation(row),
            "text": body[offset:stop],
            "next_offset": stop if stop < len(body) else None,
        }

    def close(self) -> None:
        with self.lock:
            self.database.close()

    def __enter__(self) -> KnowledgeIndex:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
