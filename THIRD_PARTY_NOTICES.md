# Third-party notices

DBA Brain is licensed under the [Apache License 2.0](https://github.com/tanthanhkaka01/dba-brain/blob/main/LICENSE).
It uses the software below, which stays under its own license. Nothing here is modified.

- **The Python package** (`pip install dbabrain`) carries one third-party work in its own files: Tabler's stylesheet
  (below). Every library is installed by pip from PyPI, under its own license, with its license files in its own
  `*.dist-info` folder.
- **The container image** (`ghcr.io/tanthanhkaka01/dbabrain`) contains those libraries and the operating-system
  software listed below. Whoever redistributes the image redistributes them, under their terms.

## Bundled in the package

| Work | Version | License | Where |
| --- | --- | --- | --- |
| Tabler (CSS) | 1.6.1 | MIT, Copyright 2018-2026 The Tabler Authors | `dbabrain/lib/vendor/tabler/tabler.min.css`, `LICENSE` beside it; its banner is kept in every page DBA Brain writes |
| Bootstrap (inside Tabler's stylesheet) | 5.x | MIT, Copyright 2011-2026 The Bootstrap Authors | `dbabrain/lib/vendor/tabler/LICENSE-bootstrap.txt` |
| dbabrain.dev site kit (CSS) | 1.12.0 | Apache-2.0, the same author as DBA Brain | `dbabrain/lib/vendor/site_kit/` (`kit.css`, `bs/kit-bs.css`, `VERSION`) |
| Manrope (font, latin subset) | Fontsource 5 | SIL OFL 1.1, Copyright 2019 The Manrope Project Authors | `dbabrain/lib/vendor/site_kit/fonts/manrope/`, `LICENSE` beside it; inlined in every report page |
| Space Grotesk (font, latin subset) | Fontsource 5 | SIL OFL 1.1, Copyright 2020 The Space Grotesk Project Authors | `dbabrain/lib/vendor/site_kit/fonts/space-grotesk/`, `LICENSE` beside it; inlined in every report page |
| JetBrains Mono (font, latin subset) | Fontsource 5 | SIL OFL 1.1, Copyright 2020 The JetBrains Mono Project Authors | `dbabrain/lib/vendor/site_kit/fonts/jetbrains-mono/`, `LICENSE` beside it; inlined in every report page |

## Python libraries

Installed from PyPI by pip; in the image, in `/opt/venv`. The extra that brings each one in brackets.

| Library | License |
| --- | --- |
| cryptography | Apache-2.0 OR BSD-3-Clause |
| pyrage | MIT |
| PyYAML | MIT |
| tzdata | Apache-2.0 |
| pyodbc [mssql] | MIT-0 |
| pymssql [mssql] | **LGPL-2.1** - see below |
| oracledb [oracle] | UPL-1.0 OR Apache-2.0 |
| pg8000 [postgres], scramp, asn1crypto, python-dateutil, six | BSD-3-Clause, MIT-0, MIT, Apache-2.0 / BSD-3-Clause, MIT |
| PyMySQL [mysql] | MIT |
| paramiko [ssh] | **LGPL-2.1** - see below |
| bcrypt, PyNaCl (with libsodium, ISC), invoke [ssh] | Apache-2.0, Apache-2.0, BSD-2-Clause |
| pypsrp, pyspnego [winrm] | MIT |
| requests, urllib3, idna, charset-normalizer [winrm] | Apache-2.0, MIT, BSD-3-Clause, MIT |
| certifi [winrm] | **MPL-2.0** - unmodified; its source is the PyPI distribution |
| anthropic, jiter, docstring-parser, sniffio [ai] | Apache-2.0, MIT, MIT, MIT OR Apache-2.0 |
| mcp, mcp-types, pydantic, pydantic-core, annotated-types, typing-inspection, anyio, h11, jsonschema, jsonschema-specifications, referencing, rpds-py, attrs, PyJWT, truststore [mcp] | MIT |
| starlette, uvicorn, sse-starlette, httpx2, httpcore2, click, websockets, pycparser [mcp] | BSD-3-Clause |
| python-multipart, opentelemetry-api [mcp] | Apache-2.0 |
| typing-extensions, cffi | PSF-2.0, MIT-0 |
| pywin32 (Windows only), sspilib [winrm] (Windows only) | PSF-2.0, MIT |
| pytest, pluggy, iniconfig, packaging, Pygments, colorama (Windows only) - in the image, for its self-test | MIT, MIT, MIT, Apache-2.0 OR BSD-2-Clause, BSD-2-Clause, BSD-3-Clause |

Every one of them is named here. A check run on every push installs every extra, reads each installed library's
license from its own metadata, and fails when one is not named in this table or is under a copyleft license that
is not explained on this page.

### The LGPL libraries

`paramiko` (pure Python) and `pymssql` are used as unmodified libraries, imported at run time and replaceable by any
other version pip installs. Their source is the matching release on PyPI (`pip download --no-binary :all:
paramiko==<version>` / `pymssql==<version>`). `pymssql`'s Linux wheel contains FreeTDS (LGPL), and OpenSSL, krb5 and
keyutils libraries it was built with, in `pymssql.libs/`; their sources are named by the pymssql release of that
version (https://github.com/pymssql/pymssql).

## Machine-readable inventory (SBOM)

From 2.0.0 the container image is published with an SPDX software bill of materials and a build provenance
attestation, made by the build itself: every operating-system package and every Python library in it, with the
exact version that was built. Read them with

```bash
docker buildx imagetools inspect ghcr.io/tanthanhkaka01/dbabrain:<version> --format '{{ json .SBOM }}'
docker buildx imagetools inspect ghcr.io/tanthanhkaka01/dbabrain:<version> --format '{{ json .Provenance }}'
```

The same SBOM is attached to each GitHub Release as `dbabrain-<version>-image.spdx.json`.

The Python package declares ranges (`>=`), not pinned versions, so what `pip install dbabrain` installs is decided
on the day it runs. Its inventory is the environment it was installed into; one way to write it down:
`pip install cyclonedx-bom` and `cyclonedx-py environment <path-to-that-python>`.

## In the container image only

The image is Ubuntu 24.04 with these added. A package's license file is in `/usr/share/doc/<package>/` in the image.

| Software | License | Source / terms |
| --- | --- | --- |
| Microsoft ODBC Driver 17 and 18 for SQL Server (`msodbcsql17`, `msodbcsql18`) | Microsoft's license terms (EULA) | `/usr/share/doc/msodbcsql17/LICENSE.txt`, `/usr/share/doc/msodbcsql18/LICENSE.txt`; https://aka.ms/odbc18eula. **Using the image means accepting them.** |
| sqlcmd - go-sqlcmd v1.10.0 (`/usr/local/bin/sqlcmd`) | MIT, Copyright Microsoft Corp. | `/usr/share/doc/go-sqlcmd/LICENSE`, `NOTICE.md`; https://github.com/microsoft/go-sqlcmd |
| PowerShell 7 | MIT | `/opt/microsoft/powershell/7/LICENSE.txt`, `ThirdPartyNotices.txt` |
| unixODBC | LGPL-2.1 | Ubuntu source package `unixodbc` (noble) |
| docker.io, docker-compose-v2, containerd, runc | Apache-2.0 | Ubuntu source packages (noble) |
| smbclient (Samba), rsync | **GPL-3.0** | Ubuntu source packages `samba`, `rsync` (noble): `apt-get source <package>` |
| openssh-client | BSD-style | Ubuntu source package `openssh` (noble) |
| Python 3.12, the rest of Ubuntu 24.04 | their own (`/usr/share/doc/*/copyright`) | Ubuntu source packages (noble) |

The GPL and LGPL programs are Ubuntu's own builds, unmodified, run as separate programs or loaded as unmodified
libraries. Their corresponding source is Ubuntu's for the same version: `apt-get source <package>` on Ubuntu 24.04,
or https://launchpad.net/ubuntu/+source/<package>.

Microsoft's ODBC drivers are installed from https://packages.microsoft.com under the license above.
`mssql-tools18` (Microsoft's earlier `sqlcmd` and `bcp`) is **not** in the image since 1.5.0: its license does
not allow it to be distributed to run on a platform other than Windows. go-sqlcmd takes its place.
