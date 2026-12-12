"""WAP semantic checks after pq.schema.json validation."""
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
        vector = req[field]
        if isinstance(vector, list):
            require(all(v == NEVER or v <= limit for v in vector), "WAP offset past closure")
    for i, admitted in enumerate(req["first_request_us"]):
        writes = req["first_write_us"]
        if isinstance(writes, list):
            require(writes[i] >= admitted, "WAP write before admission or without request")
        if req.get("first_write_tags") and req["first_write_tags"][i]:
            require(isinstance(writes, list) and writes[i] != NEVER, "Tag without request write")
        if admitted == NEVER:
            for field in ("providers_at_request", "retries", "timeouts"):
                require(not isinstance(req[field], list) or req[field][i] == 0, "Count without request")
        if isinstance(req["timeouts"], list) and isinstance(req["retries"], list):
            require(req["timeouts"][i] <= req["retries"][i] + 1, "Too many timed-out attempts")


def check_wap(record, context=None):
    event, data = record["event_name"], record["data"]
    if event == "pq.context" and "wap" in data:
        transport = data["aggregate_transports"].get("waggle")
        if data["wap"]["requests"]["coverage"] == "observed":
            require(transport and transport["piece_progress"]["coverage"] == "observed" and
                    transport["incomplete_receive"]["coverage"] == "observed",
                    "Request diagnostics require sampled progress and incomplete coverage")
        if data["wap"]["service"]["coverage"] == "observed":
            require(transport, "Service requires Waggle transport")
        return
    if "wap_requests" in data:
        hook = "requests"
        check_requests(data)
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
        require("wap" in context and context["wap"][hook]["coverage"] == "observed",
                "WAP attachment conflicts with context")
