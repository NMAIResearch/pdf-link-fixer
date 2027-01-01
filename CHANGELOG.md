# Changes

What to do or to know after an update, newest first.

## 1 January 2027

- The README now starts with a Summary and links to `docs/DETAILS.md` for full requirements, path rules, command details and limits.
- `check` passes a link only if the whole of it has one of a few shapes: a web or `ftp` address with the full name of a
  computer, a `mailto`, `tel`, `doi`, `urn` or `swh` address, a place in the PDF itself, or a relative link down from the PDF's
  folder. Every other link fails. Before, a `file://` link with a space before it passed, and so did a link for another program
  that names your folders, such as `vscode://file/home/<you>/NOTES.md`. Check a PDF again if it may hold such a link.
- Some harmless links fail now too, such as `zotero://select/items/1`, `../other/NOTES.md`, `http://localhost:8000/` or
  `page.html#part/b`. Look at the link, then allow it with `--allow`, in `check` and in `fix`. A link that holds signs that
  cannot be seen is refused even then, and so is one in which the tool recognises a place on a disk; the README and
  `docs/DETAILS.md` list what it recognises.
- `fix` refuses every link that `check` fails and that it cannot rewrite. Before, it left some in the copy without a word. It
  also refuses a `file://` link with a space at an end or a control character, a link to a folder outside the PDF's, and one
  to a name without an ending, such as `LICENSE`, if that file is not on this computer: it could be a folder. A link with a
  slash behind its `?` or `#`, or one such as `home/images/a.png`, is refused too, as `check` would fail the new link.
- When `check` fails a link or `fix` refuses one, it gives the page and the kind, no longer the last part of the path, which
  could be a name. In `check` this is one line on the error output; the report's fields are as before.
- The report of `check` has three new fixed words for kinds: `link of another kind`, `path with ..` and
  `link that cannot be read`.
- An option behind a file name, or an unknown one, is an error now.
- `missing_links.py` sees links it overlooked or cut: a link that goes over two lines of a quotation, the definition of a link
  whose label goes over two lines, a link around a line that looks like a definition, and an HTML link without quotation marks
  whose address holds a `=`, a quotation mark or a backtick.

## 25 December 2026

- New: `missing_links.py`. `pdf_relative_links.py` is as before.

## 23 December 2026

- `fix` keeps the path of a link to a file below the PDF's folder. Before, `docs/NOTES.md` became `NOTES.md`, which led nowhere,
  and the check passed. A PDF repaired by an older version can hold such links; repair it again from the original.
- `fix` refuses links to two different files that would become the same link, a link with a slash written as `%2F` and a link
  that ends in `.` or `..`. Before, a link with `%2F` kept the names of its folders, and the check passed.
- `fix` names the links that led to files outside the PDF's folder, on the terminal and in the record
  (`links_that_led_elsewhere`), as they may lead nowhere now.
- The fixed words of the reason that `check` gives when it cannot run `pdfinfo` have changed.
- `fix` accepts names with brackets, such as `Report (final).pdf`, and `check` reads web links written in raw UTF-8.
