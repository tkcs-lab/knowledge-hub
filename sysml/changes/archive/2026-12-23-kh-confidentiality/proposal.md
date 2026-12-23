# kh-confidentiality

## Why

Confidential knowledge must be served only inside a local trust zone (plan 128).

## What Changes

Adds HubRuntime::TrustZone, the zone rule every caller resolution and transaction uses, and Operations::LocalConsumer, the isolated Open WebUI profile. Extends the AuthOAuth and Distribution descriptions.

## Impact

One new runtime part and one new operations part. No port changes.
