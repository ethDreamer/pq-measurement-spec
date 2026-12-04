"""Semantic checks beyond JSON Schema; no proof verification or committee inference."""

from lifecycle import check_summary

MAX_RECORDED_BITS = 2048
SUMMARY_EVENTS = {"pq.aggregate_processed", "pq.aggregate_publication"}
IDENTITY_FIELDS = {"gossipsub": "gossip_message_id", "waggle": "woof_header_root"}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def bit_positions(bits):
    """Return exposed SSZ data positions; None denotes explicit unavailable data."""
    if "missing" in bits:
        return None
    length = bits["bit_length"]
    raw = bytes.fromhex(bits["ssz"][2:])
    require(0 <= length <= MAX_RECORDED_BITS, "bitlist exceeds telemetry bound")
    require(len(raw) == length // 8 + 1, "bitlist serialized length mismatch")
    delimiter = 1 << (length % 8)
    require(raw[-1] & delimiter != 0, "missing SSZ delimiter")
    require(raw[-1] < delimiter * 2, "nonzero unused bits above delimiter")
    return {i for i in range(length) if raw[i // 8] & (1 << (i % 8))}


def check_metadata(record):
    """Call after schema validation. Invalid cryptography is not a telemetry error."""
    event, data = record["event_name"], record["data"]
    if event in {"pq.aggregate_received", "pq.aggregate_receive_incomplete"}:
        occurrence = data["received"] if event == "pq.aggregate_received" else data["terminal"]
        require(record["timestamp_unix_ns"] == occurrence["unix_ns"], "Source event time differs from occurrence")
    if event == "pq.aggregate_receive_incomplete":
        require(data["terminal"]["process_id"] == data["tracking"]["process_id"] == record["process_id"],
                "Incomplete receive observation is not local to the tracker")
    if event not in SUMMARY_EVENTS:
        return
    publication = record["event_name"] == "pq.aggregate_publication"
    result = data["result"] if publication else data
    if publication:
        start = [data.get("handoff", {}), data["invoked"]]
        check_summary(record, [*start, result.get("at", {})], [*start, data["origin_dispatch"]])
    else:
        check_summary(record, [data["submitted"], data["admission"].get("at", {}),
                               data["started"], data["finished"]])
        if "mono_ns" in data["usable"]:
            check_summary(record, [data["usable"]])
    if data["metadata_status"] != "decoded":
        return
    vote, sizes = data["vote"], data["sizes"]
    if data["message"]["transport"] == "waggle":
        for field in ("ssz_bytes", "compressed_payload_bytes"):
            require(sizes[field] == {"missing": "not_exposed"}, f"WOOF has no whole GossipSub {field}")
    bits = vote["aggregation_bits"]
    positions = bit_positions(bits)
    signers = vote["signers"]
    if isinstance(signers, int) and "bit_length" in bits:
        require(signers <= bits["bit_length"], "signer count exceeds bit length")
    if positions is not None and isinstance(signers, int):
        require(signers == len(positions), "signer count does not match bitlist popcount")
    trusted_shape = (
        result.get("outcome") == "accepted"
        or data.get("pool_outcome") in {"inserted", "already_available"}
    )
    if trusted_shape:
        require(vote["committee_index"] != {"missing": "invalid_committee_bits"},
                "accepted/usable aggregate has invalid committee bits")
        if "members" in vote["committee"] and "bit_length" in bits:
            require(vote["committee"]["members"] == bits["bit_length"],
                    "accepted/usable aggregate committee length mismatch")
    # A decoded message rejected for a length mismatch retains its actual values.
    if isinstance(sizes["ssz_bytes"], int):
        if isinstance(sizes["proof_bytes"], int):
            require(sizes["proof_bytes"] <= sizes["ssz_bytes"], "proof exceeds whole SSZ size")
        if positions is not None:
            require(len(bytes.fromhex(bits["ssz"][2:])) <= sizes["ssz_bytes"],
                    "bitlist exceeds whole SSZ size")


def known_leaves(value, path=()):
    """Retain known bit_length even when bytes exceed the bound; omit missing tags."""
    if isinstance(value, dict):
        result = {}
        for key, child in value.items():
            if key != "missing":
                result.update(known_leaves(child, path + (key,)))
        return result
    return {path: value}


def aggregate_key(context, message):
    """Return the typed native identity under a resolved process context."""
    if context is None:
        return None
    transport = message["transport"]
    rule = context["aggregate_transports"].get(transport)
    require(rule is not None, "Aggregate transport is missing from its context")
    if "missing" in message:
        return None
    return (context["network"], context["genesis_root"], context["genesis_unix_ns"],
            message["topic"], transport, rule["identity_rule"], message[IDENTITY_FIELDS[transport]])


def check_metadata_sequence(records):
    """Check observed joins only; absent receipts/contexts remain coverage gaps.

    Committee state is attempt-dependent and compressed sizes are path-dependent.
    Neither is forced equal across observers. Unresolved refs stay unresolved.
    """
    contexts, receipts, messages, logical_records = {}, {}, {}, {}
    missing_receipt_ids = unresolved_receipts = unresolved_contexts = 0
    for record in records:
        key = (record["process_id"], record["event_seq"])
        if key in logical_records:
            require(logical_records[key] == record, "conflicting export-retry identity")
            continue
        logical_records[key] = record
        if record["event_name"] == "pq.context":
            ckey = (record["process_id"], record["context_id"])
            require(ckey not in contexts or contexts[ckey] == record["data"], "context conflict")
            contexts[ckey] = record["data"]

    def resolve(record):
        return contexts.get((record["process_id"], record["context_id"]))

    received_keys, incomplete_tracks = set(), set()
    for record in logical_records.values():
        event, data = record["event_name"], record["data"]
        if event == "pq.aggregate_receive_incomplete":
            check_metadata(record)
            context = resolve(record)
            aggregate_key(context, data["message"])
            if context is not None:
                hook = context["aggregate_transports"][data["message"]["transport"]]["incomplete_receive"]
                require(hook["coverage"] == "observed", "Incomplete receive conflicts with declared coverage")
            track = (data["tracking"]["process_id"], data["tracking"]["id"])
            require(track not in incomplete_tracks, "repeated terminal receive tracking")
            incomplete_tracks.add(track)
        if event != "pq.aggregate_received":
            continue
        check_metadata(record)
        ref = data["attempt"]
        rkey = (ref["process_id"], ref["id"])
        require(rkey not in receipts, "repeated first-receipt attempt")
        identity = aggregate_key(resolve(record), data["message"])
        if identity is not None:
            first = (record["process_id"], identity)
            require(first not in received_keys, "repeated first complete receipt")
            received_keys.add(first)
        receipts[rkey] = (data["message"], identity, data["received"])

    require(not incomplete_tracks.intersection(receipts), "Tracker used as a complete receipt ID")
    for record in logical_records.values():
        event, data = record["event_name"], record["data"]
        context = resolve(record)
        if event == "pq.duty_completed":
            for message in data.get("reused_messages", []):
                aggregate_key(context, message)
        if event not in SUMMARY_EVENTS:
            continue
        check_metadata(record)
        identity = aggregate_key(context, data["message"])
        if event == "pq.aggregate_processed":
            ref = data["receipt_attempt"]
            if "missing" in ref:
                missing_receipt_ids += 1
            else:
                rkey = (ref["process_id"], ref["id"])
                require(rkey not in incomplete_tracks, "Retry references an incomplete receive tracker")
                if rkey in receipts:
                    message, received_identity, received = receipts[rkey]
                    require(message == data["message"], "reprocessing receipt/message mismatch")
                    if received_identity is not None and identity is not None:
                        require(received_identity == identity, "reprocessing receipt/identity scope mismatch")
                    # Submission may already have dispatched a reconstruction/decode worker.
                    # Compare only full-object validation and production availability here.
                    check_summary(record, [received, data["started"], data["finished"]],
                                  [received, data["usable"]])
                else:
                    unresolved_receipts += 1
        if context is None:
            unresolved_contexts += 1
        if data["metadata_status"] != "decoded" or identity is None:
            continue
        immutable = {k: v for k, v in data["vote"].items() if k != "committee"}
        immutable["sizes"] = {k: data["sizes"][k] for k in ("ssz_bytes", "proof_bytes")}
        leaves = known_leaves(immutable)
        previous = messages.setdefault(identity, {})
        for field, value in leaves.items():
            require(field not in previous or previous[field] == value,
                    f"conflicting immutable metadata: {'.'.join(field)}")
            previous[field] = value
    return {"message_keys": len(messages), "unresolved_receipts": unresolved_receipts,
            "unresolved_contexts": unresolved_contexts, "missing_receipt_ids": missing_receipt_ids}
