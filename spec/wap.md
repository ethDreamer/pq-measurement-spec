# WAP request and suppression timing

Enable with `--telemetry-events=pq,wap`. This adds diagnostics to [PQ](pq.md) for Waggle announce-and-pull. The selector leaves dissemination policy unchanged. Group results by the **actual** push phase and request delay in context. Even with both zero the origin can push pieces directly.

## Coverage

In each enabled process, `pq.context.data.wap` declares `requests`, `suppression` and `service` independently. Give each a `coverage` of `observed`, `not_exposed`, `not_applicable` or `disabled`. In `description`, locate the hooks and sampling rule, explain gaps and name any correlation scheme. Change context when these change. Provider service is optional and disabled by default.

Select trackers at creation, before observing progress. Use the same selection for [piece progress](pq.md#sampled-waggle-piece-progress) and request timing, including incomplete outcomes. Recommended cohorts:

- `ordinary` captures a reproducible 1/16 sample, e.g. the low nibble of the first SHA-256 byte of the SSZ AggregateID is zero.
- `duty` captures every candidate for a known upcoming local aggregation duty. If the committee is unknown at creation, include the slot's candidates and resolve committee membership later.
- `both` counts once. Use ordinary plus both for representative estimates. Never select on completion or eventual publication.

Bound state and observation lifetimes. Report selection, capacity, late duty discovery, missing attachments and losses via [exporter health](exporter-health.md#loss-before-a-record-exists). Preserve base PQ records on loss. Never delay native work or reconstruct earlier observations from later state.

## Requester

On selected `pq.aggregate_received` and `pq.aggregate_receive_incomplete` records attach `wap_requests` alongside `waggle_progress`. Keep the same tracker and closure. Record `sample`, the tracker creation point `started` and six vectors indexed by native piece 0–63.

| Vector | Per-index observation |
| --- | --- |
| `first_available_us` | First accepted peer advertisement of this piece, including the one opening tracking. This is a claim. |
| `first_request_us` | First local admission of a request for this piece. Ignore rejected attempts. |
| `first_write_us` | First successful local stream write completing a request frame containing this bit. A replaced or coalesced request may never reach the stream. |
| `providers_at_request` | Distinct eligible peers advertising this index immediately before first admission. |
| `retries` | Further admitted requests for this index, including a switch of provider. |
| `timeouts` | Admitted attempts whose native timeout fired, once per attempt. |

Time offsets use `floor((point.mono_ns - started.mono_ns) / 1000)` in the tracker process. Zero is real. Use `4294967295` only for a boundary never reached by closure. Existing `piece_offsets_us` remain relative to **first valid retention**. Convert both anchors to the same clock before subtraction. A write requires an admission at or before it. There is no universal ordering between advertisements, requests and validated retention. Keep races and unsolicited pieces. A retained piece alone proves neither advertisement nor request.

With no admission, write is unreached and exposed counts are zero. When a hook is unavailable replace its entire vector with `{"missing":"not_exposed"}`. Admission is required for this component. Counts are unsigned 16-bit integers. Timeouts cannot exceed admitted attempts. On partial capture or overflow omit the attachment and count loss. Never clamp. See [reference checks](../tools/wap.py).

## Provider

When enabled, emit one `pq.wap_service` per sampled, decoded nonempty request bitmap for one native `message`. Select at ingress independently of success, preferably on the same ordinary IDs. Capture `request_received` at decode. For ascending unique `requested_indices`, `response_offsets_us` gives the first successful stream write completing a response carrying each requested piece, measured from that point with the same floor and sentinel rules. Count only causally associated replies. Close at final disposition of the requested bits or the declared observation bound. Use the provider clock and set event time to `terminal.unix_ns`. A sentinel describes the observation window only. Omit and count a lost observation on ambiguous local association.

For a provably shared request identity, optionally attach the same experiment-scoped opaque 128-bit `request_tag` at the provider and in requester `first_write_tags[i]` for each index whose first write it was. Retries use distinct tags. Use an empty string for untagged indices. Join on experiment, [native identity](pq.md#pq-encoding-and-identity), tag and requested index only when unique. Without a shared identity omit tags and report local durations separately. Never infer a match from time proximity or expose peer IDs. Cross-host intervals require [qualified UTC clocks](common.md#source-clocks-and-missing-points).

## Suppression

For every committee duty with an observed final coverage check, attach `wap_suppression` to its `pq.duty_completed` revision, independently of tracker sampling. Record `checked` at the actual decision in the checking process and `decision` as `suppress` or `proceed`. Include `covering_message` only for a known single decisive WOOF proof. Proceeding can still end in publication failure. An absent check leaves the decision unknown. Never substitute scheduled broadcast, receipt or publication time.

For a candidate proof compare the actual check with validated availability at that aggregator when its coverage check consults the production pool. Positive `checked − usable` means it was available before the check. Establish signer coverage separately. Arrival of a header alone cannot establish suppression eligibility.
