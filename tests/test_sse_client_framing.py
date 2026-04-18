"""Mirror browser SSE framing: CRLF must not block event delivery."""


def _frames_from_buffer(buf: str) -> tuple[list[tuple[str, str]], str]:
    """Return (list of (event_type, payload), remaining buf) like index.html readSSE."""
    buf = buf.replace("\r\n", "\n").replace("\r", "\n")
    events: list[tuple[str, str]] = []
    while True:
        frame_end = buf.find("\n\n")
        if frame_end == -1:
            break
        frame = buf[:frame_end]
        buf = buf[frame_end + 2 :]
        if not frame.strip():
            continue
        event_type = "message"
        data_lines: list[str] = []
        for line in frame.split("\n"):
            if line.startswith("event:"):
                event_type = line[6:].strip()
            elif line.startswith("data:"):
                payload = line[5:]
                if payload.startswith(" "):
                    payload = payload[1:]
                data_lines.append(payload)
        events.append((event_type, "\n".join(data_lines)))
    return events, buf


def test_lf_only_framing() -> None:
    raw = "event: session\ndata: abc\n\n"
    ev, rest = _frames_from_buffer(raw)
    assert ev == [("session", "abc")]
    assert rest == ""


def test_crlf_framing() -> None:
    raw = "event: session\r\ndata: abc\r\n\r\n"
    ev, rest = _frames_from_buffer(raw)
    assert ev == [("session", "abc")]
    assert rest == ""


def test_crlf_split_across_chunks() -> None:
    ev, buf = _frames_from_buffer("event: token\r\nda")
    assert ev == []
    ev2, _ = _frames_from_buffer(buf + "ta: hi\r\n\r\n")
    assert ev2 == [("token", "hi")]


def test_preserves_leading_space_in_data_payload() -> None:
    raw = "event: token\ndata:  I'm here\n\n"
    ev, rest = _frames_from_buffer(raw)
    assert ev == [("token", " I'm here")]
    assert rest == ""
