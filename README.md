# GroundTeX-Bench

This repository accompanies the paper
[GroundTeX: From Tagged PDF Compilation to Faithful Training Data for Document Parsing](https://arxiv.org/abs/2612.07483).
It holds the
benchmark of the paper: the bench set, the outputs of all pipelines, the
judge reports, and the scripts that produce them. The GroundTeX pipeline
itself is in [groundtex](https://github.com/phorn1/groundtex), the dataset
on [Hugging Face](https://huggingface.co/datasets/piushorn/groundtex).

The benchmark compares five pipelines that extract per-page ground truth from arXiv LaTeX
sources: GroundTeX, DocGenome, Nougat's dataset generator, NVpdftex, and
LaTeX Rainbow v1 with EditTrans's data_maker. An LLM judge checks each
page's Markdown against the PDF page.

The bench set is 50 CC-licensed arXiv papers, 10 per stratum (cs, math,
physics, stat-eess, econ-bio-fin), where all five pipelines succeed.

## Data

- `bench_set.json`: the bench set papers per stratum.
- `papers/<id>/<pipeline>.markdown/<page_no:03d>.mmd`: one Mathpix Markdown
  file per PDF page. A page that the pipeline did not extract has no file.
- `papers/<id>/<pipeline>.validation.json`: the judge report.
- `papers/<id>/groundtex.extraction.json`: GroundTeX's extraction.

The PDFs (`papers/<id>/<pipeline>.pdf`, about 750 MB) are not in the
repository.

## Results

```sh
uv run summarize_validations.py
```

Prints per pipeline the shares of PDF pages that are clean, flagged, and not
extracted, and the issues per 100 judged pages, with 95% bootstrap intervals
over papers.

## Reproduce

Needs Python 3.12+, `uv`, Docker, and a clean GroundTeX checkout at
`../groundtex` (or `GROUNDTEX_ROOT`).

Build the images:

```sh
docker build -t bench-docgenome docker/docgenome
docker build -t bench-nougat docker/nougat
docker build -t bench-engrafo docker/engrafo
docker build -t nvtexlive:latest \
    https://github.com/NVIDIA/nvtexlive.git#6f83ad331ff07991ca87acd6b09aa4263ac956d7
docker build -t bench-nvpdftex docker/nvpdftex
docker build -t bench-rainbow docker/rainbow
```

Rebuild the PDFs and the Markdown of the bench set:

```sh
uv run run_pipelines.py --stage groundtex --bench-set --jobs 8
uv run run_pipelines.py --stage docgenome --bench-set --jobs 4
uv run run_pipelines.py --stage nougat --bench-set --jobs 4
uv run run_pipelines.py --stage nvpdftex --bench-set --jobs 4
uv run run_pipelines.py --stage rainbow --bench-set --jobs 4
(cd ../groundtex && uv run groundtex markdown --all --out-root ../groundtex-bench/papers)
```

`git status papers` then lists each file that differs from the judged one.
The stages download missing e-prints from arXiv to
`.cache/eprints/<id>.tar.gz`. The bench set uses the e-prints of
[secemp9/arxiv-complete](https://huggingface.co/datasets/secemp9/arxiv-complete)
at revision `cee894837962fede5612cccf2a4c7cacf49b4c3a`; arXiv can serve a
later version.

Judge one pipeline of one paper (paid API calls, or `--via-cli` for the
Claude CLI):

```sh
uv run judge.py papers/<id>/<pipeline>.markdown
```

Draw a new bench set from scratch:

```sh
uv run sample_papers.py --from 2023-01 --until 2024-12
uv run harvest_intersection.py --target 10
```

`sample_papers.py` draws a seeded pool of CC-BY, CC-BY-SA, and CC0 papers.
`harvest_intersection.py` runs the stages over the pool in seeded order until
each stratum has `--target` papers where all five pipelines succeed. It is
resumable.

## License

The code is under the [MIT License](LICENSE). The files under `papers/`
derive from arXiv papers under CC BY, CC BY-SA, or CC0, which keep their
own licenses.

## Citation

```bibtex
@misc{horn2026groundtex,
    title = {GroundTeX: From Tagged PDF Compilation to Faithful Training Data for Document Parsing},
    author = {Horn, Pius and Keuper, Janis},
    year = {2026},
    eprint = {2612.07483},
    archivePrefix = {arXiv},
    primaryClass = {cs.CV},
    url = {https://arxiv.org/abs/2612.07483}
}
```

## Acknowledgments

This work has been supported by the German Federal Ministry of Research, Technology and Space (BMFTR) in the program "Forschung an Fachhochschulen in Kooperation mit Unternehmen (FH-Kooperativ)" within the joint project **LLMpraxis** under grant 13FH622KX2.

<p align="center">
  <img src="assets/BMFTR_logo.png" alt="BMFTR logo" width="150" />
  <img src="assets/HAW_logo.png" alt="HAW logo" width="150" />
</p>
