# LaTeX Rainbow v1 (InsightsNet/texannotate, branch v1) with EditTrans's
# data_maker (Fireblossom/EditTrans), in one image for amd64 and arm64.
# The compilation service is upstream's texcompile/service image rebuilt on
# Debian: TeX Live 2022 (tlnet-final, scheme-full), AutoTeX-Mod on perlbrew
# perl 5.22.4, LaTeXML 0.8.8 on the system perl. Rainbow and data_maker run
# with the Python packages available on 2024-06-14.
#
# Build:  docker build -t bench-rainbow docker/rainbow
# Run:    docker run --rm --init --shm-size 2g -v <dir with <id>.gz>:/paper \
#             -e ARXIV_ID=<id> bench-rainbow
#         (outputs land in <dir>/out)

FROM debian:bookworm

ARG DEBIAN_FRONTEND=noninteractive
RUN apt-get update -qq && apt-get install -qy --no-install-recommends \
    build-essential ca-certificates cpanminus curl fontconfig ghostscript \
    git perl perlbrew python3 wget xz-utils \
    imagemagick \
    libarchive-zip-perl \
    libdb-dev \
    libfile-which-perl \
    libimage-magick-perl \
    libimage-size-perl \
    libio-string-perl \
    libjson-xs-perl \
    libparse-recdescent-perl \
    libtext-unidecode-perl \
    liburi-perl \
    libuuid-tiny-perl \
    libwww-perl \
    libxml-libxml-perl \
    libxml-libxslt-perl \
    libxml2 libxml2-dev \
    libxslt1-dev \
    libxslt1.1 \
    liblocal-lib-perl \
    make \
    && rm -rf /var/lib/apt/lists/*

# install-tl picks the host platform's binaries and links them into
# /usr/local/bin.
ARG TL_REPO=https://ftp.tu-chemnitz.de/pub/tug/historic/systems/texlive/2022/tlnet-final
RUN mkdir /tmp/install-tl \
    && curl -fsSL "$TL_REPO/install-tl-unx.tar.gz" \
       | tar -xz -C /tmp/install-tl --strip-components=1 \
    && printf '%s\n' \
       'selected_scheme scheme-full' \
       'TEXDIR /usr/local/texlive/2022' \
       'tlpdbopt_install_docfiles 0' \
       'tlpdbopt_install_srcfiles 0' \
       'instopt_adjustpath 1' \
       > /tmp/install-tl/profile \
    && perl /tmp/install-tl/install-tl --profile=/tmp/install-tl/profile \
       --repository="$TL_REPO" \
    && rm -rf /tmp/install-tl

# patchperl and the two Configure flags let perl 5.22.4 build with a current
# compiler and libc.
SHELL ["/bin/bash", "-c"]
RUN perlbrew init \
    && perlbrew install-patchperl \
    && perlbrew --notest install perl-5.22.4 \
       -A ccflags=-Wno-error=incompatible-pointer-types \
       -D noextensions=SDBM_File \
    && perlbrew install-cpanm
ARG AUTOTEX_REF=d6665fcf1ebe34734c7a6a24138d241bf91cc800
RUN source ~/perl5/perlbrew/etc/bashrc \
    && perlbrew use perl-5.22.4 \
    && cpanm "https://github.com/Fireblossom/TeX-AutoTeX-Mod.git@${AUTOTEX_REF}"

RUN cpanm --notest BRMILLER/LaTeXML-0.8.8.tar.gz

# ImageMagick policy and limits as in upstream's service image.
RUN perl -pi.bak -e 's/rights="none" pattern="([XE]?PS\d?|PDF)"/rights="read|write" pattern="$1"/g' /etc/ImageMagick-6/policy.xml
RUN perl -pi.bak -e 's/policy domain="resource" name="width" value="(\w+)"/policy domain="resource" name="width" value="126KP"/' /etc/ImageMagick-6/policy.xml
RUN perl -pi.bak -e 's/policy domain="resource" name="height" value="(\w+)"/policy domain="resource" name="height" value="126KP"/' /etc/ImageMagick-6/policy.xml
RUN perl -pi.bak -e 's/policy domain="resource" name="area" value="(\w+)"/policy domain="resource" name="area" value="2GiB"/' /etc/ImageMagick-6/policy.xml
RUN perl -pi.bak -e 's/policy domain="resource" name="disk" value="(\w+)"/policy domain="resource" name="disk" value="8GiB"/' /etc/ImageMagick-6/policy.xml
RUN perl -pi.bak -e 's/policy domain="resource" name="memory" value="(\w+)"/policy domain="resource" name="memory" value="2GiB"/' /etc/ImageMagick-6/policy.xml
RUN perl -pi.bak -e 's/policy domain="resource" name="map" value="(\w+)"/policy domain="resource" name="map" value="2GiB"/' /etc/ImageMagick-6/policy.xml

COPY --from=ghcr.io/astral-sh/uv:latest /uv /usr/local/bin/uv
ARG PYTHON_DATE=2024-06-14T00:00:00Z

ARG TEXANNOTATE_REF=5d35694edb675d848ac89d621129c91f934f6656
RUN git clone -q https://github.com/InsightsNet/texannotate.git /opt/texannotate \
    && git -C /opt/texannotate checkout -q "$TEXANNOTATE_REF"
# service_config.ini names the amd64 binary directory.
RUN cd /opt/texannotate/texcompile/service \
    && uv pip install --system --break-system-packages --exclude-newer "$PYTHON_DATE" \
       -r requirements.txt \
    && sed -i "s#/bin/x86_64-linux#/bin/$(uname -m)-linux#" service_config.ini

ARG EDITTRANS_REF=c03cdb7271676f84ffdb4ab2200908acecfaa4d0
RUN git clone -q --filter=blob:none --no-checkout \
       https://github.com/Fireblossom/EditTrans.git /opt/EditTrans \
    && git -C /opt/EditTrans sparse-checkout set --no-cone /data/data_maker.py /data/helpers/ \
    && git -C /opt/EditTrans checkout -q "$EDITTRANS_REF"

# Debian's python3 is 3.11. pypandoc-binary bundles the pandoc that
# data_maker's Markdown tables use.
ARG PYLATEXENC_REF=064950cdbc6255561b3eb58f827204dc8863c0b5
RUN uv venv -q --python /usr/bin/python3 /opt/venv \
    && uv pip install --python /opt/venv/bin/python --exclude-newer "$PYTHON_DATE" \
       "pylatexenc @ git+https://github.com/phfaist/pylatexenc@${PYLATEXENC_REF}" \
       beautifulsoup4 chardet colorama docker htmlmin matplotlib numpy pandas \
       pdfplumber pymupdf pypandoc-binary requests spacy typing-extensions \
       unidecode

# generate_rainbow_colors creates data/ and caches the color list there.
WORKDIR /opt/texannotate
RUN /opt/venv/bin/python -c \
    "from texannotate.color_annotation import generate_rainbow_colors; generate_rainbow_colors()"

# Rainbow's first-run bootstrap (utils/pkgcommand.py) fetches these from
# master; here they come from pinned commits. LaTeX-Workshop's dev/pyintel
# goes flat into utils/pyintel, its data/ into data/; TeXstudio's
# completion files go to data/texstudio/completion.
ARG LATEX_WORKSHOP_REF=280452b3827a463dae07a40e045ee6354e5f61a7
RUN git init -q /tmp/latex-workshop \
    && cd /tmp/latex-workshop \
    && git remote add origin https://github.com/James-Yu/LaTeX-Workshop.git \
    && git config core.sparsecheckout true \
    && printf '%s\n' 'dev/pyintel/*' 'data/*' > .git/info/sparse-checkout \
    && git fetch -q --depth=1 origin "$LATEX_WORKSHOP_REF" \
    && git checkout -q FETCH_HEAD \
    && mkdir -p /opt/texannotate/utils/pyintel \
    && cp dev/pyintel/* /opt/texannotate/utils/pyintel/ \
    && cp -r data/. /opt/texannotate/data/ \
    && rm -rf /tmp/latex-workshop
ARG TEXSTUDIO_REF=81306ec1818eb53fcf50294270bf7db07fa282d7
RUN mkdir -p data/texstudio \
    && cd data/texstudio \
    && git init -q \
    && git remote add origin https://github.com/texstudio-org/texstudio.git \
    && git config core.sparsecheckout true \
    && echo 'completion/*' > .git/info/sparse-checkout \
    && git fetch -q --depth=1 origin "$TEXSTUDIO_REF" \
    && git checkout -q FETCH_HEAD
# The original host of unimathsymbols.txt is gone; the archived copy is
# checked against its sha256.
ARG UNIMATHSYMBOLS_URL=https://web.archive.org/web/20250725034446id_/https://milde.users.sourceforge.net/LUCR/Math/data/unimathsymbols.txt
RUN curl -fsSL "$UNIMATHSYMBOLS_URL" -o /tmp/unimathsymbols \
    && (gzip -dc /tmp/unimathsymbols 2>/dev/null || cat /tmp/unimathsymbols) \
       > data/unimathsymbols.txt \
    && echo "ed310b43f2b4e5cae8b53fce7443e429d4e826c01f90c59d709af07e6806c3a9  data/unimathsymbols.txt" \
       | sha256sum -c - \
    && rm /tmp/unimathsymbols
RUN /opt/venv/bin/python -c "from utils import pkgcommand; pkgcommand.run()"

ENV MAGICK_DISK_LIMIT=2GiB
ENV MAGICK_MEMORY_LIMIT=512MiB
ENV MAGICK_MAP_LIMIT=1GiB
ENV MAGICK_TIME_LIMIT=900
ENV MAGICK_TMPDIR=/dev/shm
ENV TMPDIR=/dev/shm

COPY run.sh /opt/run.sh
COPY annotate.py /opt/annotate.py
ENTRYPOINT ["bash", "/opt/run.sh"]
