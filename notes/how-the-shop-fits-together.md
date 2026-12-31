# How the shop fits together

Customers only reach the gateway. The gateway passes product requests to inventory and
order requests to orders. Orders asks inventory to reserve stock, then saves the order.

Orders and inventory use the same Postgres database, called shop. Each of them opens at
most 5 connections. Every service listens on port 8000 inside Docker.

The gateway waits 8 seconds for an answer. Orders waits 5 seconds for inventory. So when
inventory is slow, orders gives up first and its log has the real reason.
