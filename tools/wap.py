"""WAP semantic checks after pq.schema.json validation."""
from lifecycle import check_summary

NEVER = 2**32 - 1


def require(condition, message):
    if not condition:
        raise ValueError(message)


def elapsed_us(start, end):
    require(start["process_id"] == end["process_id"], "WAP clock mismatch")
    ns = int(end["mono_ns"]) - int(start["mono_ns"])
    require(ns >= 0, "Reversed WAP points")
    return ns // 1000


def check_requests(data):
    req = data["wap_requests"]
    start = req["started"]
    require(start["process_id"] == data["tracking"]["process_id"], "Wrong WAP tracker")
    progress = data["waggle_progress"]
    end = data.get("received", data.get("terminal"))
    for point in (progress["header_ready"], progress["first_valid_piece"], data["reconstruction_ready"]):
        if "mono_ns" in point:
            elapsed_us(start, point)
    limit = elapsed_us(start, end) if start["process_id"] == end["process_id"] else NEVER - 1
    for field in ("first_available_us", "first_request_us", "first_write_us"):
        vector = req.get(field)
        if isinstance(vector, list):
            require(all(v == NEVER or v <= limit for v in vector), "WAP offset past closure")
    for i, admitted in enumerate(req["first_request_us"]):
        writes = req.get("first_write_us")
        if isinstance(writes, list):
            require(writes[i] >= admitted, "WAP write before admission or without request")
        if req.get("first_write_tags") and req["first_write_tags"][i]:
            require(isinstance(writes, list) and writes[i] != NEVER, "Tag without request write")
        if admitted == NEVER:
            for field in ("providers_at_request", "retries", "timeouts"):
                require(not isinstance(req[field], list) or req[field][i] == 0, "Count without request")
        if isinstance(req["timeouts"], list) and isinstance(req["retries"], list):
            require(req["timeouts"][i] <= req["retries"][i] + 1, "Too many timed-out attempts")


def check_acceleration(data):
    acceleration, requests = data["wap_acceleration"], data["wap_requests"]
    require(requests["sample"] in {"duty", "both"}, "Acceleration requires a duty sample")
    start = requests["started"]
    eligible, ended = acceleration["eligible_at"], acceleration["ended_at"]
    elapsed_us(start, eligible)
    progress = data["waggle_progress"]
    header = progress["header_ready"]
    require(header.get("missing") != "not_reached", "Acceleration eligibility requires a verified header")
    if "mono_ns" in header:
        elapsed_us(header, eligible)
    active = acceleration.get("activated_at", eligible)
    elapsed_us(eligible, active)
    elapsed_us(active, ended)
    ready = data["reconstruction_ready"]
    closure = data.get("received", data.get("terminal"))
    for point in (ready, closure):
        if point.get("process_id") == start["process_id"]:
            elapsed_us(ended, point)
    first_piece_ns = int(progress["first_valid_piece"].get("mono_ns", 0))
    retained_lower_ns = [None if offset == NEVER else first_piece_ns + 1000 * offset
                         for offset in progress["piece_offsets_us"]]

    def check_remaining(point, remaining):
        at = int(point["mono_ns"])
        # Equal timestamps and the microsecond retention buckets leave event order unresolved.
        definitely_missing = sum(lower is None or lower > at for lower in retained_lower_ns)
        definitely_retained = sum(lower is not None and lower + 999 < at for lower in retained_lower_ns)
        require(definitely_missing <= remaining <= 64 - definitely_retained,
                "Missing piece snapshot conflicts with retained offsets")

    final_lower_ns = None if None in retained_lower_ns else max(retained_lower_ns)
    end_ns = int(ended["mono_ns"])
    require(final_lower_ns is None or end_ns < final_lower_ns + 1000,
            "Acceleration continued after final retention")
    if acceleration["termination"] == "complete":
        require(final_lower_ns is not None and end_ns >= final_lower_ns,
                "Acceleration completion conflicts with final retention")
        if "mono_ns" in ready:
            require(ended == ready, "Acceleration completion must occur at final retention")
    if acceleration["termination"] == "tracker_closed":
        require("terminal" in data and ended == closure, "Tracker-closed acceleration requires incomplete closure")

    coverage = acceleration["max_provider_coverage_at_eligibility"]
    remaining = acceleration["pieces_remaining"]
    check_remaining(eligible, remaining)
    if isinstance(coverage, int):
        require(coverage <= remaining, "Provider covers more than the missing pieces at eligibility")
    if "activated_at" in acceleration:
        active_remaining = acceleration["pieces_remaining_at_activation"]
        require(active_remaining <= remaining, "Missing pieces increased after acceleration eligibility")
        check_remaining(active, active_remaining)
        coverage = acceleration["max_provider_coverage_at_activation"]
        if isinstance(coverage, int):
            require(coverage <= active_remaining, "Provider covers more than the missing pieces at activation")

    def bitmap(field):
        return int.from_bytes(bytes.fromhex(acceleration[field][2:]), "little")

    accelerated = bitmap("accelerated_requests")
    redundant = bitmap("redundant_requests")
    require(accelerated.bit_count() <= acceleration.get("pieces_remaining_at_activation", 0),
            "Accelerated bits exceed missing pieces at activation")
    require(redundant & accelerated == redundant, "Redundancy must be an accelerated admission")
    require(acceleration["strategy"] != "parallel" or redundant == 0, "Parallel admits no redundant requests")
    providers = acceleration["distinct_providers_used"]
    require(bool(providers) == bool(accelerated), "Accelerated admissions and provider count disagree")

    first_batch = acceleration["first_request_batch_size"]
    advertisers = acceleration["advertising_providers"]
    capacity_eligible = requests["providers_at_request"]
    retries = requests["retries"]
    attempts = 0
    active_offset = elapsed_us(start, active)
    end_offset = elapsed_us(start, ended)
    distinct_admissions = sum(offset != NEVER for offset in requests["first_request_us"])
    for index, admitted in enumerate(requests["first_request_us"]):
        bit = 1 << index
        peak = acceleration["max_concurrent_requests"][index]
        require(bool(peak) == (admitted != NEVER), "Concurrency conflicts with request admission")
        if isinstance(first_batch, list):
            require(bool(first_batch[index]) == (admitted != NEVER), "First batch conflicts with request admission")
            require(first_batch[index] <= distinct_admissions, "First batch exceeds distinct admitted pieces")
        if isinstance(advertisers, list):
            require(admitted != NEVER or advertisers[index] == 0, "Advertiser count without first reservation")
            if isinstance(capacity_eligible, list):
                require(advertisers[index] >= capacity_eligible[index], "Advertisers fewer than capacity-eligible providers")
        if isinstance(retries, list):
            require(peak <= retries[index] + 1, "Concurrency exceeds all admitted attempts")
        if accelerated & bit:
            require(admitted != NEVER and admitted <= end_offset, "Accelerated bit lacks admission by episode end")
            retained = retained_lower_ns[index]
            # Only accelerated admissions target still-missing pieces. Ordinary requests may race retention.
            earliest_ns = max(int(active["mono_ns"]), int(start["mono_ns"]) + admitted * 1000)
            require(retained is None or retained + 999 >= earliest_ns,
                    "Accelerated piece already retained before activation or first admission")
            if isinstance(retries, list):
                attempts += retries[index] + 1
                require(retries[index] or admitted >= active_offset, "Only admission precedes acceleration")
        if redundant & bit:
            require(peak >= 2, "Redundant admission requires overlapping requests")
    if isinstance(retries, list):
        require(providers <= attempts, "Distinct providers exceed all attempts for accelerated bits")


def check_wap(record, context=None):
    event, data = record["event_name"], record["data"]
    if event == "pq.context" and "wap" in data:
        transport = data["aggregate_transports"].get("waggle")
        if data["wap"]["requests"]["coverage"] == "observed":
            require(transport and transport["piece_progress"]["coverage"] == "observed" and
                    transport["incomplete_receive"]["coverage"] == "observed",
                    "Request diagnostics require sampled progress and incomplete coverage")
        if data["wap"]["request_writes"]["coverage"] == "observed":
            require(data["wap"]["requests"]["coverage"] == "observed", "Writes require request admission")
        acceleration = data["wap"].get("acceleration", {})
        if acceleration.get("coverage") == "observed":
            require(data["wap"]["requests"]["coverage"] == "observed", "Acceleration requires request admission")
        for key in ("service", "suppression_ready"):
            if data["wap"][key]["coverage"] == "observed":
                require(transport, f"{key} requires Waggle transport")
        return
    profile = context.get("wap") if context else None
    if "wap_requests" in data:
        hook = "requests"
        check_requests(data)
        if "wap_acceleration" in data:
            check_acceleration(data)
            if context is not None:
                acceleration = profile.get("acceleration", {}) if profile else {}
                require(acceleration.get("coverage") == "observed" and
                        data["wap_acceleration"]["strategy"] in acceleration["strategies"],
                        "Acceleration attachment conflicts with context")
        if profile:
            writes = data["wap_requests"].get("first_write_us")
            coverage = profile["request_writes"]["coverage"]
            if coverage == "observed":
                require(writes is not None, "Missing declared WAP write observation")
            elif coverage == "not_exposed":
                require(not isinstance(writes, list), "Write vector without write coverage")
            else:
                require(writes is None, "Write field on disabled or inapplicable path")
    elif event == "pq.aggregate_processed" and data["message"]["transport"] == "waggle":
        hook = "suppression_ready"
        ready = data.get("wap_suppression_ready")
        if ready is None:
            require(not profile or profile[hook]["coverage"] != "observed", "Missing suppression readiness")
            return
        if "mono_ns" in ready:
            require(data["metadata_status"] == "decoded" and data["outcome"] not in {"rejected", "not_reached"}
                    and data["admission"]["outcome"] not in {"rejected", "not_reached", "pending"},
                    "Invalid suppression readiness")
            check_summary(record, [data["submitted"], data["started"], ready])
    elif "wap_suppression" in data:
        hook = "suppression"
        decision = data["wap_suppression"]
        checked = decision["checked"]
        for point in (data["terminal"], data.get("published_at", {})):
            if "mono_ns" in point and checked["process_id"] == point["process_id"]:
                elapsed_us(checked, point)
        if decision["decision"] == "suppress":
            require(data["outcome"] == "suppressed", "Suppression requires suppressed duty")
        if "covering_message" in decision:
            require(decision["decision"] == "suppress" and decision["covering_message"]["slot"] == data["slot"],
                    "Covering proof conflicts with duty or decision")
    elif event == "pq.wap_service":
        hook = "service"
        indices, offsets = data["requested_indices"], data["response_offsets_us"]
        require(indices == sorted(indices) and len(indices) == len(offsets), "Misaligned WAP responses")
        end = data["terminal"]
        require(end["process_id"] == record["process_id"] and end["unix_ns"] == record["timestamp_unix_ns"],
                "Wrong provider closure")
        limit = elapsed_us(data["request_received"], end)
        require(all(v == NEVER or v <= limit for v in offsets), "Response past closure")
    else:
        return
    if context is not None:
        require(profile and profile[hook]["coverage"] == "observed",
                "WAP attachment conflicts with context")
