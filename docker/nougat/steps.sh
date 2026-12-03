#!/bin/bash
# Compile the paper at /paper and split the engrafo-derived markdown into
# per-page .mmd files under /paper/nougat/pages/main/. Called by run.sh under
# the run timeout; $1 is the main tex file name. Expects the LaTeXML HTML at
# /paper/engrafo-out/index.html, produced by the bench-engrafo
# container that the host runs first.
set -eu
main_tex=$1
cd /paper

out=/paper/nougat
rm -rf "$out"
mkdir -p "$out/html" "$out/pdfs" "$out/figures"

cp /paper/engrafo-out/index.html "$out/html/main.html"

# -f continues past recoverable TeX errors; the cp fails when no PDF came out.
latexmk -pdf -interaction=nonstopmode -f "$main_tex" || true
cp "${main_tex%.tex}.pdf" "$out/pdfs/main.pdf"

# Figure JSONs are produced on demand via PDFFIGURES_PATH into --figure.
/opt/venv/bin/python -m nougat.dataset.split_htmls_to_pages \
    --html "$out/html" --pdfs "$out/pdfs" --out "$out/pages" \
    --markdown "$out/markdown" --figure "$out/figures" \
    --workers 1 --timeout 1200

# split_htmls_to_pages logs per-paper faults instead of failing; no page
# .mmd means the paper did not survive the split.
ls "$out"/pages/main/*.mmd >/dev/null
