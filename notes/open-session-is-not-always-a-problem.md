# An open session isn't always a problem

A session that is "idle in transaction" may be somebody's unfinished work, for example
in the stock tool. If blocked_by shows that nobody waits for it, leave it alone. Ending it
throws the work away and fixes nothing. Look for the real cause elsewhere.
