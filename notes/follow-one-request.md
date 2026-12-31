# Follow one request through all services

Every request has a request_id. The gateway makes it, and orders and inventory write the
same one in their logs.

Take the request_id of a failed request from the gateway log, then search the orders log
and the inventory log for it. The last service that logged it is the place to look. If
the next service never saw the request, the call between the two failed.
