# kh-dashboard

## Why

The admin panel becomes the dashboard of every signed-in person. It must read and merge pull requests in the git forge for people who are not administrators, so the panel gains a dependency on the forge client adapter.

## What Changes

- `Operations::AdminPanel` keeps its name and gets a new description: pages for every signed-in person plus the administration tabs for administrators.
- New dependency from `Operations::AdminPanel` to `Adapters::ForgejoClient` (pull request reads, merge and close as the signed-in person).

## Impact

No part def or port is added or removed. The rendered diagram gains one dependency edge.
