# Copyright 2026 contributors
# SPDX-License-Identifier: Apache-2.0
"""OFA-T26: the texts that a person adds to a request for an office area, so an app can review them.

This program reads each file and gives back its text; the page keeps it until the job starts. The texts travel whole with
the start of the job, are checked again, and stay on this computer under the job: every version of it sends the same ones.
An app gets their text and their names inside the request, never a file or a folder. Nothing is ever cut: what does not fit,
cannot be read or seems to have a key is refused with the name of its file, and never with what it says."""
from __future__ import annotations

import codecs
import hashlib
import io
import re
import unicodedata
import zipfile
import zlib
from collections.abc import Mapping, Sequence
from pathlib import PurePosixPath
from typing import Any
from xml.parsers import expat

from ..secret_gate import scan_text
from . import office_app_step
from .errors import IDEMPOTENCY_CONFLICT, INVALID_REQUEST, ServiceError

TEXTS_MAX = 5
CHARS_MAX = 14_000                                 # among all the texts of a request
FILE_MAX_BYTES = 10 * 1024 * 1024
EXTENSIONS = (".txt", ".md", ".csv", ".docx")
NAME_MAX = 120
EVENT = "office_texts_added"

# A .docx is a .zip that can say it is small and grow without end: its sizes are looked at before anything is opened.
WORD_PART_MAX_BYTES = 8 * 1024 * 1024
WORD_PARTS_MAX = 2_000
WORD_DEPTH_MAX = 500                                # a real document has some tens; without end, a few kilobytes take minutes
WORD_STYLES = "word/styles.xml"
_WORD_PART = re.compile(r"word/document\d*\.xml")
_WORD_SPACES = frozenset({"http://schemas.openxmlformats.org/wordprocessingml/2006/main",
                          "http://purl.oclc.org/ooxml/wordprocessingml/main"})
_BLOCK = 64 * 1024
_NOT_READ = (zipfile.BadZipFile, zipfile.LargeZipFile, zlib.error, expat.ExpatError, NotImplementedError, RuntimeError, EOFError,
             OSError, ValueError, LookupError)

_NOT_TEXT = re.compile(r"[\x00-\x08\x0e-\x1f\x7f-\x84\x86-\x9f\ud800-\udfff\ufffe\uffff]")
_NEW_LINE = re.compile("\r\n|[\r\v\f\x85\u2028\u2029]")


def _refused(reason: str, name: str = "", **more: Any) -> ServiceError:
    """Always 422, with the name of the file and never what it says."""
    return ServiceError(INVALID_REQUEST, "This text cannot go with the request", status=422,
                        details={"reason": reason, **({"name": name} if name else {}), **more})


def clean_name(name: str) -> str:
    """Only the name of the file, without its folder, control characters or marks that turn the writing around."""
    last = re.split(r"[\\/]", unicodedata.normalize("NFC", name))[-1]
    seen = " ".join("".join(" " if char.isspace() else char for char in last
                            if char.isspace() or unicodedata.category(char)[0] != "C").split())
    if len(seen) <= NAME_MAX:
        return seen
    suffix = PurePosixPath(seen).suffix[:10]
    return seen[:NAME_MAX - len(suffix) - 1].rstrip() + "…" + suffix


def _suffix(name: str) -> str:
    suffix = PurePosixPath(name).suffix.lower()
    if suffix not in EXTENSIONS:
        raise _refused("text_format", name)
    return suffix


def _checked(name: str, text: str) -> str:
    """The same text with one kind of line break, or the reason why it cannot go."""
    text = _NEW_LINE.sub("\n", text)
    if _NOT_TEXT.search(text):
        raise _refused("text_unreadable", name)
    text = text.strip("\n")
    if not text.strip():
        raise _refused("text_empty", name)
    if len(text) > CHARS_MAX:
        raise _refused("text_too_long", name, count=len(text), limit=CHARS_MAX)
    if scan_text(text) or scan_text(name):
        raise _refused("secret_in_text", name)
    return text


def _plain(raw: bytes) -> str:
    """UTF-8 with or without its mark, UTF-16 with it, or the Western encoding of Windows. ``ValueError`` for anything else."""
    if raw.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return raw.decode("utf-16")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1252")


def _doctype(*_: Any) -> None:
    raise ValueError("A Word document has no DOCTYPE")          # the only place where an entity could grow or open a file


def _read_xml(part: Any, start: Any, end: Any = None, data: Any = None) -> None:
    """One part of a Word file, never reading more than ``WORD_PART_MAX_BYTES`` whatever size it says it has."""
    parser = expat.ParserCreate(namespace_separator=" ")
    parser.buffer_text = True
    parser.StartDoctypeDeclHandler = _doctype
    parser.StartElementHandler, parser.EndElementHandler, parser.CharacterDataHandler = start, end, data
    read = 0
    while block := part.read(_BLOCK):
        read += len(block)
        if read > WORD_PART_MAX_BYTES:
            raise ValueError("The text of the document is too large")
        parser.Parse(block, False)
    parser.Parse(b"", True)


def _value(attributes: Mapping[str, str], wanted: str = "val") -> str:
    return next((value for key, value in attributes.items() if key.rpartition(" ")[2] == wanted), "true")


def _listed_styles(part: Any) -> set[str]:
    """The styles that draw a number or a mark before their paragraphs, by themselves or through the style they come from."""
    draws: dict[str, bool] = {}
    comes_from: dict[str, str] = {}
    style = ""

    def start(tag: str, attributes: dict[str, str]) -> None:
        nonlocal style
        space, _, name = tag.rpartition(" ")
        if space in _WORD_SPACES and name == "style":
            style = _value(attributes, "styleId")
        elif space in _WORD_SPACES and name == "basedOn":
            comes_from[style] = _value(attributes)
        elif space in _WORD_SPACES and name == "numId":
            draws[style] = _value(attributes) != "0"

    _read_xml(part, start)
    for name in list(comes_from):
        chain = []
        while name not in draws and name in comes_from:
            draws[name] = False                    # seen: two styles that come from each other do not go round for ever
            chain.append(name)
            name = comes_from[name]
        draws.update(dict.fromkeys(chain, draws.get(name, False)))
    return {name for name, listed in draws.items() if listed}


class _Word:
    """The visible text of the main part of a Word file: paragraphs, line breaks, tabs, and tables with a tab between cells.

    What the person sees as deleted or hidden, the codes of the fields and the second copy that old versions of Word read stay
    out. ``partial`` says that something the person can see is not in the text."""

    def __init__(self, listed_styles: set[str]) -> None:
        self.partial = False
        self._listed_styles = listed_styles
        self._listed = False                       # whether Word draws a number or a mark before the paragraph that is open
        self._out: list[list[str]] = [[]]          # the text of the document, or of the cell that is open
        self._rows: list[list[str]] = []
        self._path: list[str] = []
        self._hidden: list[bool] = []              # one per open run: a box goes inside the run that holds it
        self._skipping = 0

    def parse(self, part: Any) -> str:
        _read_xml(part, self._start, self._end, self._data)
        return "".join(self._out[0])

    def _start(self, tag: str, attributes: dict[str, str]) -> None:
        space, _, name = tag.rpartition(" ")
        word = space in _WORD_SPACES
        above = self._path[-1] if self._path else ""
        self._path.append(name if word else tag)
        if len(self._path) > WORD_DEPTH_MAX:
            raise ValueError("The document has too many things one inside another")
        if self._skipping or name == "Fallback" or word and name in {"moveFrom", "pPrChange"}:      # the last one: how it was before
            self._skipping += 1
            return
        if not word:
            self.partial = self.partial or name in {"blip", "imagedata", "OLEObject", "chart", "relIds", "oMath"}
        elif name == "p":
            self._new_line()
        elif name == "tr":
            self._rows.append([])
        elif name == "tc":
            self._out.append([])
        elif name == "r":
            self._hidden.append(False)
        elif name == "vanish" and self._hidden and self._path[-3:-1] == ["r", "rPr"]:
            self._hidden[-1] = _value(attributes) not in {"0", "false", "off"}
        elif name == "pStyle":
            self._listed = _value(attributes) in self._listed_styles
        elif name == "numId":                      # what the paragraph says goes before its style, and 0 is no list
            self._listed = _value(attributes) != "0"
        elif name in {"tab", "ptab", "br", "cr", "noBreakHyphen"} and above == "r":
            self._put("-" if name == "noBreakHyphen" else "\t" if name.endswith("tab") else "\n")
        elif name in {"footnoteReference", "endnoteReference", "commentReference", "headerReference", "footerReference", "sym",
                      "altChunk", "subDoc"}:
            self.partial = True

    def _end(self, tag: str) -> None:
        name = self._path.pop()
        if self._skipping:
            self._skipping -= 1
        elif name == "p":
            self._out[-1].append("\n")
        elif name == "pPr":
            self.partial, self._listed = self.partial or self._listed, False
        elif name == "tc":
            cell = "".join(self._out.pop()).strip("\n")
            if self._rows:
                self._rows[-1].append(cell)
            else:
                self._out[-1].append(cell)
        elif name == "tr":
            cells = self._rows.pop()
            if any(cells):
                self._new_line()
                self._out[-1].append("\t".join(cells) + "\n")
        elif name == "r":
            self._hidden.pop()

    def _data(self, text: str) -> None:
        if not self._skipping and self._path and self._path[-1] == "t":
            self._put(text.replace("\n", " "))

    def _put(self, text: str) -> None:
        if any(self._hidden):
            self.partial = True
        else:
            self._out[-1].append(text)

    def _new_line(self) -> None:
        """A box or a table that opens in the middle of a line starts on its own."""
        if self._out[-1] and not self._out[-1][-1].endswith("\n"):
            self._out[-1].append("\n")


def _word(name: str, raw: bytes) -> tuple[str, bool]:
    with zipfile.ZipFile(io.BytesIO(raw)) as package:
        parts = package.infolist()
        found = [part for part in parts if _WORD_PART.fullmatch(part.filename)]
        if len(parts) > WORD_PARTS_MAX or len(found) != 1 or found[0].compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
            raise ValueError("Not a Word document")
        if found[0].file_size > WORD_PART_MAX_BYTES:
            raise _refused("text_too_large", name)
        styles: set[str] = set()
        if any(part.filename == WORD_STYLES for part in parts):
            with package.open(WORD_STYLES) as part:
                styles = _listed_styles(part)
        reader = _Word(styles)
        with package.open(found[0]) as part:
            return reader.parse(part), reader.partial


class OfficeTextsServices:
    """Reads the files a person adds, keeps their texts under the job, and gives them back for every version of it."""

    def __init__(self, services: Any) -> None:
        self._services = services

    # --- which area can take them ---------------------------------------------------------------------------------------

    @staticmethod
    def _allowed(data_class: str | None) -> None:
        if data_class in {"sensitive", "restricted"}:
            raise _refused("area_protected")
        if data_class != "non_sensitive":
            raise _refused("level_required")

    def _area(self, office_id: str, area_id: str | None) -> None:
        """The level of the chosen area; before one is chosen, some area of the office must be able to take a text."""
        classes = {area["id"]: area["data_class"] for area in self._services.offices.privacy(office_id)["areas"]}
        if area_id is None:
            open_ones = [level for level in classes.values() if level == "non_sensitive"]
            unset = [level for level in classes.values() if level not in {"sensitive", "restricted"}]
            self._allowed("non_sensitive" if open_ones else None if unset else "restricted")
        elif area_id not in classes:
            raise ServiceError(INVALID_REQUEST, "The office has no such area", status=422, details={"reason": "office_area_not_installed"})
        else:
            self._allowed(classes[area_id])

    # --- before the job -------------------------------------------------------------------------------------------------

    def read(self, office_id: str, area_id: str | None, name: str, raw: bytes) -> dict[str, Any]:
        """The text of one file, whole, for the page to keep until the job starts. Nothing is stored or sent."""
        self._area(office_id, area_id)
        name = clean_name(name)
        suffix, partial = _suffix(name), False
        if len(raw) > FILE_MAX_BYTES:
            raise _refused("text_too_large", name)
        try:
            text, partial = _word(name, raw) if suffix == ".docx" else (_plain(raw), False)
        except _NOT_READ:
            raise _refused("text_unreadable", name) from None
        text = _checked(name, text)
        return {"name": name, "text": text, "chars": len(text), "partial": partial}

    # --- with the start of the job ----------------------------------------------------------------------------------------

    def take(self, bundle: str | None, texts: Sequence[tuple[str, str]], *, inputs: Mapping[str, str], sensitive: bool,
             by_hand: bool) -> list[dict[str, Any]]:
        """Check every text again, whatever the page did, and keep them. It goes before the run exists: a refusal starts nothing.

        ``by_hand`` says that some step waits for a person or an app; the model of the office would never see them."""
        offices = self._services.offices
        if sensitive or not isinstance(bundle, str) or offices.office_of(bundle) is None:
            raise _refused("area_protected")
        self._allowed(offices.area_class(bundle))
        if not by_hand:
            raise _refused("texts_need_app")
        checked: list[tuple[str, str]] = []
        for given, text in texts:
            name = clean_name(given)
            if len(checked) == TEXTS_MAX:
                raise _refused("texts_too_many", name, limit=TEXTS_MAX)
            _suffix(name)
            text = _checked(name, text)
            if name.casefold() in {other.casefold() for other, _ in checked}:
                raise _refused("text_repeated", name)
            total = sum(len(other) for _, other in checked) + len(text)
            if total > CHARS_MAX:
                raise _refused("text_too_long", name, count=total, limit=CHARS_MAX)
            checked.append((name, text))
        if not office_app_step.fits(office_app_step.request_data(inputs, checked)):
            raise _refused("request_too_long")
        kept = []
        for name, text in checked:
            blob = self._services.envelopes.put_blob(text.encode("utf-8"), actor="user:gui", media_type="text/plain")
            kept.append({"name": name, "sha256": blob["sha256"], "chars": len(text)})
        return kept

    def events(self, kept: list[dict[str, Any]]) -> tuple[tuple[str, dict[str, Any]], ...]:
        """What says which texts a new job has. It is saved with the job itself, so no job is ever left without them."""
        return ((EVENT, {"texts": kept}),) if kept else ()

    def same(self, run: Mapping[str, Any], kept: list[dict[str, Any]]) -> None:
        """The same click sent twice is the same job; with other texts it is refused, because that job keeps its own."""
        if (self._of(run) or []) != kept:
            raise ServiceError(IDEMPOTENCY_CONFLICT, "This job was started with other texts", status=409, details={"run_id": run["id"]})

    # --- while the job lives ------------------------------------------------------------------------------------------------

    @staticmethod
    def _of(run: Mapping[str, Any]) -> list[dict[str, Any]] | None:
        return next((event["payload"]["texts"] for event in run.get("events") or [] if event["event_type"] == EVENT), None)

    def names(self, run: Mapping[str, Any]) -> list[dict[str, Any]]:
        """What the page says of them: their names and how long they are."""
        return [{"name": text["name"], "chars": text["chars"]} for text in self._of(run) or []]

    def contents(self, run: Mapping[str, Any]) -> list[tuple[str, str]] | None:
        """The texts of this job exactly as they were added, or ``None`` when one of them is gone or was changed."""
        found = []
        for text in self._of(run) or []:
            try:
                raw = self._services.envelopes.store.read_blob(text["sha256"])
            except OSError:
                return None
            if hashlib.sha256(raw).hexdigest() != text["sha256"]:
                return None
            found.append((text["name"], raw.decode("utf-8")))
        return found
