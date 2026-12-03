# Engrafo (arxiv-vanity/engrafo), the LaTeXML frontend whose HTML the Nougat
# dataset pipeline consumes. Docker Hub's arxivvanity/engrafo is amd64-only;
# this builds the same upstream Dockerfile natively for the host platform.
# Changes against upstream: buster's apt sources point at archive.debian.org,
# the Node.js 12.20.0 package matches the host architecture, and yarn comes
# from npm because the yarn apt repository key has expired.
#
# Build:  docker build -t bench-engrafo docker/engrafo
# Run:    docker run --rm -v <paper_source_dir>:/workdir -w /workdir \
#             bench-engrafo engrafo <main.tex> /workdir/engrafo-out

FROM debian:buster-20211115

RUN printf 'deb http://archive.debian.org/debian buster main\ndeb http://archive.debian.org/debian-security buster/updates main\n' \
        > /etc/apt/sources.list

RUN apt-get update -qq && apt-get install -qy texlive-full

RUN set -ex \
    && apt-get update -qq \
    && apt-get install -qy \
    curl \
    gnupg2 \
    ca-certificates \
    git-core \
    python3-minimal \
    libarchive-zip-perl libfile-which-perl libimage-size-perl  \
    libio-string-perl libjson-xs-perl libtext-unidecode-perl \
    libparse-recdescent-perl liburi-perl libuuid-tiny-perl libwww-perl \
    libxml2 libxml-libxml-perl libxslt1.1 libxml-libxslt-perl  \
    imagemagick libimage-magick-perl perl-doc build-essential \
    && curl -o nodejs.deb https://deb.nodesource.com/node_12.x/pool/main/n/nodejs/nodejs_12.20.0-deb-1nodesource1_$(dpkg --print-architecture).deb \
    && dpkg -i ./nodejs.deb \
    && rm nodejs.deb \
    && npm install -g yarn@1.22.19 \
    && rm -rf /var/lib/apt/lists/*

RUN mkdir -p /usr/src/latexml
WORKDIR /usr/src/latexml
ENV LATEXML_COMMIT=7fe716a7e8d67958e4005512c0c6f2acf838781a
RUN curl -L https://github.com/brucemiller/LaTeXML/tarball/$LATEXML_COMMIT | tar --strip-components 1 -zxf - \
    && perl Makefile.PL \
    && make \
    && make install

ARG ENGRAFO_REF=cb14a8bbfef4ca331a2e2f528df40468b51265eb
RUN git clone https://github.com/arxiv-vanity/engrafo /app && \
    git -C /app checkout "$ENGRAFO_REF" && \
    cp /app/.docker/policy.xml /etc/ImageMagick-6/policy.xml

WORKDIR /app
RUN yarn install --pure-lockfile && yarn cache clean
ENV PATH="/app/bin:/app/node_modules/.bin:${PATH}"
RUN yarn run build
