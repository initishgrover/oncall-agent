# Requests hang because of a database lock

A session that changed or locked something and never finished its transaction keeps its
locks. Everybody who needs the same rows or table has to wait.

List the database sessions and look at blocked_by. Follow the chain to its start: the
session that blocks others and isn't blocked itself. If its state is "idle in
transaction", nobody is working in it. Ending it undoes its unfinished change and frees
the others. If its state is "active", it is still working, so ask the owner first.
