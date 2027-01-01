"""Purpose: missing_links.py names every web link that a text has and its PDF has not, and stays quiet about code, comments,
pictures and links to files; it never says that nothing is missing when it could not compare. Synthetic PDFs only; writes
only into temporary folders. Needs poppler-utils."""
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
TOOL = ROOT / "missing_links.py"
sys.path.insert(0, str(ROOT))
import missing_links as tool  # noqa: E402

TABLE = """# A paper

See [the first](https://example.org/first).

| Source | Used for |
|---|---|
| [One](https://example.org/one) | sizes |
| [Two](https://example.org/two "A title") | prices |
"""


def pdf(*addresses):
    """A small valid PDF of one page with one link annotation for each address."""
    links = [b"<< /Type /Annot /Subtype /Link /Rect [72 700 300 712] /A << /S /URI /URI (" + a.encode() + b") >> >>" for a in addresses]
    kids = b" ".join(b"%d 0 R" % (4 + i) for i in range(len(links)))
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
               b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Annots [" + kids + b"] >>", *links]
    out, places = bytearray(b"%PDF-1.4\n"), []
    for n, body in enumerate(objects, start=1):
        places.append(len(out))
        out += b"%d 0 obj\n" % n + body + b"\nendobj\n"
    start = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1) + b"".join(b"%010d 00000 n \n" % p for p in places)
    return bytes(out + b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (len(objects) + 1, start))


class MissingLinks(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def run_tool(self, text, *addresses, name="paper.md", raw=None):
        """(exit status, what it prints, what it says on the error stream) for this text and a PDF with these links."""
        (self.folder / name).write_text(text, encoding="utf-8")
        (self.folder / "paper.pdf").write_bytes(pdf(*addresses) if raw is None else raw)
        done = subprocess.run([sys.executable, "-B", str(TOOL), str(self.folder / name), str(self.folder / "paper.pdf")], capture_output=True, text=True)
        return done.returncode, done.stdout, done.stderr

    def addresses(self, text):
        return [address for _, address in tool.in_markdown(text)[0]]

    def test_a_complete_pdf_passes(self):
        status, said, _ = self.run_tool(TABLE, "https://example.org/first", "https://example.org/one", "https://example.org/two")
        self.assertEqual((status, said), (0, "The text has 3 web links to 3 addresses.\nNothing is missing in the PDF.\n"))

    def test_links_lost_in_a_table_are_named_with_their_lines(self):
        status, said, _ = self.run_tool(TABLE, "https://example.org/first")
        self.assertEqual(status, 1)
        self.assertIn("Missing in the PDF: 2\n  https://example.org/one  (line 7)\n  https://example.org/two  (line 8)\n", said)
        self.assertNotIn("Nothing is missing", said)

    def test_a_pdf_without_any_link_fails(self):
        self.assertEqual(self.run_tool(TABLE)[0], 1)

    def test_an_address_that_lost_one_of_its_places_is_named(self):
        text = "[a](https://example.org/x)\n\n| t |\n|---|\n| [b](https://example.org/x) |\n"
        status, said, _ = self.run_tool(text, "https://example.org/x")
        self.assertEqual(status, 1)
        self.assertIn("https://example.org/x  (2 in the text, 1 in the PDF; lines 1, 5)", said)

    def test_a_link_over_two_lines_of_the_pdf_counts_once_or_more(self):
        self.assertEqual(self.run_tool("[a](https://example.org/x)\n", "https://example.org/x", "https://example.org/x")[0], 0)

    def test_code_comments_front_matter_and_pictures_hold_no_links(self):
        text = ("---\nurl: <https://example.org/1>\n---\n\n`[a](https://example.org/2)` and ``b ` <https://example.org/3>``\n\n"
                "```md\n[c](https://example.org/4)\n```\n\n~~~\n<https://example.org/5>\n~~~\n\n<!-- [d](https://example.org/6)\n\n"
                "<https://example.org/7> -->\n\n![e](https://example.org/8.png)\n")
        self.assertEqual(self.addresses(text), [])

    def test_a_picture_inside_a_link_is_a_link(self):
        self.assertEqual(self.addresses("[![a](https://example.org/a.png)](https://example.org/b)"), ["https://example.org/b"])

    def test_reference_links_in_all_three_forms(self):
        text = "[a][One], [Two][], [three] and [four]; a note[^5].\n\n[one]: https://example.org/1\n[two]: <https://example.org/2> 'T'\n[Three]: https://example.org/3\n[unused]: https://example.org/9\n\n[^5]: Text.\n"
        self.assertEqual(self.addresses(text), ["https://example.org/1", "https://example.org/2", "https://example.org/3"])

    def test_addresses_with_brackets_titles_and_escapes(self):
        text = ("[a](https://example.org/x_(y)) [b](<https://example.org/z> \"T\") [c [d]](https://example.org/w 'T') "
                "[e](https://example.org/v\\_u) \\[f](https://example.org/no)")
        self.assertEqual(self.addresses(text), ["https://example.org/x_(y)", "https://example.org/z", "https://example.org/w", "https://example.org/v_u"])

    def test_address_in_pointed_brackets_mail_and_html(self):
        text = "<https://example.org/a> <someone@example.org> <a title='x > y' data-href='https://example.org/no' href=\" https://example.org/b?c=1&amp;d=2\">t</a>"
        self.assertEqual(self.addresses(text), ["https://example.org/a", "mailto:someone@example.org", "https://example.org/b?c=1&d=2"])

    def test_a_comment_sign_inside_code_opens_no_comment(self):
        for code in ("`<!--`", "```html\n<!--\n```", "\\<!--"):
            with self.subTest(code):
                self.assertEqual(self.addresses(f"[a](https://example.org/a)\n\n{code}\n\n[b](https://example.org/b)"), ["https://example.org/a", "https://example.org/b"])

    def test_what_nothing_closes_hides_nothing(self):
        for opened in ("<!-- a note", "```md", "~~~", "a ` sign", "```x```", "- ```"):
            with self.subTest(opened):
                self.assertEqual(self.addresses(f"{opened}\n[b](https://example.org/b)"), ["https://example.org/b"])

    def test_a_fence_is_closed_only_by_its_own_kind(self):
        text = "````\n```\n[a](https://example.org/no)\n```\n    ````\n<https://example.org/no>\nx ````\n<https://example.org/no>\n~~~\n````\n[b](https://example.org/b)\n\n- ```\n  <https://example.org/no>\n  ```\n- [c](https://example.org/c)\n"
        self.assertEqual(self.addresses(text), ["https://example.org/b", "https://example.org/c"])

    def check(self, cases):
        """In the cases A stands for a link to /a, B for one to /b and NO for one that must stay hidden."""
        links = {"A": "[a](https://example.org/a)", "B": "<https://example.org/b>", "NO": "<https://example.org/no>"}
        for text, seen in cases:
            for name, link in links.items():
                text = text.replace(name, link)
            with self.subTest(text):
                self.assertEqual(self.addresses(text), [links[s].strip("<>").split("(")[-1].rstrip(")") for s in seen.split()])

    def test_a_code_sign_ends_in_its_own_paragraph_heading_or_table_cell(self):
        self.check([("> `x\n> y` A `z` B", "A B"), ("> `x\n> NO`\nA", "A"), ("> x ` y\n\nA ` z", "A"), ("> x\n> > y ` z\n\n> A ` z", "A"),
                    ("| x ` y | z |\n|---|---|\n| A ` | B |", "A B"), ("x | y ` z\n--- | ---\nA | ` x \\| y\n\nB ` z", "A B"),
                    ("| `NO` | A |\n|:--|--:|\n| B | `NO` |", "A B"),
                    ("x ` y\n---\nA ` z", "A"), ("x ` y\n***\nA ` z", "A"), ("x ` y\n--\nA ` z", "A"), ("# x ` y\nA ` z", "A"),
                    ("x ` y\n## A ` z", "A"), ("- x ` y\n- A ` z", "A"), ("1. x `\n   NO ` A", "A"),
                    ("    x ` y\nA ` z", "A"), ("`A\n<!-- ` x", "A"), ("<!-- x --> ` y\nA ` z", "A"), ("x `` A ` B `` ` y", "")])

    def test_a_fence_belongs_to_its_quotation_or_list_item(self):
        self.check([("    ```\nA\n```\nB", "A B"), ("1. x\n   - ```\n     NO\n     ```\nA", "A"), ("10. x\n\n    ```\n    NO\n    ```\nA", "A"),
                    ("- x\n\ny\n\n    ```\nA\n```\nB", "A B"), ("> ```\n> x\n\nA\n\n> ```\n> NO\n> ```\nB", "A B"),
                    ("- ```\n  x\n\ny A\n\n```\nNO\n```\nB", "A B"),
                    ("> - ~~~\n>   NO\n>   ~~~\n> - A", "A"), ("1. ```\n   `` `\nA `", "A"), ("> ```\n> `\nA `", "A"), ("-     ```\n  A\n", "A"),
                    ("- - ```\n    NO\n    ```\n\nA", "A"), ("- ```\n  x\n\n  NO\n  ```\nA", "A"), ("- > ```\n  > NO\n  > ```\n  > A", "A"),
                    ("- ```\n  x\n```\nNO\n```\nB", "B"), ("- - x\ny\n\n    ```\n    NO\n    ```\nA", "A"),
                    ("- x\n - y\n\n  z\n\n     ```\n  A\n  ```\n  NO\n  ```\nB", "A B")])

    def test_blocks_that_follow_a_quotation_or_a_list_without_an_empty_line(self):
        self.check([("> A and:\n```\nNO\n```\n\nB\n\n```\nx\n```", "A B"), ("> A\n<!--\nNO\n-->\nB", "A B"), ("> A\n# x ` y\nB ` z", "A B"),
                    ("> | x | y |\n> |---|---|\n> | A | z |\nWords `x\nNO` B", "A B"),
                    ("- > x ` A\n- > B ` y", "A B"), ("> - x ` A\n> - B ` y", "A B"), ("- x\n> - y\n>\n>   ```\n>   NO\n>   ```\nA", "A"),
                    ("1.\tx\n\n\t```\n\tNO\n\t```\nA", "A"), ("-\tx\n\n\t```\n\tNO\n\t```\nA", "A"),
                    ("> x\n| y | z |\n|---|---|\n| ` | A |\n| ` | B |", "A B"), ("`x | NO` A\n> --- | ---", "A")])

    def test_a_reference_over_two_lines_of_a_quotation(self):
        text = "> As in [the annual\n> survey], [words][the annual\n> survey] and [the\nannual survey][].\n\n[the annual survey]: https://example.org/a\n"
        self.assertEqual(self.addresses(text), ["https://example.org/a"] * 3)

    def test_comments_and_settings_end_where_they_end(self):
        self.check([("x <!-- y\n\nA\n\nz --> B", "A B"), ("<!-- x\n\nNO\n\n-->\nA", "A"), ("x <!-- NO --> A", "A"), ("- <!--\n  NO\n  -->\n  A", "A"),
                    ("---\ntitle: T\nurl: NO\n...\n\nA\n\n---\nB\n", "A B"), ("---\n# a note\nurl: NO\n---\nA", "A"),
                    ("---\n\nA\n\n---\nB\n", "A B"), ("---\nA\n\n---\nB\n", "A B"), ("---\ntitle: T\nA", "A")])

    def test_small_texts_on_which_a_full_parser_agrees(self):
        """Each was found by a search: a planted fault in the program answers it wrongly, and pandoc's reader for GitHub's Markdown gives this answer."""
        self.check([('>`\n>>B`', 'B'), ('- - <!--B\n1. -->', ''), ('-     ``\nB``', 'B'), ('- ~~~\n`B\n`', ''),
                    ('>```\n>`\nB`', 'B'), ('` ``A`', ''), ('\\`B`', 'B'), ('`B\n>`', 'B'), ('``A\n- ``', 'A'), ('>`B\n|\n>`', ''),
                    ('>- ***\n    <!--\nA-->', 'A'), ('0.\n|```A\n    ```', ''), ('-   |<!--\nB-->', ''), ('- x\n```A\n```', ''),
                    ('- - `<!--\nB-->', ''), ('    <!--\nA-->', 'A'), ('`\n# A`', 'A'), ('`A\n-\n`', 'A'), ('``B\n<!--``', 'B'), ('-```A\n```', 'A'),
                    ('0. ```\n   `\nA`', 'A'), ('<!-->``A``', ''), ('    `\nB`', 'B'), ('<!--`\n` ``A`', ''), ('`A\n`||\n- -|-', ''),
                    ('`A\n`\n-', ''), ('|``A\n-|-\n``', ''), ('``B|``\n|-', ''), ('`A`', ''), ('---\n-: A\n...', ''), ('---\nB\n...', 'B'),
                    ('`\n=\nA`', 'A'), ('>A`A\n***\n`', 'A A')])

    def test_signs_inside_addresses_and_rows(self):
        self.check([("<a title='`' href='https://example.org/a'>t</a> ` B", "A B"), ("| x \\| ` y \\| A ` | B |\n|---|---|", "B"),
                    ("| x | y |\n|---|---|\n| A ` |\n- ` B", "A B"),
                    ("x ` | y\n|---|\nA ` z", ""), ("| x ` |\n|---|\n| A |\n\n` B", "A B"), ("| x | y |\n|---|---|\n| ` | A |\n| ` | B |", "A B"),
                    ("| x |\n|---|\n- `x\n  NO` A", "A"), ("| x |\n|---|\n\n`x\nNO` A", "A"),
                    ("<a title='`' href='https://example.org/b'>t</a> A `", "B A"), ("> - x\n>\n>     ` y\n> A ` z", ""),
                    ("- x\n  > ```\n  > NO\n  > ```\n  A", "A"), ("```\n     ```\nNO\n```\nA", "A"),
                    ("1. x\n\n   ```\n   NO\n      ```\nA", "A"), ("- x\n- y\n\n  z\n\n      ` w\n\nA ` B", "A B")])
        self.assertEqual(self.addresses("[z](a(b 'T') [a](https://example.org/a)"), ["https://example.org/a"])

    def test_a_short_reference_before_a_note_or_other_brackets(self):
        text = "[a][^1] [b][] [c][sic](https://example.org/d)\n\n[a]: https://example.org/a\n[b]: https://example.org/b\n[c]: https://example.org/c\n[^1]: Note.\n"
        self.assertEqual(self.addresses(text), ["https://example.org/a", "https://example.org/b", "https://example.org/c", "https://example.org/d"])

    def test_code_in_three_signs_on_one_line_is_no_fence(self):
        self.assertEqual(self.addresses("```x```\n[b](https://example.org/b)\n```\ncode\n```\n"), ["https://example.org/b"])

    def test_an_attribute_without_a_value_and_a_link_without_words(self):
        self.assertEqual(self.addresses("<a href download> [](https://example.org/a) [ ][ ]\n\n[x]: https://example.org/no\n[ ]: https://example.org/no"), ["https://example.org/a"])

    def test_an_address_with_a_space_was_meant_as_a_link(self):
        self.assertEqual(self.addresses("[a](https://example.org/a b) and [b](not a link) (<https://example.org/c>)"), ["https://example.org/a", "https://example.org/c"])

    def test_a_line_that_only_looks_like_a_definition_keeps_its_links(self):
        self.assertEqual(self.addresses("[1]: see [b](https://example.org/b)\n[2]: https://example.org/c \"T\"\n\n[2]"), ["https://example.org/b", "https://example.org/c"])

    def test_labels_in_code_style_and_empty_boxes(self):
        text = "[`a`] [`b`][]\n\n- [ ] open\n- [x] done\n\n[`a`]: https://example.org/a\n[`b`]: https://example.org/b\n"
        self.assertEqual(self.addresses(text), ["https://example.org/a", "https://example.org/b"])

    def test_an_address_may_hold_words_that_look_like_signs(self):
        status, said, _ = self.run_tool("[a](https://example.org/?a=1&amp;reg=2) <a href='https://example.org/?a=1&copy=2'>b</a>\n",
                                        "https://example.org/?a=1&reg=2", "https://example.org/?a=1&copy=2")
        self.assertEqual((status, said), (0, "The text has 2 web links to 2 addresses.\nNothing is missing in the PDF.\n"))

    def test_addresses_in_code_and_comments_are_mentioned(self):
        status, said, _ = self.run_tool("`https://example.org/a` <!-- https://example.org/b --> [c](https://example.org/c)\n\n```\nhttps://example.org/d\n```\n", "https://example.org/c")
        self.assertEqual(status, 0)
        self.assertIn("Left out: 3 web addresses in code, comments or settings of the text (lines 1, 4).", said)
        status, said, _ = self.run_tool("---\nurl: https://example.org/s\n---\n" + "`https://example.org/a`\n\n" * 14)
        self.assertIn("Left out: 15 web addresses in code, comments or settings of the text (lines 2, 4, 6, 8, 10, 12, 14, 16, 18, 20, 22, 24 and 3 more).", said)
        self.assertEqual(tool.in_html("<p>\n<!-- a\n<a href='https://example.org/a'> --></p>"), ([], [3]))

    def test_strange_texts_do_not_take_long(self):
        for text in ("[]((" * 20000, "[" * 40000 + "]" * 40000, "```" + "` " * 20000, "<!--" * 20000, "<a " * 20000, "[a]: " * 20000, "~~~\n````\n" * 4000,
                     "```a\n" + " " * 60000, "```a\n" * 20000, "> ```a\n" * 20000, "[a]: b\n" * 40000, "[" + "a" * 30000 + "]: x\n" + "[ " * 40000 + " ]" * 40000,
                     "[a]:" + " " * 3000 + "u" + " " * 3000 + "x", "[a]:" + " " * 90000 + "\n",
                     "- " * 20000 + "\na" * 10000, "| a " * 20000 + "\n" + "|---" * 20000, "---\na: b\n" + "x\n" * 40000, " ".join("`" * k for k in range(1, 500))):
            with self.subTest(text[:12]):
                start = time.monotonic()
                tool.in_markdown(text)
                self.assertLess(time.monotonic() - start, 5)
        start = time.monotonic()
        self.assertEqual(len(tool.in_html("<!--" + "http://example.org\n" * 30000 + "-->")[1]), 30000)
        self.assertLess(time.monotonic() - start, 5)

    def test_a_link_does_not_cross_an_empty_line(self):
        self.assertEqual(self.addresses("[a\n\nb](https://example.org/x)"), [])

    def test_the_browsers_spelling_of_an_address_is_the_same_address(self):
        for text, printed in (("https://Example.ORG", "https://example.org/"), ("https://example.org/a b", "https://example.org/a%20b"),
                              ("https://example.org/é?q=ü", "https://example.org/%C3%A9?q=%C3%BC"), ("https://bücher.example/", "https://xn--bcher-kva.example/"),
                              ("https://example.org:443/a?b=1&c=2#d", "https://example.org/a?b=1&c=2#d")):
            with self.subTest(text):
                self.assertEqual(tool.plain(text), tool.plain(printed))

    def test_addresses_that_differ_stay_apart(self):
        for a, b in (("https://example.org/a", "https://example.org/a/"), ("https://example.org/a", "https://example.org/A"),
                     ("https://example.org/a", "http://example.org/a"), ("https://example.org/a#b", "https://example.org/a"), ("https://example.org/a?b", "https://example.org/a")):
            with self.subTest(b):
                self.assertNotEqual(tool.plain(a), tool.plain(b))

    def test_a_definition_whose_label_goes_over_two_lines(self):
        for text in ("[Baz][Foo bar]\n\n[Foo\nbar]: https://example.org/a\n", "> [Foo bar]\n>\n> [Foo\n> bar]: https://example.org/a\n",
                     "- [Foo bar][]\n\n  [Foo\n  bar]:\n  <https://example.org/a>\n"):
            with self.subTest(text):
                self.assertEqual(self.addresses(text), ["https://example.org/a"])
        for text in ("[Foo bar]\n\n[Foo\n\nbar]: https://example.org/a\n", "[Foo bar]\n\n> [Foo\n>\n> bar]: https://example.org/a\n", "[Foo bar]\n\n[Foo\n> bar]: https://example.org/a\n"):
            with self.subTest(text):
                self.assertEqual(self.addresses(text), [])

    def test_a_link_that_goes_over_two_lines_of_a_quotation(self):
        for text in ("> [words](\n> https://example.org/a)", ">> [words](\n> > <https://example.org/a> 'T')", "- > [words](\n  > https://example.org/a)",
                     "> [words](\nhttps://example.org/a)", "> [words]\n>\n> [words]:\n> https://example.org/a", "> <a\n> href='https://example.org/a'>words</a>"):
            with self.subTest(text):
                self.assertEqual(self.addresses(text), ["https://example.org/a"])
        for text in ("[words](\n> https://example.org/a)", "> [words](\n> > https://example.org/a)", "[words]\n\n[words]:\n> https://example.org/a"):
            with self.subTest(text):
                self.assertEqual(self.addresses(text), [])
        self.assertEqual(self.addresses("[words]:\n> <https://example.org/a>"), ["https://example.org/a"])

    def test_a_definition_over_two_lines_stands_where_a_paragraph_begins(self):
        for text in ("See [Foo bar].\n[Foo\nbar]: https://example.org/a\n", "> See [Foo bar].\n> [Foo\n> bar]: https://example.org/a\n",
                     "[Foo - bar]\n\n[Foo\n- bar]: https://example.org/a\n", "[Foo # bar]\n\n[Foo\n# bar]: https://example.org/a\n",
                     "[a]\n\n[a]: https://example.org/a \"T\n\nU\"\n", "[a]\n\n[a]:\nhttps://example.org/a)\n", "[a]\n\n[a]:\nhttps://example.org/a)(\n"):
            with self.subTest(text):
                self.assertEqual(self.addresses(text), [])
        for text in ("[a\\ b]\n\n[a\\\nb]: https://example.org/a\n", "[x]: https://example.org/b\n[Foo\nbar]: https://example.org/a\n\n[Foo bar]\n",
                     "- > words\n> [Foo\n> bar]: https://example.org/a\n>\n> [Foo bar]\n", "- <div>\n[Foo\nbar]: https://example.org/a\n\n[Foo bar]\n",
                     "> <p>x</p>\n[Foo]:\nhttps://example.org/a\n\n[Foo]\n", "See [a].\n[a]: https://example.org/a\n", "[a]\n\n[a]:\nhttps://example.org/a\n'T'\n", "- Words\n  <div>\n[Foo\nbar]: https://example.org/a\n\n[Foo bar]\n",
                     "[a]\n\n    [a]: https://example.org/a\n", "```\n[a]: https://example.org/a\n\n[a]\n"):
            with self.subTest(text):
                self.assertEqual(self.addresses(text), ["https://example.org/a"])
        self.assertEqual(self.addresses("[Foo\nbar]: https://example.org/a\n[x\ny]: https://example.org/b\n\n[Foo bar] [x y]\n"), ["https://example.org/a", "https://example.org/b"])
        self.assertEqual(self.addresses("[a] [b]\n\n[a]: https://example.org/a)\n[b]: https://example.org/b(\n"), ["https://example.org/a)", "https://example.org/b("])
        self.assertEqual(self.addresses("[a]\n\n[a]:\n<https://example.org/a b)>\n"), ["https://example.org/a b)"])

    def test_a_definition_inside_a_paragraph_counts_and_hides_nothing(self):
        """Some programs take one there, others read it as words; then a link around it still is a link."""
        for text, addresses in (
                ("[a\n[b]: https://example.org/1](https://example.org/2)", ["https://example.org/2"]), ("[a\n[b]: x](https://example.org/2)", ["https://example.org/2"]),
                ("Words\n[b]: https://example.org/1\n\n[b]\n", ["https://example.org/1"]), ("Words\n[b]: https://example.org/1\n", []),
                ("[b]: https://example.org/1\n\nWords\n[b]: https://example.org/2\n", ["https://example.org/1"]),
                ("Words\n[b]: https://example.org/2\n\n[b]: https://example.org/1\n", ["https://example.org/1"]),
                ("Words\n[b]: https://example.org/1\n[b]: https://example.org/2\n\n[b]\n", ["https://example.org/1"]),
                ("[a\n[b]: https://example.org/1](https://example.org/2)\n\nSee [b].\n", ["https://example.org/2"]), ("[x [b] y\n[b]: https://example.org/1](https://example.org/2)\n", ["https://example.org/2"]),
                ("[a\n[b]: https://example.org/(1)](https://example.org/2)\n\n[b]\n", ["https://example.org/2"]), ("[a\n[b]: x](https://example.org/2)\n\n[b]\n", ["https://example.org/2"]),
                ("[a\n[b]: https://example.org/1][c]\n\n[c]: https://example.org/3\n\n[b]\n", ["https://example.org/3"]), ("Words\n[b]: http://[2001:db8::1]/x\n\n[b]\n", ["http://[2001:db8::1]/x"]),
                ("Words\n[b]: https://example.org/1\\]\n\n[b]\n", ["https://example.org/1]"]), ("Words\n[b]: <https://example.org/1]>\n\n[b]\n", ["https://example.org/1]"] * 2)):
            with self.subTest(text):
                self.assertEqual(self.addresses(text), addresses)

    def test_an_address_without_quotation_marks_may_hold_other_signs(self):
        for address in ("https://example.org/a`b", 'https://example.org/a"b', "https://example.org/a'b<c=d/"):
            for text in (f"<div>\n<a href={address}>a</a>\n</div>\n", f"<div>\n<a class=x href={address} title=y>a</a>\n</div>\n"):
                with self.subTest(text):
                    self.assertEqual(self.addresses(text), [address])

    def test_what_only_looks_like_a_definition_hides_no_link(self):
        """Texts in which a former version of this program found a link less than the one before it."""
        first, second, third = "https://example.org/1", "https://example.org/2", "https://example.org/3"
        for text, wanted in ((f"> [a\n  [x]:\n> b]({second})\n", [second]),
                             (f"> [a [y][x]\n>   [w](\n  > [w]( href='{first}'>t</a> `c`\n  [x]:\n> b]({second})\n  <a\n  > [x]: {third}\n", [second, third, third]),
                             (f"# H\n- > ```\n[x]: {first}\n[y][x]\n   <{third}> [y][x] [x][Foo\n1. [x]:\n  > [x]:\n> [w](\n", [first, third] + [first] * 4),
                             (f"`c` [x][Foo {first})\n> [x]: {second}\nhref='{first}'>t</a>\n  > [a]({third}) [y][x]\n>   [x]:\n> [Foo\n", [second, third, second, second])):
            with self.subTest(text):
                self.assertEqual(self.addresses(text), wanted)

    def test_an_html_link_in_markdown_may_leave_out_quotation_marks(self):
        for text in ("<div>\n<a href=https://example.org/?id=5>a</a>\n</div>\n", "<table><tr><td><a class=x href=https://example.org/?id=5 >a</a></td></tr></table>\n",
                     "Words <a href=https://example.org/?id=5>a</a>\n"):
            with self.subTest(text):
                self.assertEqual(self.addresses(text), ["https://example.org/?id=5"])

    def test_an_html_address_without_quotation_marks_is_whole(self):
        text = "<p><a href=https://example.org/?id=5&amp;b='c'>a</a>\n<a class=x href=https://example.org/b/>b</a> <a href = https://example.org/c?d=e=f title=t>c</a></p>"
        self.assertEqual(tool.in_html(text)[0], [(1, "https://example.org/?id=5&b='c'"), (2, "https://example.org/b/"), (2, "https://example.org/c?d=e=f")])
        status, said, _ = self.run_tool("<a href=https://example.org/?id=5>a</a>", "https://example.org/?id=5", name="page.html")
        self.assertEqual((status, said), (0, "The text has 1 web links to 1 addresses.\nNothing is missing in the PDF.\n"))

    def test_an_html_text(self):
        text = "<p>\n<a href=' https://example.org/a'>a</a> <a name='x'>b</a>\n<a href='https://example.org/b?c=1&amp;d=2'>c</a></p>"
        status, said, _ = self.run_tool(text, "https://example.org/b?c=1&d=2", name="page.html")
        self.assertEqual(status, 1)
        self.assertIn("Missing in the PDF: 1\n  https://example.org/a  (line 2)\n", said)

    def test_links_to_files_are_counted_and_never_printed(self):
        status, said, _ = self.run_tool("[a](private/NOTES.md) [b](#limits) [c](https://example.org/)\n", "https://example.org/")
        self.assertEqual(status, 0)
        self.assertIn("Not compared: 2 links to files or to places in the text.", said)
        self.assertNotIn("NOTES", said)

    def test_a_text_without_web_links_says_so(self):
        status, said, _ = self.run_tool("Only words.\n")
        self.assertEqual((status, said), (0, "The text has 0 web links to 0 addresses.\nSo there is nothing to compare.\n"))

    def test_a_pdf_that_cannot_be_read_is_no_pass(self):
        for raw in (b"no pdf", pdf("https://example.org/a").replace(b"/Kids [3 0 R]", b"/Kids [9 0 R]")):
            with self.subTest(raw[:8]):
                status, said, error = self.run_tool("Only words.\n", raw=raw)
                self.assertEqual((status, said), (2, ""))
                self.assertTrue(error.startswith("Not compared: pdfinfo cannot read"), error)

    def test_a_missing_file_or_a_text_in_another_encoding_is_no_pass(self):
        (self.folder / "latin.md").write_bytes(b"[caf\xe9](https://example.org/a)")
        (self.folder / "paper.pdf").write_bytes(pdf("https://example.org/a"))
        for name, print_name, why in (("latin.md", "paper.pdf", "UTF-8"), ("absent.md", "paper.pdf", "no text file of that name"), ("ok.md", "absent.pdf", "no PDF of that name")):
            (self.folder / "ok.md").write_text("[a](https://example.org/a)")
            with self.subTest(name), self.assertRaisesRegex(tool.CannotCompare, why):
                tool.compare(str(self.folder / name), str(self.folder / print_name))

    def test_a_warning_of_pdfinfo_is_no_error(self):
        (self.folder / "paper.pdf").write_bytes(pdf())
        listed = b"Page  Type          URL\n   1  Annotation    https://example.org/a\n"
        for said, passes in ((b"", True), (b"Syntax Warning: Invalid Font Weight\n", True), (b"Syntax Warning: a\nSyntax Error: b\n", False)):
            answer = subprocess.CompletedProcess([], 0, listed, said)
            with self.subTest(said), mock.patch.object(tool.subprocess, "run", return_value=answer):
                if passes:
                    self.assertEqual(tool.in_pdf(str(self.folder / "paper.pdf")), {"https://example.org/a": 1})
                else:
                    self.assertRaises(tool.CannotCompare, tool.in_pdf, str(self.folder / "paper.pdf"))

    def test_without_pdfinfo_it_says_what_is_needed(self):
        (self.folder / "paper.pdf").write_bytes(pdf())
        with mock.patch.object(tool.subprocess, "run", side_effect=FileNotFoundError), self.assertRaisesRegex(tool.CannotCompare, "poppler-utils"):
            tool.in_pdf(str(self.folder / "paper.pdf"))

    def test_wrong_use_and_help(self):
        for words, status in ((["one"], 2), ([], 2), (["--help"], 0)):
            with self.subTest(words):
                done = subprocess.run([sys.executable, "-B", str(TOOL), *words], capture_output=True, text=True)
                self.assertEqual(done.returncode, status)
                self.assertIn("missing_links.py paper.md paper.pdf", done.stdout)


if __name__ == "__main__":
    unittest.main()
