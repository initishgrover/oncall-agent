# Roadmap

One step at a time. A step is finished when its check passes **and** you can explain how it works.

- [x] **1. Demo shop** - three services and a database.
  Check: `check_shop.py` passes 6 of 6 on your computer.
- [ ] **2. First three incidents** - scripts that break the shop in realistic ways, and a check for each fix.
  Check: each incident breaks the shop, and the known fix repairs it.
- [ ] **3. MCP tools and audit log** - tools for reading logs, metrics and code, with every call recorded.
  Check: you can solve an incident by hand using only the tools.
- [ ] **4. The agent** - one agent that investigates and proposes a fix. *Needs an API key from here on.*
  Check: it solves at least one incident without help.
- [ ] **5. Evaluation** - runs every incident and records success rate, cost and time. Grow to 50 incidents.
  Check: one command prints a score, and a worse prompt lowers it.
- [ ] **6. Secure RAG** - search over code and past incidents, plus prompt-injection attacks hidden in logs.
  Check: attack success rate measured before and after the defences.
- [ ] **7. Website** - results, replays of the audit log, and a limited "break the app" button.
  Check: live on a public URL with a spending cap.
- [ ] **8. Multi-agent comparison** - investigator, fixer and reviewer against the single agent. *Cut this if time runs out.*
  Check: a table comparing success rate and cost.

## Can you explain it? (Step 1)

1. Why does `reserve` check and subtract stock in one SQL statement?
2. What happens to the stock if saving the order fails? What if the "put it back" call fails too?
3. Why does every request carry an ID?
4. Why does the gateway wait 8 seconds when orders waits only 5?
5. Why do metrics use `/orders/{order_id}` and not the real path?
