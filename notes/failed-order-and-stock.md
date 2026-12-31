# Failed orders and the stock count

Orders reserves stock before it saves the order. If saving fails, it asks inventory to put
the stock back. If orders stops waiting before inventory has answered, the stock may be
taken without an order.

After an outage at checkout, compare the stock with the saved orders. Correcting stock
counts is a job for a person.
