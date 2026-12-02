# Bandwidth hook implementation notes

These are source-inspection findings, **not implementation or deployment certification**. The normative boundaries are in [BANDWIDTH.md](../spec/bandwidth.md). A library metric with a similar name is not sufficient evidence of conformity.

| Client | Inspected source/dependency | Required work |
| --- | --- | --- |
| Lighthouse | `sigp/lighthouse@b261e788`; `ethDreamer/rust-libp2p@5f32482b` | Complete payload RX before filtering and TX after successful peer-queue push already exist. Extend the Rust partial-message path for body/metadata and update pins; bounded categories replace per-topic scaling. |
| Prysm | `OffchainLabs/prysm@1474900d`; `go-libp2p-pubsub@c2780c04` | Raw RPC tracer covers complete and partial fields. Extend accounting/categories; verify no RPC inspector rejects before RX hook. Don't use protobuf-size counters as payload bytes. |
| Lodestar | `ChainSafe/lodestar@589e27b0`; `@libp2p/gossipsub17.2.2` | Add decoded-RPC RX and successful-buffer TX callbacks in `libp2p/js-libp2p`, including both send paths. Existing batched metric runs even after a push throws; do not reuse blindly. |
| Teku | `Consensys/teku@6e18e596`, next-devnet `e9f01007`; `jvm-libp2p1.4.0` | RX listener follows peer gating; TX listener precedes write submission. Add earlier RX hook and prototype precise Netty accepted-buffer TX boundary. Until tested, TX is `not_exposed`. |
| Nimbus | `status-im/nimbus-eth2@9ad17ee0`; `vacp2p/nim-libp2p@5ada87dc` | Add lightweight read-only callbacks after decode/before rate limits and after actual split/queue acceptance. Generic mutable observers fire before rejection and disable encode-once broadcasting. Preserve fast paths. |

Recommended source change locations: each client's collector/export adapter; Rust, JS, JVM and Nim networking dependencies as above; Prysm's current raw tracer appears sufficient without an ordinary-gossip dependency patch. Confirm the actual target branch/dependency before implementation—pins identify the audit, not a required release.

Teku's focused prototype must distinguish closed channel, immediate rejection, unwritable/buffered channel and delayed write failure. Successful future completion is not automatically the acceptance timestamp, and counting a pre-write callback then subtracting every later failure is incorrect.

Across clients, decoder-to-router queues can precede the observed RX callback. Declare that delay; do not compare callback bursts as identical physical ingress timing. Changing the actual decode path to propagate decode-completion timestamps would be additional scope. No networking-protocol changes or per-peer exported events are required by the baseline.

Future networking proposals' announcement, request/repair and control accounting remain separate protocol-specific work. This release does not claim those are covered by ordinary gossip payload descriptors.
