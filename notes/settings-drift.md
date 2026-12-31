# The running settings don't match the repo

Somebody started a container by hand with other settings, for example while testing. The
service looks healthy, because the health check doesn't use that setting.

Compare the running settings with docker-compose.yml. If they differ, redeploy that one
service. If they are the same, the file itself may be wrong. Then redeploying doesn't
help, and a person has to correct the file.
