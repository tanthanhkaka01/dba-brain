"""Who else may change a node's folder, and so run commands as the daemon's account.

``data/app_commands.json`` is what the daemon starts, ``assets/`` what the SQL tasks run, ``config.json`` where both are read from.
Whoever may write there needs no other right. On Windows a folder made under ``C:\\`` lets every account that can sign in write into it,
by Windows' own default, and nothing said so: ``init`` and the daemon look, and say it with the command that ends it.

It looks and says; it changes no right. What it cannot read it does not call safe: that is a sentence too.
"""

from __future__ import annotations

import ctypes
import os
import re
import stat
from pathlib import Path

__all__ = ["findings", "of_mode", "of_sddl"]

#: What is looked at, under the tool root: a right on any of these is a right to run something.
RUN_FROM = (".", "config.json", "data", "data/app_commands.json", "assets")
#: And read: this one file holds passwords in clear until they are in the store.
CLEAR_SECRETS = "secrets/secret_text.json"

#: The groups that hold whoever is there, as SDDL writes them, and what they are called.
_EVERYBODY = {"WD": "Everyone", "S-1-1-0": "Everyone", "AU": "every account that can sign in", "S-1-5-11": "every account that can sign in",
              "BU": "the group Users", "S-1-5-32-545": "the group Users", "IU": "whoever is signed in", "S-1-5-4": "whoever is signed in",
              "NU": "every account over the network", "S-1-5-2": "every account over the network", "DU": "every account of the domain",
              "AN": "anonymous", "S-1-5-7": "anonymous", "BG": "the group Guests", "S-1-5-32-546": "the group Guests"}
_RIGHTS = {"CC": 0x1, "DC": 0x2, "LC": 0x4, "SW": 0x8, "RP": 0x10, "WP": 0x20, "DT": 0x40, "LO": 0x80, "CR": 0x100, "SD": 0x10000, "RC": 0x20000,
           "WD": 0x40000, "WO": 0x80000, "GA": 0x10000000, "GX": 0x20000000, "GW": 0x40000000, "GR": 0x80000000,
           "FA": 0x1F01FF, "FR": 0x120089, "FW": 0x120116, "FX": 0x1200A0}
#: Write or add a file, add a folder, delete a child, delete, change the rights, take the ownership; and the generic two.
_MAY_WRITE = 0x2 | 0x4 | 0x40 | 0x10000 | 0x40000 | 0x80000 | 0x40000000 | 0x10000000
_MAY_READ = 0x1 | 0x80000000 | 0x10000000
_ACE = re.compile(r"\((\w+);(\w*);(\w*);[^;]*;[^;]*;([^;)]+)")


def _mask(rights: str) -> int:
    if rights.lower().startswith("0x"):
        return int(rights, 16)
    return sum({_RIGHTS.get(rights[at:at + 2], 0) for at in range(0, len(rights), 2)})


def of_sddl(sddl: str, *, reading: bool = False) -> list[str]:
    """Who, of the groups that hold everybody, a Windows descriptor (``D:(A;OICI;0x1301bf;;;AU)``) lets write - or ``reading``, read."""
    wanted, denied, found = _MAY_READ if reading else _MAY_WRITE, {}, []
    _, _, listed = sddl.partition("D:")
    if not _ACE.search(listed):
        return ["everybody (it has no list of rights)"] if "NO_ACCESS_CONTROL" in sddl or not listed else []
    for kind, flags, rights, sid in _ACE.findall(listed):
        name = _EVERYBODY.get(sid) or ("every account of the domain" if re.fullmatch(r"S-1-5-21-[\d-]+-513", sid) else None)
        if name is None or "IO" in [flags[at:at + 2] for at in range(0, len(flags), 2)]:
            continue  # another account, or a rule for what will be made below and not for this
        if kind == "D":
            denied[name] = denied.get(name, 0) | _mask(rights)
        elif kind == "A" and _mask(rights) & wanted & ~denied.get(name, 0) and name not in found:
            found.append(name)
    return found


def of_mode(mode: int, owner: int, group: int, *, me: int, reading: bool = False) -> list[str]:
    """The same of a Linux file: its mode, its owner's and its group's numbers, and the account asking (``me``)."""
    everybody, its_group = (stat.S_IROTH, stat.S_IRGRP) if reading else (stat.S_IWOTH, stat.S_IWGRP)
    found = ["every account of this host"] if mode & everybody else []
    if not found and mode & its_group and group not in (0, owner, me):
        found.append(f"the group {_named('grp', group)}")
    if owner not in (0, me):
        found.append(f"its owner, {_named('pwd', owner)}")
    return found


def _named(module: str, number: int) -> str:
    try:
        return (__import__("grp").getgrgid(number).gr_name if module == "grp" else __import__("pwd").getpwuid(number).pw_name)
    except (ImportError, KeyError):
        return str(number)


def _sddl(path: Path) -> str:
    """The rights of ``path`` as Windows writes them."""
    advapi, kernel = ctypes.WinDLL("advapi32", use_last_error=True), ctypes.WinDLL("kernel32", use_last_error=True)
    descriptor, text = ctypes.c_void_p(), ctypes.c_wchar_p()
    status = advapi.GetNamedSecurityInfoW(ctypes.c_wchar_p(str(path)), 1, 4, None, None, None, None, ctypes.byref(descriptor))
    if status:
        raise OSError(status, ctypes.FormatError(status), str(path))
    try:
        if not advapi.ConvertSecurityDescriptorToStringSecurityDescriptorW(descriptor, 1, 4, ctypes.byref(text), None):
            raise ctypes.WinError(ctypes.get_last_error())
        said = str(text.value or "")
        kernel.LocalFree(ctypes.cast(text, ctypes.c_void_p))
        return said
    finally:
        kernel.LocalFree(descriptor)


def _who(path: Path, *, reading: bool = False) -> list[str]:
    if os.name == "nt":
        return of_sddl(_sddl(path), reading=reading)
    info = path.stat()
    return of_mode(info.st_mode, info.st_uid, info.st_gid, me=os.geteuid(), reading=reading)


def findings(root: Path) -> list[str]:
    """What is to be said of ``root``, a sentence each; empty where nobody else may change it."""
    root = Path(root).resolve()
    may: dict[str, list[str]] = {}
    said = []
    for name in RUN_FROM:
        path = root / name
        if not path.exists():
            continue
        try:
            for who in _who(path):
                may.setdefault(who, []).append(str(root) if name == "." else name)
        except OSError as exc:
            said.append(f"who may change {path} was not read: {exc}")
    own = (f'icacls "{root}" /inheritance:r /grant:r "%USERNAME%:(OI)(CI)F" "*S-1-5-18:(OI)(CI)F" "*S-1-5-32-544:(OI)(CI)F"' if os.name == "nt"
           else f"chmod -R go-w '{root}', and chown it to the account that runs dbabrain")
    for who, names in may.items():
        said.append(f"{who} may change {', '.join(names)}, and so have the daemon run any command as its own account: {own}")
    secrets = root / CLEAR_SECRETS
    try:
        if secrets.is_file() and re.search(rb':\s*"[^"]', secrets.read_bytes()):
            said += [f"{who} may read {CLEAR_SECRETS}, which holds passwords in clear" for who in _who(secrets, reading=True)]
    except OSError as exc:
        said.append(f"who may read {secrets} was not read: {exc}")
    return said
