"""What a row of ``DATABASE_USER_PERMISSIONS`` is, in its ``metric_unit``: the collector says it, and no reader guesses it from the engine.

SQL Server has logins of the instance and users of a database, and its rows are users, with no unit. The accounts of PostgreSQL, Oracle and
MySQL are the instance's own. Read as SQL Server's they were users of a database nobody knew, and since only SQL Server's rows name a login,
every right somebody holds on a database was a user whose login is gone.
"""

from __future__ import annotations

LOGIN = "login"    # an account that signs in to the instance itself
GROUP = "group"    # one that only gives its rights to its members
GRANT = "grant"    # a right on a database, or one given to everybody: nobody signs in as it

#: The rows that are no user of a database.
NO_DATABASE_USER = frozenset({LOGIN, GROUP, GRANT})
