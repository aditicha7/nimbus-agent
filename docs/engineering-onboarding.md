# Engineering Onboarding Guide

Owner: Developer Experience. Last reviewed: 2026-11-02.

## First week

New engineers receive a laptop and an onboarding buddy on day one. During the
first week you should set up your dev environment with `newco-bootstrap`, ship a
small starter task, and attend the architecture overview session held every
Wednesday.

## Observability stack

NewCo services emit OpenTelemetry traces, metrics, and logs. Telemetry goes
through the shared OTel Collector fleet. Service owners must define at least
one SLO per user-facing endpoint. LLM-powered features must also record prompt,
completion, and token usage on their spans so that cost and quality can be
reviewed.

## On-call readiness

Engineers join the on-call rotation after 90 days. Before your first shift,
shadow two shifts and complete the incident-response training in the learning
portal.

## Code review

Every pull request needs at least one approving review from a code owner. PRs
that touch payment or authentication code need two approvals, one of which must
come from the Security team.
