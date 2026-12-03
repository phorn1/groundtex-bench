# NVpdftex (NVIDIA's instrumented TeX engine, the Éclair/Nemotron-Parse
# ground-truth pipeline): nvtexlive carries the modified pdflatex, nvtexpy
# receives its hook signals and emits per-page flat-layout annotations. The
# entrypoint is the NeMo-Curator launcher, which tolerates per-page
# flat-layout failures (nvtexpy's own nvpdflatex CLI aborts the whole paper
# on the first failing page).
#
# Build:  docker build -t nvtexlive:latest <pinned nvtexlive git URL, see README.md>
#         docker build -t bench-nvpdftex docker/nvpdftex
# Run:    docker run --rm -v <paper_source_dir>:/paper bench-nvpdftex
#         (pages land next to the main tex file as nvpdftex_page_N.*)

FROM nvtexlive:latest

# The launcher renders pages with gs; the nvtexlive image does not ship it.
# git-lfs is needed for the install: nvtexpy's fonts_glyphmap.zip lives in
# LFS, so the GitHub archive tarball carries only a pointer file.
RUN apk add --no-cache ghostscript git git-lfs && git lfs install --system

ARG NVTEXPY_REF=11e00eaeb1223b2ea71903ccdc2430e985aeda8a
RUN pip3 install --no-cache-dir \
    git+https://github.com/NVIDIA/nvtexpy.git@${NVTEXPY_REF}

ARG CURATOR_REF=59013046042bdefdc4088fa89cc11f860663cf97
RUN wget -q -O /opt/process_latex.py \
    https://raw.githubusercontent.com/NVIDIA-NeMo/Curator/${CURATOR_REF}/experimental/nvpdftex/process_latex.py

COPY run.sh /opt/run.sh
ENTRYPOINT ["sh", "/opt/run.sh"]
