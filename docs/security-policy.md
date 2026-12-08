# Security and Data Handling Policy

Owner: Security. Last reviewed: 2026-08-05.

## Data classification

NewCo classifies data into four tiers: Public, Internal, Confidential, and
Restricted. Customer data and credentials are always Restricted. Restricted data
must never be pasted into third-party AI tools that are not on the approved
vendor list.

## Approved AI tools

Approved AI tools for Internal and Confidential data are listed on the Security
wiki. Any new AI or LLM vendor requires a security review, which usually takes
about 3 weeks. Prompts and completions sent to approved vendors must have
zero-data-retention enabled.

## Access and authentication

All employees must use SSO with a hardware security key. Production access is
granted just in time through Teleport, with a maximum session length of 8 hours.

## Reporting a security incident

Report suspected phishing or security incidents to security@newco.example or the
#security-help Slack channel immediately. Do not try to investigate a suspected
compromise on your own.

## Laptop requirements

Laptops must have full-disk encryption enabled and lock automatically after 5
minutes of inactivity. Lost or stolen devices must be reported within 24 hours.
