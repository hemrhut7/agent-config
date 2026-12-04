---
name: md-to-pdf
description: Convert Markdown (.md) files into clean, A4-formatted PDF documents using Python mistune and headless Google Chrome, with Traditional Chinese (CJK) font support, crisp tables, and pure black typography. Use this skill whenever the user wants to convert a Markdown file to PDF, export a .md report/document to .pdf, or render Markdown with Chinese fonts into an A4 PDF, even if they don't mention Chrome or mistune.
---

# Markdown to PDF (`md-to-pdf`)

Convert `.md` files into publication-ready A4 PDFs using `mistune` + `google-chrome --headless`, preserving CJK typography, tables, footnotes, and code styling.

## Prerequisites & Environment

- **Python**: Prefer `.venv/bin/python -u` if `.venv` exists, otherwise `python3 -u`.
- **Required Python package**: `mistune` (with `table`, `strikethrough`, `footnotes` plugins) — or falls back to `markdown` (`tables`, `fenced_code`, `footnotes`) if `mistune` is not installed.
- **System binaries**: `google-chrome` and `pdfinfo` (from `poppler-utils`).
- **Temporary files**: Intermediate HTML files MUST be placed in `.agent_scratchpad/` inside the project root (never `/tmp`).

## Quick Conversion Workflow

Run the bundled script [`scripts/md_to_pdf.py`](scripts/md_to_pdf.py):

```bash
python3 -u .agents/skills/md-to-pdf/scripts/md_to_pdf.py <input.md> [output.pdf]
```

*(If `.venv/bin/python` exists in the workspace, use `.venv/bin/python -u` instead of `python3 -u`.)*

### Options

- `[output.pdf]`: Optional output path. Defaults to `<input_stem>.pdf` in the same directory as `<input.md>`.
- `--inline-code-inherit`: Render inline `` `code` `` using the same font family and size as body text (`inherit`) instead of monospace.
- `--keep-html`: Keep the intermediate `.agent_scratchpad/<stem>_mdtopdf.html` file after conversion for inspection.

## What the Script Does

1. **Markdown → Styled HTML**:
   - Parses the input `.md` using `mistune.create_markdown(plugins=["table", "strikethrough", "footnotes"])`.
   - Applies an A4 print stylesheet (`@page { size: A4; margin: 18mm; }`) with:
     - Body font: `"Noto Sans CJK TC", "Noto Serif CJK TC", "PingFang TC", "Microsoft JhengHei", sans-serif` (`10.5pt`, line-height `1.6`).
     - Inline code font: `"DejaVu Sans Mono", "Noto Sans CJK TC", monospace` (`9.2pt`, `#f6f8fa` background, `#d0d7de` border).
     - Pure black text (`#000000`) across headings, body, lists, tables, and code.
     - Table page-break protection (`page-break-inside: avoid`) and subtle alternating row shading.
   - Writes HTML to `.agent_scratchpad/<stem>_mdtopdf.html`.

2. **HTML → A4 PDF**:
   - Runs:
     ```bash
     google-chrome --headless --disable-gpu --no-sandbox --no-pdf-header-footer --print-to-pdf=<output.pdf> <html_path>
     ```
   - `--no-pdf-header-footer` removes browser default header/footer (date, URL, page numbers).

3. **Verification & Cleanup**:
   - Runs `pdfinfo <output.pdf>` to verify page count and A4 dimensions (`594.96 x 841.92 pts`).
   - Deletes the intermediate HTML file from `.agent_scratchpad/` (unless `--keep-html` is passed).

## Customization Notes

- **Alternative installed fonts** (check via `fc-list : family`):
  - CJK body: `Noto Sans CJK TC`, `Noto Serif CJK TC`
  - Monospace: `DejaVu Sans Mono`, `Ubuntu Mono`, `Liberation Mono`, `Noto Sans Mono`, `Noto Sans Mono CJK TC`
- If custom CSS tweaks are needed for a one-off document, run with `--keep-html`, adjust the CSS in `.agent_scratchpad/<stem>_mdtopdf.html`, and re-run `google-chrome --headless --disable-gpu --no-sandbox --no-pdf-header-footer --print-to-pdf=<output.pdf> <html_path>`.
