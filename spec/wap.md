# WAP request and suppression timing

Enable with `--telemetry-events=pq,wap`. This adds diagnostics to [PQ](pq.md) for Waggle announce-and-pull. The selector leaves dissemination policy unchanged. Group results by the **actual** push phase and request delay in context. Even with both zero the origin can push pieces directly.

## Coverage

In each enabled process, `pq.context.data.wap` declares `requests`, `request_writes`, `suppression_ready`, `suppression` and `service` independently. Give each a `coverage` of `observed`, `not_exposed`, `not_applicable` or `disabled`. In `description`, locate the hooks and sampling rule, explain gaps and name any correlation scheme. Change context when these change. Request stream writes and provider service are optional and disabled by default. Observing writes requires request capture. Neither requires cross-peer tags.

Select trackers at creation, before observing progress. Use the same selection for [piece progress](pq.md#sampled-waggle-piece-progress) and request timing, including incomplete outcomes. Recommended cohorts:

- `ordinary` captures a reproducible 1/16 sample, e.g. the low nibble of the first SHA-256 byte of the SSZ AggregateID is zero.
- `duty` captures every candidate for a known upcoming local aggregation duty. If the committee is unknown at creation, include the slot's candidates and resolve committee membership later.
- `both` counts once. Use ordinary plus both for representative estimates. Never select on completion or eventual publication.

Bound state and observation lifetimes. Report selection, capacity, late duty discovery, missing attachments and losses via [exporter health](exporter-health.md#loss-before-a-record-exists). Preserve base PQ records on loss. Never delay native work or reconstruct earlier observations from later state.

## Requester

On selected `pq.aggregate_received` and `pq.aggregate_receive_incomplete` records attach `wap_requests` alongside `waggle_progress`. Keep the same tracker and closure. Record `sample`, the tracker creation point `started` and the following vectors indexed by native piece 0–63.

| Vector | Per-index observation |
| --- | --- |
| `first_available_us` | First accepted peer advertisement of this piece, including the one opening tracking. This is a claim. |
| `first_request_us` | First local admission of a request for this piece. Ignore rejected attempts. |
| `first_write_us` (optional) | First successful local flush of a complete outbound frame whose final request bitmap includes this bit. |
| `providers_at_request` | Distinct advertising peers the scheduler could assign this piece to immediately before reserving it for the first admitted request. |
| `retries` | Every subsequent admission for the index, including a provider switch after cancellation or a ban. |
| `timeouts` | Once per admitted attempt, when the client first observes its native piece deadline expired while outstanding, even if no replacement is available. |

For provider counts apply the native sender, ban, header and capacity checks. Deduct earlier reservations in the same scheduling pass. Keep the snapshot only on successful admission. A peer at its outstanding limit contributes zero. Use `not_exposed` if only the total number of advertisers is available.

Timeouts follow native event order and the effective deadline. Exclude header timers, failed admissions and attempts cleared before observed expiry. A later retry, repeated expiry scan or late reply cannot count that expiry again. A retry alone gives no timeout evidence.

Omit `first_write_us` and tags for disabled or inapplicable writes. For `not_exposed`, omit the field or supply the unavailable marker. For observed writes supply the vector or the marker for a documented hook gap. Follow bits through replacement and coalescing. Queue acceptance, partial writes and failed flushes give no write timestamp. Remote receipt remains unknown after a local flush. Resolve writes through tracker closure even if callbacks lag. If that cannot be done, report capture loss.

Time offsets use `floor((point.mono_ns - started.mono_ns) / 1000)` in the tracker process. Zero is real. Use `4294967295` only for a boundary never reached by closure. Existing `piece_offsets_us` remain relative to **first valid retention**. Convert both anchors to the same clock before subtraction. A write requires an admission at or before it. There is no universal ordering between advertisements, requests and validated retention. Keep races and unsolicited pieces. A retained piece alone proves neither advertisement nor request.

With no admission, write is unreached and exposed counts are zero. For unavailable vector hooks on enabled paths replace the entire vector with `{"missing":"not_exposed"}`. Admission is required for this component. Counts are unsigned 16-bit integers. Timeouts cannot exceed admitted attempts. On partial capture or overflow omit the attachment and count loss. Never clamp. See [reference checks](../tools/wap.py).

### Covering-proof acceleration

Enable optional `pq.context.data.wap.acceleration` observations only with observed requests. For `observed`, list the available `strategies` and describe the duty, header, eligibility, admission and end hooks, gaps, assignment rule, limits, activation and cutoff. Otherwise omit `strategies`. Update context when these change.

For every eligible `duty` or `both` tracker attach one `wap_acceleration` beside `wap_requests` on its complete **or** incomplete outcome. Include baseline, treatment never activated and activation without admissions. Keep ordinary-only trackers unchanged for measuring spillover.

Stamp `eligible_at` on the tracker clock as soon as the scheduler knows all three conditions hold, even if the duty becomes known after the header.

- A local committee duty is still pending and at least one piece is missing.
- The validated signed header matches the duty’s slot, `committee_index` and prepared attestation data root.
- Under the same ordered committee, the header’s signer bits contain every signer of the prepared local aggregate. Require equal bit lengths. This claim alone cannot establish proof validity or suppression.

Assign the strategy independently of subsequent progress. Document one deterministic tie-break for simultaneous duties. Apply the same trigger and tie-break in every arm. Keep the first qualifying duty through closure. Never infer eligibility retrospectively. Copy its exact `duty` reference and `duty_revision` if proven by closure. Otherwise use `duty={"missing":"not_exposed"}` without a revision. Never infer identity from slot, committee or timing, or wait for another process.

| Field | Observation |
| --- | --- |
| `strategy` | Assigned policy. `baseline` observes the trigger under native scheduling. `parallel` allows more distinct pieces in flight per peer. `redundant` allows immediate overlap across peers and `hedged` allows overlap after a declared wait. |
| `max_outstanding_per_peer` | Assigned cap on outstanding pieces per tracker and peer, including the native cap for baseline. |
| `pieces_remaining`, `max_provider_coverage_at_eligibility` | Missing count and maximum number of those pieces advertised by one provider at eligibility, before reservations. Zero coverage means none advertised. |
| `activated_at` | First application of acceleration, even if all reservations fail. Only then repeat the pre-reservation snapshot as `pieces_remaining_at_activation` and `max_provider_coverage_at_activation`. Omit all three otherwise. |
| `accelerated_requests` | Union of still-missing indices admitted under acceleration, including retries. Exclude ordinary admissions. |
| `redundant_requests` | Subset whose accelerated admission overlapped an outstanding request for that index to another peer. |
| `distinct_providers_used` | Distinct peers with accelerated admissions. Without activation this and both bitmaps are zero. |
| `ended_at`, `termination` | First episode end, including baseline. Final piece retention (`complete`, even if reconstruction fails), policy cutoff (`deadline`), duty or proof replacement (`superseded`), explicit cancellation (`cancelled`), other eligibility loss (`ineligible`) or other incomplete tracker closure (`tracker_closed`). |

On the tracker clock, eligibility follows creation and header readiness. Optional activation comes between eligibility and end. End occurs by tracker closure. Resolve ties by native event order. Tracking may continue after end. Encode bitmaps as eight bytes of lowercase hex, index 0 in the low bit of byte 0. Pieces 0 and 63 together give `0x0100000000000080`.

Record these vectors over the **entire tracker lifetime** in every arm. Use zero for indices never requested.

| Vector | Per piece 0–63 |
| --- | --- |
| `first_request_batch_size` | Distinct indices admitted to the same peer in this piece’s first reservation batch, before frame coalescing or replacement. |
| `advertising_providers` | Distinct advertisers just before first admission under `providers_at_request` checks, ignoring capacity and earlier reservations in that pass. Use this same rule for both coverage snapshots. |
| `max_concurrent_requests` | Peak simultaneous admissions outstanding for this piece. Retire only when native state clears the attempt, e.g. on retention, timeout, cancellation or disconnect. |

Use `{"missing":"not_exposed"}` for each unavailable coverage snapshot or entire unavailable batch or advertiser vector. Bound counts locally and omit peer IDs. Admissions establish neither flush nor which response supplied a piece. See [reference checks](../tools/wap.py).

On incomplete capture or overflow omit the attachment and preserve other observations. Report selected, eligible, activated and attached counts by outcome and losses including contention via [exporter health](exporter-health.md#loss-before-a-record-exists). Missing attachments alone leave eligibility unknown.

Compare assigned arms from eligibility. Deduplicate retries, follow existing processing links and join schedules and `wap_suppression` by logical node, process-qualified duty and revision. Check committee kind, vote slot and committee index. Separate unavailable references from unresolved records. Preserve the actual checking node and compare readiness with decisive checks only on comparable clocks.

## Provider

Only when `service` is observed, emit one `pq.wap_service` per sampled, decoded nonempty request bitmap for one native `message`. Select at ingress independently of success, preferably on the same ordinary IDs. Capture `request_received` at decode. For ascending unique `requested_indices`, `response_offsets_us` gives the first successful local flush of a complete response frame carrying each requested piece, measured from that point with the same floor and sentinel rules. Count only causally associated replies. Close at final disposition of the requested bits or the declared observation bound. Use the provider clock and set event time to `terminal.unix_ns`. A sentinel describes the observation window only. Omit and count a lost observation on ambiguous local association.

Omit correlation tags unless both endpoints expose a provably shared request identity. In that case, optionally attach the same experiment-scoped opaque 128-bit `request_tag` at the provider and in requester `first_write_tags[i]` for each index whose first write it was. Retries use distinct tags. Use an empty string for untagged indices. Join on experiment, [native identity](pq.md#pq-encoding-and-identity), tag and requested index only when unique. Report unpaired local durations separately. Never infer a match from time proximity or expose peer IDs. Cross-host intervals require [qualified UTC clocks](common.md#source-clocks-and-missing-points).

## Suppression

When `suppression_ready` is observed, include `wap_suppression_ready` on **every** Waggle `pq.aggregate_processed` attempt, independently of piece sampling. Stamp the first instant this attempt makes verified signer coverage visible to the local publication suppression check. In Lighthouse this is the observed-attestations cache update. A client that consults the production pool directly can reuse `usable` only if the two transitions coincide.

Use [missing points](common.md#source-clocks-and-missing-points) for no new visibility by closure (`not_reached`, including an already covered duplicate), unavailable evidence (`not_exposed`) or an inapplicable path (`not_applicable`). Never copy another attempt's update. Visibility follows complete receipt and validation start and precedes or coincides with processing closure, on comparable clocks. It can occur during validation or survive a later pool failure. Header receipt and proof verification alone do not establish visibility.

When `suppression` is observed, attach `wap_suppression` to the exact `pq.duty_completed` committee revision for each observed final decision. Record `checked` at the decisive lookup in the checking process and `decision` as `suppress` or `proceed`. An early positive check is decisive. If an early negative is rechecked, use the later decision. Include `covering_message` only for a known single decisive WOOF proof. A boolean cache hit supplies no proof ID. Proceeding can still end in publication failure. An absent check leaves the decision unknown.

For the same node, vote and covering signer set, positive `checked − wap_suppression_ready` means coverage became visible before the check. A tie leaves order unresolved. Confirm coverage still applied at lookup and use [comparable clocks](common.md#source-clocks-and-missing-points). Never infer which proof won from timing alone.
