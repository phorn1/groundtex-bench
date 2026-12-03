"""Run LaTeX Rainbow v1 and EditTrans's data_maker on one arXiv e-print.

The annotation replays main_multiprocess.annotate of texannotate v1 call
for call against the compilation service on port 8000, without its debug
archive of the annotated source. Temporary directories go to TMPDIR,
which the image sets to /dev/shm. data_maker then runs with its olmOCR
settings: Markdown tables, tables and captions in page order.

Writes to the output directory: <id>.pdf (the third compile, with the
annotation colors set to black), <id>_data.csv, <id>_toc.csv, and
olmocr/mmd/<id>_<page_index>.mmd with a 0-based page_index.

Usage: python annotate.py <id>.gz <output dir>
"""

import gzip
import sys
import tarfile
import tempfile
from pathlib import Path

import fitz
from data_maker import DatasetMaker
from pdfextract.export_annotation import export_annotation
from pdfextract.pdf_extract import pdf_extract
from texannotate.annotate_file import annotate_file
from texannotate.color_annotation import ColorAnnotation
from texcompile.client import compile_pdf_return_bytes
from utils.utils import find_latex_file, postprocess_latex, preprocess_latex, tup2str

PORT = 8000


def unpack(eprint: Path, td: str) -> None:
    """Extract a tar.gz e-print, or write a gzipped single file as main.tex."""
    try:
        with tarfile.open(eprint, "r:gz") as tar:
            tar.extractall(td)
    except tarfile.ReadError:
        with gzip.open(eprint, "rb") as gz:
            Path(td, "main.tex").write_bytes(gz.read())


def main() -> None:
    eprint, output = Path(sys.argv[1]), Path(sys.argv[2])
    output.mkdir(parents=True, exist_ok=True)
    stem = eprint.stem

    with tempfile.TemporaryDirectory() as td:
        unpack(eprint, td)
        preprocess_latex(td)
        basename, pdf_bytes = compile_pdf_return_bytes(sources_dir=td, port=PORT)
        shapes, tokens = pdf_extract(pdf_bytes)
        color_dict = ColorAnnotation()
        for rect in shapes:
            color_dict.add_existing_color(tup2str(rect["stroking_color"]))
        for token in tokens:
            color_dict.add_existing_color(token["color"])

    with tempfile.TemporaryDirectory() as td:
        unpack(eprint, td)
        tex_file = find_latex_file(Path(basename).stem, basepath=td)
        color_dict.extract_defs(tex_file, td, PORT)
        annotate_file(tex_file, color_dict, latex_context=None, basepath=td)
        postprocess_latex(tex_file)
        basename, pdf_bytes = compile_pdf_return_bytes(sources_dir=td, port=PORT)
        shapes, tokens = pdf_extract(pdf_bytes)
        color_dict.run_standardize_tex()
    df_toc, df_data = export_annotation(shapes, tokens, color_dict)
    df_toc.to_csv(output / f"{stem}_toc.csv", sep="\t")
    df_data.to_csv(output / f"{stem}_data.csv", sep="\t")

    with tempfile.TemporaryDirectory() as td:
        color_dict = ColorAnnotation()
        color_dict.black = True
        unpack(eprint, td)
        tex_file = find_latex_file(Path(basename).stem, basepath=td)
        annotate_file(tex_file, color_dict, latex_context=None, basepath=td)
        postprocess_latex(tex_file)
        basename, pdf_bytes = compile_pdf_return_bytes(sources_dir=td, port=PORT)
        with fitz.open("pdf", pdf_bytes) as doc:
            doc.save(output / f"{stem}.pdf")

    markdown = output / "olmocr"
    markdown.mkdir(exist_ok=True)
    DatasetMaker("md", "middle", "middle").process_file(output / f"{stem}.pdf", markdown)


if __name__ == "__main__":
    main()
