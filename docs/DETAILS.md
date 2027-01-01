# PDF link fixer: full reference

This page holds full requirements, command rules, path behaviour, limits, and alternatives detail for PDF link fixer. For the overview and quick commands, see [README.md](../README.md).

## Requirements

- Python 3, standard library only.
- poppler 21.11 or newer, for `pdfinfo -url`; the tests also use `pdftotext`. Debian, Ubuntu and Fedora: the package `poppler-utils`. Homebrew: `brew install poppler`.

Tested on Linux with Python 3.10 to 3.15 and poppler 26.08.0. Not tried on Windows or macOS. On Windows `fix` probably keeps only the file name of every link.

## The problem with local links

When Chromium prints a page to PDF, it makes relative links absolute ([Puppeteer issue 3682](https://github.com/puppeteer/puppeteer/issues/3682)). For a page opened from a local HTML file, a Markdown link such as `NOTES.md` can end up in the PDF as `file:///home/<you>/<project>/NOTES.md`: the PDF then names a folder on your disk, and the link works only on a machine that has the same file at the same path. The same has been reported for the VS Code extension [Markdown PDF](https://github.com/yzane/vscode-markdown-pdf/issues/142) and for the [gutterpress](https://github.com/dimm-city/gutterpress/issues/263) book builder.

## Lost links and path rules

Run `missing_links.py` on Markdown, or HTML if its name ends in `.html` or `.htm`. If the program and your files lie in different folders, give their paths and quote paths containing spaces:

```text
python3 /path/to/missing_links.py "my paper.md" "my paper.pdf"
```

Every `http`, `https` and `mailto` address linked in the text must appear as a link in the PDF in at least as many places. Exit status: 0 nothing is missing, 1 something is, 2 the two could not be compared.

For `pdf_relative_links.py`, if a link fails, `check` says on which page and of which kind it is. To see the links themselves, run `pdfinfo -url paper.pdf`; it does not show a bookmark or a link outside the pages, whereas `grep -a /URI paper.pdf` does. Both lists show your folder names, so do not share them.

Run `fix` while the PDF lies beside its files, and keep the new PDF in the same folder:

```text
cd /folder/of/the/pdf
python3 /path/to/pdf_relative_links.py fix paper.pdf paper.fixed.pdf fix-record.json 2
python3 /path/to/pdf_relative_links.py check paper.fixed.pdf
```

A link to a file below that folder keeps its path from there (`docs/NOTES.md`), so subfolder names stay in the PDF. A link to any other file, or to one on another computer, keeps only the file name, and `fix` names those links: put each file beside the PDF or change the link before printing. If another file of that name already lies there, the link opens that one.

Any link the tool does not know to be safe fails too, such as `zotero://select/items/1` for another program, or a link with `..`. Look at the link; if it may stay, allow it written exactly as it stands in the PDF (`fix` takes the same `--allow` option, always before the file names):

```text
python3 pdf_relative_links.py check --allow "zotero://select/items/1" paper.pdf
```

If `fix` refuses a link, it gives the page, or says that the link is a bookmark or stands outside the pages. Change or remove that link in the HTML or Markdown and print again. A link with a section mark (`NOTES.md#part2`) is refused for about half of all folder paths because the new link must match the exact byte length of the old one; without the mark it goes through.

Exit status: 0 when every PDF passes (or a fix succeeds), 1 when a check fails or a fix is refused, 2 on an unexpected error (printing only the error's class). A pass means every link has one of the shapes listed under Commands, or was allowed by you, and no action opens another file. It does not mean every link leads somewhere, nor that no folder is named in one (see More limits). The report names PDFs as given on the command line; the fix record names them by file name and lists what is kept of each link. Review both before sharing them.

## Commands of `pdf_relative_links.py`

- `check [--allow LINK ...] PDF [PDF ...]` reads each PDF with a strict parser accepting one narrow kind of file, and reads every link target held in a `/URI` entry. A link passes only if the whole of it has one of these shapes:
  - an `http`, `https` or `ftp` address whose computer has a name with a dot, such as `example.org`, and not one kept for local networks or tests, such as `.local` or `.test`;
  - a `mailto`, `tel`, `doi`, `urn` or `swh` address in its basic form;
  - a place in the PDF itself, or a relative link down from the PDF's folder, by names that can be seen: without `..`, without a slash behind its `?` or `#`, and not into a folder in `home`, `Users`, `root` or `Documents and Settings`.

  Every other link is stopped: it counts as local and fails the PDF until you allow it. Two sorts are refused even then: a link that cannot be read (for example because it holds signs that cannot be seen), and a link in which the tool recognises a place on a disk. It reads a link to the end first, with all its `%` codes and wide letters, and recognises `file:`, a Windows drive, a UNC path, an absolute path (`//name/...` too), `~/`, `~name`, and what lies in a folder called `home`, `Users`, `root` or `Documents and Settings` (also in an address for another program, as in `vscode://file/home/<you>/NOTES.md`, or behind a local-network host name).

  This list is what the tool knows, and it can grow. A PDF also fails when an action can open another file (`Launch`, `GoToR`, `GoToE`, `ImportData`, `SubmitForm`, `Thread`, `Sound`, `Movie`, `Rendition`). It cross-checks its own reading with poppler's `pdfinfo -url`, failing when `pdfinfo` cannot run, reports any error, or finds more local targets than its own reading. It prints one JSON report giving each PDF's link target count and local target counts by kind, without printing the targets themselves; failing pages stand in one line on error output.
- `fix [--allow LINK ...] IN.pdf OUT.pdf RECORD.json EXPECTED_COUNT` rewrites each `file://` link as a relative link of the same byte length (`./` padding, then the path from the PDF's folder or the file name, then the query and fragment), so no object moves and the cross-reference table stays valid. It refuses to overwrite files, refuses a PDF it cannot read fully, refuses every other link `check` would fail, refuses a link it cannot rewrite exactly or that `check` would fail in its new form, refuses a link to a folder outside the PDF's, refuses a link whose file is not on this computer and has no ending such as `.md` (because it could be a folder), and refuses links to two different files that would become the same link. It fails unless exactly `EXPECTED_COUNT` links change, checks that no byte outside the rewritten links changed, re-checks the result and writes a record.
- `vocabulary` prints the fixed words the report may use.

A PDF that the parser does not fully accept, or that `pdfinfo` reports an error for, is reported `incomplete`, which also fails.

## More limits

### `missing_links.py`

- Compares addresses, not places: a link on the wrong words passes, and a link running over two lines counts twice in the PDF, which can hide the loss of another link to the same address.
- Reads Markdown by rules of its own rather than a full parser. On 288 real texts with 216 links it found every link pandoc found, and one more. In doubt it reads extra links (indented or unclosed code, or an HTML link Markdown itself would reject). A badly broken text can still hide a link, and so can a list directly under an HTML table. In HTML it overlooks addresses starting with `//`, a page's `<base>`, and links inside SVG pictures.
- Reports counts and line numbers of web addresses skipped in code, comments or top settings; bare URLs are not counted. Does not open URLs, prints your text's web addresses, and only counts file links.
- Tried on the PDFs of 14 NMAI Research papers printed by Chromium, not on PDFs from LaTeX or Word.

### `pdf_relative_links.py`

- Accepts only a single revision with a classic cross-reference table and direct stream lengths; object or cross-reference streams, incremental updates, encryption, indirect stream lengths, or unrelated `pdfinfo` errors (such as an annotation without a rectangle) report `incomplete`.
- Tried on synthetic PDFs and on the 91 different PDFs that NMAI Research has published, at least 86 of them printed by Chromium.
- Reads link targets and action types only (no JavaScript, metadata, embedded files and their names, or page text).
- Does not look into an address that passes: `https://example.org/?file=/home/<you>/NOTES.md` and `mailto:a@example.org?subject=/home/<you>/` pass, and so does such a path behind a `tel`, `doi`, `urn` or `swh` address. If the PDF sets a web address as its base, its relative links are web addresses, whatever they hold.
- A relative link shows the names of the folders on its way, and passes: `clients/<name>/a.md`. `home/j.smith` passes too, because its last name looks like a file.
- **Look before you allow a link.** An address for another program, or a link with `..`, can name a folder that the tool does not know as a place on a disk, such as `/srv/<name>/`, `/Volumes/<disk>/` or `/mnt/`. Under a base that is no web address, the base, the link and both together each have to be allowed.
- Judges a link by its shape, not by what it does, so it stops harmless links too. Most pass once allowed, such as `page.html#part/b`, `home/images/a.png`, a web address with numbers or letters such as `ü` for a computer's name, and a file name with a sign such as `…` or `§`. (Letters and digits of every script, dashes and quotation marks pass.)
- Some harmless links are refused for good because they look like a place on a disk: `//example.org/page` (write it with `https:`), an address such as `slack://app/home/messages`, and a web address with a line break in it.
- `fix` rewrites only `file://` direct literal strings with no escapes except `\(` and `\)`. On odd padding it adds an empty `#` fragment to a link with none (viewer support unverified) and refuses links that already have a fragment.
- `fix` keeps the last part of a link's path as a file name; if that is a non-existent folder with a dot in its name (such as `j.smith`), that name stays in the PDF.
- `fix` writes the new PDF and record sequentially, so an interruption can leave the PDF without its record.
- Not a general PDF sanitiser; use a metadata tool and manual review for the rest.

## Alternatives detail

- **For lost links:** a short search on 25 December 2026 found no other tool comparing a text with its PDF. [markdown-link-check](https://github.com/tcort/markdown-link-check) and [lychee](https://github.com/lycheeverse/lychee) test whether addresses in a text work; [pdfx](https://github.com/metachris/pdfx) extracts PDF references.
- **Fix before printing:** drop or rewrite relative links in HTML before the browser prints it. gutterpress does this in its PDF builds since 0.10.9: it drops the `href` of each relative link and keeps the text, leaves `#anchor`, web and `mailto:` links as they are, and warns with the file, line and target (issue 263).
- **Edit the PDF with a general library:** `pikepdf` maps a PDF's dictionaries, arrays and streams directly to Python types; `pypdf` reads and creates annotations; `PyMuPDF` reads, writes and annotates PDFs; `qpdf`'s QDF mode makes a PDF editable (with restrictions) in a text editor and `fix-qdf` restores it within constraints.
- **Check other actions:** `veraPDF`'s rules for PDF/A-2 and PDF/A-3 forbid `Launch` and several other actions (allowing `URI` and `GoToR`); Didier Stevens' `pdfid` counts risky keywords for triage.
