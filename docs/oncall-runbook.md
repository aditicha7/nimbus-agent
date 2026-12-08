# On-Call Runbook: Public API

Owner: Platform SRE. Last reviewed: 2026-10-20.

## Paging and acknowledgement

The primary on-call engineer must acknowledge a page within 5 minutes. If the
page is not acknowledged, PagerDuty escalates to the secondary on-call. If
neither acknowledges within 15 minutes, it escalates to the Platform SRE
engineering manager.

## Elevated API error rates

1. Check the "Public API Overview" dashboard for the 5xx rate by endpoint and region.
2. If errors started within 30 minutes of a deploy, roll back with `deployctl rollback public-api`.
3. If errors are concentrated in one region, drain that region with `trafficctl drain <region>`.
4. If the database is the bottleneck (p99 query latency above 500 ms), page the Data Platform on-call.

## Escalation

If the incident is not mitigated within 30 minutes, declare a SEV2 in the
#incidents Slack channel and page the incident commander rotation. Any incident
affecting more than 10% of customer requests is automatically a SEV1, which also
notifies the VP of Engineering.

## Incident freeze

After a SEV1, a 48-hour deploy freeze applies to the affected service. Only
fixes approved by the incident commander may ship during the freeze.

## Post-incident

A blameless postmortem is due within 5 business days for every SEV1 and SEV2.
Use the postmortem template in Confluence and link it from the incident ticket.
