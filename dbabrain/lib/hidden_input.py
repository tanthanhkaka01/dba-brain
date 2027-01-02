"""What a person types and nobody sees: a password, a token, a passphrase - asked on the terminal, in no history and on no command line.

One place, for the commands of ``common`` and for the apps, which may not import ``common`` (rules R03).
"""

from __future__ import annotations

import getpass
import sys
from pathlib import Path

from dbabrain.lib import errors, secret_broker
from dbabrain.lib.secret_text import ENCRYPTED_SECRET_TEXT_FILENAME, SECRET_KEY_ENV_VAR

__all__ = ["first_passphrase_again", "hidden", "said_without", "stdin_is_a_console"]

#: Shorter than this, a value is likely to be part of an ordinary word of a message.
_LONG_ENOUGH_TO_BE_ITSELF = 12


def stdin_is_a_console() -> bool:
    """True only when stdin is a console a person types into - never the null device.

    ``sys.stdin.isatty()`` answers true on Windows for a stdin on ``NUL`` (measured, see
    ``common.confirm.read_answer``), so a caller that must refuse when nobody is there cannot ask it alone. On
    2026-12-15 ``key-request`` run by an agent with a null stdin never met its refusal - it printed
    the link to stderr and waited ten minutes for an approval nobody had been shown. On Windows the
    console is the handle ``GetConsoleMode`` answers for; the null device is a character device it
    refuses.
    """
    try:
        if sys.stdin is None or not sys.stdin.isatty():
            return False
        if sys.platform != "win32":
            return True
        import ctypes
        import msvcrt

        handle = msvcrt.get_osfhandle(sys.stdin.fileno())
        mode = ctypes.c_uint32()
        return bool(ctypes.windll.kernel32.GetConsoleMode(handle, ctypes.byref(mode)))
    except (AttributeError, ValueError, OSError):  # closed, replaced, or no file descriptor
        return False


def hidden(what: str, *, twice: bool = False) -> str:
    """``what``, typed on the terminal and not shown. ``twice`` where nothing would find a typing error: a password that is being made."""
    typed = getpass.getpass(f"{what} (it is not shown): ")
    if twice and typed != getpass.getpass(f"{what}, again: "):
        raise errors.Refused("the two are not the same. Nothing was stored.")
    return typed


def first_passphrase_again(data_dir: str | Path, key: str | None) -> None:
    """Ask for the passphrase once more before the first secret of a node is sealed with it, or raise.

    Whatever stands in the variable then becomes the passphrase of the store: one typed wrong opens everything until the day it is
    typed right. Only while there is no store, and only where a person is at the terminal: a script states what it means."""
    if not key or key == secret_broker.BROKER_KEY or (Path(data_dir) / ENCRYPTED_SECRET_TEXT_FILENAME).exists() or not stdin_is_a_console():
        return
    if hidden(f"This is the first secret of this node: ${SECRET_KEY_ENV_VAR} becomes the passphrase of its store, and nothing can recover "
              "it.\nThe passphrase, once more") != key:
        raise errors.Refused(f"that is not what ${SECRET_KEY_ENV_VAR} holds. Set the variable again and run this again. Nothing was stored.")


def said_without(value: str, reason: object) -> str:
    """The text of ``reason`` with no ``value`` in it. A short value is not cut out of the words it stands in - what is left around the
    cut spells it - so such a reason is not shown at all."""
    text = str(reason)
    if not value or value not in text:
        return text
    if len(value) >= _LONG_ENOUGH_TO_BE_ITSELF:
        return text.replace(value, "<value>")
    return f"it failed ({type(reason).__name__}), and the reason is not shown because it has the characters of the value in it"
