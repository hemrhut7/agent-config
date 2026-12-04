#!/usr/bin/env python3
"""Convert a Markdown file to an A4 PDF using mistune and headless Google Chrome."""

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path


def render_markdown(md_text: str) -> str:
    try:
        import mistune
        md = mistune.create_markdown(plugins=["table", "strikethrough", "footnotes"])
        return md(md_text)
    except ImportError:
        import markdown
        return markdown.markdown(md_text, extensions=["tables", "fenced_code", "footnotes"])


def build_html(body_html: str, inline_code_inherit: bool = False) -> str:
    code_font = "inherit" if inline_code_inherit else '"DejaVu Sans Mono", "Noto Sans CJK TC", monospace'
    code_size = "inherit" if inline_code_inherit else "9.2pt"

    return f"""<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="utf-8">
<style>
  @page {{
    size: A4;
    margin: 18mm 18mm 18mm 18mm;
  }}
  body {{
    font-family: "Noto Sans CJK TC", "Noto Serif CJK TC", "PingFang TC", "Microsoft JhengHei", sans-serif;
    font-size: 10.5pt;
    line-height: 1.6;
    color: #000000;
    max-width: 100%;
  }}
  h1 {{
    font-size: 19pt;
    color: #000000;
    border-bottom: 2px solid #000000;
    padding-bottom: 6px;
    margin-top: 0;
    margin-bottom: 12px;
  }}
  h2 {{
    font-size: 13.5pt;
    color: #000000;
    margin-top: 18px;
    margin-bottom: 8px;
  }}
  h3 {{
    font-size: 11.5pt;
    color: #000000;
    margin-top: 12px;
    margin-bottom: 6px;
  }}
  p, li {{
    color: #000000;
    margin-top: 4px;
    margin-bottom: 4px;
  }}
  ul, ol {{
    padding-left: 22px;
    margin-top: 4px;
    margin-bottom: 8px;
  }}
  code {{
    font-family: {code_font};
    font-size: {code_size};
    color: #000000;
    background-color: #f6f8fa;
    padding: 1px 5px;
    border-radius: 4px;
    border: 1px solid #d0d7de;
  }}
  pre {{
    background-color: #f6f8fa;
    border: 1px solid #d0d7de;
    border-radius: 4px;
    padding: 10px 12px;
    overflow-x: auto;
    page-break-inside: avoid;
  }}
  pre code {{
    background-color: transparent;
    border: none;
    padding: 0;
  }}
  table {{
    border-collapse: collapse;
    width: 100%;
    margin: 10px 0 12px 0;
    font-size: 9.5pt;
    color: #000000;
    page-break-inside: avoid;
  }}
  th, td {{
    border: 1px solid #888888;
    padding: 6px 10px;
    color: #000000;
  }}
  th {{
    background-color: #f6f8fa;
    font-weight: 600;
  }}
  tr:nth-child(even) td {{
    background-color: #fafbfc;
  }}
  hr {{
    border: none;
    border-top: 1px solid #888888;
    margin: 14px 0;
  }}
</style>
</head>
<body>
{body_html}
</body>
</html>
"""


def main() -> int:
    parser = argparse.ArgumentParser(description="Convert Markdown (.md) to A4 PDF (.pdf)")
    parser.add_argument("input_md", help="Path to input Markdown file")
    parser.add_argument("output_pdf", nargs="?", help="Path to output PDF file (default: <input>.pdf)")
    parser.add_argument(
        "--inline-code-inherit",
        action="store_true",
        help="Use body font-family and font-size for inline code",
    )
    parser.add_argument(
        "--keep-html",
        action="store_true",
        help="Keep intermediate HTML file in .agent_scratchpad/",
    )
    args = parser.parse_args()

    input_path = Path(args.input_md).resolve()
    if not input_path.is_file():
        print(f"Error: Input file not found: {input_path}", file=sys.stderr)
        return 1

    output_path = (
        Path(args.output_pdf).resolve()
        if args.output_pdf
        else input_path.with_suffix(".pdf")
    )
    output_path.parent.mkdir(parents=True, exist_ok=True)

    chrome_bin = shutil.which("google-chrome")
    if not chrome_bin:
        print("Error: google-chrome not found in PATH.", file=sys.stderr)
        return 1

    md_text = input_path.read_text(encoding="utf-8")
    body_html = render_markdown(md_text)
    html = build_html(body_html, inline_code_inherit=args.inline_code_inherit)

    scratch_dir = Path.cwd() / ".agent_scratchpad"
    scratch_dir.mkdir(parents=True, exist_ok=True)
    html_path = scratch_dir / f"{input_path.stem}_mdtopdf.html"
    html_path.write_text(html, encoding="utf-8")

    try:
        cmd = [
            chrome_bin,
            "--headless",
            "--disable-gpu",
            "--no-sandbox",
            "--no-pdf-header-footer",
            f"--print-to-pdf={output_path}",
            str(html_path),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode != 0 or not output_path.is_file():
            print(f"Error: Chrome PDF conversion failed (rc={res.returncode})", file=sys.stderr)
            if res.stderr:
                print(res.stderr, file=sys.stderr)
            return 1

        print(f"Generated PDF: {output_path}")

        pdfinfo_bin = shutil.which("pdfinfo")
        if pdfinfo_bin:
            info = subprocess.run([pdfinfo_bin, str(output_path)], capture_output=True, text=True)
            for line in info.stdout.splitlines():
                if line.startswith(("Pages:", "Page size:")):
                    print(f"  {line}")
    finally:
        if not args.keep_html and html_path.exists():
            os.remove(html_path)

    return 0


if __name__ == "__main__":
    sys.exit(main())
