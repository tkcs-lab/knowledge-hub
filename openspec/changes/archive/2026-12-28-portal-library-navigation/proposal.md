# Change: Library facets in the navigation and readable badges

## Why

The Library showed its facets, sources and groups in a panel of their own between the navigation and the documents. The table lost that width, and its badges were cut to a few letters ("auth…", "Confidentia…").

## What Changes

- The facets, sources and groups open inside the left navigation, under Library, with their document counts.
- The Library page has no facet panel; the documents use the whole width beside the navigation.
- A badge always shows its whole text; a table that is wider than the page scrolls sideways in its own frame.

## Capabilities

### Modified Capabilities

- `web-ui`: two requirements added.

## Impact

The browser application only. No API, address or permission changes: every Library link keeps working.
