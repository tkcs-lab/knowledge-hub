## Why

Administrators cannot create or change a dataset in the admin application: it waits for a preview that the panel refuses for these operations. The forms also state none of their rules. On a shared host, another stack such as a metrics collector can only reach the hub through a network that is attached by hand and lost when the container is recreated.

## What Changes

- The panel reports which operations can be previewed. The admin application previews those and asks for confirmation before it applies any other.
- Stopping the history of a dataset works again and names the loss.
- The dataset forms show the rules the panel reports, count the description, check fields before sending and offer the active groups as audiences.
- `deployment.yaml` gets `hub.networks`: internal Docker networks the operator owns, with stable aliases for the hub. `khctl` checks them before it stops anything and never creates or deletes them.
- While attached, the hub reaches its own services under private names, so a neighbour with the same service name does not answer in their place.

## Capabilities

### Modified Capabilities

- `admin-panel-and-ops`: preview capability, confirmation, dataset form rules.
- `distribution`: external networks for the hub.

## Impact

The admin API (new answer fields), the admin application, dataset name messages, `deployment.yaml`, the renderer, `compose.yaml`, `khctl`, the distribution CI script and the guides. A deployment without `hub.networks` renders as before.
