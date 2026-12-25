# Changes

What to do or to know after an update, newest first.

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
