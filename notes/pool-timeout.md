# PoolTimeout: couldn't get a connection

A service has used up its 5 database connections. This is nearly always a symptom, not
the cause. Something keeps the connections busy.

Look at the database sessions. If many of them wait for a lock, find the session that
blocks the others. If none of them wait, look for slow queries or a database that is
down. Making the pool bigger only delays the problem.
