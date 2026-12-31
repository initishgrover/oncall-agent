# Connection refused, or name not known

One service can't reach another. First check that the other service is running.

If it is running and healthy, the caller has the wrong address. Compare the caller's
running settings with docker-compose.yml, above all the ..._URL settings: host name and
port. Redeploying the caller restores the settings from the repo.

"Connection refused" usually means a wrong port or a stopped service. "Name or service
not known" usually means a wrong host name or a stopped service.
