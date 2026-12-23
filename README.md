# PDF link fixer

`pdf_relative_links.py` finds links in a rendered PDF that point at your own disk, and can rewrite them as relative links
without changing any other byte of the file.

## Use

```text
python3 pdf_relative_links.py check paper.pdf
```

To see the links and their pages, run `pdfinfo -url paper.pdf`. That list shows your folder names, so do not share it.

If the check fails with local targets, rewrite them, giving the count the report shows as `local_targets`. Run `fix` while
the PDF lies beside its files, and keep the new PDF in the same folder. So go to the PDF's folder, not the script's, and
call the script by its path:

```text
cd /folder/of/the/pdf
python3 /path/to/pdf_relative_links.py fix paper.pdf paper.fixed.pdf fix-record.json 2
python3 /path/to/pdf_relative_links.py check paper.fixed.pdf
```

A link to a file below that folder keeps its path from there (`docs/NOTES.md`), so the names of those subfolders stay in
the PDF. A link to any other file, or to one on another computer, keeps only the file name, and `fix` names these links:
put each file beside the PDF, or change the link before printing. If another file of that name already lies there, the
link opens that one.

If `fix` refuses a link, change or remove that link in the HTML or Markdown and print again. A link with a section mark
(`NOTES.md#part2`) is refused for about half of all folder paths, because the new link must be exactly as long as the old
one. Without the mark it goes through.

Exit status: 0 when every PDF passes (or a fix succeeds), 1 when a check fails or a fix is refused, 2 on an unexpected
error, which prints only the error's class. A pass means that the tool found no link target that is a local path or opens
another file (see Limits). It does not mean that every link leads to a file: the tool does not look for that.

The report names the PDFs as you gave them. The fix record names them by file name and lists what is kept of each link.
Review both before sharing them.

## Requirements

- Python 3, standard library only.
- poppler 21.11 or newer, for `pdfinfo -url`; the tests also use `pdftotext`. Debian, Ubuntu and Fedora: the package
  `poppler-utils`. Homebrew: `brew install poppler`.

Tested on Linux with Python 3.10 to 3.15 and poppler 26.08.0. Not tried on Windows or macOS. On Windows `fix` probably
keeps only the file name of every link.

## The problem it addresses

When Chromium prints a page to PDF, it makes relative links absolute (Puppeteer issue #3682,
https://github.com/puppeteer/puppeteer/issues/3682). For a page opened from a local HTML file, a Markdown link such as
`NOTES.md` can end up in the PDF as `file:///home/<you>/<project>/NOTES.md`: the PDF then names a folder on your disk, and
the link works only on a machine that has the same file at the same path. The same has been reported for the VS Code
extension Markdown PDF (https://github.com/yzane/vscode-markdown-pdf/issues/142) and for the gutterpress book builder
(https://github.com/dimm-city/gutterpress/issues/263).

## Commands

- `check PDF [PDF ...]` reads each PDF with a strict parser that accepts one narrow kind of file (see Limits), and reads
  every link target held in a `/URI` entry. It fails a PDF when a target is local (a `file:` link, a Windows drive or UNC
  path, an absolute or `~` path, or a relative path that climbs into a home folder) or when an action can open another
  file (Launch, GoToR, GoToE, ImportData, SubmitForm, Thread, Sound, Movie, Rendition). It cross-checks its own reading
  with poppler's `pdfinfo -url`, and fails when `pdfinfo` cannot run, reports any error, or finds more local targets than
  its own reading. It prints one JSON report, which gives for each PDF the number of link targets and how many are local,
  of which kinds, without the targets themselves.
- `fix IN.pdf OUT.pdf RECORD.json EXPECTED_COUNT` rewrites each `file://` link as a relative link of exactly the same byte
  length (`./` padding, then the path from the PDF's folder or the file name, then the query and fragment), so no object
  moves and the cross-reference table stays valid. It refuses to overwrite files. It refuses a PDF it cannot read fully, a
  link it cannot rewrite exactly, and links to two different files that would become the same link. It fails unless
  exactly `EXPECTED_COUNT` links change, checks that no byte outside the rewritten links changed, re-checks the result and
  writes a record.
- `vocabulary` prints the fixed words the report may use.

A PDF that the parser does not fully accept, or that `pdfinfo` reports an error for, is reported `incomplete`, which also
fails.

## Limits

- It accepts one narrow kind of file: a single revision with a classic cross-reference table and direct stream lengths.
  The first version read every one of 117 PDFs printed by Chromium (Producer Skia/PDF m149 to m155) that it was checked
  against; the tests use synthetic PDFs. PDFs that use object or cross-reference streams, incremental updates, encryption
  or indirect stream lengths are reported `incomplete`.
- It also reports `incomplete` when `pdfinfo` reports an error that has nothing to do with links, such as an annotation
  without a rectangle.
- It reads link targets and action types only. It does not inspect JavaScript, metadata, embedded files or page text, such
  as the words of a link, and it does not classify a link's query or fragment. A relative link that leaves the PDF's
  folder without entering a home folder, such as `../other/NOTES.md`, passes.
- `fix` rewrites only `file://` links held in direct literal strings with no escapes but `\(` and `\)`. When the padding
  is odd it adds an empty fragment `#` to a link that has none, and refuses a link that already has a fragment; whether
  every PDF viewer follows such a link has not been established.
- `fix` writes the new PDF and its record as two files, one after the other, so an interruption can leave the PDF without
  its record.
- It is not a general PDF sanitiser; use a metadata tool and your own review for the rest of the file.

## Alternatives

- **Fix it before printing.** Drop or rewrite relative links in the HTML before the browser prints it. gutterpress does
  this in its PDF builds since 0.10.9: it drops the `href` of each relative link and keeps the text, leaves `#anchor`, web
  and `mailto:` links as they are, and warns with the file, line and target (issue #263).
- **Edit the PDF with a general library.** pikepdf maps a PDF's dictionaries, arrays and streams directly to Python types;
  pypdf can read and create annotations; PyMuPDF can read, write and annotate PDFs; qpdf's QDF mode makes a PDF editable,
  with some restrictions, in an ordinary text editor, and if the edits are kept within certain constraints its fix-qdf
  program can restore the file to a correct state, recomputing parts of it.
- **Check other actions.** veraPDF's rules for PDF/A-2 and PDF/A-3 forbid Launch and several other actions (they allow URI
  and GoToR); Didier Stevens' `pdfid` counts risky keywords for triage.

What this tool adds is narrow: a standard-library check that fails a PDF it cannot read, or that poppler reports an error
for, and is cross-checked by poppler; and a repair that changes no byte outside the rewritten links.

## Changes in the version of 23 December 2026

- **`fix` keeps subfolders.** A link to a file below the PDF's folder keeps its path from there. Before, `docs/NOTES.md`
  became `NOTES.md`, which led nowhere, and the check passed.
- `fix` refuses links to two different files that would become the same link; the same path on two computers
  (`file://HOST/`) is two files.
- `fix` names the links that led to files outside the PDF's folder, on the terminal and in the record
  (`links_that_led_elsewhere`), as they may lead nowhere now.
- `fix` refuses a link with a slash written as `%2F`. Before, such a link kept the names of its folders, and the check
  passed. It also refuses a link that ends in `.` or `..`, which would lead to a folder.
- `fix` accepts names with escaped brackets, such as `Report (final).pdf`. One such name used to block the whole PDF.
- When `fix` refuses a link, it names the link.
- `fix` refuses a record that has the new PDF's name, or whose folder does not exist, before it writes the PDF.
- `check` names `pdfinfo` when it cannot run it. **The fixed words of that reason have changed**, in case a program of
  yours reads them.
- `check` reads web links written in raw UTF-8 that it used to report as `incomplete`.

## Tests

```text
python3 -m unittest discover -s tests
```

50 tests on synthetic PDFs, writing only into temporary folders.

## Review status

The first version: an OpenAI GPT-6 model's independent review in October 2026 found one defect; a GPT-6.1 model's
re-check found it fixed. Before release, Gemini 4 Neon, a model of Google, read the changes in this version without
running them, and then the mends that followed from its reading. Its last points were mended after that and not read
again. The changes were tried on synthetic PDFs, not on a new print from Chromium.

## AI assistance

Written with AI assistance (Anthropic Claude Opus 5.5 in Claude Code; the changes of 23 December 2026 with Claude Opus
5.6).

## Licence

Code under the MIT licence, documentation under CC BY 4.0; see `LICENSE.md`.
