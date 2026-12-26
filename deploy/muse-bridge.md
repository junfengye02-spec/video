# Muse response adapter

The production New API image has private video changes absent from its GitHub
branch. Keep that image. For the dedicated muse-video-2.0 channel only, run
the adapter using a verified Studio app image on the New API Docker network.
It never schedules requests. It proxies the original request once to a fixed
HTTPS origin and normalizes error strings in existing task responses. The
gateway remains responsible for status transitions and refunds.

Set MUSE_ORIGIN to the original channel HTTPS origin and APP_IMAGE to the
verified release image. Export both variables and run deploy/muse-bridge.sh.
For an upgrade set BRIDGE_NAME to a new internal DNS name. Verify Docker
health and the private /health endpoint, then change only the Muse channel
base URL to http://BRIDGE_NAME:8787. Do not publish a host port. Retain the
previous origin for rollback. Wait for channel cache refresh before removing
the old adapter. Keep this service separate from the Studio API and workers.
If a future gateway natively handles these responses, restore the original
channel origin before retiring the adapter.

A missing task ID alone cannot prove a refund. Reconcile against the original
quote, task and refund log. For a rejected submission without a real task or
receipt, verify the correlated gateway error, absence of consumption and
return of preauthorization before manually releasing a hold. Never resubmit
to diagnose a missing receipt.
