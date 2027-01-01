#!/usr/bin/env python3
"""missing_links.py - name the web links of a text that its PDF has lost.

    python3 missing_links.py paper.md paper.pdf

A program that turns a text into a PDF can drop links without a word, for example every link inside a table. The words
still stand on the page, so nobody notices. This compares the text (Markdown, or HTML if the name ends in .html or .htm)
with the finished PDF: every http, https and mailto address that the text links to has to be a link in the PDF too, in at
least as many places. It prints what is missing, with the lines of the text where it stands.

Exit status: 0 nothing is missing, 1 something is, 2 the two could not be compared. It needs Python 3 and poppler's
pdfinfo, changes nothing and opens no address.
"""
import html
import re
import subprocess
import sys
from bisect import bisect_right
from collections import Counter
from html.parser import HTMLParser
from urllib.parse import unquote, urlsplit

WEB = re.compile(r"(?i)(?:https?://|mailto:)")
SETTINGS = re.compile(r"---[ \t]*\n(?:#.*\n)*[\w\"'-][^\n:]*:(?:[ \t].*)?\n(?:.*\n)*?(?:---|\.\.\.)[ \t]*(?:\n|\Z)")
SPACES = re.compile(r"[ \t]*")
QUOTE = re.compile(r"[ \t]*> ?")
ITEM = re.compile(r"[-+*](?=[ \t\n]|\Z)|\d{1,9}[.)](?=[ \t\n]|\Z)")
RULE = re.compile(r"(?:=+|(?:-[ \t]*)+|(?:\*[ \t]*){3,}|(?:_[ \t]*){3,})$", re.M)       # a line across, or one under a heading
HEADING = re.compile(r"#{1,6}(?=[ \t\n]|\Z)")
HTML = re.compile(r"(?i)</?(?:address|article|aside|base|basefont|blockquote|body|caption|center|col|colgroup|dd|details|dialog|"
                  r"dir|div|dl|dt|fieldset|figcaption|figure|footer|form|frame|frameset|h[1-6]|head|header|hr|html|iframe|legend|li|"
                  r"link|main|menu|menuitem|nav|noframes|ol|optgroup|option|p|param|search|section|summary|table|tbody|td|tfoot|th|"
                  r"thead|title|tr|track|ul)(?=[ \t\n>]|/>|\Z)")                       # what opens a block of HTML
FENCE = re.compile(r"(?:(`{3,})[^`\n]*|(~{3,})[^\n]*)$", re.M)
UNDER_A_TABLE_HEAD = re.compile(r"(?:\|[ \t]*)?:?-+:?[ \t]*(?:\|[ \t]*:?-+:?[ \t]*)*\|?[ \t]*$", re.M)
PIPE = re.compile(r"\\.|\|")
TITLE = r"(?:\"(?:[^\"\\]|\\.)*\"|'(?:[^'\\]|\\.)*'|\((?:[^()\\]|\\.)*\))"
DEFINITION = re.compile(r"\[(?!\^)((?:[^\[\]\\\n]|\\.|\\?\n)+)\]:"
                        r"[ \t]*(?:\n[ \t]*)?(<[^<>\n]*>|[^\s<]\S*)(?:[ \t]*(?:\n[ \t]*)?(?<=\s)" + TITLE + r")?[ \t]*$", re.M)
TAG = re.compile(r"(?i)<(?:a|area)((?:\s+[a-z_:@][\w.:@-]*(?:\s*=\s*(?:\"[^\"]*\"|'[^']*'|[^\s\"'>][^\s>]*))?)*)\s*/?>")
ATTRIBUTE = re.compile(r"([^\s\"'>/=]+)(?:\s*=\s*(\"[^\"]*\"|'[^']*'|[^\s\"'>][^\s>]*))?")      # as a browser reads it
AUTOLINK = re.compile(r"(?i)<((?:https?://|mailto:)[^\s<>]*)>|<([\w.!#$%&'*+/=?^`{|}~-]+@[\w-]+(?:\.[\w-]+)+)>")
SECOND = re.compile(r"\[((?:[^\[\]\\]|\\.)*)\]")
AFTER = re.compile(r"\s+" + TITLE + r"\s*\)|\s*\)")
LONGEST_LABEL, DEEPEST = 999, 100                                         # CommonMark's limit; quotations or lists in each other


class CannotCompare(Exception):
    """The text or the PDF could not be read; the message says which."""


def label(words):
    """The words of a reference in one spelling, without the signs of a quotation in which they go over two lines."""
    return " ".join(re.sub(r"\n(?:[ \t]*> ?)+", " ", words).split()).casefold()


def spelled_out(address):
    """The address with its character references (&amp; and the like, with their semicolon) replaced."""
    reference = r"&(?:#\d{1,7}|#[xX][0-9a-fA-F]{1,6}|[A-Za-z][A-Za-z0-9]{1,31});"
    return re.sub(reference, lambda m: html.unescape(m[0]), address).strip()


def href(attributes):
    """The address in the attributes of an <a>, or None."""
    for name, value in ATTRIBUTE.findall(attributes):
        if name.lower() == "href" and value:
            return spelled_out(value[1:-1] if value[0] in "\"'" else value)
    return None


def width(spaces, column=0):
    """How many columns these spaces and tabs take from this column on."""
    return len((" " * column + spaces).expandtabs(4)) - column


def line_start(text, i):
    """What stands before the words of the line at i: (number of quotation signs, whether a list item opens, and behind the
    last quotation sign: column of the first list sign, columns of the words of the items, column of the first word; column of
    the first quotation sign and of the words of the item that opens before it; the place of the first word)."""
    quotes, opens, sign, items, column, lead, holder = 0, False, None, [], 0, 0, 0
    while True:
        m = QUOTE.match(text, i) if quotes < DEEPEST else None
        if m:
            if not quotes:
                lead, holder = column + width(SPACES.match(text, i)[0], column), items[-1] if items else 0
            quotes, sign, items, column, i = quotes + 1, None, [], 0, m.end()
            continue
        spaces = SPACES.match(text, i)
        m = ITEM.match(text, spaces.end()) if len(items) < DEEPEST and not RULE.match(text, spaces.end()) else None
        column, i = column + width(spaces[0], column), spaces.end()
        if not m:
            return quotes, opens, sign, items, column, lead, holder, i
        opens, sign, column, i = True, column if sign is None else sign, column + len(m[0]), m.end()
        gap = width(SPACES.match(text, i)[0], column)
        items.append(column + (gap if 0 < gap < 5 else 1))


def columns(row):
    """How many cells a line would have as a row of a table; 0 if it has no sign of one."""
    signs = [m.start() for m in PIPE.finditer(row) if m[0] == "|"]
    return len(signs) + 1 - (row[0] == "|") - (signs[-1] == len(row) - 1) if signs else 0


def end_of_fence(text, i, mark, quotes, inner):
    """(where the code ends that a fence before i opens, 0), or (None, where its quotation, list item or the text ends): a
    fence is closed in its own quotation and list item or not at all."""
    before = re.compile(r"(?:[ \t]*> ?){%d}" % quotes)
    line = re.compile(r"([ \t]*)(%s{%d,}[ \t]*$)?" % (re.escape(mark[0]), len(mark)), re.M)
    while True:
        i = text.find("\n", i) + 1
        start = before.match(text, i) if i else None
        if not start:
            return None, i or len(text)
        m = line.match(text, start.end())
        if m[2] and inner <= width(m[1]) <= inner + 3:
            return m.end(), 0
        if width(m[1]) < inner and text[m.end(1):m.end(1) + 1] not in ("", "\n"):
            return None, i


def without_code(text):
    """(text with fenced code, comments and settings at the top blanked, and the signs of a quotation inside a paragraph; the
    text with that code and code spans masked; places of the web addresses left out by that; where each paragraph begins and
    ends). A code sign or a comment ends in its own paragraph, heading or table cell. What nothing closes is read as text:
    better one link too many than one too few."""
    shown, mask, left_out, n, last_comment = list(text), list(text), [], len(text), text.rfind("-->")
    paragraphs = []

    def hide(start, end, code_span=False):
        for k in range(start, end):
            if text[k] != "\n":
                mask[k] = "\0"
                if not code_span:
                    shown[k] = " "
        left_out.extend(m.start() for m in WEB.finditer(text, start, end))

    def read(start, end):
        """One paragraph, heading or table cell."""
        special, run = re.compile(r"[\\`<]"), re.compile(r"`+")
        last = {len(m[0]): m.start() for m in run.finditer(text, start, end)}
        close = text.rfind("-->", start, end)
        while True:
            m = special.search(text, start, end)
            if not m:
                return
            i = m.start()
            start = i + 1
            if m[0] == "\\":
                start = i + 2
            elif m[0] == "`":
                m = run.match(text, i, end)
                start = m.end()
                if last.get(len(m[0]), -1) > i:
                    start = next(k.end() for k in run.finditer(text, start, end) if len(k[0]) == len(m[0]))
                    hide(i, start, code_span=True)
            elif close >= i + 2 and text.startswith("<!--", i):
                start = text.find("-->", i + 2) + 3
                hide(i, start)
            else:
                m = TAG.match(text, i, end) or AUTOLINK.match(text, i, end)
                start = m.end() if m else start

    def cells(start, end):
        for m in PIPE.finditer(text, start, end):
            if m[0] == "|":
                read(start, m.start())
                start = m.end()
        read(start, end)

    def starts_table(end, quotes, place):
        below = line_start(text, end + 1)
        under = UNDER_A_TABLE_HEAD.match(text, below[-1]) if below[0] == quotes and not below[1] else None
        return under and 0 < columns(text[place:end].rstrip()) == columns(under[0].rstrip())

    settings = SETTINGS.match(text)
    i = settings.end() if settings else 0
    hide(0, i)
    paragraph, depth, items, table, loose, raw, outer = None, 0, [], False, 0, False, 0
    while i < n:
        end = text.find("\n", i)
        end = n if end < 0 else end
        quotes, opens, sign, new, column, lead, holder, place = line_start(text, i)
        if i < loose:                                                     # after a fence that nothing closes: line by line
            read(place, end)
            paragraphs.append((place, end))
            i = end + 1
            continue
        left = quotes > 0 and lead < outer                                # a quotation beside the list item that held the last one
        open_items = items if quotes == depth else []
        inner = max(new or [c for c in open_items if c <= column], default=0)      # where the words of the innermost block begin
        far_in = column - inner > 3                                       # too far in for a sign: code, or a line that goes on
        fence, comment = None if far_in else FENCE.match(text, place), not far_in and text.startswith("<!--", place)
        rule, heading, tag = RULE.match(text, place), HEADING.match(text, place), not far_in and HTML.match(text, place)
        if (paragraph is None or opens or left or quotes > depth or place >= end or fence or comment or rule or heading
                or tag and not raw or raw and (quotes != depth or any(c > column for c in items))  # HTML ends with its list item
                or starts_table(end, quotes, place)):                     # else a paragraph goes on, perhaps further out
            if paragraph is not None:
                read(paragraph, i)
                paragraphs.append((paragraph, i))
                paragraph = None
            table = table and quotes == depth
            items = [c for c in open_items if c <= (sign if new else column)] + new if new or place < end else open_items
            depth, outer = quotes, holder or (outer if quotes and not left else 0)
        else:
            shown[i:place] = " " * (place - i)                            # a link may go on behind the signs of its quotation
        if fence:
            stop, loose = end_of_fence(text, end, fence[1] or fence[2], quotes, inner)
            if stop is None:
                read(place, end)
            else:
                hide(place, stop)
                end = stop
        elif comment and last_comment >= place + 2:
            stop = text.find("-->", place + 2) + 3
            hide(place, stop)
            end = text.find("\n", stop)
            end = n if end < 0 else end
            read(stop, end)
        elif heading or comment or far_in and paragraph is None and place < end:
            read(place, end)
            paragraphs.append((place, end))
        elif place < end and not rule:
            if table and not opens or paragraph is None and starts_table(end, quotes, place):
                cells(place, end)
                table, i = True, end + 1
                continue
            paragraph, raw = (place, bool(tag)) if paragraph is None else (paragraph, raw)
        table, i = False, end + 1
    if paragraph is not None:
        read(paragraph, n)
        paragraphs.append((paragraph, n))
    return "".join(shown), "".join(mask), left_out, paragraphs


def destination(text, i):
    """(address or None, where it ends) of an inline link whose bracket opens before text[i]: <...>, or brackets in pairs.
    What does not end like a link counts only if it begins like a web address: it was meant as one."""
    while i < len(text) and text[i] in " \t\n":
        i += 1
    pointed = re.compile(r"<([^<>\n]*)>").match(text, i)
    if pointed:
        address, i = pointed[1], pointed.end()
    else:
        start, depth = i, 0
        while i < len(text) and not text[i].isspace():
            if text[i] == "\\" and i + 1 < len(text):
                i += 1
            elif text[i] == "(":
                depth += 1
                if depth > 32:
                    return None, i
            elif text[i] == ")":
                if depth == 0:
                    break
                depth -= 1
            i += 1
        address = text[start:i]
    end = AFTER.match(text, i) if pointed or not depth else None
    if end:
        return address or None, end.end()
    return address if WEB.match(address) else None, i


def in_pairs(address, pair="()"):
    """Whether the round brackets of an address come in pairs, as Markdown asks, or the square ones; not asked of one in <...>."""
    depth = 0
    for sign in "" if address[0] == "<" else re.sub(r"\\.", "", address):
        depth += (sign == pair[0]) - (sign == pair[1])
        if depth < 0:
            return False
    return not depth


def in_markdown(text):
    """((line, address) of every link in a Markdown text, lines of the web addresses left out)."""
    shown, mask, left_out, paragraphs = without_code(text)
    known, mask, later = {}, list(mask), {}
    for i, end in paragraphs:
        while i < end:                                                    # definitions stand only where their paragraph begins
            m = DEFINITION.match(shown, i, end)
            if not (m and label(m[1]) and in_pairs(m[2])):
                break
            known.setdefault(label(m[1]), m[2][1:-1] if m[2][0] == "<" else m[2])
            mask[i:m.end()] = re.sub(r"[^\n]", " ", m[0])
            i = SPACES.match(shown, min(m.end() + 1, end)).end()
        while i < end:                                                    # some programs take one on a line of its own later too: it
            line = shown.find("\n", i, end)                               # counts, hides nothing, and is none if it ends a link around it
            line = end if line < 0 else line
            m = DEFINITION.match(shown, i, line)
            if m and label(m[1]) and in_pairs(m[2], "[]"):
                later[i] = label(m[1]), m[2][1:-1] if m[2][0] == "<" else m[2]
            i = SPACES.match(shown, min(line + 1, end)).end()
    later = {i: pair for i, pair in later.items() if pair[0] not in known}
    for words, address in later.values():
        known.setdefault(words, address)
    mask, found, opened, i = "".join(mask), [], [], 0

    def add(place, address):
        found.append((place, spelled_out(re.sub(r"\\([!-/:-@\[-`{-~])", r"\1", address))))

    special = re.compile(r"[\\<\[\]\n]")
    while True:
        following = special.search(mask, i)
        if not following:
            break
        i = following.start()
        c = mask[i]
        if c == "\\":
            i += 2
            continue
        if c == "\n" and re.compile(r"\n[ \t]*\n").match(mask, i):
            opened = []                                              # a link does not cross an empty line
        elif c == "<":
            tag, direct = TAG.match(shown, i), AUTOLINK.match(shown, i)
            address = href(tag[1]) if tag else direct and (direct[1] or "mailto:" + direct[2])
            if address:
                found.append((i, address))
            if tag or direct:
                i = (tag or direct).end()
                continue
        elif c == "[":
            opened.append(i)
        elif c == "]" and opened:
            start = opened.pop()
            picture = mask[start - 1:start] == "!" and mask[start - 2:start - 1] != "\\"
            address, end = destination(shown, i + 2) if mask[i + 1:i + 2] == "(" else (None, i + 1)
            if address is None and known and start not in later:
                second = SECOND.match(shown, i + 1, i + 3 + LONGEST_LABEL)
                if second:
                    address, end = known.get(label(second[1])), second.end()
                if address is None and i - start <= LONGEST_LABEL + 1:   # [words][] and [words], also before a [^note]
                    address, end = known.get(label(shown[start + 1:i])), second.end() if second and not second[1].strip() else i + 1
            if address:
                if not picture:
                    add(start, address)
                i = end
                continue
        i += 1
    ends = [m.start() for m in re.finditer("\n", text)]
    line = lambda place: bisect_right(ends, place) + 1
    return [(line(place), address) for place, address in sorted(found)], [line(place) for place in left_out]


class Anchors(HTMLParser):
    def __init__(self):
        super().__init__()
        self.found, self.left_out = [], []

    def handle_starttag(self, tag, attrs):
        address = tag in ("a", "area") and href(self.get_starttag_text()[len(tag) + 1:])
        if address:
            self.found.append((self.getpos()[0], address))

    def handle_comment(self, data):
        self.left_out += [line for line, words in enumerate(data.split("\n"), self.getpos()[0]) for _ in WEB.findall(words)]


def in_html(text):
    reader = Anchors()
    reader.feed(text)
    reader.close()
    return reader.found, reader.left_out


def plain(address):
    """One spelling for addresses that lead to the same place: a browser may write an address anew when it prints."""
    address = address.strip()
    if address[:7].lower() == "mailto:":
        return "mailto:" + unquote(address[7:])
    try:
        parts = urlsplit(address)
        host, port = parts.hostname or "", parts.port
    except ValueError:
        return address
    try:
        host = host.encode("idna").decode("ascii")
    except UnicodeError:
        pass
    port = "" if port in (None, {"http": 80, "https": 443}.get(parts.scheme)) else f":{port}"
    rest = unquote(parts.path) or "/"
    rest += "?" + unquote(parts.query) if parts.query else ""
    rest += "#" + unquote(parts.fragment) if parts.fragment else ""
    return f"{parts.scheme}://{host}{port}{rest}"


def in_pdf(path):
    """How often each web address is a link in the PDF, as poppler's pdfinfo lists them."""
    try:
        with open(path, "rb"):
            done = subprocess.run(["pdfinfo", "-url", path], capture_output=True, timeout=120)
    except FileNotFoundError as error:
        if error.filename == path:
            raise CannotCompare("there is no PDF of that name here") from None
        raise CannotCompare("pdfinfo is not installed; it comes with poppler (package poppler-utils)") from None
    except (OSError, subprocess.SubprocessError):
        raise CannotCompare("the PDF cannot be opened, or pdfinfo cannot run") from None
    lines = done.stdout.decode("utf-8", "replace").splitlines()
    errors = [l for l in done.stderr.decode("utf-8", "replace").splitlines() if l.strip() and not l.startswith("Syntax Warning")]
    if done.returncode or errors or not lines or lines[0].split()[:3] != ["Page", "Type", "URL"]:
        raise CannotCompare("pdfinfo cannot read the links of this PDF, or reports an error for it")
    rows = [line.split(None, 2) for line in lines[1:]]
    return Counter(plain(row[2]) for row in rows if len(row) == 3 and WEB.match(row[2]))


def compare(text_path, pdf_path):
    """(links of the text, addresses, missing, in fewer places, links not compared, lines of the web addresses left out);
    the two lists hold (address, lines, places in the PDF)."""
    try:
        with open(text_path, encoding="utf-8-sig") as f:
            text = f.read()
    except FileNotFoundError:
        raise CannotCompare("there is no text file of that name here") from None
    except OSError:
        raise CannotCompare("the text file cannot be opened") from None
    except UnicodeError:
        raise CannotCompare("the text is not written in UTF-8") from None
    links, left_out = in_html(text) if text_path.lower().endswith((".html", ".htm")) else in_markdown(text)
    web = [(line, address) for line, address in links if WEB.match(address)]
    lines, shown = {}, {}
    for line, address in web:
        lines.setdefault(plain(address), []).append(line)
        shown.setdefault(plain(address), address)
    pdf = in_pdf(pdf_path)
    missing = [(shown[a], where, 0) for a, where in lines.items() if not pdf[a]]
    fewer = [(shown[a], where, pdf[a]) for a, where in lines.items() if 0 < pdf[a] < len(where)]
    return len(web), len(lines), missing, fewer, len(links) - len(web), left_out


def report(text_path, pdf_path):
    links, addresses, missing, fewer, rest, left_out = compare(text_path, pdf_path)
    say = lambda where: ("line " if len(where) == 1 else "lines ") + ", ".join(map(str, where))
    few = sorted(set(left_out))
    print(f"The text has {links} web links to {addresses} addresses.")
    if missing:
        print(f"Missing in the PDF: {len(missing)}")
        for address, where, _ in missing:
            print(f"  {address}  ({say(where)})")
    if fewer:
        print(f"In fewer places than in the text: {len(fewer)}")
        for address, where, places in fewer:
            print(f"  {address}  ({len(where)} in the text, {places} in the PDF; {say(where)})")
    if not missing and not fewer:
        print("Nothing is missing in the PDF." if links else "So there is nothing to compare.")
    if rest:
        print(f"Not compared: {rest} links to files or to places in the text.")
    if left_out:
        more = f" and {len(few) - 12} more" if len(few) > 12 else ""
        print(f"Left out: {len(left_out)} web addresses in code, comments or settings of the text ({say(few[:12])}{more}).")
    return 1 if missing or fewer else 0


def main(argv):
    if len(argv) != 2 or argv[0] in ("-h", "--help"):
        print(__doc__.strip())
        return 0 if argv and argv[0] in ("-h", "--help") else 2
    try:
        return report(*argv)
    except CannotCompare as why:
        print(f"Not compared: {why}.", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
