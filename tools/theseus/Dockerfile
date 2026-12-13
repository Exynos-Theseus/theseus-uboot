# SPDX-License-Identifier: GPL-2.0-or-later
# Copyright (C) 2026 Wilson Ying <wilson@exynos-theseus.org>
#
# Exynos Theseus: build environment for the Theseus U-Boot configurations.
#
# Every input is pinned, so that the same source gives the same binary:
#   - the base image by digest (ubuntu:24.04, linux/arm64 manifest);
#   - every apt package by the Ubuntu snapshot service at one point in time,
#     which gives arm-linux-gnueabihf-gcc 13.3.0-6ubuntu2~24.04.1.
# tools/theseus/build.sh also fixes SOURCE_DATE_EPOCH, TZ and the locale.

ARG BASE_IMAGE=ubuntu:24.04@sha256:c92376659a7f14cc1f51615d73c9f4b7d8e18d59f370e02b4ed683ab4485c66c
FROM ${BASE_IMAGE}
ARG UBUNTU_SNAPSHOT=20261111T000000Z
ARG BUILDER_UID=1000

# Only the snapshot is used as a source.  snapshot.ubuntu.com redirects to
# https, and the base image has no CA certificates: certificate checks are
# switched off only to install ca-certificates from the snapshot (apt still
# checks the GPG-signed InRelease), and switched on again right after.
RUN set -eux; \
    rm -f /etc/apt/sources.list.d/ubuntu.sources /etc/apt/sources.list; \
    printf 'Types: deb\nURIs: http://snapshot.ubuntu.com/ubuntu/%s/\nSuites: noble noble-updates noble-security\nComponents: main universe\nSigned-By: /usr/share/keyrings/ubuntu-archive-keyring.gpg\n' \
        "${UBUNTU_SNAPSHOT}" > /etc/apt/sources.list.d/snapshot.sources; \
    printf 'Acquire::Retries "10";\nAcquire::Queue-Mode "access";\nAcquire::http::Timeout "120";\nAcquire::https::Timeout "120";\nAPT::Install-Recommends "false";\n' > /etc/apt/apt.conf.d/90theseus; \
    echo 'Acquire::https::Verify-Peer "false";' > /etc/apt/apt.conf.d/99bootstrap-insecure; \
    apt-get update; \
    DEBIAN_FRONTEND=noninteractive apt-get install -y ca-certificates; \
    rm /etc/apt/apt.conf.d/99bootstrap-insecure; \
    apt-get update; \
    DEBIAN_FRONTEND=noninteractive apt-get install -y \
        bash bc bison build-essential ca-certificates device-tree-compiler \
        file flex gcc-arm-linux-gnueabihf git libgnutls28-dev libssl-dev \
        make python3 python3-dev python3-pyelftools python3-setuptools \
        swig uuid-dev xz-utils ; \
    rm -rf /var/lib/apt/lists/*; \
    dpkg-query -W -f '${Package}=${Version}\n' > /etc/theseus-packages.txt

RUN set -eux; \
    if id -u ubuntu >/dev/null 2>&1; then userdel -r ubuntu; fi; \
    useradd -m -u "${BUILDER_UID}" -s /bin/bash builder; \
    mkdir -p /work /out; chown builder:builder /work /out
USER builder
WORKDIR /work
ENV LANG=C.UTF-8 LC_ALL=C.UTF-8 TZ=UTC
