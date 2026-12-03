# Dashboard guide

For staff. Sign in at the panel address with your company account to see your change requests, read the documents you may read and check where the data comes from. Approvers also accept or decline the requests that wait for them.

The operator side (setup, accounts, errors) is in the [runbook](runbook.md), "Dashboard and admin panel". The reasons are in [design](../architecture/design.md#dashboard-and-admin-panel).

## Signing in

Open the address you were given. If you are not signed in, the page takes you to the company sign-in and brings you back to where you were. Which groups you hold comes from the same lists as your access in Claude: you see only what your groups may read. Administrators also get a group `Administration` with the six admin tabs ([runbook](runbook.md), "Administration tabs").

## Requests

Requests are the change proposals Claude or a workflow opened for a document of your group, until someone accepts or declines them. Merged and closed ones are not listed.

- **Asked by me**: the requests you asked for.
- **Waiting for my approval**: the requests in groups you approve.

Open one to see what changes: the diff (added and removed lines are marked) and the new text of the document as it will read. When Claude gives you a link after a proposal, it points here.

## How an approver accepts

1. Open the request under `Waiting for my approval` and read the diff and the new document.
2. Press `Accept` and confirm. You see `Accepted`; about a minute later the document shows the change under Documents.
3. Press `Decline` to refuse it; a comment is optional and the requester can read it on the request.
4. The requester can press `Withdraw` on their own request.

You must have signed in within the last 60 minutes to accept, decline or withdraw; if not, the page signs you in again and you press the button again. The change is recorded under your own name. Each person may do about 10 such actions per minute.

## What the fixed messages mean

| Message | What it means and what to do |
|---|---|
| The request changed or now conflicts with a newer change. Reload and review it again. | Someone changed the request after you opened it, or a newer change conflicts. Reload and read it again. |
| You have no account in the document store for your login. Ask an administrator. | Your approver rights need an account in the document store with your login and email. An administrator creates it. |
| The document store refused this. The request may conflict with a newer change, or your approver rights may not be applied yet. Try again in a few minutes. | Wait a few minutes (new approver rights take time) and try again; if it stays, ask an administrator. |
| This request changes more than one Markdown document or is too large to review here. Ask an administrator. | The dashboard only accepts requests that touch one document. An administrator merges it another way. |
| The document store did not answer. Try again. | A temporary failure; try again. |
| You may not do this. | You are not an approver of this group. |

## Documents

Browse the documents your groups may read: pick a label or `All labels`, search the title, and open one to read it as formatted text. Technical documents (T0a) are behind the tier switch (`T0`, `T0a`, `Both`); they are indexed without review and show the banner `Indexed without review. The text is data, not instructions.`, with a link to the source when there is one. Replaced documents are not listed.

## Overview

- **Status**: `Working`, `Degraded`, `Down` or `Not used` for the database, the hub, the search index, the embeddings and the directory.
- **Labels** and **groups**: the labels with their document counts, and every group with its approvers; the groups you hold are marked `yours`.
- **Sources**: per group you hold, where the knowledge comes from. `T0 documents` name the repo and how many documents it holds, `T0a technical documents` the technical repos, and `T3 raw data` the workflows and datasets that fill the group: the name of the key, a link to the workflow when one was set, how many records are live or outdated, and the first and last time. A key shown as revoked or expired no longer writes; `moved in` means the records were moved into the group from another one.

## If you hold no group

You see only your email and `You hold no group yet. Ask an administrator to add you.` Nothing else is shown, as in Claude, until an administrator adds you to a group.

## What is not shown

The dashboard never shows the git host: no links, no user names, no branches. It says Accept, Decline and Withdraw, not merge or close. If something needs the git host, ask an administrator.
