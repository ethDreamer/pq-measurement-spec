# Implementing bandwidth measurements

Verify the actual client and networking library revisions when choosing [bandwidth hooks](../spec/bandwidth.md).

## Gossip payloads

- Inspect RX from decoded RPC entries through filtering, routing and duplicate handling. Include ordinary and library-specific partial-message paths. Check for an RPC inspector, peer gate or queue ahead of the candidate hook. Document any decoder-to-hook buffering or dispatch and keep delay-sensitive comparisons scoped to equivalent boundaries.
- Inspect each TX path for successful peer-buffer acceptance. Exercise closed and unwritable/buffered channels, full queues, exceptions, partial batch admission and delayed write failures. Verify actual buffer acceptance before using a callback timestamp. Send completion can occur later. Keep accepted copies counted when later delivery fails.
- Keep callbacks lightweight and read-only. Confirm they preserve existing allocation, encode-once and queue fast paths. Measure encoded payload bytes at the declared boundary and keep protobuf framing counters separate.
- Declare unsupported directions or paths as `not_exposed` and preserve supported descriptor coverage. Validate applicability of any partial-unit descriptor against the active protocol. Announcements, request/repair and control frames require separate protocol-specific accounting.

## Optional Waggle aggregate entries

- Bind direction and category from the selected subscription. Capture raw field lengths on decoded RX before application field decode and dispatch. Count TX in the actual successful peer queue branch. Include piggybacks, repeated entries and ID-only sends once each.
- In PQ-from-genesis Waggle runs, report a removed GossipSub aggregate path as inactive. Check pre-PQ/fallback traffic separately where configured. Test that actual mux counters include selected Waggle streams on TCP and QUIC.
- The eight optional series add up to 288,000 points per node-hour at 100 ms for both directions. Use a stable cohort and keep sampled PQ per-object progress independent of cumulative byte/entry counters.

## Optional P2P stream and Req/Resp bytes

- For total stream bytes, prefer sampling the existing stream I/O counters on the bandwidth meter if the counters match the boundary and cover all configured transports. Verify reads after decryption and demultiplexing, and writes accepted into the local stream transport. For TCP with Noise and a multiplexer, this is the mux substream. For QUIC, it is the QUIC stream. Preserve ordinary Prometheus collection.
- For method attribution, bind the registered method once on the selected Req/Resp stream and observe the actual I/O under its framer. Test both initiator roles, partial operations with later failures, and buffered sends. With lazy negotiation, a successful call into an upper buffer may precede acceptance of its first RPC bytes at the stream boundary. Keep negotiation bytes out of method counts and declare directions with unverifiable prefixes unavailable.
- Share process resource identity with the existing gossip counters. Start each instrument's accounting epoch at its zero baseline. At 100 ms, the two total-stream directions add up to 72,000 points per node-hour. The 34 method-direction series add up to 1,224,000.

## Optional protocol and object bytes

- Observe both stream roles at the selected I/O boundary. Preserve positive counts across a later failure and carry the wrapper through any codec transition. Exercise vectored I/O and unaccepted queues. Attach Waggle totals at the carrier boundary for all active strategies and check WOOF object attribution independently.
- For an observed partition, preserve the original field spans. Test partial TX and RX read-ahead, duplicate or unsupported fields, mixed full topics, maintenance, alternate stream roles and bounded ID provenance. Verify settled totals before interpreting a remainder.
- For aggregate TX only, carry the existing native ID with the encoded frame and intersect its owned spans with successful write prefixes. Declare other paths separately. Use a bounded accumulator and async logger for indexed batches and coverage seals. Test a capped queue, a stalled collector and a restart through the declared cohort deadline.
- Keep publication, receipt and verified identity hooks independent of accounting closure. Verify that late aliases resolve earlier native rows, and check DA root and index evidence before merging complete and partial forms.

Run the [client conformance and pilot tests](../spec/bandwidth.md#required-conformance-and-pilot-tests) and verify the actual metric and context data in [ingestion](ingestion.md#optional-bandwidth-profile).
