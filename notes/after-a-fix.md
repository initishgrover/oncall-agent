# What to check after a fix

A passing health check doesn't prove that customers can order. Visit the shop: the product
list must load, and an order for an unknown product must be refused with 404 "product not
found". Then look for new errors, and compare the times, because old errors stay in the
log.

If something still fails, there may be a second problem behind the first.
