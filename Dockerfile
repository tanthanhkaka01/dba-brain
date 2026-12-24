# DBA Brain (dbabrain) — Ubuntu runtime image.
#
# The image mirrors the repository layout under /app/tools/dbabrain so that the
# daemon's REPO_ROOT/TOOL_ROOT path math and the app_commands "working_dir"
# values ("tools/dbabrain") resolve exactly as they do on a developer checkout.
# Secrets are read (encrypted) from the mounted data/ dir; the passphrase is
# handed at runtime to a locked daemon through DBABRAIN_UNLOCK_FILE (docker-compose.yml,
# control unlock-worker), and never baked into the image.
FROM ubuntu:24.04

ENV DEBIAN_FRONTEND=noninteractive \
    ACCEPT_EULA=Y \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    VIRTUAL_ENV=/opt/venv \
    PATH=/opt/venv/bin:$PATH \
    LANG=en_US.UTF-8 \
    LC_ALL=en_US.UTF-8

# System dependencies:
#   - unixodbc + msodbcsql17/18               : SQL Server access via pyodbc
#     (driver 17 is kept for legacy SQL Server 2008 R2 hosts that driver 18's
#      stricter TLS/cert defaults reject). Microsoft's EULA; its LICENSE.txt is kept in
#      /usr/share/doc/msodbcsql*/ (Ubuntu's image excludes /usr/share/doc - included back below)
#   - sqlcmd: go-sqlcmd (MIT, microsoft/go-sqlcmd), not mssql-tools18 - see the step below
#   - powershell (pwsh)                      : Windows-target remote operations from Linux
#   - openssh-client, rsync, smbclient       : Linux-target copy/exec and SMB copy
# Ubuntu apt mirror. Defaults to an HTTPS regional mirror: the default
# archive/security.ubuntu.com endpoints over HTTP are intercepted/corrupted on
# some networks (403s and index/package hash-sum mismatches from a transparent
# proxy). HTTPS bypasses that; GPG signatures still verify package integrity, so
# TLS peer verification is disabled to avoid a ca-certificates bootstrap problem.
# Override for other environments:
#   docker build --build-arg UBUNTU_MIRROR=http://archive.ubuntu.com/ubuntu ...
ARG UBUNTU_MIRROR=https://mirror.sg.gs/ubuntu

RUN set -eux; \
    # Skip TLS peer/host verification for apt only (integrity guaranteed by GPG). \
    APT_OPTS="-o Acquire::Retries=5 -o Acquire::https::Verify-Peer=false -o Acquire::https::Verify-Host=false"; \
    # Point apt at the chosen mirror and drop the unused noble-backports suite. \
    sed -i "s|http://archive.ubuntu.com/ubuntu|${UBUNTU_MIRROR}|g; s|http://security.ubuntu.com/ubuntu|${UBUNTU_MIRROR}|g; s/ noble-backports//g" /etc/apt/sources.list.d/ubuntu.sources 2>/dev/null || true; \
    sed -i "s|http://archive.ubuntu.com/ubuntu|${UBUNTU_MIRROR}|g; s|http://security.ubuntu.com/ubuntu|${UBUNTU_MIRROR}|g; /noble-backports/d" /etc/apt/sources.list 2>/dev/null || true; \
    apt-get $APT_OPTS update; \
    apt-get $APT_OPTS install -y --no-install-recommends \
        ca-certificates curl gnupg apt-transport-https locales \
        python3 python3-venv \
        unixodbc unixodbc-dev \
        openssh-client rsync smbclient bzip2 \
        docker.io docker-compose-v2; \
    # docker client + `docker compose` plugin: the SRE create-db-docker command drives
    # the HOST docker daemon (via the mounted /var/run/docker.sock) to provision lab DB
    # containers. Only the client is used; the bundled dockerd is never started here. \
    locale-gen en_US.UTF-8; \
    curl -sSL -O https://packages.microsoft.com/config/ubuntu/24.04/packages-microsoft-prod.deb; \
    dpkg -i packages-microsoft-prod.deb; \
    rm packages-microsoft-prod.deb; \
    apt-get $APT_OPTS update; \
    # Microsoft's licence texts stay in the image: Ubuntu's minimal image drops /usr/share/doc/*, \
    # and the drivers are redistributed under their EULA, which the image must carry (1.5.0, 1.461). \
    printf 'path-include=/usr/share/doc/msodbcsql*/*\n' > /etc/dpkg/dpkg.cfg.d/zz-keep-microsoft-licences; \
    apt-get $APT_OPTS install -y --no-install-recommends msodbcsql17 msodbcsql18 powershell; \
    # Allow legacy TLS 1.0 so the ODBC drivers can reach old SQL Server 2008 R2 \
    # hosts. OpenSSL 3 blocks TLS < 1.2 by default; those servers only offer \
    # TLS 1.0, so without this every connect fails with \
    # "SSL routines::unsupported protocol". (Windows/SChannel allows it, which is \
    # why the same targets work from the PC but not the Linux container.) \
    # \
    # The value is TLSv1, not TLSv1.0. OpenSSL 3.0 tolerated the second spelling, so this \
    # line worked for a year; OpenSSL 3.5 refuses it outright with \
    # "bad value:cmd=MinProtocol, value=TLSv1.0", and then EVERY connect fails - including \
    # the modern ones, because a config error takes the whole system_default section with \
    # it. Found on 2026-09-03 running the same estate from a pip install on an OpenSSL \
    # 3.5 host. TLSv1 is the documented token and is accepted by both. \
    sed -i '/^\[openssl_init\]/a ssl_conf = ssl_sect' /etc/ssl/openssl.cnf; \
    printf '\n[ssl_sect]\nsystem_default = system_default_sect\n\n[system_default_sect]\nMinProtocol = TLSv1\nCipherString = DEFAULT@SECLEVEL=0\n' >> /etc/ssl/openssl.cnf; \
    apt-get clean; \
    rm -rf /var/lib/apt/lists/*

# sqlcmd is go-sqlcmd, Microsoft's MIT-licensed sqlcmd (1.5.0, 1.461). mssql-tools18's EULA forbids
# distributing it "to run on a platform other than the Windows platform", so a public Linux image may
# not carry it. dbabrain uses -S -C -U -E -l -t -b -Q and SQLCMDPASSWORD, which go-sqlcmd takes the same:
# checked on 2026-11-30 against SQL Server 2025 through run-sqlcmd - exit codes under -b, the
# "NN percent processed" lines of BACKUP / RESTORE WITH STATS, and the certificate import batch.
# Pinned to a release and its SHA-256 (GitHub's own digests of v1.10.0), its licence beside it.
ARG GO_SQLCMD_VERSION=v1.10.0
ARG GO_SQLCMD_SHA256=92516d98c63d99b0994de5b61350c91f6915f9b76f139a59039fbcb225c2e987
ARG GO_SQLCMD_LICENSE_SHA256=79c70fd791d8178b4d97aec43d6583c309e075845882c0e3db58d8c9c0a47c03
RUN set -eux; \
    cd /tmp; \
    curl -fsSL -o sqlcmd.tar.bz2 "https://github.com/microsoft/go-sqlcmd/releases/download/${GO_SQLCMD_VERSION}/sqlcmd-linux-amd64.tar.bz2"; \
    echo "${GO_SQLCMD_SHA256}  sqlcmd.tar.bz2" | sha256sum -c -; \
    curl -fsSL -o LICENSE "https://raw.githubusercontent.com/microsoft/go-sqlcmd/${GO_SQLCMD_VERSION}/LICENSE"; \
    echo "${GO_SQLCMD_LICENSE_SHA256}  LICENSE" | sha256sum -c -; \
    mkdir -p go-sqlcmd /usr/share/doc/go-sqlcmd; \
    tar -xjf sqlcmd.tar.bz2 -C go-sqlcmd; \
    install -m 0755 go-sqlcmd/sqlcmd /usr/local/bin/sqlcmd; \
    cp go-sqlcmd/NOTICE.md LICENSE /usr/share/doc/go-sqlcmd/; \
    rm -rf go-sqlcmd sqlcmd.tar.bz2 LICENSE; \
    sqlcmd --version

# Isolated virtualenv keeps Python deps off the PEP 668 system interpreter.
RUN python3 -m venv "$VIRTUAL_ENV"

WORKDIR /app/tools/dbabrain

# Install Python deps first so this layer caches across source changes.
COPY requirements.txt ./
RUN pip install --upgrade pip && pip install -r requirements.txt

# Application source. config/data/sql/secrets are supplied at runtime via mounts
# (see docker-compose.yml) and are intentionally NOT baked into the image.
COPY dbabrain ./dbabrain

# Install it, rather than relying on the source being in the working directory.
#
# Copying alone is enough for the daemon, which runs from this WORKDIR — and it is why the image
# had no `dbabrain` command and `python -m dbabrain...` failed from anywhere else. Both are what the
# documentation tells a reader to type, so an image that cannot do them is an image the docs are
# wrong about. `--no-deps` because requirements.txt above already resolved them, and installing
# again would let a transitive pin drift between the two layers.
# LICENSE, NOTICE and the third-party notices too: LICENSE and NOTICE go into the installed dist-info (pyproject's
# license-files), and all three stay at the tool root - an image that is redistributed carries the licences it is
# under (1.5.0, 1.461; it carried none).
COPY pyproject.toml README.md LICENSE NOTICE THIRD_PARTY_NOTICES.md ./
# `pip install .` runs the build backend in-tree, which leaves `build/` and `dbabrain.egg-info/`
# beside the source — a stale second copy of the whole package inside the image, on the import path
# under `build/lib/`. Removed in the same layer, or deleting it later would not reclaim the space.
RUN pip install --no-deps .     && rm -rf build dbabrain.egg-info

# dbabrain's bytecode, compiled once, here. A container writes none of its own (PYTHONDONTWRITEBYTECODE, above), so without
# it every process compiled every module it imported before it did anything - and the scheduler starts some two hundred a
# minute: importing `metrics collect` took 340 ms of CPU, and takes 134 from bytecode. After the install, which would
# package it; a file that does not compile fails the build.
RUN python -m compileall -q dbabrain

COPY docker/entrypoint.sh /usr/local/bin/entrypoint.sh
RUN chmod +x /usr/local/bin/entrypoint.sh

# Run as a normal user. The daemon reads databases over the network and writes logs; it needs no
# privilege in the container, and an image that ships as root gives every operator of it more than
# they asked for.
#
# The uid is **pinned to 10001** rather than left to the distribution's next-free number, because
# the thing that matters is the number a host has to `chown` its bind mounts to — and that number
# has to be stable across rebuilds or the instruction in the docs stops being true.
#
# `data/`, `logs/` and `runtime/` arrive as mounts owned by the host user. Where they are not
# writable the entrypoint says so and names the fix; where an operator would rather not chown
# anything, `--user 0:0` (or `user: "0:0"` in compose) restores the old behaviour in one line.
ARG APP_UID=10001
RUN groupadd --gid "${APP_UID}" dbabrain \
    && useradd --uid "${APP_UID}" --gid "${APP_UID}" --create-home --shell /bin/bash dbabrain \
    && chown -R dbabrain:dbabrain /app "$VIRTUAL_ENV"
USER dbabrain

ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]
CMD ["daemon"]
