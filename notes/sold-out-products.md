# What happens when a product is sold out

The shop refuses the order with status 409 and "not enough stock". That is correct and
not an incident. The Collector's mug has been sold out since the first day.

A server error (500) for a sold-out product is a bug. Reserving stock must check that
enough is left and take it in one step.
