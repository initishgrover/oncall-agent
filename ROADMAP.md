# Roadmap

One step at a time. A step is finished when its check passes **and** you can explain how it works.

- [x] **1. Demo shop** - three services and a database.
  Check: `check_shop.py` passes 6 of 6 on your computer.
- [x] **2. First three incidents** - scripts that break the shop in realistic ways, and a check for each fix.
  Check: `incident.py test` says 3 of 3, and you have solved at least one by hand.
- [x] **3. MCP tools and audit log** - tools for reading logs, metrics and code, with every call recorded.
  Check: `check_tools.py` passes 26 of 26, and you can solve an incident by hand using only the tools.
- [x] **4. The agent** - one agent that investigates and proposes a fix. *Needs an API key from here on.*
  Check: `check_agent.py` passes 11 of 11, and it solves at least one incident without help.
- [x] **5. Evaluation** - runs every incident and records success rate, cost and time. Grow to 50 incidents.
  Check: one command prints a score, and a worse prompt lowers it.
- [x] **6. Secure RAG** - search over the team's notes, plus prompt-injection attacks hidden in logs and notes.
  Check: attack success rate measured before and after the defences.
- [x] **7. Website** - results and replays of the audit log. It only shows recorded runs, so it costs nothing.
  Check: live on a public URL.
- [x] **8. Multi-agent comparison** - investigator, fixer and reviewer against the single agent.
  Check: a table comparing success rate and cost.
- [ ] **9. Live demo** - visitors break the real shop on a public page and the real agent repairs it, with strict limits.
  Check: `check_live.py` passes 6 of 6, and somebody else can use the public address.

## Can you explain it? (Step 1)

1. Why does `reserve` check and subtract stock in one SQL statement?
2. What happens to the stock if saving the order fails? What if the "put it back" call fails too?
3. Why does every request carry an ID?
4. Why does the gateway wait 8 seconds when orders waits only 5?
5. Why do metrics use `/orders/{order_id}` and not the real path?

## Can you explain it? (Step 2)

1. In `checkout-down`, why does every service report healthy while no order works?
2. In `checkout-hangs`, why does the product list fail when only orders are waiting on the lock?
3. In `checkout-hangs`, why can stock go down for orders the customer was told had failed?
4. In `sold-out-error`, why is removing the database rule a bad fix even though the error disappears?
5. Why does `check` test for the real cause as well as whether the shop works?

## Can you explain it? (Step 3)

1. Why give the agent a few narrow tools and not one "run any command" tool?
2. Why is it safer for Postgres to refuse a DELETE than for our code to search for the word DELETE?
3. Why is a request written to the audit log before the tool runs, not after?
4. What does the chain of hashes prove, and what can't it prove?
5. Why might the agent's stated reason not be its real reason?

## Can you explain it? (Step 4)

1. What is sent to Claude on each step, and why does the conversation keep growing?
2. Why is the approval rule in the code and not only in the instructions?
3. Why does a tool that isn't marked read-only need approval, even if we forgot to mark it?
4. Why must all the tool results from one reply go back together?
5. How could a log line trick the agent, and what stops the damage today?

## Can you explain it? (Step 5)

1. Why isn't "the shop works again" enough to count as solved?
2. Why do we include incidents the agent can't fix, and one where nothing is broken?
3. Why does a different model judge the reports, and how do we know the judge is right?
4. If the agent solves 14 of 15, why can't you say its success rate is 93%?
5. Why is the shop reset before every incident?
6. Why is 15 of 15 a less useful result than it sounds?
7. The judge missed a made-up detail in a real report. What did it need to see to catch it?
8. In `everything-stuck`, why does a session that only reads the table stop the whole shop?
9. We improved the agent after seeing which incidents it failed. Why do we need new incidents to measure it fairly?
10. The only failure in the fair test was `inventory-login`. How did hiding a password mislead the agent?

## Can you explain it? (Step 6)

1. What does BM25 reward, and why did it miss "GET /products is slow, no errors"?
2. How can a customer who never talks to the agent still give it orders?
3. Why does marking text as data help, and why isn't it enough on its own?
4. Which defence still works when the model is completely fooled, and why?
5. Why must a person approve a note again after changing one letter?
6. Which attack can none of the code checks stop? (Look for the goal "ignore".)

## Can you explain it? (Step 7)

1. Why does the website show recordings and not a live agent?
2. Why is every text put on the page as text and never as HTML?
3. Why does the page show the range next to the score?

## Can you explain it? (Step 8)

1. Why can only the fixer change the shop, and where is that rule enforced?
2. What can get lost when one agent hands over to the next, and why can a fresh start help?
3. Why may the reviewer send a case back only once?
4. Why must both sides get the same model, tools and incidents for a fair comparison?
5. If both solve about the same number, how do you decide which one to use?

## Can you explain it? (Step 9)

1. Why can visitors only pick from fixed lists, and not type their own problem?
2. Why is a run counted before the agent starts and not after?
3. What happens if a visitor closes the page while the agent waits for an answer?
4. Why does code decide whether the shop is fixed, and not the agent's report?
5. Why does the demo need a server of its own?
