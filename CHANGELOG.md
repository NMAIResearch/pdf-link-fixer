# Changes

What to do or to know after an update, newest first.

## 1 January 2027

- `check` passes only the kinds of link that are known to lead to no place on a computer: `http`, `https`, `ftp`, `mailto`,
  `tel`, `doi`, `urn` and `swh` addresses, places in the PDF itself, and relative links without `..`. Every other link fails.
  Before, a `file://` link with a space before it passed, and so did a link for another program that names your folders, such
  as `vscode://file/home/<you>/NOTES.md`. Check a PDF again if it may hold such a link.
- Harmless links of other kinds fail now too, such as `zotero://select/items/1` or `../other/NOTES.md`. Look at the link, then
  allow it with `--allow`, in `check` and in `fix`.
- `fix` refuses every link that `check` fails and that it cannot rewrite. Before, it left some in the copy without a word. It
  also refuses a `file://` link with a space at an end or a control character, and a link to a folder outside the PDF's.
- When `fix` refuses a link, it gives the page and the kind, no longer the last part of the path, which could be a name.
- The report of `check` has two new fixed words for kinds, `link of another kind` and `path with ..`.
- `missing_links.py` sees a link that goes over two lines of a quotation, the definition of a link whose label goes over two
  lines, and an HTML link without quotation marks whose address holds a `=`. Before, it overlooked them, or cut the address.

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
