# Implementing gossip bandwidth measurements

Use the [bandwidth profile](../spec/bandwidth.md) to classify complete and partial gossip payload copies. Verify the actual client and networking library revisions before choosing hooks.

- Inspect RX from decoded RPC entries through filtering, routing and duplicate handling. Include ordinary and library-specific partial-message paths. Check for an RPC inspector, peer gate or queue ahead of the candidate hook. Document any decoder-to-hook buffering or dispatch and keep delay-sensitive comparisons scoped to equivalent boundaries.
- Inspect each TX path for successful peer-buffer acceptance. Exercise closed and unwritable/buffered channels, full queues, exceptions, partial batch admission and delayed write failures. Verify actual buffer acceptance before using a callback timestamp. Send completion can occur later. Keep accepted copies counted when later delivery fails.
- Keep callbacks lightweight and read-only. Confirm they preserve existing allocation, encode-once and queue fast paths. Measure encoded payload bytes at the declared boundary and keep protobuf framing counters separate.
- Declare unsupported directions or paths as `not_exposed` and preserve supported descriptor coverage. Validate applicability of any partial-unit descriptor against the active protocol. Announcements, request/repair and control frames require separate protocol-specific accounting.

Run the [client conformance and pilot tests](../spec/bandwidth.md#required-conformance-and-pilot-tests) and verify the actual metric and context data in [ingestion](ingestion.md#optional-bandwidth-profile).
