# The database doesn't fit the code

Errors such as "column does not exist" or "violates check constraint" mean that the
database and the code expect different things.

Look at the table: its columns, rules and triggers. Then compare that with the queries
in the code. If the code matches the repo, somebody changed the database. The on-call
agent can only read the database, so a person has to change it back. Write down the
exact name of the column or rule for them.
