# AI On-Call Engineer

An AI agent that investigates a broken app, finds the cause and proposes a tested fix.

**Status: Step 2 of 8.** The demo shop and three incidents exist so far. There is no agent yet. See [ROADMAP.md](ROADMAP.md).

## The demo shop

The agent needs something to look after, so we start with a small online shop:

```
customer -> gateway -> orders -> inventory
                          |          |
                          +- Postgres +
```

| Service | Job |
|---|---|
| gateway | The only public service. Passes requests on. |
| orders | Reserves stock, then saves the order. |
| inventory | Owns the products and the stock count. |
| db | Postgres database shared by orders and inventory. |

## Run it

You need Docker Desktop, open and running.

```bash
docker compose up -d --build --wait    # start (the first time takes a few minutes)
python3 scripts/check_shop.py          # should say: 6 of 6 checks passed
```

Try it in the browser: http://localhost:8000/products and http://localhost:8000/docs

```bash
docker compose logs -f                 # watch the logs (Ctrl+C stops watching)
docker compose down                    # stop, keep the data
docker compose down -v                 # stop and reset the data
```

## Break it by hand

This is the job our agent will learn to do.

```bash
# 1. Break the shop
docker compose stop inventory

# 2. Place an order. It fails with a 503.
curl -H 'X-Request-ID: my-test-1' -H 'Content-Type: application/json' \
     -d '{"product_id": 1, "quantity": 1}' http://localhost:8000/orders

# 3. Investigate: follow that one request through every service
docker compose logs --no-log-prefix | grep my-test-1

# 4. Fix it, wait a few seconds, then check
docker compose start inventory
python3 scripts/check_shop.py
```

In step 3, the gateway only says "503". The orders service gives the real reason: its
call to inventory failed. The first service to complain is often not the one that broke.

## Incidents

Three realistic failures, each with a check that proves it's fixed:

| Incident | What customers see |
|---|---|
| `checkout-down` | Products load, but every order fails immediately. |
| `checkout-hangs` | Orders hang and then fail. Soon the product list fails too. |
| `sold-out-error` | Most orders work, but a few get a server error. |

```bash
python3 scripts/incident.py test                    # should say: 3 of 3 incidents work
python3 scripts/incident.py break checkout-down     # break the shop
python3 scripts/incident.py check checkout-down     # is it fixed yet?
python3 scripts/incident.py fix checkout-down       # give up and apply the known fix
```

Try solving them before you read `scripts/incident.py`, because it contains the answers.
Useful places to look:

```bash
docker compose ps
docker compose logs --no-log-prefix orders | grep ERROR
docker compose exec orders printenv
docker compose exec inventory cat main.py
docker compose exec db psql -U shop -d shop -c "SELECT pid, state, wait_event_type, query FROM pg_stat_activity WHERE datname = 'shop'"
```

An incident counts as fixed only if the shop works **and** the real cause is gone.

## Problems

| You see | Do this |
|---|---|
| `Cannot connect to the Docker daemon` | Open Docker Desktop and wait until it says it's running. |
| `port is already allocated` | `SHOP_PORT=8010 docker compose up -d --wait`, then `SHOP_URL=http://localhost:8010 python3 scripts/check_shop.py` |
| A service is `unhealthy` | `docker compose logs orders` (or whichever service it is) |
| The data looks wrong | `docker compose down -v`, then start again |

## Where things are

```
docker-compose.yml       how the four containers fit together
db/init.sql              the tables and starting products
services/common.py       logs, request IDs, metrics, calls between services
services/*/main.py       the three services
scripts/check_shop.py    checks that the shop works
scripts/incident.py      breaks the shop and checks the fix (contains the answers)
```
