# DocGenome auto-labeling pipeline (upstream repo: Alpha-Innovator/DocParser)
# with the fixes found during the 2026-07 feasibility test.
#
# Build:  docker build -t bench-docgenome benchmark/docker/docgenome
# Run:    docker run --rm -v <paper_source_dir>:/paper bench-docgenome
#         (annotations land in <paper_source_dir>/output/result)

FROM texlive/texlive:latest

RUN apt-get update && apt-get install -y --no-install-recommends \
    poppler-utils fonts-dejavu-core git && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

ARG DOCGENOME_REF=f0e3ee44a3e904a9e4b09d26fdf846bc79513031
RUN git clone https://github.com/Alpha-Innovator/DocParser /opt/DocGenome && \
    git -C /opt/DocGenome checkout "$DOCGENOME_REF"

# setup.py declares the vendored arxiv_cleaner as a (nonexistent) PyPI package
# and omits loguru, so the dependencies are installed explicitly and the
# package itself with --no-deps. Python is pinned: numpy 1.24 has no wheels
# past 3.11.
RUN uv venv --python 3.10 /opt/venv && \
    uv pip install --python /opt/venv/bin/python \
        arxiv==1.4.8 graphviz==0.20.1 matplotlib==3.7.1 numpy==1.24.3 \
        pdf2image==1.16.3 "pdfminer.six==20221105" Pillow==10.1.0 \
        pyparsing==3.1.1 scikit_image==0.19.3 tqdm==4.66.1 texsoup loguru && \
    uv pip install --python /opt/venv/bin/python --no-deps -e /opt/DocGenome

# The bench runs this image as the host user: uv's Python is under /root,
# and DocGenome writes vrdu_debug.log to the working directory.
RUN chmod a+rx /root && chmod 1777 /workdir

COPY run.sh /opt/run.sh
ENTRYPOINT ["bash", "/opt/run.sh"]
