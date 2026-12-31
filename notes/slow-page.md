# A page is slow but nothing fails

Compare the average duration of the same request in the gateway and in the service behind
it. The slowest service that isn't waiting for another one is the place to look.

If the database answers quickly, the time is lost in the code. Compare the running code
with the repo.
