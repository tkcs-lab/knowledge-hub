## Why

Issue #145: the document page of a PDF shows only the original. A reader cannot see the text the hub stored and searches, so a bad extraction is invisible to them.

## What Changes

- The document page has a tab "Stored text" with the text the hub stores for the shown revision, as Markdown source or formatted.

## Capabilities

### Modified Capabilities
- `web-ui`: the stored text of a document on its own tab.

## Impact

The browser application only. No new endpoint, setting or migration.
