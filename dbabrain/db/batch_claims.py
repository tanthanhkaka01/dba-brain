"""Which metric batches are being collected now, on every node that shares this store.

A batch - one server's metrics of one category - is claimed by a lock on a file, and a file is one node's. So the pass of another
node could not see it, and at a hand-over the new node started no metric pass before the old node's last one had ended: 94 s on
2026-12-26, and a quarter of an hour where that pass was the nightly index scan.

The claim that both nodes see is a **session lock of the PostgreSQL store**, held on one connection for as long as the batch runs:

* nothing is written: no row, nothing to clean up, nothing for vacuum;
* a pass that dies loses its connection, and PostgreSQL lets go of its locks: no claim is left behind;
* it never waits: a batch another pass holds is skipped, and is due again at the next pass.

One connection a pass, opened by its first claim. A store in SQLite is one node's, whose passes see each other's files: it takes none.
"""

from __future__ import annotations

import hashlib
import threading
from typing import Any

from dbabrain.db import backend as backend_mod


def lock_key(server: str, category: str) -> int:
    """The 64-bit number PostgreSQL knows a batch's lock by. The name before it keeps it apart from any other lock of the database."""
    text = "\x1f".join(("dbabrain metric batch", str(server), str(category)))
    return int.from_bytes(hashlib.sha256(text.encode("utf-8")).digest()[:8], "big", signed=True)


class BatchClaims:
    """One pass's claims. Its batches run in threads, and a connection serves one of them at a time."""

    def __init__(self, target: "backend_mod.StoreTarget") -> None:
        self._target = target
        self._shared = not target.is_sqlite
        self._one = threading.Lock()
        self._session: Any = None

    def _ask(self, function: str, key: int) -> bool:
        if self._session is None:
            # Its own, never one that is handed on to the next store call: the locks end with it.
            self._session = backend_mod.open_connection(self._target.store, key=self._target.key, password=self._target.password)
        try:
            answer = bool(self._session.execute(f"SELECT {function}(?) AS answer", (key,)).fetchone()["answer"])
            # The locks are the session's, not the transaction's: ended here, it is never idle inside one.
            self._session.commit()
            return answer
        except Exception:
            self._drop()
            raise

    def _drop(self) -> None:
        session, self._session = self._session, None
        try:
            session.close()
        except Exception:  # noqa: BLE001 - it is gone, and its locks with it
            pass

    def claim(self, server: str, category: str) -> bool:
        """Is this batch this pass's now? ``False``: another pass, of any node, is collecting it."""
        if not self._shared:
            return True
        key = lock_key(server, category)
        with self._one:
            if self._session is not None:
                try:
                    return self._ask("pg_try_advisory_lock", key)
                except Exception:  # noqa: BLE001 - the store was restarted under a long pass: asked once more, on a new session
                    pass
            return self._ask("pg_try_advisory_lock", key)

    def release(self, server: str, category: str) -> None:
        if not self._shared:
            return
        with self._one:
            if self._session is None:
                return
            try:
                self._ask("pg_advisory_unlock", lock_key(server, category))
            except Exception:  # noqa: BLE001 - a session that ended let go of it already; the batch's rows are stored
                pass

    def close(self) -> None:
        with self._one:
            if self._session is not None:
                self._drop()
