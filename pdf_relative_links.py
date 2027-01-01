#!/usr/bin/env python3
"""pdf_relative_links.py - find and rewrite local file links in a rendered PDF, so a deposit PDF carries no local path.

A browser that prints from a local HTML file (Chromium, through Puppeteer or a similar driver) turns a relative link such as
NOTES.md into a /URI action holding an absolute file:// path, which names the home folder. A render pipeline can run check
and, when it fails, fix; a publication gate can run check on every shipped PDF. Three modes:

  check [--allow LINK ...] PDF [PDF ...]
      Reads each PDF as a strict validator for the one kind of file it accepts: a single revision with a classic
      cross-reference table that agrees with the objects found (every in-use entry points at the object it names, and every
      object has an entry), each object closed by endobj, each stream read by its direct /Length and closed by endstream, a
      %PDF- header and a %%EOF marker. Tokens: comments, names with #xx escapes, literal strings with nested parentheses and
      every escape, hexadecimal strings, numbers of at most 32 characters, indirect references. A stream length may carry a
      plus sign; the cross-reference table may not list an object twice; the %%EOF marker must be the file's last line. It
      lists every link target in a /URI entry, following one indirect reference to a string; the catalogue's /URI
      dictionary gives the document's base, and a /URI dictionary anywhere else cannot be read. An /S or /Type given by an
      indirect reference is resolved. A second reader, poppler's `pdfinfo -url`, lists the link annotations' targets as a
      conforming reader resolves them.
      A PDF fails when a link does not as a whole have one of the shapes below, or when an action can open another file or
      resource (Launch, GoToR, GoToE, ImportData, SubmitForm, Thread, Sound, Movie, Rendition). The shapes:
      - an http, https or ftp address whose computer has a name with a dot. Numbers do not count, nor do names kept for this
        computer, a local network or tests: localhost, .local, .internal, .lan, .test and the others in KEPT;
      - mailto:NAME@COMPUTER with such a name, tel:NUMBER, doi:10.NUMBER/..., urn:NAME:... and swh:1:KIND:HASH, each in its basic
        form. Spaces and control characters around an address of these two sorts are dropped, as browsers do; no control character
        may stand in it. What stands behind the computer's name, or behind the address, number or name that makes the other
        kinds, is not read;
      - a relative link, read to its plain form first, until no %-escape and no wide letter is left. Its signs are those of
        ASCII that can be seen, the letters and digits of every script with their marks, dashes, quotation marks and spaces.
        Before the first ? or # it is a way down from the PDF's folder: names with a letter or digit in each (or . alone), none
        that begins with ~, begins or ends with a space or is a drive, no slash in front, no backslash; a folder's name ends in
        a letter, a digit or one of . _ - ) ]. Behind the ? or # stand no slash, no backslash, no ~ and no |, and neither .. nor
        a drive nor file: as a word of its own. A way through a folder home, Users, root or Documents and Settings into another
        folder, or to a name without an ending, fails too. Under a document base that is a web address, every relative link is a
        web address.
      Every other link is stopped and counts as local. An author who has looked at one can let it pass with --allow LINK,
      written exactly as it stands in the PDF. A link is refused even then when it cannot be read (it holds a sign that cannot
      be seen or bytes that are not UTF-8, or its escapes need more than nine rounds), or when the tool recognises a place on
      a disk in its plain form, all that cannot be seen taken out. It recognises file:, a drive (C:), a UNC path, ~/, ~NAME,
      and a folder or file in home, Users, root or Documents and Settings (but not in a relative link that is otherwise a
      plain way down), each at the beginning or inside, and an absolute path (//NAME/... too) at the beginning or right behind
      a program's name. What stands behind the name of a computer elsewhere is not read here either, if the link begins with
      that address or with view-source: and the like before it. This is a list of what the tool knows, and it can grow:
      x-app://open/srv/NAME/ is not on it. So look before you allow.
      A PDF is incomplete, which also fails, when it holds anything the validator does not accept, when the second reader
      cannot run or writes anything to stderr (poppler reports syntax errors there, such as a page it cannot read, while
      still exiting 0), or when the second reader finds more local targets than the first. Prints one JSON report that names
      each PDF as given on the command line and reports reasons and kinds only in the fixed words of VOCABULARY; with
      --allow it also gives the number of links allowed. For a PDF that fails because of its links, one line on stderr gives
      the page and the kind of each. Exit 0 only when every PDF passes.

  fix [--allow LINK ...] IN.pdf OUT.pdf RECORD.json EXPECTED_COUNT
      Rewrites each file:// target held in a direct literal string with no escapes but \\( and \\) as a relative reference of
      the same byte length: "./" repeated, then the part of the link's path below the folder of IN.pdf, or only its last
      segment when it lies elsewhere or on another computer (file://HOST/), as written (still percent-encoded), then its
      query and fragment unchanged. The links of the second kind, which now look for a file of that name beside the PDF, are
      named on stderr and in the record (links_that_led_elsewhere). When the padding is odd, an empty fragment "#" is added
      if the link has none; a link that already has a fragment and odd padding is refused. No object moves, so the
      cross-reference table stays valid. Refuses to overwrite OUT.pdf or RECORD.json; refuses an incomplete PDF, a
      file-opening action, a PDF that sets a document base, every other link that check would fail, a file:// link with a
      space at an end or a control character, one that leads to a folder outside the PDF's, one whose file is not here, or is
      on another computer, and has a name without an ending such as .md (it could be a folder's name), one that would fail the
      check once it is rewritten, and links to two different files that would become the same link; and fails unless exactly
      EXPECTED_COUNT links are rewritten, every replacement keeps its length and its parentheses balanced, no byte outside the rewritten strings changes and the result checks clean. A
      refusal of one link gives its page (or that it is a bookmark, or stands outside the pages) and its kind, and nothing of
      the link itself.

  vocabulary
      Prints the fixed words that check may report (VOCABULARY), as JSON.

The report names PDFs as the caller gave them; the rewrite record names them by file name and lists the kept part of each
link. Review both before sharing them. An unexpected error prints only its class, never its message or a path, and exits 2.
Limits: PDFs with object or cross-reference streams, encryption, incremental updates or indirect stream lengths are
reported incomplete; JavaScript and embedded files are not inspected."""
import hashlib
import json
import os
import re
import subprocess
import sys
import unicodedata
from pathlib import Path
from urllib.parse import unquote_to_bytes

WHITESPACE = b"\x00\t\n\x0c\r "
DELIMITERS = b"()<>[]{}/%"
ESCAPES = {ord("n"): b"\n", ord("r"): b"\r", ord("t"): b"\t", ord("b"): b"\b", ord("f"): b"\f", ord("("): b"(", ord(")"): b")",
           ord("\\"): b"\\"}
NUMBER = re.compile(rb"[+-]?(\d+\.?\d*|\.\d+)")
INTEGER = re.compile(rb"\d+")
LENGTH = re.compile(rb"\+?\d+")
MAX_NUMBER = 32
MAX_DEPTH = 100
MAX_CHAIN = 8
AROUND = bytes(range(0x21))                                               # what a browser drops around an address
CONTROL = re.compile(rb"[\x00-\x1f\x7f]")
MAX_ESCAPED = 10
# A link passes only by the shape of the whole of it: an address of one of these kinds, or a plain relative link (kind_of). A
# computer needs a name with a dot whose last part is not one of KEPT, which stand for this computer, a local network or a test (RFC
# 6761; RFC 6762, appendix G; RFC 8375; that list can grow). What stands behind that name, or behind the address, number or name that
# makes the other kinds, is not read, but may hold no control character.
KEPT = r"(?:localhost|localdomain|localnet|local|internal|intranet|private|corp|home|lan|test|invalid|(?<=home\.)arpa)"
NAME = (r"(?:[a-z0-9_-]{1,63}\.)+(?!" + KEPT + r"(?![a-z]))(?:[a-z]{2,63}|xn--[a-z0-9-]{1,59})").encode("ascii")
REST = rb"[^\x00-\x1f\x7f]*"
WEB = re.compile(rb"(?i)(?:https?|ftp)://" + NAME + rb"\.?(?::[0-9]{1,5})?(?:[/?#]" + REST + rb")?")
MAIL = rb"[!#-'*+\-.0-9=?A-Z^_`{|}~]+@" + NAME
OTHERS = re.compile(rb"(?i)mailto:" + MAIL + rb"(?:," + MAIL + rb")*(?:\?" + REST + rb")?"
                    rb"|doi:10\.[0-9]{4,9}(?:\.[0-9]+)*/[!-~]+"
                    rb"|urn:[a-z0-9][a-z0-9-]{0,30}[a-z0-9]:[!-.0-\[\]-~][!-~]*"
                    rb"|swh:1:(?:cnt|dir|rel|rev|snp):[0-9a-f]{40}(?:;[!-~]*)?"
                    rb"|tel:\+?[0-9*#(][0-9*#(). -]*(?:;[!-~]*)?")
NAMED = re.compile(rb"[^/\\?#]*:|\\\\")                                     # begins with a kind, a drive or a computer's name
# Signs of which nothing is seen though Unicode counts them as letters, marks or symbols: those of Default_Ignorable_Code_Point, some
# blanks, and the sign that stands for bytes that are not UTF-8
UNSEEN = frozenset(map(chr, (0x34F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x3164, 0xFFA0, 0x180F, *range(0x180B, 0x180E), *range(0xFE00, 0xFE10),
                             *range(0xE0100, 0xE01F0), 0x2800, 0x13441, 0x13442, 0x16FE4, 0x1D159, 0xFFFD)))
MARKS = ("Mc", "Me", "Mn", "Pd", "Pf", "Pi")                              # marks on letters, dashes and quotation marks
# The places on a disk that the tool recognises and that --allow cannot let pass, a list that can grow: how one begins; how one stands
# inside a link, behind a sign that is no letter or digit; a way into a folder that holds home folders (HOME); and a path right behind
# a program's name (ABSOLUTE). A web address is read only as far as its computer's name (ELSEWHERE).
BEGINS = re.compile(r"(?i)(file:)|([a-z][:|])|(\\\\)|(~)|([/\\])")
INSIDE = re.compile(r"(?i)((?<![^\W_])file:)|((?<![^\W_])[a-z][:|][/\\]|(?<!\w)[a-z]:(?=[^\s/\\])(?![0-9a-f:.]{0,45}\]))"
                    r"|(\\\\)|((?<![^\W_])~(?:[\w.-]*[/\\]|(?![0-9\s])))")
PLACES = ("file link", "drive path", "UNC path", "home path", "absolute path")
HOMES = r"(?:home|users|root|documents.?and.?settings)"                   # where a system keeps its users' folders, and root's own
HOME = re.compile(r"(?i)(?<![\w.~-])" + HOMES + r"[/\\]+[^/\\?#&\s]")
ABSOLUTE = re.compile(r"(?i)^(?:[^/\\?#:]*:)+[/\\](?![/\\])|(?:https?|ftp)://[/\\]")
ELSEWHERE = re.compile(r"(?i)(?:[^/\\?#:]*:)*?((?:https?|ftp)://(?:[\w-]+\.)+(?!" + KEPT + r"(?![\w-]))[^\W\d_][\w-]*\.?(?=[:/?#]|\Z))")
# What a relative link may not hold: a way into such a folder (a file with an ending right in it is none), and, behind its ? or #,
# anything that a path needs
INTO_A_HOME = re.compile(r"(?i)(?:^|/)" + HOMES + r"/+(?:[^/]+/|\.?[^/.]+\Z)")
BEHIND = re.compile(r"(?i)[/\\~|]|(?<!\w)(?:\.\.(?!\w)|[a-z]:)")
FILE_ACTIONS = ("GoToE", "GoToR", "ImportData", "Launch", "Movie", "Rendition", "Sound", "SubmitForm", "Thread")
STREAM_TYPES = ("ObjStm", "XRef")
READER_TYPES = ("Annotation", "Widget")
UNSUPPORTED = (
    "not a PDF", "no end-of-file marker", "more than one revision", "no classic cross-reference table",
    "a cross-reference table that disagrees with the objects", "an object defined more than once", "an object without endobj",
    "a stream length that is not a direct integer", "a stream whose length does not match", "malformed syntax", "a number too long",
    "nesting too deep", "an object or cross-reference stream", "encryption", "a /URI value that is not a string",
    "a /URI reference to a missing object", "an action or type given by a missing or unreadable object",
    "the file could not be read", "the independent link reader (pdfinfo, from poppler) could not run",
    "the two link readers disagree", "the independent link reader reported an error")
ALLOWABLE = ("link of another kind", "path with ..")                      # what --allow can sign off
UNCLEAR = "link that cannot be read"
LOCAL_KINDS = ("absolute path", "drive path", "file link", "home path", *ALLOWABLE, UNCLEAR, "UNC path")
VOCABULARY = {"unsupported": UNSUPPORTED, "local_kinds": LOCAL_KINDS, "file_opening_actions": FILE_ACTIONS}


class Unreadable(Exception):
    """A structure or syntax this tool does not read; its argument is one of UNSUPPORTED."""

    def __init__(self, reason):
        if reason not in UNSUPPORTED:
            raise ValueError("unknown reason")
        super().__init__(reason)


def literal_string(data, i):
    """Decode the literal string whose "(" is at i; return (value, raw content span, index after the closing ")")."""
    out, depth, j = bytearray(), 1, i + 1
    while j < len(data):
        c = data[j]
        if c == 0x5C:
            j += 1
            if j >= len(data):
                break
            e = data[j]
            if e in ESCAPES:
                out += ESCAPES[e]
                j += 1
            elif 0x30 <= e <= 0x37:
                k = j
                while k < len(data) and k < j + 3 and 0x30 <= data[k] <= 0x37:
                    k += 1
                out.append(int(data[j:k], 8) & 0xFF)
                j = k
            elif e == 0x0D:
                j += 2 if data[j + 1:j + 2] == b"\n" else 1
            elif e == 0x0A:
                j += 1
            else:
                out.append(e)
                j += 1
            continue
        if c == 0x28:
            depth += 1
        elif c == 0x29:
            depth -= 1
            if depth == 0:
                return bytes(out), (i + 1, j), j + 1
        out.append(c)
        j += 1
    raise Unreadable("malformed syntax")


def stream_length(out):
    """The direct /Length of the dictionary that ends the token list, which must precede the stream keyword."""
    if not out or out[-1][0] != "dict_close":
        raise Unreadable("malformed syntax")
    depth, k = 0, len(out) - 1
    while k >= 0:
        depth += {"dict_close": 1, "dict_open": -1}.get(out[k][0], 0)
        if depth == 0:
            break
        k -= 1
    if k < 0:
        raise Unreadable("malformed syntax")
    (kind, pairs), _ = parse(out, k)
    value = dict(pairs).get("Length")
    if value is None or value[0] != "number" or not LENGTH.fullmatch(value[1].encode("ascii")):
        raise Unreadable("a stream length that is not a direct integer")
    return int(value[1])


def tokens(data):
    """Tokens as (kind, value, raw content span or None, byte offset); kinds: name, string, hex, number, keyword, stream,
    dict_open, dict_close, array_open, array_close. A stream's data is skipped by its direct /Length and must be followed by
    an end-of-line marker and endstream; the stream is one token."""
    out, i, n = [], 0, len(data)
    while i < n:
        c, at = data[i], i
        if c in WHITESPACE:
            i += 1
        elif c == 0x25:
            while i < n and data[i] not in b"\r\n":
                i += 1
        elif c == 0x2F:
            j = i + 1
            while j < n and data[j] not in WHITESPACE and data[j] not in DELIMITERS:
                j += 1
            name = re.sub(rb"#([0-9A-Fa-f]{2})", lambda m: bytes([int(m.group(1), 16)]), data[i + 1:j])
            out.append(("name", name.decode("latin-1"), None, at))
            i = j
        elif c == 0x28:
            value, span, i = literal_string(data, i)
            out.append(("string", value, span, at))
        elif data[i:i + 2] == b"<<":
            out.append(("dict_open", None, None, at))
            i += 2
        elif data[i:i + 2] == b">>":
            out.append(("dict_close", None, None, at))
            i += 2
        elif c == 0x3C:
            j = data.find(b">", i)
            digits = re.sub(rb"\s", b"", data[i + 1:j]) if j > 0 else b"?"
            if not re.fullmatch(rb"[0-9A-Fa-f]*", digits):
                raise Unreadable("malformed syntax")
            out.append(("hex", bytes.fromhex((digits + b"0" * (len(digits) % 2)).decode("ascii")), None, at))
            i = j + 1
        elif c == 0x5B:
            out.append(("array_open", None, None, at))
            i += 1
        elif c == 0x5D:
            out.append(("array_close", None, None, at))
            i += 1
        elif c in b"{})>":
            raise Unreadable("malformed syntax")
        else:
            j = i
            while j < n and data[j] not in WHITESPACE and data[j] not in DELIMITERS:
                j += 1
            word = data[i:j]
            if word == b"stream":
                length = stream_length(out)
                if data[j:j + 2] == b"\r\n":
                    start = j + 2
                elif data[j:j + 1] == b"\n":
                    start = j + 1
                else:
                    raise Unreadable("malformed syntax")
                end = start + length
                after = end + (2 if data[end:end + 2] == b"\r\n" else 1 if data[end:end + 1] in (b"\n", b"\r") else 0)
                if end > n or data[after:after + 9] != b"endstream":
                    raise Unreadable("a stream whose length does not match")
                out.append(("stream", None, (start, end), at))
                j = after + 9
            elif NUMBER.fullmatch(word):
                if len(word) > MAX_NUMBER:
                    raise Unreadable("a number too long")
                out.append(("number", word.decode("ascii"), None, at))
            else:
                out.append(("keyword", word.decode("latin-1"), None, at))
            i = j
    return out


def is_integer(tok):
    return tok[0] == "number" and tok[1].isdigit()


def is_reference(toks, k):
    return k + 2 < len(toks) and is_integer(toks[k]) and is_integer(toks[k + 1]) and toks[k + 2][:2] == ("keyword", "R")


def parse(toks, k, depth=0):
    """One value from the token list at k, and the next k. A dictionary becomes ("dict", [(key, value), ...])."""
    if depth > MAX_DEPTH:
        raise Unreadable("nesting too deep")
    if k >= len(toks):
        raise Unreadable("malformed syntax")
    kind, value, span, _ = toks[k]
    if kind == "dict_open":
        pairs, k = [], k + 1
        while True:
            if k >= len(toks):
                raise Unreadable("malformed syntax")
            if toks[k][0] == "dict_close":
                return ("dict", pairs), k + 1
            if toks[k][0] != "name":
                raise Unreadable("malformed syntax")
            key = toks[k][1]
            item, k = parse(toks, k + 1, depth + 1)
            pairs.append((key, item))
    if kind == "array_open":
        items, k = [], k + 1
        while True:
            if k >= len(toks):
                raise Unreadable("malformed syntax")
            if toks[k][0] == "array_close":
                return ("array", items), k + 1
            item, k = parse(toks, k, depth + 1)
            items.append(item)
    if kind in ("dict_close", "array_close", "stream"):
        raise Unreadable("malformed syntax")
    if is_reference(toks, k):
        return ("ref", (int(value), int(toks[k + 1][1]))), k + 3
    if kind == "string":
        return ("string", (value, span)), k + 1
    return (kind, value), k + 1


def xref_table(toks, k):
    """The entries of a classic cross-reference table that starts after the xref keyword at k: {(number, generation): offset}
    for in-use entries, and the next k."""
    entries, seen, k = {}, set(), k + 1
    while k + 1 < len(toks) and is_integer(toks[k]) and is_integer(toks[k + 1]):
        if k + 2 < len(toks) and toks[k + 2][:2] in (("keyword", "n"), ("keyword", "f")):
            raise Unreadable("a cross-reference table that disagrees with the objects")
        first, count, k = int(toks[k][1]), int(toks[k + 1][1]), k + 2
        if count > (len(toks) - k) // 3:
            raise Unreadable("a cross-reference table that disagrees with the objects")
        for number in range(first, first + count):
            if not (is_integer(toks[k]) and is_integer(toks[k + 1]) and toks[k + 2][:2] in (("keyword", "n"), ("keyword", "f"))):
                raise Unreadable("a cross-reference table that disagrees with the objects")
            if number in seen:
                raise Unreadable("a cross-reference table that disagrees with the objects")
            seen.add(number)
            if toks[k + 2][1] == "n":
                entries[(number, int(toks[k + 1][1]))] = int(toks[k][1])
            k += 3
    return entries, k


def read_pdf(data):
    """The PDF's objects by (number, generation) and its trailer, after the structural checks in the docstring."""
    if not data.startswith(b"%PDF-"):
        raise Unreadable("not a PDF")
    tail = data.rstrip(b"\r\n\t\x0c\x00 ")
    if not tail.endswith(b"%%EOF") or tail[-6:-5] not in (b"\n", b"\r"):
        raise Unreadable("no end-of-file marker")
    toks = tokens(data)
    objects, offsets, entries, trailer, startxref, xref_at, k = {}, {}, None, None, None, None, 0
    while k < len(toks):
        kind, value, _, at = toks[k]
        if is_integer(toks[k]) and k + 2 < len(toks) and is_integer(toks[k + 1]) and toks[k + 2][:2] == ("keyword", "obj"):
            key = (int(value), int(toks[k + 1][1]))
            if key in objects:
                raise Unreadable("an object defined more than once")
            item, k = parse(toks, k + 3)
            if k < len(toks) and toks[k][0] == "stream":
                if item[0] != "dict":
                    raise Unreadable("malformed syntax")
                k += 1
            if k >= len(toks) or toks[k][:2] != ("keyword", "endobj"):
                raise Unreadable("an object without endobj")
            objects[key], offsets[key], k = item, at, k + 1
        elif toks[k][:2] == ("keyword", "xref"):
            if entries is not None:
                raise Unreadable("more than one revision")
            xref_at = at
            entries, k = xref_table(toks, k)
        elif toks[k][:2] == ("keyword", "trailer"):
            if trailer is not None:
                raise Unreadable("more than one revision")
            trailer, k = parse(toks, k + 1)
            if trailer[0] != "dict":
                raise Unreadable("malformed syntax")
        elif toks[k][:2] == ("keyword", "startxref"):
            if startxref is not None:
                raise Unreadable("more than one revision")
            if k + 1 >= len(toks) or not is_integer(toks[k + 1]):
                raise Unreadable("malformed syntax")
            startxref, k = int(toks[k + 1][1]), k + 2
        else:
            raise Unreadable("malformed syntax")
    if entries is None or trailer is None or startxref is None:
        raise Unreadable("no classic cross-reference table")
    if startxref != xref_at or entries != offsets:
        raise Unreadable("a cross-reference table that disagrees with the objects")
    if "Encrypt" in dict(trailer[1]):
        raise Unreadable("encryption")
    return objects, trailer


def resolve(item, objects):
    """Follow indirect references to a direct value, or None if an object is missing or the chain is too long or cyclic."""
    seen = set()
    while item is not None and item[0] == "ref":
        if item[1] in seen or len(seen) >= MAX_CHAIN:
            return None
        seen.add(item[1])
        item = objects.get(item[1])
    return item


def _name(item, objects):
    """The name an /S or /Type value gives, directly or through references; "" for none; None if it cannot be read."""
    if item is None:
        return ""
    target = resolve(item, objects)
    if target is None or target[0] != "name":
        return None
    return target[1]


def uri_value(item, objects, found):
    """Record the link target that a /URI entry's value holds, following indirect references to a string."""
    target = resolve(item, objects)
    if target is None:
        found["unsupported"].add("a /URI reference to a missing object")
    elif target[0] == "string":
        text, span = target[1]
        found["targets"].append({"value": text, "span": span, "direct": item[0] == "string", "form": "literal"})
    elif target[0] == "hex":
        found["targets"].append({"value": target[1], "span": None, "direct": False, "form": "hex"})
    else:
        found["unsupported"].add("a /URI value that is not a string")


def walk(item, objects, found, catalogue=False, depth=0):
    """Visit every dictionary and array of an object: /URI entries, action types and stream types."""
    if depth > MAX_DEPTH:
        raise Unreadable("nesting too deep")
    kind, value = item
    if kind == "dict":
        for key, sub in value:
            if key in ("S", "Type"):
                name = _name(sub, objects)
                if name is None:
                    found["unsupported"].add("an action or type given by a missing or unreadable object")
                elif key == "S" and name in FILE_ACTIONS:
                    found["actions"].add(name)
                elif key == "Type" and name in STREAM_TYPES:
                    found["unsupported"].add("an object or cross-reference stream")
            elif key == "URI" and catalogue:
                base_dict = resolve(sub, objects)
                if base_dict is None or base_dict[0] != "dict":
                    found["unsupported"].add("a /URI value that is not a string")
                    continue
                base = dict(base_dict[1]).get("Base")
                if base is not None:
                    before = len(found["targets"])
                    uri_value(base, objects, found)
                    if len(found["targets"]) > before:
                        found["base"] = found["targets"][-1]["value"]
                continue
            elif key == "URI":
                uri_value(sub, objects, found)
            walk(sub, objects, found, depth=depth + 1)
    elif kind == "array":
        for sub in value:
            walk(sub, objects, found, depth=depth + 1)


def fully_read(part):
    """A part of a link with its %-escapes read until none is left, or None if that takes more than nine rounds."""
    for _ in range(MAX_ESCAPED):
        plain = unquote_to_bytes(part)
        if plain == part:
            return part
        part = plain
    return None


def plain_form(link):
    """A link as (every sign that its escapes stand for, the same with its letters as plain ones), or None if that takes too long. Both
    are read on until nothing changes, as wide letters can stand for an escape."""
    signs = text = ""
    for _ in range(MAX_ESCAPED):
        read = fully_read(link)
        if read is None:
            return None
        signs += read.decode("utf-8", "replace")
        text = unicodedata.normalize("NFKC", read.decode("utf-8", "replace"))
        link = text.encode("utf-8")
        if unquote_to_bytes(link) == link:
            return signs, text
    return None


def seen(sign):
    """Whether a sign may stand in a relative link that passes: printable ASCII, a letter or digit of any script, a mark on one, a
    dash or a quotation mark."""
    return " " <= sign <= "~" or sign not in UNSEEN and (sign.isalnum() or unicodedata.category(sign) in MARKS)


def shown(sign):
    """Whether a person who looks at a link sees this sign, or a plain space."""
    return sign.isprintable() and sign not in UNSEEN


def way_down(path):
    """Whether the part of a relative link before its ? or # leads down from the PDF's folder: names of folders and of a file, each
    with a letter or digit, no space at its ends and no ~ before it. A folder's name does not end in a sign such as = or :."""
    names = path.split("/")
    if "\\" in path or path[:1] == "/" or ":" in names[0] or any(re.match(r"(?i)[a-z][:|]", name) for name in names):
        return False
    for name in names[:-1]:
        if name and not (name[-1].isalnum() or name[-1] in "._-)]" or unicodedata.category(name[-1])[0] == "M"):
            return False
    return all(name in ("", ".") or name[0] not in " ~" and name[-1] != " " and any(map(str.isalnum, name)) for name in names)


def on_a_disk(text, down):
    """The kind of place on a disk that a link in its plain form begins with or holds, one of PLACES, or None. In a plain way down from
    the PDF's folder a folder called home is none."""
    web = ELSEWHERE.match(text)
    end = web.start(1) if web else len(text)
    found = BEGINS.match(text) or INSIDE.search(text, 0, end)
    if found:
        return PLACES[found.lastindex - 1]
    if HOME.search(text, re.search(r"[?#]|\Z", text).start() if down else 0, end):
        return "home path"
    return "absolute path" if ABSOLUTE.search(text, 0, end) else None


def local_kind(value, base=None):
    """None for a link that passes by its shape, otherwise its kind, one of LOCAL_KINDS. Under a document base that is a web address, a
    relative link is a web address; under any other base it fails when it would fail alone, when the base does, or when both
    together are a place on a disk."""
    link = value.strip(AROUND)
    if WEB.fullmatch(link) or OTHERS.fullmatch(link):
        return None
    relative = not NAMED.match(link)
    if relative and base is not None and WEB.fullmatch(base.strip(AROUND)):
        return None
    kind = kind_of(value, relative)
    if not relative or base is None or kind and kind not in ALLOWABLE:
        return kind
    together = kind_of(base + value, False)
    return together if together in PLACES else local_kind(base) or kind


def kind_of(link, relative):
    """The kind of a link that has none of the shapes WEB and OTHERS, or None for a plain relative link. It is read to its plain form
    first, and that form is judged as a whole, in this order. If a place on a disk is found once all that cannot be seen is taken out,
    with the spaces or without them, that is its kind. If it is a plain way down, it passes. If it holds anything that cannot be seen
    or read, it has a kind of its own. Only what is left then can be allowed."""
    form = plain_form(link)
    if form is None:
        return UNCLEAR
    signs, text = form
    cut = re.search(r"[?#]|\Z", text).start()
    path, behind = text[:cut], text[cut:]
    down = relative and all(map(seen, signs)) and way_down(path)
    visible = "".join(filter(shown, text))
    place = on_a_disk(visible.replace(" ", ""), down) or on_a_disk(visible, down)
    if place:
        return place
    if down and not BEHIND.search(behind) and not INTO_A_HOME.search(path.replace(" ", "")):
        return None
    if not all(map(shown, signs)):
        return UNCLEAR
    return "path with .." if relative and ".." in re.split(r"[/\\]", path) else "link of another kind"


def not_allowed(value, base, allowed):
    """The kind of a link that fails a PDF, or None: a link of a kind in ALLOWABLE passes once the caller has named it."""
    kind = local_kind(value, base)
    return None if kind in ALLOWABLE and value in allowed else kind


def places_of_links(objects, trailer):
    """Where the links held in each object stand, for a message: the first page that leads to the object, or a bookmark."""
    where, done = {}, set()

    def mark(item, place):
        waiting = [item]
        while waiting:
            kind, value = waiting.pop()
            if kind == "ref":
                if value in objects and value not in where:
                    where[value] = place
                    waiting.append(objects[value])
            elif kind == "array":
                waiting += value
            elif kind == "dict":
                waiting += [sub for key, sub in value if key not in ("D", "Dest", "P", "Parent")]

    def entry(item, key):
        target = resolve(item, objects) if item is not None else None
        return dict(target[1]).get(key) if target and target[0] == "dict" else None

    root, number, waiting = dict(trailer[1]).get("Root"), 0, []
    waiting.append(entry(root, "Pages"))
    while waiting:
        node = waiting.pop()
        if node is None or node[0] == "ref" and node[1] in done:
            continue
        done.add(node[1] if node[0] == "ref" else id(node))
        kids = entry(node, "Kids")
        kids = resolve(kids, objects) if kids is not None else None
        if kids and kids[0] == "array":
            waiting += reversed(kids[1])
            continue
        number += 1
        if node[0] == "ref":
            where[node[1]] = f"page {number}"
        for key in ("Annots", "AA"):
            if entry(node, key) is not None:
                mark(entry(node, key), f"page {number}")
    if entry(root, "Outlines") is not None:
        mark(entry(root, "Outlines"), "a bookmark")
    return where


def second_reader(data):
    """(page, target) of each link annotation as poppler's pdfinfo -url resolves it (the catalogue base applied), or None if it
    cannot run or prints anything but its table. Each row must reach the column where the header's URL starts and name a page and a type
    pdfinfo prints (Annotation or Widget); the URL is read from that column, so a padded empty URL stays. Raises Unreadable
    when pdfinfo writes anything to stderr: poppler reports syntax errors there, such as a page it cannot read, while still
    exiting 0 and printing its table."""
    try:
        done = subprocess.run(["pdfinfo", "-url", "-"], input=data, capture_output=True, timeout=120)
    except (OSError, subprocess.SubprocessError):
        return None
    if done.stderr.strip():
        raise Unreadable("the independent link reader reported an error")
    lines = done.stdout.decode("latin-1").replace("\r\n", "\n").split("\n")
    if done.returncode != 0 or not lines or lines[0].split()[:3] != ["Page", "Type", "URL"]:
        return None
    column, rows = lines[0].index("URL"), []
    for line in lines[1:]:
        if not line.strip():
            continue
        fields = line[:column].split()
        if len(line) < column or len(fields) != 2 or not fields[0].isdigit() or fields[1] not in READER_TYPES:
            return None
        rows.append((int(fields[0]), line[column:].encode("latin-1")))
    return rows


def analyse(data, allowed=frozenset()):
    """Link targets, file-opening actions, the document base and unreadable structures of one PDF's bytes."""
    found = {"targets": [], "actions": set(), "unsupported": set(), "base": None, "local": [], "allowed": 0}
    try:
        objects, trailer = read_pdf(data)
        root = dict(trailer[1]).get("Root")
        catalogue_key = root[1] if root is not None and root[0] == "ref" else None
        where = places_of_links(objects, trailer)
        for key, item in objects.items():
            before = len(found["targets"])
            walk(item, objects, found, catalogue=key == catalogue_key)
            for target in found["targets"][before:]:
                target["place"] = where.get(key, "outside the pages")
    except Unreadable as error:
        found["unsupported"].add(str(error))
    except RecursionError:
        found["unsupported"].add("nesting too deep")
    if found["unsupported"]:
        return found
    base = found["base"]
    bases = [None if t["value"] == base else base for t in found["targets"]]
    for target, its_base in zip(found["targets"], bases):
        target["kind"] = not_allowed(target["value"], its_base, allowed)
        found["allowed"] += not target["kind"] and local_kind(target["value"], its_base) is not None
    found["local"] = [t["kind"] for t in found["targets"] if t["kind"]]
    try:
        rows = second_reader(data)
    except Unreadable as error:
        found["unsupported"].add(str(error))
        return found
    if rows is None:
        found["unsupported"].add("the independent link reader (pdfinfo, from poppler) could not run")
    elif sum(1 for _, url in rows if not_allowed(url, None, allowed)) > len(found["local"]):
        found["unsupported"].add("the two link readers disagree")
    return found


def check(paths, allowed=frozenset()):
    report = []
    for path in paths:
        try:
            found = analyse(Path(path).read_bytes(), allowed)
        except OSError:
            found = {"targets": [], "actions": set(), "unsupported": {"the file could not be read"}, "local": [], "allowed": 0}
        except Exception:
            found = {"targets": [], "actions": set(), "unsupported": {"malformed syntax"}, "local": [], "allowed": 0}
        kinds = found["local"]
        status = "incomplete" if found["unsupported"] else "fail" if kinds or found["actions"] else "pass"
        report.append({"pdf": str(path), "status": status, "uri_targets": len(found["targets"]), "local_targets": len(kinds),
                       "local_kinds": sorted(set(kinds)), "file_opening_actions": sorted(found["actions"]),
                       "unsupported": sorted(found["unsupported"]), **({"links_allowed": found["allowed"]} if allowed else {})})
        if status == "fail" and kinds:
            failing = [t for t in found["targets"] if t["kind"]]
            on_pages = [t["place"].startswith("page ") for t in failing]
            print(f"{path}: " + "; ".join(dict.fromkeys(f"{t['place']}, {t['kind']}" for t in failing)) + "."
                  + (" pdfinfo -url shows the links of the pages." if any(on_pages) else "")
                  + (" pdfinfo does not show a bookmark or a link outside the pages; grep -a /URI does." if not all(on_pages) else "")
                  + (" A path with .. or a link of another kind can be allowed once you have looked at it (--allow)."
                     if any(t["kind"] in ALLOWABLE for t in failing) else ""), file=sys.stderr)
    status = "pass" if all(r["status"] == "pass" for r in report) else "fail"
    print(json.dumps({"check": "pdf link targets", "status": status, "results": report}, indent=1))
    return 0 if status == "pass" else 1


def unescaped(raw):
    """The raw content of a literal string without the backslash before each escaped parenthesis."""
    return re.sub(rb"\\([()])", rb"\1", raw)


def label(target):
    """Where a link stands and what kind it is, for a message that shows nothing of the link itself."""
    return f"{target['place']}, {local_kind(target['value'])}"


def below(path, folder):
    """The part of a file link's path that lies below the folder, or only its last segment when it lies elsewhere. A .. segment
    ends the search: what stands before it may name a folder outside."""
    parts = path.split(b"/")
    for n in range(1, len(parts)):
        if unquote_to_bytes(parts[-n]) == b"..":
            break
        above = unquote_to_bytes(unescaped(b"/".join(parts[:-n]))) or b"/"
        if os.path.isdir(above) and os.path.samefile(above, folder):
            return b"/".join(parts[-n:])
    return parts[-1]


def replacement_for(old, folder):
    """For the raw content of a file link: a same-length relative reference to the part of its path that is kept, with its
    query and fragment unchanged; that part, for the record; and the file the link leads to, as the computer it names (empty
    for this one) and its path there. A file on another computer keeps only its name."""
    rest = old[old.index(b":") + 1:]
    hash_at = rest.find(b"#")
    fragment = rest[hash_at:] if hash_at >= 0 else b""
    rest = rest[:hash_at] if hash_at >= 0 else rest
    query_at = rest.find(b"?")
    query = rest[query_at:] if query_at >= 0 else b""
    path = rest[:query_at] if query_at >= 0 else rest
    host = b""
    if path.startswith(b"//"):
        host, slash, after = path[2:].partition(b"/")
        host, path = host.lower(), slash + after
    if host == b"localhost":
        host = b""
    kept = path.rsplit(b"/", 1)[-1] if host else below(path, folder)
    if unquote_to_bytes(unescaped(kept)) in (b"", b".", b".."):
        raise ValueError("the link's path ends in a folder, so there is no file name to keep")
    read = [fully_read(part) for part in unescaped(kept).split(b"/")]
    if any(part is None or re.search(rb"[/\\]", part) for part in read):
        raise ValueError("the link's path holds an encoded slash (%2F or %5C), which could keep a folder's name in the PDF")
    tail = kept + query + fragment
    pad = len(old) - len(tail)
    if pad % 2:
        if fragment:
            raise ValueError("odd padding and an existing fragment: a same-length rewrite would change the fragment")
        new = b"./" * ((pad - 1) // 2) + tail + b"#"
    else:
        new = b"./" * (pad // 2) + tail
    depth = 0
    for c in re.sub(rb"\\[()]", b"", new):
        depth += (c == 0x28) - (c == 0x29)
        if depth < 0:
            break
    if len(new) != len(old) or depth != 0:
        raise ValueError("the rewritten link would change length or leave unbalanced parentheses")
    still = local_kind(unescaped(new))
    if still:
        raise ValueError(f"the new link would still fail the check ({still}), because of a name that begins with ~ or holds a sign that "
                         "does not pass, of a folder called home, Users, root or Documents and Settings, or of what stands behind the ? or #")
    path = unquote_to_bytes(unescaped(path))
    return new, unescaped(kept).decode("latin-1"), (host, path if host else os.path.realpath(path))


def fix(src, out, record_path, expected, allowed=frozenset()):
    if out.exists() or record_path.exists():
        raise SystemExit("refusing to overwrite the output or record")
    if out.resolve() == record_path.resolve() or not record_path.parent.is_dir():
        raise SystemExit("the record needs a name of its own, in a folder that exists")
    data = src.read_bytes()
    found = analyse(data, allowed)
    if found["unsupported"]:
        raise SystemExit("the PDF holds a structure this tool cannot read: " + "; ".join(sorted(found["unsupported"])))
    if found["actions"]:
        raise SystemExit("the PDF holds an action that opens another file: " + ", ".join(sorted(found["actions"])))
    if found["base"] is not None:
        raise SystemExit("the PDF sets a document base, so a relative rewrite would resolve against it")
    local = [t for t in found["targets"] if not_allowed(t["value"], None, allowed)]
    rewritable = [t for t in local if t["direct"] and t["form"] == "literal" and t["value"].lower().startswith(b"file://")
                  and b"\\" not in t["value"] and not CONTROL.search(t["value"]) and t["value"] == t["value"].strip()
                  and unescaped(data[t["span"][0]:t["span"][1]]) == t["value"]]
    if len(rewritable) != len(local):
        first = next(t for t in local if t not in rewritable)
        raise SystemExit(f"{label(first)}: " + (
            "this link cannot be rewritten: look at it, then remove it or allow it (--allow)" if local_kind(first["value"]) in ALLOWABLE
            else "this link cannot be rewritten: only file:// links in direct literal strings can be, with no escapes but those of "
            "parentheses, no space at an end and no control characters"))
    if len(rewritable) != expected:
        raise SystemExit(f"expected {expected} local file links, found {len(rewritable)}")
    new, spans, names, files, elsewhere = bytearray(data), [], [], {}, []
    for target in rewritable:
        start, end = target["span"]
        try:
            replacement, name, file = replacement_for(data[start:end], src.parent)
            if files.setdefault(unquote_to_bytes(name.encode("latin-1")), file) != file:
                raise ValueError("links to two different files would become the same link")
        except ValueError as error:
            raise SystemExit(f"{label(target)}: {error}") from None
        new[start:end] = replacement
        spans.append((start, end))
        names.append(name)
        if file != (b"", os.path.realpath(os.path.join(os.fsencode(src.parent), unquote_to_bytes(name.encode("latin-1"))))):
            last = unquote_to_bytes(name.encode("latin-1")).lstrip(b".")
            if not file[0] and os.path.isdir(file[1]):
                raise SystemExit(f"{label(target)}: the link leads to a folder outside the PDF's, and its name would stay")
            if b"." not in last and (file[0] or not os.path.exists(file[1])):
                raise SystemExit(f"{label(target)}: there is no such file here and its name has no ending such as .md, so it could be "
                                 "the name of a folder, which would stay")
            elsewhere.append(name)
    changed = [i for i in range(len(data)) if data[i] != new[i]]
    if any(not any(s <= i < e for s, e in spans) for i in changed):
        raise SystemExit("a byte outside the rewritten links changed")
    after = analyse(bytes(new), allowed)
    if after["unsupported"] or after["actions"] or len(after["targets"]) != len(found["targets"]) or after["local"]:
        raise SystemExit("the rewritten PDF does not check clean")
    with out.open("xb") as handle:
        handle.write(bytes(new))
    record = {"purpose": "Local file links in a rendered PDF rewritten as same-length relative links.", "input": src.name,
              "input_sha256": hashlib.sha256(data).hexdigest(), "output": out.name,
              "output_sha256": hashlib.sha256(bytes(new)).hexdigest(), "bytes": len(data),
              "links_rewritten": names, "links_that_led_elsewhere": elsewhere, "byte_spans": spans, "bytes_changed": len(changed),
              **({"links_allowed": found["allowed"]} if allowed else {})}
    with record_path.open("x", encoding="utf-8") as handle:
        handle.write(json.dumps(record, indent=1) + "\n")
    print(json.dumps({k: record[k] for k in ("input_sha256", "output_sha256", "links_rewritten", "links_that_led_elsewhere",
                                             "bytes_changed", "links_allowed") if k in record}))
    if elsewhere:
        print("These links led to files outside the PDF's folder and now look for a file of that name beside the PDF: "
              + ", ".join(ascii(name) for name in dict.fromkeys(elsewhere)), file=sys.stderr)
    return 0


def main(argv):
    if argv == ["vocabulary"]:
        print(json.dumps(VOCABULARY, indent=1))
        return 0
    mode, rest, allowed = argv[0] if argv else "", argv[1:], set()
    while len(rest) > 1 and rest[0] == "--allow":
        allowed.add(os.fsencode(rest[1]))
        rest = rest[2:]
    if any(word.startswith("--") for word in rest):                       # an option behind a file name, or an unknown one
        raise SystemExit(__doc__)
    if mode == "check" and rest:
        return check(rest, allowed)
    if mode == "fix" and len(rest) == 4 and rest[3].isdigit():
        return fix(Path(rest[0]), Path(rest[1]), Path(rest[2]), int(rest[3]), allowed)
    raise SystemExit(__doc__)


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except SystemExit:
        raise
    except Exception as error:
        print(f"pdf_relative_links.py: unexpected error ({type(error).__name__})", file=sys.stderr)
        sys.exit(2)
