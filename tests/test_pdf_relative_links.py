"""Purpose: pdf_relative_links.py reads PDF link targets through a strict validator and a second reader (poppler's pdfinfo)
and fails closed on local targets, file-opening actions and PDFs it cannot read fully; it rewrites file:// links in place,
and a link to a file below the PDF's folder still leads there. Synthetic PDFs only; writes only into temporary folders.
Needs poppler-utils."""
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock
from urllib.parse import quote, unquote_to_bytes

ROOT = Path(__file__).resolve().parent.parent
TOOL = Path(os.environ.get("PDF_LINKS_TEST_SOURCE", str(ROOT / "pdf_relative_links.py")))
spec = importlib.util.spec_from_file_location("pdf_links_under_test", TOOL)
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)


def link(uri_token, key=b"/URI"):
    return b"<< /Type /Annot /Subtype /Link /Rect [72 700 300 712] /Border [0 0 0] /A << /S /URI " + key + b" " + uri_token + b" >> >>"


def make_pdf(annots, extra=(), trailer_extra=b"", pad=0, catalogue_extra=b""):
    """A small valid one-page PDF carrying the given annotation dictionaries, then the extra objects, with a correct
    cross-reference table; pad adds spaces to the page content so the file can pass a size floor."""
    content = b"BT /F1 12 Tf 72 720 Td (Hello links) Tj ET" + b" " * pad
    objects = [b"<< /Type /Catalog /Pages 2 0 R" + catalogue_extra + b" >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>", None,
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>", b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream"]
    first = len(objects) + 1
    objects += list(annots) + list(extra)
    objects[2] = (b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R /Annots ["
                  + b" ".join(b"%d 0 R" % (first + i) for i in range(len(annots))) + b"] >>")
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for n, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % n + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for off in offsets:
        out += b"%010d 00000 n \n" % off
    out += b"trailer\n<< /Size %d /Root 1 0 R" % (len(objects) + 1) + trailer_extra + b" >>\nstartxref\n%d\n%%%%EOF\n" % xref
    return bytes(out)


def minimal_pdf(uris, uri_form="literal", pad=0):
    tokens = [(b"(" + u + b")") if uri_form == "literal" else (b"<" + u.hex().encode("ascii") + b">") for u in uris]
    return make_pdf([link(t) for t in tokens], pad=pad)


def broken_page(pdf):
    """The PDF with its page tree pointing at an object that does not exist: the validator accepts it (the cross-reference
    table still agrees with the objects), while poppler reports syntax errors on stderr and still exits 0."""
    assert pdf.count(b"/Kids [3 0 R]") == 1
    return pdf.replace(b"/Kids [3 0 R]", b"/Kids [9 0 R]")


def pdftotext(path):
    return subprocess.run(["pdftotext", "-layout", str(path), "-"], capture_output=True, check=True).stdout


def run_check(folder, *names, allow=()):
    options = [word for address in allow for word in ("--allow", address)]
    done = subprocess.run([sys.executable, "-B", str(TOOL), "check", *options, *names], cwd=folder, capture_output=True, text=True, timeout=60)
    return done.returncode, json.loads(done.stdout), done.stderr


class Folder(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)

    def write(self, name, data):
        path = self.dir / name
        path.write_bytes(data)
        return path

    def check_one(self, data):
        self.write("c.pdf", data)
        code, report, _ = run_check(self.dir, "c.pdf")
        return code, report["results"][0]


class Rewrite(Folder):
    def run_fix(self, uris, expected):
        src = self.write("in.pdf", minimal_pdf(uris))
        out, record = self.dir / "out.pdf", self.dir / "record.json"
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            tool.fix(src, out, record, expected)
        return src, out, json.loads(record.read_text(encoding="utf-8"))

    def target(self, out):
        data = out.read_bytes()
        start = data.index(b"/URI (", data.index(b"/S /URI")) + 6
        return data[start:data.index(b")", start)]

    def test_even_padding(self):
        uri = b"file:///var/home/someone/Desk/top/FORECASTS.md"
        self.assertEqual((len(uri) - len(b"FORECASTS.md")) % 2, 0)
        src, out, record = self.run_fix([uri], 1)
        data = out.read_bytes()
        self.assertEqual(len(data), len(src.read_bytes()))
        self.assertEqual(self.target(out), b"./" * ((len(uri) - 12) // 2) + b"FORECASTS.md")
        self.assertNotIn(b"someone", data)
        self.assertEqual(record["links_rewritten"], ["FORECASTS.md"])

    def test_odd_padding_without_a_fragment_adds_an_empty_one(self):
        uri = b"file:///var/home/someone/Desktop/RESULTS.json"
        self.assertEqual((len(uri) - len(b"RESULTS.json")) % 2, 1)
        src, out, _ = self.run_fix([uri], 1)
        self.assertTrue(self.target(out).endswith(b"/RESULTS.json#"))
        self.assertEqual(len(out.read_bytes()), len(src.read_bytes()))

    def test_query_and_fragment_are_kept(self):
        for uri, tail in ((b"file:///tmpxy/A.pdf#section", b"/A.pdf#section"), (b"file:///tmpxy/A.pdf#section:x", b"/A.pdf#section:x"),
                          (b"file:///tmpx/A.pdf?page=2", b"/A.pdf?page=2#"), (b"file://host/dir/A.pdf", b"/A.pdf")):
            with self.subTest(uri=uri):
                (self.dir / "out.pdf").unlink(missing_ok=True)
                (self.dir / "record.json").unlink(missing_ok=True)
                _, out, _ = self.run_fix([uri], 1)
                self.assertTrue(self.target(out).endswith(tail), self.target(out))

    def test_odd_padding_with_a_fragment_is_refused(self):
        src = self.write("in.pdf", minimal_pdf([b"file:///tmpx/A.pdf#section"]))
        with self.assertRaisesRegex(SystemExit, "existing fragment"):
            tool.fix(src, self.dir / "out.pdf", self.dir / "record.json", 1)
        self.assertFalse((self.dir / "out.pdf").exists())

    def test_text_and_validity_unchanged(self):
        src, out, _ = self.run_fix([b"file:///var/home/someone/x/FORECASTS.md", b"file:///var/home/someone/x/RESULTS.json"], 2)
        self.assertEqual(pdftotext(src), pdftotext(out))
        info = subprocess.run(["pdfinfo", str(out)], capture_output=True, text=True)
        self.assertEqual((info.returncode, info.stderr), (0, ""))

    def test_only_link_bytes_change(self):
        src, out, record = self.run_fix([b"file:///var/home/someone/x/FORECASTS.md"], 1)
        a, b = src.read_bytes(), out.read_bytes()
        diff = [i for i in range(len(a)) if a[i] != b[i]]
        (start, end), = record["byte_spans"]
        self.assertTrue(diff)
        self.assertTrue(all(start <= i < end for i in diff))

    def test_percent_encoding_is_kept(self):
        _, out, record = self.run_fix([b"file:///var/home/someone/My%20Docs/My%20File.md"], 1)
        self.assertIn(b"My%20File.md", out.read_bytes())
        self.assertEqual(record["links_rewritten"], ["My%20File.md"])

    def test_refusals(self):
        cases = [
            ("wrong count", "expected 2 local file links, found 1", minimal_pdf([b"file:///var/home/someone/x/FORECASTS.md"]), 2),
            ("hexadecimal string", "cannot be rewritten", minimal_pdf([b"file:///var/home/someone/x/FORECASTS.md"], uri_form="hex"), 1),
            ("escaped literal", "cannot be rewritten", make_pdf([link(b"(file:///tmp/\\101.md)")]), 1),
            ("escaped backslash", "cannot be rewritten", make_pdf([link(b"(file:///tmp/a\\\\(b\\\\).md)")]), 1),
            ("indirect string", "cannot be rewritten", make_pdf([link(b"7 0 R")], [b"(file:///tmp/A.md)"]), 1),
            ("unbalanced result", "unbalanced parentheses", make_pdf([link(b"(file:///tmpa/(b/c)d.md)")]), 1),
            ("host without a path", "no file name to keep", make_pdf([link(b"(file://server)")]), 1),
            ("file-opening action", "action that opens another file",
             make_pdf([link(b"(https://example.com/)"), b"<< /Type /Annot /Subtype /Link /Rect [72 600 300 612] /A << /S /Launch /F (x.pdf) >> >>"]), 0),
            ("unreadable structure", "cannot read",
             make_pdf([link(b"(file:///tmp/A.md)")], [b"<< /Type /ObjStm /N 0 /First 0 /Length 0 >>\nstream\n\nendstream"]), 1),
            ("document base", "document base", make_pdf([link(b"(file:///tmp/A.md)")], catalogue_extra=b" /URI << /Base (https://example.org/) >>"), 1),
            ("page poppler cannot read", "cannot read", broken_page(make_pdf([link(b"(file:///tmp/A.md)")])), 1),
        ]
        for name, message, data, count in cases:
            with self.subTest(case=name):
                src = self.write("in.pdf", data)
                with self.assertRaisesRegex(SystemExit, message):
                    tool.fix(src, self.dir / "out.pdf", self.dir / "record.json", count)
                self.assertFalse((self.dir / "out.pdf").exists())

    def refusal(self, data, count, allowed=frozenset()):
        src = self.write("in.pdf", data)
        with self.assertRaises(SystemExit) as caught:
            tool.fix(src, self.dir / "out.pdf", self.dir / "record.json", count, allowed)
        self.assertFalse((self.dir / "out.pdf").exists())
        return str(caught.exception)

    def test_a_local_link_that_is_no_plain_file_link_is_refused(self):
        """A copy that still held it would look repaired, and the message may show no folder and no name."""
        for token, kind in ((b"( file:///home/someone/client.md)", "file link"), (b"(file:///home/someone/client.md )", "file link"),
                            (b"(file:///home/someone/client.md\x01)", "file link"), (b"(file:///home/someone/\tclient.md)", "file link"),
                            (b"(fi\\tle:///home/someone/client.md)", "file link"), (b"(/home/someone)", "absolute path"),
                            (b"(C:%5CUsers%5Csomeone%5Cclient.docx)", "drive path"), (b"(..%252Fsomeone%252Fclient.md)", "path with .."),
                            (b"(vscode://file/home%252Fsomeone%252Fclient.md)", "home path"),
                            (b"(ms-word:ofe|u|C:%5CUsers%5Csomeone%5Cclient.docx)", "drive path"),
                            (b"(x-app://open/home/someone/)", "home path"), (b"(client://someone)", "link of another kind"),
                            (b"(file:///home/someone/\nclient.md)", "file link"), (b"(file:///home/someone/\x7fclient.md)", "file link"), (b"(file:///home/someone/\x00client.md)", "file link"),
                            (b"(client:\x01someone)", "link that cannot be read")):
            for count in (1, 2):
                with self.subTest(token=token, count=count):
                    said = self.refusal(make_pdf([link(b"(file:///home/someone/GOOD.md)"), link(token)]), count)
                    self.assertTrue(said.startswith(f"page 1, {kind}: this link cannot be rewritten: "), said)
                    self.assertEqual("--allow" in said, kind in tool.ALLOWABLE)
                    self.assertNotRegex(said, "someone|client|home/|Users")

    def test_a_refusal_says_where_the_link_stands(self):
        """Also when pdfinfo does not list the link."""
        action = b"<< /S /URI /URI (client://someone) >>"
        for place, data in (
                ("a bookmark", make_pdf([link(b"(#a)")], [b"<< /First 8 0 R >>", b"<< /Title (x) /A " + action + b" >>"], catalogue_extra=b" /Outlines 7 0 R")),
                ("outside the pages", make_pdf([link(b"(#a)")], catalogue_extra=b" /OpenAction " + action)),
                ("page 1", make_pdf([link(b"7 0 R")], [b"(client://someone)"]))):
            with self.subTest(place=place):
                self.assertTrue(self.refusal(data, 0).startswith(place + ", link of another kind: "))
                self.write("c.pdf", data)
                said = run_check(self.dir, "c.pdf")[2]
                self.assertTrue(said.startswith(f"c.pdf: {place}, link of another kind. "))
                self.assertEqual(("pdfinfo -url shows" in said, "grep -a /URI" in said), (place == "page 1", place != "page 1"))
        self.write("c.pdf", make_pdf([link(b"(client://someone)")], catalogue_extra=b" /OpenAction " + action))
        said = run_check(self.dir, "c.pdf")[2]
        self.assertEqual(("page 1, link" in said, "outside the pages, link" in said, "pdfinfo -url shows" in said, "grep -a /URI" in said), (True,) * 4)

    def test_pages_are_counted_through_the_page_tree(self):
        """Objects 3, 6 and 9 are pages; 4 is a branch with a way back up; 5 stands on two pages, 7 is a list of its own, and 8 and 10 lead to page 3."""
        ref = lambda *numbers: ("array", [("ref", (n, 0)) for n in numbers])
        objects = {(1, 0): [("Pages", ("ref", (2, 0)))], (2, 0): [("Kids", ref(3, 4, 9))], (3, 0): [("Annots", ref(5))], (4, 0): [("Kids", ref(6, 2))],
                   (5, 0): [("P", ("ref", (6, 0))), ("A", ("ref", (10, 0)))], (6, 0): [("Annots", ("ref", (7, 0)))], (8, 0): [("Dest", ref(9))], (9, 0): [("Annots", ref(11))], (10, 0): [("D", ref(9))], (11, 0): []}
        objects = {key: ("dict", pairs) for key, pairs in objects.items()} | {(7, 0): ref(5, 8)}
        self.assertEqual(tool.places_of_links(objects, ("dict", [("Root", ("ref", (1, 0)))])),
                         {(3, 0): "page 1", (5, 0): "page 1", (10, 0): "page 1", (6, 0): "page 2", (7, 0): "page 2", (8, 0): "page 2", (9, 0): "page 3", (11, 0): "page 3"})
        self.assertEqual(tool.places_of_links({}, ("dict", [])), {})

    def test_a_space_behind_a_link_to_a_file_that_exists_is_refused_too(self):
        """Otherwise the link would keep the space and lead nowhere, without a word."""
        self.write("A.md", b"x")
        self.assertIn("cannot be rewritten", self.refusal(minimal_pdf([b"file://" + os.fsencode(self.dir) + b"/A.md "]), 1))

    def test_a_link_to_a_folder_elsewhere_is_refused(self):
        """Its name would stay in the PDF and in the record, and it can be the name of a person."""
        (self.dir / "someone").mkdir()
        (self.dir / "paper").mkdir()
        src = self.dir / "paper/in.pdf"
        src.write_bytes(minimal_pdf([b"file://" + os.fsencode(self.dir) + b"/someone"]))
        with self.assertRaisesRegex(SystemExit, "^page 1, file link: the link leads to a folder outside") as caught:
            tool.fix(src, self.dir / "paper/out.pdf", self.dir / "paper/record.json", 1)
        self.assertNotIn("someone", str(caught.exception))
        self.assertEqual([p.name for p in (self.dir / "paper").iterdir()], ["in.pdf"])

    def test_a_named_link_stays_and_the_others_are_rewritten(self):
        data = minimal_pdf([b"file:///home/someone/A.md", b"zotero://select/items/1", b"../data/B.csv"])
        self.assertIn("path with ..", self.refusal(data, 1, {b"zotero://select/items/1"}))
        src = self.write("in.pdf", data)
        done = subprocess.run([sys.executable, "-B", str(TOOL), "fix", "--allow", "zotero://select/items/1", "--allow", "../data/B.csv", str(src),
                               str(self.dir / "out.pdf"), str(self.dir / "record.json"), "1"], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        for named in (b"(zotero://select/items/1)", b"(../data/B.csv)"):
            self.assertIn(named, (self.dir / "out.pdf").read_bytes())
        record = (self.dir / "record.json").read_text(encoding="utf-8")
        self.assertEqual((json.loads(record)["links_rewritten"], json.loads(record)["links_allowed"]), (["A.md"], 2))
        self.assertEqual(json.loads(done.stdout)["links_allowed"], 2)
        self.assertNotRegex(record + done.stdout + done.stderr, "zotero|data/B|someone")

    def test_refuses_to_overwrite(self):
        src = self.write("in.pdf", minimal_pdf([b"file:///var/home/someone/x/FORECASTS.md"]))
        out = self.write("out.pdf", b"existing")
        with self.assertRaisesRegex(SystemExit, "refusing to overwrite"):
            tool.fix(src, out, self.dir / "record.json", 1)
        self.assertEqual(out.read_bytes(), b"existing")


class Destination(Folder):
    """Links to files that exist: where they lead after fix."""

    def make(self, name):
        path = self.dir / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
        return path

    def uri(self, path, tail=b""):
        """The link as Chromium writes it: percent-encoded, with a backslash before each parenthesis."""
        return b"file://" + quote(str(path), safe="/()").encode("ascii").replace(b"(", b"\\(").replace(b")", b"\\)") + tail

    def fix(self, folder, uris, expected=None):
        (self.dir / folder).mkdir(exist_ok=True)
        src = self.write(folder + "/in.pdf", minimal_pdf(uris))
        out, record = src.with_name("out.pdf"), src.with_name("record.json")
        for old in (out, record):
            old.unlink(missing_ok=True)
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()) as self.said:
            tool.fix(src, out, record, len(uris) if expected is None else expected)
        self.assertEqual(run_check(src.parent, "out.pdf")[0], 0)
        return out, json.loads(record.read_text(encoding="utf-8"))["links_rewritten"]

    def assert_leads_to(self, out, files):
        values = [t["value"] for t in tool.analyse(out.read_bytes())["targets"]]
        self.assertEqual(len(values), len(files))
        for value, file in zip(values, files):
            reached = os.path.join(os.fsencode(out.parent), unquote_to_bytes(re.split(rb"[?#]", value)[0]))
            self.assertTrue(os.path.samefile(reached, file), value)

    def test_a_link_below_the_folder_keeps_its_path_from_there(self):
        files = [self.make(n) for n in ("my paper/NOTES.md", "my paper/data/table.csv", "my paper/ch1/index.md", "my paper/ch2/index.md",
                                        "my paper/ch2/my notes/a.md")]
        out, names = self.fix("my paper", [self.uri(f) for f in files])
        self.assertEqual(names, ["NOTES.md", "data/table.csv", "ch1/index.md", "ch2/index.md", "ch2/my%20notes/a.md"])
        self.assert_leads_to(out, files)
        self.assertNotIn(b"my%20paper", out.read_bytes())

    def test_a_link_to_a_folder_below_is_kept(self):
        folder = self.make("paper/docs/NOTES.md").parent
        out, names = self.fix("paper", [self.uri(folder, b"/")])
        self.assertEqual(names, ["docs/"])
        self.assert_leads_to(out, [folder])

    def test_another_spelling_of_the_folder_still_matches(self):
        file = self.make("paper/docs/NOTES.md")
        (self.dir / "other").symlink_to(self.dir / "paper", target_is_directory=True)
        uris = [self.uri(self.dir / "other/docs/NOTES.md"), self.uri(file)]
        out, names = self.fix("paper", uris)
        self.assertEqual(names, ["docs/NOTES.md"] * 2)
        self.assert_leads_to(out, [file, file])
        out, names = self.fix("other", uris)
        self.assertEqual(names, ["docs/NOTES.md"] * 2)

    def test_a_link_elsewhere_keeps_only_the_file_name(self):
        self.make("paper/docs/NOTES.md")
        _, names = self.fix("paper", [self.uri(self.dir / "elsewhere/docs/OTHER.md"), b"file:///no/such/folder/GONE.md"])
        self.assertEqual(names, ["OTHER.md", "GONE.md"])

    def test_a_link_to_another_computer_keeps_only_the_file_name(self):
        """Its path there can be the same as that of a file below the PDF's folder here."""
        file = self.make("paper/docs/NOTES.md")
        there = self.uri(file).replace(b"file://", b"file://Server7")
        for uri, kept in ((there, "NOTES.md"), (self.uri(file).replace(b"file://", b"file://LocalHost"), "docs/NOTES.md")):
            with self.subTest(uri=uri):
                out, names = self.fix("paper", [uri])
                self.assertEqual(names, [kept])
                self.assertNotIn(b"server7", out.read_bytes().lower())

    def test_one_path_on_two_computers_is_two_files(self):
        """Otherwise one link would be made of both, and the fix would seem to have worked."""
        for first, second in ((b"file://host1", b"file://host2"), (b"file://host1", b"file://")):
            with self.subTest(second=second), self.assertRaisesRegex(SystemExit, "^page 1, file link: .*two different files"):
                self.fix("paper", [first + b"/share/index.md", second + b"/share/index.md"])
        self.assertEqual(self.fix("paper", [b"file://host1/share/index.md", b"file://HOST1/share/index.md"])[1], ["index.md"] * 2)

    def test_links_that_led_elsewhere_are_named(self):
        """A link that may now lead nowhere must not pass without a word."""
        self.make("paper/docs/NOTES.md")
        self.make("paper/A.md")
        uris = [self.uri(self.dir / "paper/docs/NOTES.md"), self.uri(self.dir / "paper/A.md"), self.uri(self.dir / "else/B.md"),
                self.uri(self.dir / "else/B.md", b"?p=2"), b"file://host1/paper/C%20d.md"]
        out, _names = self.fix("paper", uris)
        said = self.said
        record = json.loads(out.with_name("record.json").read_text(encoding="utf-8"))
        self.assertEqual(record["links_that_led_elsewhere"], ["B.md", "B.md", "C%20d.md"])
        self.assertEqual(said.getvalue().count("\n"), 1)
        self.assertTrue(said.getvalue().endswith("beside the PDF: 'B.md', 'C%20d.md'\n"), said.getvalue())
        self.assertNotIn("else", said.getvalue().replace("elsewhere", ""))
        out, _names = self.fix("paper", uris[:2])
        self.assertEqual(self.said.getvalue(), "")
        self.assertEqual(json.loads(out.with_name("record.json").read_text(encoding="utf-8"))["links_that_led_elsewhere"], [])

    def test_a_link_that_leaves_the_folder_with_dots_shows_no_folder_outside(self):
        file, base = self.make("paper/docs/N.md"), self.uri(self.dir / "paper")
        out, names = self.fix("paper", [base + b"/../../someone/client/plan.md", base + b"/%2e%2e/client/list.md", base + b"/docs/../docs/N.md"])
        self.assertEqual(names, ["plan.md", "list.md", "docs/N.md"])
        self.assertNotIn(b"client", out.read_bytes())

    def test_a_link_that_ends_in_a_folder_is_refused(self):
        """Otherwise the new link would lead to the PDF's own folder or the one above it."""
        for uri in (b"file://host1/share/..", b"file://host1/share/.", b"file://host1/share/%2e%2E", b"file:///else/docs/..",
                    b"file:///else/docs/%2E", self.uri(self.dir / "paper", b"/docs/..")):
            with self.subTest(uri=uri), self.assertRaisesRegex(SystemExit, "ends in a folder"):
                self.fix("paper", [uri])
        self.assertEqual(self.fix("paper", [b"file://host1/share/..a.md", b"file:///else/a.."])[1], ["..a.md", "a.."])

    def test_a_name_without_an_ending_that_is_no_file_here_is_refused(self):
        """It could be the name of a folder, and so of a person: nobody can look on another computer."""
        for uri in (b"file://host1/home/someone", b"file:///gone/someone", b"file:///gone/.someone", b"file://host1/share/some%20one?x=1"):
            with self.subTest(uri=uri), self.assertRaisesRegex(SystemExit, "^page 1, file link: .*no ending such as .md") as caught:
                self.fix("paper", [uri])
            self.assertNotIn("one", str(caught.exception).replace("no ending", ""))
            self.assertEqual([p.name for p in (self.dir / "paper").iterdir()], ["in.pdf"])
        self.assertEqual(self.fix("paper", [self.uri(self.make("else/LICENSE"))])[1], ["LICENSE"])

    def test_a_link_with_an_encoded_slash_is_refused(self):
        """Otherwise the folders between encoded slashes would stay in the PDF, and the check would pass."""
        for uri in (b"file:///home%2Fsomeone%2FNOTES.md", b"file://host1/home%2fsomeone%2fNOTES.md", b"file:///%2F%2Fsomeone%2FNOTES.md",
                    self.uri(self.dir / "paper", b"/docs%2Fsomeone/NOTES.md"), b"file:///home%255Csomeone%255CNOTES.md",
                    b"file:///home%5Csomeone%5CNOTES.md", b"file:///home%25252Fsomeone%25252FNOTES.md", b"file:///a%" + b"25" * 12 + b"2Fsomeone"):
            with self.subTest(uri=uri):
                with self.assertRaisesRegex(SystemExit, "^page 1, (file link|link that cannot be read): .*encoded slash") as caught:
                    self.fix("paper", [uri])
                self.assertNotIn("someone", str(caught.exception))
                self.assertFalse((self.dir / "paper/out.pdf").exists())

    def test_a_pdf_in_the_top_folder(self):
        self.assertEqual(tool.below(b"/docs/N.md", "/"), b"docs/N.md")

    def test_two_files_that_would_share_one_link_are_refused(self):
        self.make("paper/index.md")
        for first, second in (("ch1/index.md", "ch2/index.md"), ("paper/index.md", "ch1/index.md")):
            with self.subTest(first=first, second=second):
                with self.assertRaisesRegex(SystemExit, "^page 1, file link: .*two .*files"):
                    self.fix("paper", [self.uri(self.dir / first), self.uri(self.dir / second)])
                self.assertEqual(sorted(p.name for p in (self.dir / "paper").iterdir()), ["in.pdf", "index.md"])
        _, names = self.fix("paper", [self.uri(self.dir / "ch1/index.md"), self.uri(self.dir / "ch1/index.md", b"?page=2")])
        self.assertEqual(names, ["index.md"] * 2)

    def test_a_name_written_in_two_ways_is_one_name(self):
        for one, other in ((b"Report\\(1\\).pdf", b"Report%281%29.pdf"), ("Å.md".encode(), b"%C3%85.md")):
            with self.subTest(one=one):
                with self.assertRaisesRegex(SystemExit, "two different files"):
                    self.fix("paper", [b"file:///ch1/" + one, b"file:///ch2/" + other])
                self.assertEqual(len(self.fix("paper", [b"file:///ch1/" + one, b"file:///ch1/" + other])[1]), 2)

    def test_escaped_parentheses_in_a_file_name(self):
        files = [self.make("paper/Report (final).pdf"), self.make("paper/NOTES.md"), self.make("paper/old :)/a.md")]
        uris = [self.uri(f) for f in files]
        self.assertIn(b"Report%20\\(final\\).pdf", uris[0])
        out, names = self.fix("paper", uris)
        self.assertEqual(names, ["Report%20(final).pdf", "NOTES.md", "old%20%3A)/a.md"])
        self.assertIn(b"/Report%20\\(final\\).pdf", out.read_bytes())
        self.assert_leads_to(out, files)

    def test_escaped_parentheses_in_a_folder_above(self):
        file = self.make("paper (1)/docs/NOTES.md")
        out, names = self.fix("paper (1)", [self.uri(file)])
        self.assertEqual(names, ["docs/NOTES.md"])
        self.assert_leads_to(out, [file])

    def test_each_refusal_of_a_link_says_where_it_is_and_shows_nothing_of_it(self):
        odd = b"file:///home/someone/xy/client.md#part2"
        cases = [(link(b"(" + (odd if (len(odd) - len(b"client.md#part2")) % 2 else odd.replace(b"xy", b"x")) + b")"), "file link: .*existing fragment"),
                 (link(b"(file:///home/someone/(b/c)client.md)"), "file link: .*unbalanced"),
                 (link(b"(file:///home/someone/client/)"), "file link: .*ends in a folder"),
                 (link(b"(file:///home/someone/~client.md)"), "file link: the new link would still fail .*begins with ~"),
                 (link(b"(file:///home/someone/client%E2%80%8B.md)"), "file link: the new link would still fail .*cannot be read"),
                 (link(b"(file:///home/someone/client.html?file=/srv/someone/b.pdf)"), "file link: the new link would still fail .*behind the"),
                 (link(b"<" + b"file:///home/someone/client.md".hex().encode("ascii") + b">"), "file link: .*cannot be rewritten"),
                 (link(b"(C:\\\\Users\\\\someone\\\\client.md)"), "drive path: .*cannot be rewritten"),
                 (link(b"(/home/someone/client.md?x=/home/someone)"), "absolute path: .*cannot be rewritten")]
        for annot, message in cases:
            with self.subTest(annot=annot):
                src = self.write("in.pdf", make_pdf([link(b"(file:///home/someone/GOOD.md)"), annot]))
                with self.assertRaisesRegex(SystemExit, "^page 1, " + message) as caught:
                    tool.fix(src, self.dir / "out.pdf", self.dir / "record.json", 2)
                self.assertNotRegex(str(caught.exception), "someone|client")
                self.assertFalse((self.dir / "out.pdf").exists())

    def test_a_record_that_cannot_be_written_leaves_no_pdf(self):
        src = self.write("in.pdf", minimal_pdf([b"file:///home/someone/A.md"]))
        out = self.dir / "out.pdf"
        for record in (self.dir / "missing" / "record.json", out, self.dir / "x" / ".." / "out.pdf"):
            with self.subTest(record=record):
                with self.assertRaisesRegex(SystemExit, "record needs"):
                    tool.fix(src, out, record, 1)
                self.assertFalse(out.exists())
        with redirect_stdout(io.StringIO()):
            self.assertEqual(tool.fix(src, out, self.dir / "record.json", 1), 0)


class Check(Folder):
    def test_local_targets_fail_in_every_spelling(self):
        cases = [link(b"(file:///var/home/someone/x/FORECASTS.md)"), link(b"(/home/someone/notes.md)"), link(b"(notes/../home/someone/x.md)"),
                 link(b"<" + b"file:///tmp/x.md".hex().encode() + b">"), link(b"(FILE:///tmp/A.pdf)"), link(b"(C:\\\\Users\\\\someone\\\\A.pdf)"),
                 link(b"(D:/data/A.pdf)"), link(b"(\\\\\\\\server\\\\share\\\\A.pdf)"), link(b"(file:///home/someone/A(1).md)"),
                 link(b"(\\146ile:///tmp/A.md)"), link(b"(fi\\\nle:///tmp/A.md)"), link(b"(file:///tmp/A.md)", key=b"/U#52I"),
                 link(b"%a comment\n(file:///tmp/A.md)")]
        for annot in cases:
            with self.subTest(annot=annot):
                code, result = self.check_one(make_pdf([annot]))
                self.assertEqual((code, result["status"], result["local_targets"]), (1, "fail", 1))

    def test_indirect_and_base_targets_are_followed(self):
        code, result = self.check_one(make_pdf([link(b"7 0 R")], [b"(file:///tmp/A.md)"]))
        self.assertEqual((code, result["status"], result["local_targets"]), (1, "fail", 1))
        code, result = self.check_one(make_pdf([link(b"(A.md)")], catalogue_extra=b" /URI << /Base (file:///tmp/) >>"))
        self.assertEqual((code, result["status"], result["local_targets"], result["local_kinds"]), (1, "fail", 2, ["file link"]))
        action_dictionary = b"<< /Type /Annot /Subtype /Link /A << /S /URI /URI << /Base (file:///tmp/) >> >> >>"
        code, result = self.check_one(make_pdf([action_dictionary]))
        self.assertEqual((code, result["status"], result["unsupported"]), (1, "incomplete", ["a /URI value that is not a string"]))

    def test_relative_targets_follow_the_document_base(self):
        web = b" /URI << /Base (https://example.org/) >>"
        for uri, base, expected in ((b"/report.pdf", web, (0, "pass", 0)), (b"docs/home/manual.pdf", web, (0, "pass", 0)),
                                    (b"../../home/someone/x.md", web, (0, "pass", 0)), (b"search.html?next=/home/page", b"", (1, "fail", 1)), (b"search.html?next=home/page", b"", (1, "fail", 1)), (b"search.html?next=home", b"", (0, "pass", 0)),
                                    (b"search.html?next=/home/page", web, (0, "pass", 0)),
                                    (b"docs/home/manual.pdf", b"", (0, "pass", 0)), (b"~/notes.md", b"", (1, "fail", 1)),
                                    (b"../../home/someone/x.md", b"", (1, "fail", 1)), (b"../Users/someone/x.md", b"", (1, "fail", 1)),
                                    (b"/report.pdf", b"", (1, "fail", 1))):
            with self.subTest(uri=uri, base=base):
                code, result = self.check_one(make_pdf([link(b"(" + uri + b")")], catalogue_extra=base))
                self.assertEqual((code, result["status"], result["local_targets"]), expected)

    def test_each_local_kind_is_named(self):
        for uri, kind in ((b"file:///tmp/A.md", "file link"), (b"/home/someone/A.md", "absolute path"), (b"~/A.md", "home path"),
                          (b"../A.md", "path with .."), (b"x-app:A.md", "link of another kind"), (b"x-app:a/../A.md", "link of another kind"), (b"sftp://files.example.org/A.md", "link of another kind"), (b"C:\\\\Users\\\\A.md", "drive path"),
                          (b"\\\\\\\\server\\\\share\\\\A.md", "UNC path")):
            with self.subTest(uri=uri):
                code, result = self.check_one(make_pdf([link(b"(" + uri + b")")]))
                self.assertEqual((code, result["status"], result["local_kinds"]), (1, "fail", [kind]))

    def test_a_relative_link_with_two_dots_fails_in_every_spelling(self):
        for uri, expected in ((b".././home/someone/a.pdf", (1, "fail", 1)), (b"..//home/someone/a.pdf", (1, "fail", 1)),
                              (b"..\\\\home\\\\someone\\\\a.pdf", (1, "fail", 1)), (b"./../docs/a.pdf", (1, "fail", 1)), (b"%2e%2E/a.pdf", (1, "fail", 1)),
                              (b"docs%2F..%2F..%2Fa.pdf", (1, "fail", 1)), (b"..", (1, "fail", 1)), (b"docs/./home/manual.pdf", (0, "pass", 0)),
                              (b"docs/a..b/..c.pdf", (0, "pass", 0)), (b"a.pdf?up=a..b#..", (1, "fail", 1)), (b"a.pdf?up=a..b#1..2", (0, "pass", 0))):
            with self.subTest(uri=uri):
                code, result = self.check_one(make_pdf([link(b"(" + uri + b")")]))
                self.assertEqual((code, result["status"], result["local_targets"]), expected)

    def test_a_document_base_decides_relative_targets(self):
        for base, expected in ((b"ftp://example.org/docs/", (0, "pass", 0)), (b"file:///tmp/", (1, "fail", 2)),
                               (b"https://example.org/", (0, "pass", 0))):
            with self.subTest(base=base):
                code, result = self.check_one(make_pdf([link(b"(A.pdf)")], catalogue_extra=b" /URI << /Base (" + base + b") >>"))
                self.assertEqual((code, result["status"], result["local_targets"]), expected)

    def test_signed_stream_lengths(self):
        text = b"BT (signed) Tj ET"
        for length, expected in ((b"+%d" % len(text), (0, "pass", [])), (b"-1", (1, "incomplete", ["a stream length that is not a direct integer"]))):
            with self.subTest(length=length):
                stream = b"<< /Length " + length + b" >>\nstream\n" + text + b"\nendstream"
                code, result = self.check_one(make_pdf([link(b"(https://example.org/)")], [stream]))
                self.assertEqual((code, result["status"], result["unsupported"]), expected)

    def test_an_empty_target_is_read_and_malformed_reader_output_is_not(self):
        code, result = self.check_one(make_pdf([link(b"()")]))
        self.assertEqual((code, result["status"], result["uri_targets"]), (0, "pass", 1))
        for stdout in (b"Page  Type          URL\ngarbage\n", b"Page  Type          URL\n   x  Annotation    https://example.org/\n", b"nonsense\n",
                       b"Page  Type          URL\n   1  Annotation\n", b"Page  Type          URL\n   1  Bogus         https://example.org/\n"):
            with self.subTest(stdout=stdout):
                fake = subprocess.CompletedProcess(["pdfinfo"], 0, stdout=stdout, stderr=b"")
                with mock.patch.object(tool.subprocess, "run", return_value=fake):
                    self.assertIsNone(tool.second_reader(minimal_pdf([b"https://example.org/"])))
        for stdout, urls in ((b"Page  Type          URL\n   1  Annotation    \n", [b""]),
                             (b"Page  Type          URL\n   1  Widget        https://example.org/\n", [b"https://example.org/"])):
            with self.subTest(stdout=stdout):
                fake = subprocess.CompletedProcess(["pdfinfo"], 0, stdout=stdout, stderr=b"")
                with mock.patch.object(tool.subprocess, "run", return_value=fake):
                    self.assertEqual(tool.second_reader(minimal_pdf([b"https://example.org/"])), [(1, url) for url in urls])

    def test_cross_reference_subsections_may_not_overlap(self):
        good = make_pdf([link(b"(https://example.org/)")])
        start, end = good.index(b"xref\n") + 5, good.index(b"trailer\n")
        lines = good[start:end].split(b"\n")
        size, entries = int(lines[0].split()[1]), lines[1:int(lines[0].split()[1]) + 1]
        tables = {"split": (b"0 1\n" + entries[0] + b"\n1 %d\n" % (size - 1) + b"\n".join(entries[1:]) + b"\n", (0, "pass", [])),
                  "repeated in-use entry": (b"0 1\n" + entries[0] + b"\n1 1\n0000000000 00000 n \n1 %d\n" % (size - 1) + b"\n".join(entries[1:]) + b"\n",
                                            (1, "incomplete", ["a cross-reference table that disagrees with the objects"])),
                  "in-use then free": (b"0 %d\n" % size + b"\n".join(entries) + b"\n1 1\n0000000000 65535 f \n",
                                       (1, "incomplete", ["a cross-reference table that disagrees with the objects"]))}
        for name, (table, expected) in tables.items():
            with self.subTest(case=name):
                code, result = self.check_one(good[:start] + table + good[end:])
                self.assertEqual((code, result["status"], result["unsupported"]), expected)

    def test_the_end_marker_must_be_the_last_line(self):
        good = make_pdf([link(b"(https://example.org/)")])
        self.assertTrue(good.endswith(b"\n%%EOF\n"))
        code, result = self.check_one(good[:-6] + b"% extra text %%EOF\n")
        self.assertEqual((code, result["status"], result["unsupported"]), (1, "incomplete", ["no end-of-file marker"]))
        code, result = self.check_one(good + b"\r\n")
        self.assertEqual((code, result["status"]), (0, "pass"))

    def test_stream_data_is_skipped_by_its_length(self):
        hidden = b"endstream\n9 0 obj << /S /URI /URI (https://example.org/) >> endobj"
        decoy = b"<< /Length %d >>\nstream\n" % len(hidden) + hidden + b"\nendstream"
        code, result = self.check_one(make_pdf([link(b"(file:///tmp/A.pdf)")], [decoy]))
        self.assertEqual((code, result["status"], result["local_targets"]), (1, "fail", 1))
        text = b"BT (endstream) Tj ET"
        ordinary = b"<< /Length %d >>\nstream\n" % len(text) + text + b"\nendstream"
        code, result = self.check_one(make_pdf([link(b"(https://example.org/)")], [ordinary]))
        self.assertEqual((code, result["status"]), (0, "pass"))

    def test_indirect_action_and_type_names_are_resolved(self):
        for action in (b"Launch", b"GoToR", b"SubmitForm"):
            with self.subTest(action=action):
                annot = b"<< /Type /Annot /Subtype /Link /Rect [72 600 300 612] /A << /S 8 0 R /F (notes.pdf) /D [0 /Fit] >> >>"
                code, result = self.check_one(make_pdf([link(b"(https://example.org/)"), annot], [b"/" + action]))
                self.assertEqual((code, result["status"], result["file_opening_actions"]), (1, "fail", [action.decode()]))
        stream = b"<< /Type 7 0 R /N 0 /First 0 /Length 0 >>\nstream\n\nendstream"
        code, result = self.check_one(make_pdf([link(b"(https://example.org/)")], [b"/ObjStm", stream]))
        self.assertEqual((code, result["status"], result["unsupported"]), (1, "incomplete", ["an object or cross-reference stream"]))
        annot = b"<< /Type /Annot /Subtype /Link /A << /S 99 0 R /F (notes.pdf) >> >>"
        code, result = self.check_one(make_pdf([annot]))
        self.assertEqual((code, result["status"], result["unsupported"]),
                         (1, "incomplete", ["an action or type given by a missing or unreadable object"]))

    def test_malformed_files_are_incomplete_without_a_traceback(self):
        good = make_pdf([link(b"(https://example.org/)")])
        xref = good.index(b"xref\n")
        first_entry = good.index(b" 00000 n", xref) - 10
        cases = {
            "empty file": (b"", "not a PDF"),
            "object without endobj": (b"%PDF-1.4\n1 0 obj\n<< /Type /Catalog >>\n%%EOF\n", "an object without endobj"),
            "number too long": (b"%PDF-1.4\n" + b"9" * 5000 + b" 0 obj\n<< >>\nendobj\n%%EOF\n", "a number too long"),
            "empty /URI dictionary": (make_pdf([link(b"<< >>")]), "a /URI value that is not a string"),
            "/URI dictionary without /Base": (make_pdf([link(b"<< /Wrong (file:///tmp/A.pdf) >>")]), "a /URI value that is not a string"),
            "no end marker": (good[:good.rindex(b"%%EOF")], "no end-of-file marker"),
            "no cross-reference table": (good[:xref] + b"%%EOF\n", "no classic cross-reference table"),
            "a moved object": (good[:first_entry] + b"%010d" % (int(good[first_entry:first_entry + 10]) + 1) + good[first_entry + 10:],
                               "a cross-reference table that disagrees with the objects"),
            "a second revision": (good + b"1 0 obj\n<< /Type /Catalog /Pages 2 0 R >>\nendobj\nxref\n1 1\n0000000000 00000 n \n"
                                  b"trailer\n<< /Size 9 /Root 1 0 R >>\nstartxref\n0\n%%EOF\n", "an object defined more than once"),
            "a stream of the wrong length": (good.replace(b"<< /Length 42 >>", b"<< /Length 41 >>"), "a stream whose length does not match"),
            "an indirect stream length": (good.replace(b"<< /Length 42 >>", b"<< /Length 4 0 R >>"), "a stream length that is not a direct integer"),
        }
        self.assertIn(b"<< /Length 42 >>", good)
        for name, (data, reason) in cases.items():
            with self.subTest(case=name):
                self.write("c.pdf", data)
                code, report, stderr = run_check(self.dir, "c.pdf")
                result = report["results"][0]
                self.assertEqual((code, result["status"], result["unsupported"], stderr), (1, "incomplete", [reason], ""))

    def test_the_second_reader_is_required_and_compared(self):
        self.write("c.pdf", minimal_pdf([b"https://example.org/"]))
        done = subprocess.run([sys.executable, "-B", str(TOOL), "check", "c.pdf"], cwd=self.dir, capture_output=True, text=True,
                              timeout=60, env={"PATH": str(self.dir)})
        result = json.loads(done.stdout)["results"][0]
        self.assertEqual((done.returncode, result["status"], result["unsupported"]),
                         (1, "incomplete", ["the independent link reader (pdfinfo, from poppler) could not run"]))
        with mock.patch.object(tool, "second_reader", return_value=[(1, b"file:///tmp/A.pdf")]):
            found = tool.analyse(minimal_pdf([b"https://example.org/"]))
        self.assertEqual(found["unsupported"], {"the two link readers disagree"})

    def test_poppler_errors_make_the_check_incomplete(self):
        broken = broken_page(minimal_pdf([b"https://example.org/"]))
        self.write("broken.pdf", broken)
        poppler = subprocess.run(["pdfinfo", "-url", str(self.dir / "broken.pdf")], capture_output=True, text=True, timeout=60)
        self.assertEqual(poppler.returncode, 0)
        self.assertIn("Syntax Error", poppler.stderr)
        code, result = self.check_one(broken)
        self.assertEqual((code, result["status"], result["unsupported"]),
                         (1, "incomplete", ["the independent link reader reported an error"]))
        code, result = self.check_one(minimal_pdf([b"https://example.org/"]))
        self.assertEqual((code, result["status"]), (0, "pass"))

    def test_any_reader_diagnostic_fails_closed(self):
        table = b"Page  Type          URL\n   1  Annotation    https://example.org/\n"
        for stderr, expected in ((b"", set()), (b"\n", set()),
                                 (b"Syntax Warning: an unusual but readable object\n", {"the independent link reader reported an error"}),
                                 (b"Syntax Error: Invalid XRef entry 9\n", {"the independent link reader reported an error"})):
            with self.subTest(stderr=stderr):
                fake = subprocess.CompletedProcess(["pdfinfo"], 0, stdout=table, stderr=stderr)
                with mock.patch.object(tool.subprocess, "run", return_value=fake):
                    found = tool.analyse(minimal_pdf([b"https://example.org/"]))
                self.assertEqual(found["unsupported"], expected)

    def test_vocabulary_is_printed_and_closed(self):
        done = subprocess.run([sys.executable, "-B", str(TOOL), "vocabulary"], capture_output=True, text=True, timeout=60)
        self.assertEqual(json.loads(done.stdout), {k: list(v) for k, v in tool.VOCABULARY.items()})
        with self.assertRaises(ValueError):
            tool.Unreadable("/synthetic-private/home/id")

    def test_unexpected_errors_print_only_their_class(self):
        src = self.write("in.pdf", minimal_pdf([b"file:///var/home/someone/x/FORECASTS.md"]))
        done = subprocess.run([sys.executable, "-B", str(TOOL), "fix", str(src), str(self.dir / "missing" / "out.pdf"),
                               str(self.dir / "record.json"), "1"], capture_output=True, text=True, timeout=60)
        self.assertEqual((done.returncode, done.stderr.strip()), (2, "pdf_relative_links.py: unexpected error (FileNotFoundError)"))

    def test_a_target_is_read_as_a_browser_reads_it(self):
        """Spaces and control characters around an address, and tabs and line breaks in it, do not count for a browser."""
        for uri, kind in ((b" file:///home/someone/A.md", "file link"), (b"file:///home/someone/A.md ", "file link"),
                          (b"\\t\\001 FILE:///tmp/A.md", "file link"), (b"fi\\tle:///tmp/A.md", "file link"), (b" /home/someone/A.md", "absolute path"),
                          (b"\\037~/A.md", "home path"), (b" C:/Users/someone/A.md", "drive path"),
                          (b" vscode://file/home/someone/A.md", "home path"), (b" vscode://file/srv/A.md", "link of another kind"), (b"\\177/tmp/A.md", "absolute path"),
                          (b"\\376\\377\\000/\\000t\\000m\\000p\\000/\\000A", "absolute path"), (b"\\t./A.md", "link that cannot be read")):
            with self.subTest(uri=uri):
                found = tool.analyse(make_pdf([link(b"(" + uri + b")")]))
                self.assertEqual((found["local"], found["unsupported"]), ([kind], set()))
        for uri in (b" https://example.org/home/someone/A.md ", b"\\thttps://example.org/A.md\\n", b" mailto:a@example.org\\n"):
            with self.subTest(uri=uri):
                found = tool.analyse(make_pdf([link(b"(" + uri + b")")]))
                self.assertEqual((found["local"], found["unsupported"]), ([], set()))
        for uri in (b" ./A.md", b"A.md ", b" ", b"%20A.md", b"A.md%20"):    # a relative link stands without them
            with self.subTest(uri=uri):
                self.assertEqual(tool.local_kind(uri), "link of another kind")
        code, result = self.check_one(make_pdf([link(b"(A.md)")], catalogue_extra=b" /URI << /Base ( file:///tmp/) >>"))
        self.assertEqual((code, result["status"], result["local_targets"]), (1, "fail", 2))

    def test_the_kinds_of_link_that_pass(self):
        uris = [b"https://example.org/home/someone/A.md", b"https://example.org/?file=/home/someone/A.md", b"HTTP://example.org/Users/someone#/home/someone",
                b"mailto:someone@example.org,b@example.org?subject=/home/someone", b"tel:+36 1 234 5678;isub=/1", b"DOI:10.1000/home/~a#/b",
                b"urn:oasis:names:tc:file:schema", b"ftp://archive.example.org:2121/home/someone/A.md", b"https://xn--bcher-kva.example./x y", b"https://xn--e1afmkfd.xn--p1ai/", b"https://e164.arpa", b"https://a_b.example.org",
                b"swh:1:cnt:" + b"94a9" * 10 + b";path=/src/main.c", b"", b"#part", b"#sec:one", b"#fn:1", b"A.md", b"docs/A%20b.md#part", b"./docs//A.md?x=b.md&y=[1]",
                b"100%25.md", b"A.md?at=10:30", b"A.md#part_b:1", b"docs/", b"home/A.md", b"docs/Users/A.md", b"home", b"home/", b"docs/old (1)/A!.md", "\u0939\u093f/\u0915\u0940/A.md".encode(), b"docs/Table A: all.md", b"docs/A ~ B.md", b"docs/smart-home/x/A.md", b"docs/my home/x/A.md", b"A.md?p=..x", b"docs/10:y.md", "\u00c1rv\u00edz/\u0442\u0435\u043a\u0441\u0442.pdf#\u00e9".encode(), b"%C3%81rv%C3%ADz%20%E2%80%93%20A.pdf",
                b"docs/home/manual.pdf", b"./old%20%3A)/a.md", b"a~x/b~"]
        for uri in uris:
            with self.subTest(uri=uri):
                self.assertIsNone(tool.local_kind(uri))
        self.write("ok.pdf", minimal_pdf(uris, uri_form="hex"))
        code, report, said = run_check(self.dir, "ok.pdf")
        self.assertEqual((code, report["status"], report["results"][0]["uri_targets"], report["results"][0]["local_targets"], said), (0, "pass", len(uris), 0, ""))

    def test_every_other_kind_fails_until_it_is_named(self):
        """Whatever the kind is called and whatever it carries: x-new-app does not exist."""
        uris = ["zotero://select/library/items/ABCD1234", "x-new-app:", "../shared/A.md", "http://localhost:8000/docs", "sftp://me@example.org/A.md", "data:,x"]
        self.write("c.pdf", minimal_pdf([u.encode() for u in uris] + [b"https://example.org/"]))
        for allow, left in (((), 6), (uris[:1], 5), (uris[1:], 1), (uris, 0), (["zotero://select", "zotero:"], 6)):
            with self.subTest(allow=allow):
                code, report, said = run_check(self.dir, "c.pdf", allow=allow)
                result = report["results"][0]
                self.assertEqual((code, result["local_targets"], result.get("links_allowed")), (1 if left else 0, left, 6 - left if allow else None))
                self.assertEqual(result["local_kinds"], sorted({tool.local_kind(u.encode()) for u in uris if u not in allow}))
                self.assertEqual((result["unsupported"], "(--allow)" in said, said.count("\n")), ([], left > 0, int(left > 0)))
                self.assertNotIn("zotero", json.dumps(report) + said)

    def test_no_place_on_a_disk_passes_or_can_be_allowed(self):
        """Each place, in each disguise: what cannot be seen is taken out before --allow is looked at."""
        places = {"file:///srv/A.md": "file link", "file:/srv/A.md": "file link", "C:/work/A.md": "drive path", "C:work": "drive path", "c|/work": "drive path", "c|work": "drive path",
                  "\\\\server\\share": "UNC path", "//server/share": "absolute path", "/srv/someone/A.md": "absolute path", "\\srv\\A.md": "absolute path",
                  "~/A.md": "home path", "~someone:x/A.md": "home path", "../home/someone/A.md": "home path", "x/../../Users/someone": "home path",
                  "x-app://open/Home/someone/A.md": "home path", "x-app:///users/someone/": "home path", "x-app://open?u=file:/srv/A.md": "file link",
                  "x-app://open?p=D:\\A.md": "drive path", "A.md?p=/home/someone/A.md": "home path", "A.md#x=~/A.md": "home path",
                  "x-app://open/home/someone": "home path", "x-app:Users/someone": "home path", "x-app://open?p=home/someone": "home path", "x-app://open?p=~someone": "home path", "x-app://open?p=~": "home path",
                  "../../root/A.md": "home path", "../Documents and Settings/someone": "home path", "x-app://open?p=C:A.md": "drive path", "x-app://open?u=file:A.md": "file link",
                  "x-app:/srv/A.md": "absolute path", "http://nas.local/home/someone": "home path", "A.md?p=C:A.md": "drive path", "~1": "home path", "sftp://example.org/home/someone": "home path", "x-app://open/home//someone": "home path",
                  "x-app://open/Documents+and+Settings/someone": "home path", "x-app:x-app:/srv/A.md": "absolute path", "x-app:\\srv\\A.md": "absolute path", "x-app:a/bc:https://example.org/home/someone": "home path"}
        unseen = [chr(n) for n in (*range(0x21), 0x7F, 0x80, 0x85, 0xA0, 0xAD, 0x34F, 0x1160, 0x200B, 0x200E, 0x2003, 0x2028, 0x202E, 0x2800, 0x3000, 0x3164, 0xFE0F, 0xFEFF, 0xFFFD, 0xE0041)]
        def escaped(text, rounds):
            for _ in range(rounds):
                text = "".join(f"%{b:02X}" for b in text.encode()) if "%" not in text else text.replace("%", "%25")
            return text
        wide = str.maketrans({chr(n): chr(n + 0xFEE0) for n in range(0x21, 0x7F)})
        disguises = [lambda p: p, str.upper, lambda p: p.translate(wide), lambda p: p.replace("/", "\uff0f"), lambda p: p.replace("..", "\u2025"),
                     lambda p: p.encode("utf-16").decode("latin-1"), lambda p: "\ufeff" + p,
                     *(lambda p, c=c: c + p for c in unseen), *(lambda p, c=c: p[0] + c + p[1:] for c in unseen), *(lambda p, c=c: p + c for c in unseen),
                     *(lambda p, n=n: escaped(p, n) for n in (1, 2, 9, 10, 11, 30)), *(lambda p, c=c: escaped(c + p, 1) for c in unseen),
                     lambda p: "".join(chr(ord(sign) + 0xFEE0) if sign.isalpha() else sign for sign in p)]
        for place, kind in places.items():
            for number, disguise in enumerate(disguises):
                hidden = disguise(place)
                for value in {hidden.encode(), hidden.encode("latin-1") if max(hidden) < "\u0100" else hidden.encode()}:
                    with self.subTest(place=place, number=number, value=value):
                        found = tool.local_kind(value)
                        self.assertIn(found, (*tool.PLACES, tool.UNCLEAR))
                        self.assertEqual(tool.not_allowed(value, None, {value}), found)
                        if number in (0, 1, 7):                          # as it stands, in capitals, with a NUL byte before it
                            self.assertEqual(found, kind)
        for before in "+.-_=,;\"'([{<|&: ":                                   # whatever stands before a place inside a link
            for place, kind in (("file:///srv/A.md", "file link"), ("C:/srv/A.md", "drive path"), ("/home/someone", "home path"), ("~someone", "home path"), ("~1/A.md", "home path"), ("\\\\server\\share", "UNC path")):
                for uri in (f"x-app://open?p=see{before}{place}", f"A.md#see{before}{place}", f"x-app://open?p=see%{ord(before):02X}{place}"):
                    with self.subTest(uri=uri):
                        self.assertEqual(tool.local_kind(uri.encode()), kind)
        for uri in ("%\uff17\uff25/A.md", "\uff05\uff12\uff26srv", "x-app://open?p=\uff05%\uff13\uff17E", "C\uff05\uff12\uff15\uff13A/srv", "..%25\uff12Fhome/someone"):   # wide letters that stand for an escape
            with self.subTest(uri=uri):
                self.assertIn(tool.local_kind(uri.encode()), tool.PLACES)
        for front in ("x-app:", "view-source:", "x-app:x-app:", "http:", "ftp://", "mailto:", "doi:", "tel:", "urn:", "swh:1:", "x-app://open\\"):
            for place in ("file:///srv/A.md", "C:/work/A.md", "\\\\server\\share", "~/A.md", "/home/someone/A.md"):
                with self.subTest(front=front, place=place):
                    self.assertIn(tool.local_kind((front + place).encode()), tool.PLACES)
        for base in (None, b"doi:", b"mailto:", b"docs/", b"zotero://select/", b"file:///tmp/"):
            for value in (b"/home/someone/A.md", b"../home/someone/A.md", b"~/A.md"):
                with self.subTest(base=base, value=value):
                    self.assertIn(tool.not_allowed(value, base, {value, base}), tool.PLACES)
        for base, value in ((b"x-app://open/home/", b"someone/A.md"), (b"x-app://open?p=C:", b"A.md"), (b"x-app://open?p=~", b"someone.md")):
            for value in (value, value + b"?x=/b"):
                with self.subTest(base=base, value=value):                # each alone is none, both together are one
                    self.assertIn(tool.local_kind(value), (None, *tool.ALLOWABLE))
                    self.assertIn(tool.not_allowed(value, base, {value, base}), tool.PLACES)
        self.assertEqual(tool.local_kind(b"1", b"zotero://select/items/"), "link of another kind")
        for uri in ("x-app://smart-home/devices", "x-app://x.home/devices", "x-app://myhome/devices", "x-app://open/home/", "x-app://open/home/?x", "x-app://open/home", "x-app:profile:someone", "x-app://open?q=~5", "x-app://open?q=a~b",
                    "x-app://open?q=Vitamin C: a review", "x-app://open?p=/srv/A.md", "x-app://open/Volumes/x", "x-app:///show"):
            with self.subTest(uri=uri):                                   # none of these is a place that the tool knows
                self.assertEqual(tool.local_kind(uri.encode()), "link of another kind")

    def test_what_stands_behind_the_name_of_a_computer_elsewhere_is_not_read(self):
        """Also when the address stands in another program's, and only then."""
        for uri in ("view-source:https://example.org/home/someone/A.md", "x-app:http://example.org:80/file:///srv", "x-app:x-app:ftp://b\u00fccher.example?p=C:/work", "https://b\u00fccher.example/home/someone/A.md",
                    "view-source:https://example.org/?u=http:///srv", "view-source:https://example.land/home/someone"):
            with self.subTest(uri=uri):
                self.assertEqual(tool.local_kind(uri.encode()), "link of another kind")
        for uri in ("x-app:file:https://example.org/A.md", "x-app:C:x:https://example.org/A.md", "https://example.org\\home\\someone", "view-source:https://nas.local/home/someone", "view-source:https://nas.local./home/someone", "x-app://open?u=https://example.org/home/someone",
                    "https://someone@example.org/home/someone", "view-source:https://example.org /home/someone", "https://example.test/home/someone", "https://1.2.3.4/home/someone"):
            with self.subTest(uri=uri):
                self.assertIn(tool.local_kind(uri.encode()), tool.PLACES)

    def test_a_web_address_needs_the_name_of_a_computer_elsewhere(self):
        for host in ("", " ", "\0", "localhost", "LOCALHOST.", "a.localhost", "127.0.0.1", "127.1", "0x7f.1", "2130706433", "[::1]", "[::ffff:127.0.0.1]", "0.0.0.0", "C:", "archive",
                     "nas.local", "nas.local.", "nas.test", "nas.invalid", "nas.localnet", "router.lan", "x.internal", "x.home.arpa", "me@example.org", "example.org\\home", "exa mple.org", "exa\tmple.org", "example..org",
                     "example.org:x", "192.0.2.1", "192.0.2.10", "[2001:db8::1]", "ex\u00e4mple.org", "example\uff0eorg", "-", "a.b"):
            for start in ("http://", "https://", "ftp://"):
                with self.subTest(host=host, start=start):
                    self.assertIsNotNone(tool.local_kind((start + host + "/A.md").encode()))
        for host in ("localhost", "127.0.0.1", "127.1", "[::1]", "", "C:", "localhost:80", "archive", "192.0.2.1", "[2001:db8::1]", "nas.local:80", "nas.home.arpa", "10.0.0.1"):
            with self.subTest(host=host):
                self.assertIn(tool.local_kind(b"ftp://" + host.encode() + b"/home/someone/A.md"), tool.PLACES)
                self.assertEqual(tool.local_kind(b"ftp://" + host.encode() + b"/data/A.md") in tool.ALLOWABLE, host not in ("", "C:"))
        self.assertEqual(tool.local_kind(b"ftp://[2001:db8::a:1]/A.md"), "link of another kind")       # no drive a:
        for host in ("local.example.org", "nas.localx.org", "home.arpa.example.org", "e164.arpa", "test.de", "example.land", "example.homes"):
            with self.subTest(host=host):
                self.assertIsNone(tool.local_kind(b"http://" + host.encode()))
                self.assertIsNone(tool.local_kind(b"mailto:a@" + host.encode()))

    def test_no_control_character_stands_in_an_address(self):
        for sign in (*map(chr, range(0x20)), "\x7f"):
            for uri in ("https://example.org/%s/home/someone", "http://example.org?%sx", "ftp://example.org#%sx", "mailto:a@example.org?subject=%sx"):
                with self.subTest(uri=uri, sign=sign):
                    self.assertEqual(tool.local_kind((uri % sign).encode()), tool.UNCLEAR)
                    self.assertIsNone(tool.local_kind((uri % "").encode()))

    def test_the_other_kinds_need_their_own_form(self):
        for uri in ("mailto:", "mailto:x", "mailto:/srv/A.md", "mailto:a/b@example.org", "mailto:a@b", "mailto:a@127.0.0.1", "mailto:a@nas.local", "mailto:a@nas.local?subject=x", "mailto:a@example.org,b@localhost.localdomain", "mailto:a@example.org,x", "doi:", "doi:x", "doi:/10.1000/1", "doi:10.1/x", "doi:10.1000",
                    "doi:10.1000/a b", "urn:x", "urn:x:y", "urn:isbn:", "urn:isbn:/srv/A.md", "swh:", "swh:1:cnt:94a9", "swh:1:xxx:" + "0" * 40, "swh:1:cnt:" + "0" * 40 + "/srv", "tel:", "tel:x",
                    "tel:+1/srv", "tel:+1;\u00e9"):
            with self.subTest(uri=uri):
                self.assertIsNotNone(tool.local_kind(uri.encode()))

    def test_a_relative_link_passes_only_by_names_that_can_be_seen(self):
        for uri in (b"...", b".../A.md", b"-/A.md", b"docs/ /A.md", b"docs /A.md", b"docs/%20A.md", b"docs\\A.md", b"docs/~someone", b"x:y", b"%78%3Ay", b"./C:/A.md", b"docs/C|/A.md", b"c |/A.md", b"./h ome/someone/A.md",
                    b"home/someone/A.md", b"x/Home/someone/A.md", b"x/%EF%BD%88ome/someone/A.md", b"docs/\xff.md", b"docs/a%E2%80%8Bb.md", b"docs/a\x01.md",
                    b"A.md?/srv", b"A.md#/b", b"A.md?a\\b", b"A.md?u=https://example.org/", b"A.md?p=home/someone/A.md", b"A.md?p=%EF%BD%88ome/someone/A.md", b"A.md#%2Fsrv", b"A.md?%E2%80%8B"):
            with self.subTest(uri=uri):
                self.assertIsNotNone(tool.local_kind(uri))
        for uri in (b"A.md?docs/b.md", b"A.md#part/b", b"A.md?p=a/../../etc/A.md", b"A.md#a/../A.md", b"A.md%3Fnext=/srv/A.md", b"A.md%23/srv/A.md", b"A.md%253F/srv", b"A.md?p=..", b"A.md?p|q", b"home/someone", b"Users/someone",
                    b"x/home/someone", b"%68ome/someone", b"home/someone?x=1", b"home/someone#top", b"home/.config", b"root/someone/A.md", b"Documents%20and%20Settings/someone", b"x=/srv/A.md", b"x&p=/srv/A.md", b"docs,/A.md", "A.md%\uff13F/srv".encode(), "\uff052\uff25./A.md".encode(), "A\uff0541.md".encode(), b"A.md?p=C:", b"A.md?p=~5", b"docs/C:", b"docs/c|x.md", b"a%2Fbc:d/A.md"):
            with self.subTest(uri=uri):
                self.assertIn(tool.local_kind(uri), tool.ALLOWABLE)
        for uri in (b"home/someone/A.md", b"my docs/home/some one/A.md", b"A.md?/srv", b"x y/home/someone/", b"home//someone"):
            with self.subTest(uri=uri):
                self.assertIn(tool.local_kind(uri), tool.ALLOWABLE)
        for uri in (b"home/someone/c|/A.md", b"x/home/c |/A.md", b"c|home/someone/A.md", b"x/home/someone/%EF%BD%83|/A.md", b"home/someone/A?u=file:/srv"):
            with self.subTest(uri=uri):                                   # a folder called home excuses nothing else
                self.assertIn(tool.local_kind(uri), tool.PLACES)

    def test_two_guards_stop_a_place_on_a_disk_in_a_relative_link(self):
        """Each of them alone has to stop it: the shape of its names, and the list of places."""
        uris = (b"/srv/A.md", b"~/A.md", b"docs/c|/A.md", b"docs/~/A.md", b"docs/~x/A.md", b"\x00/srv/A.md")
        for guard, answer in (("way_down", True), ("on_a_disk", None)):
            with mock.patch.object(tool, guard, return_value=answer):
                for uri in uris:
                    with self.subTest(guard=guard, uri=uri):
                        self.assertIsNotNone(tool.local_kind(uri))
                self.assertIsNone(tool.local_kind(b"docs/A.md"))

    def test_a_sign_that_can_be_seen_can_be_allowed(self):
        """It does not pass, but a person can look at it; of a sign that cannot be seen nobody can say what it is."""
        for sign in "\u00a7\u00a3\u20ac\u00b0\u00b7\u2026\uff08\uff09\u00d7\u2192\u2022\u3001\u300c\U0001f600":
            for uri in (f"part_{sign}2.pdf", f"x-app://open/items/{sign}2", f"../part_{sign}2.pdf"):
                with self.subTest(uri=uri):
                    self.assertIn(tool.local_kind(uri.encode()), tool.ALLOWABLE)
            for uri in (f"{sign}/home/someone/A.md", f"../{sign}/Users/someone", f"x-app://open{sign}C:/srv/A.md", f"A.md?{sign}~someone"):
                with self.subTest(uri=uri):
                    self.assertIn(tool.local_kind(uri.encode()), tool.PLACES)
        for number in (*range(0x20), *range(0x7F, 0xA1), 0xAD, 0x34F, 0x115F, 0x180E, 0x2000, 0x200B, 0x202E, 0x2028, 0x2800, 0x3000, 0x3164, 0xE000, 0xFE0F, 0xFEFF, 0xFFA0, 0xFFFD, 0x13441, 0x1D159, 0x1D173, 0xE0041, 0xE0100):
            for uri in (f"A{chr(number)}.md", f"x-app://open/{chr(number)}", f"../{chr(number)}A.md"):
                with self.subTest(uri=uri):
                    self.assertEqual(tool.local_kind(uri.encode()), tool.UNCLEAR)
        self.assertEqual(tool.local_kind(b"x-app://open/\xa7"), tool.UNCLEAR)       # not UTF-8

    def test_a_link_is_allowed_exactly_as_it_stands(self):
        for value in (b" zotero://select/1", b"zotero://select/1 ", b"zotero://select/1#", b"Zotero://select/1", b"zotero:%2F/select/1"):
            with self.subTest(value=value):
                self.assertEqual(tool.not_allowed(value, None, {b"zotero://select/1"}), "link of another kind")
                self.assertIsNone(tool.not_allowed(value, None, {value}))

    def test_an_option_without_its_file_is_wrong_use(self):
        for words in (["check", "--allow"], ["check", "--allow", "a.pdf"], ["check"], ["fix", "--allow", "x:", "a", "b", "c"], [], ["check", "a.pdf", "--allow", "x:"],
                      ["check", "--alow", "x:", "a.pdf"], ["check", "a.pdf", "--allow"], ["fix", "a", "b", "c", "1", "--allow", "x:"], ["fix", "--allow", "x:", "--b", "b", "c", "1"]):
            with self.subTest(words=words), self.assertRaises(SystemExit) as caught:
                tool.main(words)
            self.assertEqual(caught.exception.code, tool.__doc__)

    def test_escapes_are_read_to_the_end(self):
        for uri, kind in ((b"%2Fhome%2Fsomeone%2FA.md", "absolute path"), (b"%25252Fhome", "absolute path"), (b"%7E/A.md", "home path"),
                          (b"C%3A/A.md", "drive path"), (b"file%3A///tmp/A.md", "file link"), (b"%5C%5Cserver%5CA.md", "UNC path"),
                          (b"%20/home/someone/A.md", "absolute path"), (b"x-app%3A//open", "link of another kind"),
                          (b"a" + b"%25" * 3 + b"2F..%2Fb", "path with .."), (b"%" + b"25" * 20 + b"2Fhome", "link that cannot be read"),
                          (b"%" + b"25" * 8 + b"2Fhome", "absolute path"), (b"%" + b"25" * 9 + b"2Fhome", "link that cannot be read")):
            with self.subTest(uri=uri):
                self.assertEqual(tool.local_kind(uri), kind)

    def test_the_links_of_a_reading(self):
        """Links that hide a place on a computer, and harmless ones, each as a PDF."""
        cases = json.loads((Path(__file__).parent / "link_cases.json").read_text(encoding="utf-8"))
        for name, fails in (("local", 1), ("refused", 1), ("named", 1), ("pass", 0)):
            for case in cases[name]:
                value, base = (case["link"], case["base"]) if isinstance(case, dict) else (case, None)
                with self.subTest(link=value, base=base):
                    value = value.encode("latin-1")
                    extra = b" /URI << /Base <" + base.encode("latin-1").hex().encode() + b"> >>" if base else b""
                    data = make_pdf([link(b"<" + value.hex().encode() + b">")], catalogue_extra=extra)
                    found = tool.analyse(data)
                    self.assertEqual((bool(found["local"]), found["unsupported"]), (bool(fails), set()))
                    if name == "local" and base is None:
                        kind = tool.not_allowed(value, None, {value})
                        self.assertTrue(kind is None or kind in (*tool.PLACES, tool.UNCLEAR))
                        self.assertEqual(kind is None, tool.local_kind(value) in tool.ALLOWABLE)
                    if name == "refused":
                        self.assertIn(tool.not_allowed(value, None, {value}), (*tool.PLACES, tool.UNCLEAR))
                    if name == "named":
                        found = tool.analyse(data, {value})
                        self.assertEqual((found["local"], found["allowed"], found["unsupported"]), ([], 1, set()))

    def test_strange_targets_do_not_take_long(self):
        for value in (b"a:" * 200000, b"a:" + b"%25" * 200000, b"a:" + b"?/" * 200000, b"a://b" + b"/home" * 100000, b" " * 400000 + b"x",
                      b"a:" + b"//" * 200000, b"a" + b"%25" * 200000, b"a%" + b"25" * 200000, b"a/" * 200000 + b"..", b"\\" * 400000,
                      b"ab:" * 200000, b"https://" + b"a." * 200000, b"mailto:" + b"a@b.c," * 90000, b"~" * 400000, b"/users/" * 90000, b"%C5%91/" * 90000, b"http://[" + b":" * 200000,
                      b"x-app:?" + b"a:" * 200000 + b"]", b"x-app:?" + b"~a" * 200000, b"x-app:?" + b";~" * 200000, b"x-app:" + b"http:" * 90000, b"x-app:http://" + b"a." * 200000 + b"!", b"a/" + b"home/" * 90000, b"a" + b"/" * 400000):
            with self.subTest(value=value[:12]):
                start = time.monotonic()
                tool.local_kind(value)
                self.assertLess(time.monotonic() - start, 2)

    def test_web_and_relative_targets_pass(self):
        uris = [b"https://orcid.org/0000-0000-0000-0000", b"https://example.org/home/page", b"mailto:someone@example.com", b"./FORECASTS.md",
                b"https://en.wikipedia.org/wiki/A_(B)", b"RESULTS.json#", b"https://example.org/a/../home/someone/page"]
        self.write("ok.pdf", minimal_pdf(uris))
        code, report, _ = run_check(self.dir, "ok.pdf")
        self.assertEqual((code, report["status"], report["results"][0]["uri_targets"], report["results"][0]["local_targets"]), (0, "pass", 7, 0))

    def test_web_links_in_raw_utf8_pass(self):
        code, result = self.check_one(minimal_pdf(["https://example.org/Åre".encode(), "https://example.org/ход".encode()]))
        self.assertEqual((code, result["status"], result["unsupported"]), (0, "pass", []))

    def test_file_opening_actions_fail(self):
        # Each action carries the keys poppler needs to read it, so the action alone decides the result.
        required = {b"GoToR": b" /D [0 /Fit]", b"Movie": b" /T (clip)", b"Rendition": b" /OP 1 /AN 3 0 R"}
        for action in (b"Launch", b"GoToR", b"GoToE", b"ImportData", b"SubmitForm", b"Thread", b"Sound", b"Movie", b"Rendition", b"La#75nch"):
            with self.subTest(action=action):
                annot = (b"<< /Type /Annot /Subtype /Link /Rect [72 600 300 612] /A << /S /" + action + b" /F (notes.pdf)"
                         + required.get(action, b"") + b" >> >>")
                code, result = self.check_one(make_pdf([link(b"(https://example.org/)"), annot]))
                self.assertEqual((code, result["status"]), (1, "fail"))
                self.assertEqual(result["file_opening_actions"], ["Launch" if action == b"La#75nch" else action.decode()])

    def test_an_annotation_poppler_rejects_is_incomplete_and_its_action_still_listed(self):
        # Poppler reports each of these on stderr: an annotation without /Rect ("Bad bounding box for annotation"), and
        # GoToR, Movie and Rendition actions without the keys it needs to read them.
        for action, annot in ((b"Launch", b"<< /Type /Annot /Subtype /Link /A << /S /Launch /F (notes.pdf) >> >>"),
                              (b"GoToR", b"<< /Type /Annot /Subtype /Link /Rect [72 600 300 612] /A << /S /GoToR /F (notes.pdf) >> >>"),
                              (b"Movie", b"<< /Type /Annot /Subtype /Link /Rect [72 600 300 612] /A << /S /Movie /F (notes.pdf) >> >>"),
                              (b"Rendition", b"<< /Type /Annot /Subtype /Link /Rect [72 600 300 612] /A << /S /Rendition /F (notes.pdf) >> >>")):
            with self.subTest(action=action):
                code, result = self.check_one(make_pdf([link(b"(https://example.org/)"), annot]))
                self.assertEqual((code, result["status"], result["unsupported"], result["file_opening_actions"]),
                                 (1, "incomplete", ["the independent link reader reported an error"], [action.decode()]))

    def test_unreadable_structures_are_incomplete(self):
        cases = {"object stream": (make_pdf([link(b"(https://example.org/)")], [b"<< /Type /ObjStm /N 0 /First 0 /Length 0 >>\nstream\n\nendstream"]),
                                   "an object or cross-reference stream"),
                 "cross-reference stream": (make_pdf([link(b"(https://example.org/)")], [b"<< /Type /XRef /Size 1 /W [1 1 1] /Length 0 >>\nstream\n\nendstream"]),
                                            "an object or cross-reference stream"),
                 "encryption": (make_pdf([link(b"(https://example.org/)")], trailer_extra=b" /Encrypt << /Filter /Standard >>"), "encryption"),
                 "missing object": (make_pdf([link(b"99 0 R")]), "a /URI reference to a missing object"),
                 "not a string": (make_pdf([link(b"42")]), "a /URI value that is not a string"),
                 "malformed hexadecimal": (make_pdf([link(b"<file:x>")]), "malformed syntax")}
        for name, (data, reason) in cases.items():
            with self.subTest(case=name):
                code, result = self.check_one(data)
                self.assertEqual((code, result["status"], result["unsupported"]), (1, "incomplete", [reason]))

    def test_report_names_each_pdf_as_given_and_kinds_without_text(self):
        self.write("clean.pdf", minimal_pdf([b"./A.md"]))
        self.write("local.pdf", minimal_pdf([b"file:///var/home/someone/A.md"]))
        code, report, stderr = run_check(self.dir, "clean.pdf", "local.pdf", "missing.pdf")
        self.assertEqual(code, 1)
        self.assertEqual([(r["pdf"], r["status"]) for r in report["results"]], [("clean.pdf", "pass"), ("local.pdf", "fail"), ("missing.pdf", "incomplete")])
        self.assertEqual(report["results"][1]["local_kinds"], ["file link"])
        self.assertNotIn("someone", json.dumps(report) + stderr)
        self.assertEqual(stderr, "local.pdf: page 1, file link. pdfinfo -url shows the links of the pages.\n")


if __name__ == "__main__":
    unittest.main()
