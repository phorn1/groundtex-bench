# Nougat's training-data generation pipeline (facebookresearch/nougat,
# nougat.dataset): compiled PDF + LaTeXML HTML -> markdown -> per-page .mmd
# files aligned to the PDF. The HTML comes from the bench-engrafo
# container (the authors' LaTeXML frontend, see nougat issue #10), run by the
# host beforehand into <paper_source_dir>/engrafo-out. pdffigures2 is built
# from source in a separate stage; without its figure JSON the page splitter
# drops all figure/table content.
#
# Build:  docker build -t bench-nougat benchmark/docker/nougat
# Run:    docker run --rm -v <paper_source_dir>:/workdir -w /workdir \
#             bench-engrafo engrafo <main.tex> /workdir/engrafo-out
#         docker run --rm -v <paper_source_dir>:/paper bench-nougat
#         (results land in <paper_source_dir>/nougat)

FROM eclipse-temurin:17-jdk AS pdffigures2
RUN apt-get update && apt-get install -y --no-install-recommends git curl && \
    rm -rf /var/lib/apt/lists/*
RUN curl -fL https://github.com/sbt/sbt/releases/download/v1.9.9/sbt-1.9.9.tgz | \
    tar xz -C /opt
ARG PDFFIGURES2_REF=3d7ad46753d4a315cccd1c2bcab398380e88c534
RUN git clone https://github.com/allenai/pdffigures2 /opt/pdffigures2 && \
    git -C /opt/pdffigures2 checkout "$PDFFIGURES2_REF"
# build.sbt sets assemblyOutputPath to pdffigures2.jar in the repo root.
RUN cd /opt/pdffigures2 && /opt/sbt/bin/sbt assembly && \
    cp /opt/pdffigures2/pdffigures2.jar /opt/pdffigures2.jar

# Debian trixie ships TeX Live 2024 natively for arm64, matching the 2023-24
# paper pool for the compile step.
FROM debian:trixie

# The doc trees are excluded; texlive-full otherwise exceeds the VM disk.
RUN printf 'path-exclude=/usr/share/doc/*\npath-exclude=/usr/share/man/*\npath-exclude=/usr/share/texlive/texmf-dist/doc/*\n' \
        > /etc/dpkg/dpkg.cfg.d/01_nodoc && \
    apt-get update && apt-get install -y --no-install-recommends \
    texlive-full && rm -rf /var/lib/apt/lists/*

RUN apt-get update && apt-get install -y --no-install-recommends \
    default-jre-headless git ca-certificates && rm -rf /var/lib/apt/lists/*

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv

ARG NOUGAT_REF=5a92920d342fb6acf05fc9b594ccb4053dbe8e7a
RUN git clone https://github.com/facebookresearch/nougat /opt/nougat && \
    git -C /opt/nougat checkout "$NOUGAT_REF"

# Editable install: nougat.dataset reads data files (tokenizer.json) from the
# checkout. numpy is capped: transformers 4.38 (nougat's upper pin) predates
# numpy 2. albumentations is pinned to a pure-python release; newer ones pull
# stringzilla, which needs a C toolchain this image lacks.
# torch comes from the CPU wheel index first; the default index resolves
# torch on aarch64 to a CUDA build with the whole nvidia toolchain attached.
# The interpreter lives outside /root so the container runs as the host user.
ENV UV_PYTHON_INSTALL_DIR=/opt/uv-python
RUN uv venv --python 3.11 /opt/venv && \
    uv pip install --python /opt/venv/bin/python \
        torch --index-url https://download.pytorch.org/whl/cpu && \
    uv pip install --python /opt/venv/bin/python "numpy<2" \
        "albumentations==1.3.1" -e "/opt/nougat[dataset]"

COPY --from=pdffigures2 /opt/pdffigures2.jar /opt/pdffigures2.jar
ENV PDFFIGURES_PATH=/opt/pdffigures2.jar

COPY run.sh steps.sh /opt/
ENTRYPOINT ["bash", "/opt/run.sh"]