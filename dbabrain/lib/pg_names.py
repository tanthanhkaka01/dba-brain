"""Where PostgreSQL looks for a bare name of dbabrain's own SQL: the server's catalog, and nowhere else.

A login's path ends in ``public``. PostgreSQL takes the function or operator whose types fit a call most closely, whichever
schema of the path holds it, so one made there by anybody is called in place of the server's, as the login that asked. The
driver connections set the path when they open (``common.db_connect``); a statement asked through ``psql`` on a host carries it
in the client's environment.
"""
from __future__ import annotations

CATALOG = "pg_catalog"

#: What libpq hands the server when a session starts.
PGOPTIONS = f"-csearch_path={CATALOG}"

#: ``psql`` for a statement of dbabrain's own, as words of a command line - after ``docker exec``, ``sudo -u`` or in a shell.
PSQL = f"env PGOPTIONS={PGOPTIONS} psql"
