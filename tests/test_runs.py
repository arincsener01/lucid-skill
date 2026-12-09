import asyncio
import json
import logging
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock

import pytest
from typer.testing import CliRunner

from lucid_skill import adapters, cli
from lucid_skill.adapters.tail import LineTail, SessionTail, TurnEnd
from lucid_skill.models import Message, ToolCall, ToolKind
from lucid_skill.runs.bus import EventBus, RunEnded, RunEvent, RunStarted
from lucid_skill.runs.segment import Segmenter
from lucid_skill.runs.tracker import Tracker
from lucid_skill.runs.watch import RunWatcher

GOLDEN = Path(__file__).parent / "golden"


def hms(s: str) -> datetime:
    """A time on the day most cases were recorded, or a full date and time."""
    return datetime.fromisoformat(f"{s if 'T' in s else '2026-11-08T' + s}+00:00")


# Run boundaries from each case's notes.md: (start, end or None, end reason)
EXPECTED_RUNS = {
    "claude_refactor": [("13:34:09", "13:34:32", "turn_end")],
    "claude_bugfix": [("13:34:59", "13:35:17", "turn_end")],
    "claude_checkout_feature": [("2026-11-18T18:56:20", "2026-11-18T18:56:39", "turn_end")],
    "codex_research": [("13:32:37", "13:33:55", "turn_end")],
    "codex_feature_plan": [("13:36:07", "13:37:03", "turn_end")],
    "claude_pending_approval": [("13:32:31", None, None)],
    "claude_interrupted": [("13:34:59", None, None)],
    "claude_plan_web_subagent": [("15:15:59", "15:17:09", "turn_end")],
}


def replay(case: str, tmp_path: Path) -> RunWatcher:
    """Read a whole golden log as if live, judged at the moment its last line was written."""
    session = GOLDEN / case / "session.jsonl"
    harness = "codex" if adapters.codex.is_rollout(session) else "claude_code"
    w = RunWatcher(case, session, harness, hooks=tmp_path / "none.ndjson")
    last = adapters.parse(session).events[-1]
    w.poll(now=last.at if isinstance(last, Message) else last.started_at)
    return w


@pytest.mark.parametrize("case", EXPECTED_RUNS)
def test_golden_run_boundaries(case, tmp_path):
    runs = replay(case, tmp_path).segmenter.runs
    assert len(runs) == len(EXPECTED_RUNS[case])
    for run, (start, end, reason) in zip(runs, EXPECTED_RUNS[case], strict=True):
        assert abs(run.started_at - hms(start)) < timedelta(seconds=1)
        if end is None:
            assert run.ended_at is None and run.state == "active"
        else:
            assert abs(run.ended_at - hms(end)) < timedelta(seconds=2)
            assert run.end_reason == reason


def test_every_golden_case_has_expected_runs():
    assert {p.name for p in GOLDEN.iterdir() if p.is_dir()} == set(EXPECTED_RUNS)


# --- tracking -----------------------------------------------------------------------------


class Recorder:
    def __init__(self):
        self.delivered: list[Message | ToolCall] = []
        self.cancelled: list[str] = []

    def deliver(self, run, event):
        self.delivered.append(event)

    def cancel(self, run_id):
        self.cancelled.append(run_id)

    def end(self, run):
        pass


def stream(case="claude_plan_web_subagent"):
    seg = Segmenter("a")
    out = []
    for item in SessionTail(GOLDEN / case / "session.jsonl", "claude_code").read():
        out += seg.feed(item)
    return out


def test_tracking_mid_run_sends_the_prompt_and_only_later_events():
    events = stream()
    split = 10  # track after the 10th bus event
    at = events[split].event.started_at - timedelta(milliseconds=1)
    rec = Recorder()
    tracker = Tracker(rec, clock=lambda: at)
    for e in events[:split]:
        tracker.handle(e)
    tracker.track("a")
    for e in events[split:]:
        tracker.handle(e)

    prompt, *rest = rec.delivered
    assert prompt.role == "user" and prompt.text.startswith("Work in this order")
    before = [e.event for e in events[:split] if isinstance(e, RunEvent)]
    assert not any(any(d is b for d in rest) for b in before)
    assert rest == [e.event for e in events[split:] if isinstance(e, RunEvent)]
    assert all((d.at if isinstance(d, Message) else d.started_at) >= at for d in rest)


def test_untrack_stops_every_call_to_downstream():
    events = stream()
    downstream = Mock()
    tracker = Tracker(downstream, clock=lambda: datetime(2000, 1, 1, tzinfo=UTC))
    tracker.handle(events[0])
    tracker.track("a")
    for e in events[1:5]:
        tracker.handle(e)
    tracker.untrack("a")
    downstream.cancel.assert_called_once_with("a#1")
    downstream.reset_mock()
    for e in events[5:]:
        tracker.handle(e)
    assert downstream.method_calls == []


def two_runs():
    seg = Segmenter("a")
    t0 = datetime(2026, 1, 1, tzinfo=UTC)
    msg = lambda role, s, text: Message(role=role, at=t0 + timedelta(seconds=s), text=text)  # noqa: E731
    out = seg.feed(msg("user", 0, "first")) + seg.feed(msg("assistant", 1, "ok"))
    out += seg.feed(TurnEnd(t0 + timedelta(seconds=2)))
    out += seg.feed(msg("user", 10, "second")) + seg.feed(msg("assistant", 11, "ok"))
    return out


@pytest.mark.parametrize("follow, tracked_second", [(False, False), (True, True)])
def test_tracking_is_per_run_unless_follow(follow, tracked_second):
    events = two_runs()
    rec = Recorder()
    tracker = Tracker(rec, follow=follow, clock=lambda: datetime(2000, 1, 1, tzinfo=UTC))
    tracker.handle(events[0])
    tracker.track("a")
    changes = []
    for e in events[1:]:
        changes += tracker.handle(e)
    texts = [d.text for d in rec.delivered]
    assert texts[:2] == ["first", "ok"]
    assert ("second" in texts) is tracked_second
    assert changes[0].tracking is False
    assert ("a" in tracker.tracked) is tracked_second


def test_tracking_an_idle_agent_follows_its_next_run():
    events = two_runs()
    rec = Recorder()
    tracker = Tracker(rec, clock=lambda: datetime(2026, 1, 1, 0, 0, 5, tzinfo=UTC))
    for e in events[:3]:  # the first run has ended: the agent is idle
        tracker.handle(e)
    tracker.track("a")
    changes = []
    for e in events[3:]:
        changes += tracker.handle(e)
    assert [c.tracking for c in changes] == [False, True]
    assert tracker.tracked["a"].prompt == "second"
    assert "second" in [d.text for d in rec.delivered]
    assert not tracker.tracked["a"].tracked_from > tracker.tracked["a"].started_at  # whole run


def test_a_run_resumed_after_idle_stays_tracked():
    seg = Segmenter("a", idle_after_s=60)
    out = seg.feed(user(0, "big task")) + seg.feed(said(1))
    rec = Recorder()
    tracker = Tracker(rec, clock=lambda: at(2))
    for e in out:
        tracker.handle(e)
    tracker.track("a")
    later = seg.tick(at(100)) + seg.feed(said(120, "still on it"))
    for e in later:
        tracker.handle(e)
    run = tracker.tracked["a"]
    assert run.run_id == "a#2" and run.resumed and run.prompt == "big task"
    assert rec.delivered[-1].text == "still on it"


# --- segmentation edge cases --------------------------------------------------------------


T0 = datetime(2026, 1, 1, tzinfo=UTC)


def at(s):
    return T0 + timedelta(seconds=s)


def user(s, text):
    return Message(role="user", at=at(s), text=text)


def said(s, text="ok"):
    return Message(role="assistant", at=at(s), text=text)


def call(s, ended=True):
    return ToolCall(
        id=f"c{s}", kind=ToolKind.SHELL, started_at=at(s), ended_at=at(s) if ended else None
    )


def test_prompt_without_reaction_is_not_a_run():
    seg = Segmenter("a")
    for item in (user(0, "<command-name>/clear</command-name>"), user(5, "real"), said(6)):
        seg.feed(item)
    assert [r.prompt for r in seg.runs] == ["real"]


def test_next_prompt_ends_the_run():
    seg = Segmenter("a")
    for item in (user(0, "one"), said(1), user(5, "two"), said(6)):
        seg.feed(item)
    assert [(r.prompt, r.end_reason) for r in seg.runs] == [("one", "next_prompt"), ("two", None)]


def test_idle_minute_ends_the_run_unless_a_call_is_open():
    seg = Segmenter("a")
    seg.feed(user(0, "go"))
    seg.feed(call(1, ended=False))  # e.g. waiting for approval
    assert seg.tick(at(500)) == []
    seg.runs[0]  # still active
    seg._open["c1"].ended_at = at(400)
    assert seg.tick(at(500)) == []  # its result is to be answered yet
    seg.feed(said(510))
    assert seg.tick(at(569)) == []
    [ended] = seg.tick(at(570))
    assert isinstance(ended, RunEnded) and ended.run.end_reason == "idle"
    assert seg.tick(at(30)) == []


def test_a_long_call_does_not_split_the_run_when_it_ends():
    # agent-2's case: a 3.5 minute command; its result is not 3.5 minutes of silence.
    seg = Segmenter("a")
    seg.feed(user(0, "mimari bir değişiklik"))
    seg.feed(call(5, ended=False))
    assert seg.tick(at(100)) == []  # running
    seg._open["c5"].ended_at = at(212)  # the tail fills in the result in place
    assert seg.tick(at(215)) == []  # the run goes on
    seg.feed(said(220))
    assert [(r.prompt, r.state) for r in seg.runs] == [("mimari bir değişiklik", "active")]
    [ended] = seg.tick(at(300))  # a real quiet minute after the last activity
    assert ended.run.end_reason == "idle" and ended.run.ended_at == at(220)


def test_a_log_read_at_once_is_cut_like_one_read_live():
    # Reopened, luseit reads the whole log in one go: calls arrive already finished and no
    # clock ticks between events. The runs must still be the ones it saw live.
    seg = Segmenter("a")
    seg.feed(user(0, "go"))
    long = call(5)
    long.ended_at = at(212)  # a 3.5 minute command, finished by the time it is read
    seg.feed(long)
    seg.feed(said(220))  # 8 s after the command: the same run
    assert len(seg.runs) == 1
    seg.feed(said(400))  # 3 quiet minutes in the log: the run had ended, as live
    assert [(r.end_reason, r.ended_at, r.resumed) for r in seg.runs] == [
        ("idle", at(220), False),
        (None, None, True),
    ]


def test_a_run_goes_on_while_the_agent_thinks_about_a_result():
    # LS-15: one piece of work was cut in three, at 72 s of thinking after a finished call.
    seg = Segmenter("a")
    seg.feed(user(0, "go"))
    seg.feed(call(5))
    assert seg.tick(at(5 + 72)) == [] and seg.tick(at(5 + 899)) == []
    [ended] = seg.tick(at(5 + 900))  # nothing at all for this long: it is not coming back
    assert ended.run.end_reason == "idle"


def test_words_before_a_call_do_not_end_the_run():
    seg = Segmenter("a")
    seg.feed(user(0, "go"))
    seg.feed(Message(role="assistant", at=at(5), text="Now the page.", goes_on=True))
    assert seg.tick(at(200)) == []  # a long file is being written
    seg.feed(call(300))  # and as read at once
    seg.feed(said(310, "Done."))
    assert len(seg.runs) == 1
    [ended] = seg.tick(at(370))
    assert ended.run.ended_at == at(310)


def test_a_prompt_from_a_hook_waits_for_the_agents_first_thought():
    seg = Segmenter("a")
    seg.prompt_submitted("go", at(0))
    seg._last_activity = at(0)
    assert seg.tick(at(184)) == []


def test_an_interrupt_ends_the_run_at_once():
    seg = Segmenter("a")
    seg.feed(user(0, "go"))
    seg.feed(call(5))
    [ended] = seg.feed(user(8, "[Request interrupted by user]"))
    assert isinstance(ended, RunEnded) and len(seg.runs) == 1


def test_claude_says_when_its_words_are_not_the_last():
    def record(stop):
        return json.dumps({
            "type": "assistant", "timestamp": at(1).isoformat(),
            "message": {"id": "m", "stop_reason": stop, "content": [
                {"type": "text", "text": "ok"}]},
        })  # fmt: skip

    for stop, goes_on in (("tool_use", True), ("end_turn", False), (None, False)):
        [message] = adapters.claude_code.Parser().feed(record(stop))
        assert message.goes_on is goes_on
        assert "goes_on" not in message.model_dump()  # only for cutting runs


def test_a_reply_written_late_cuts_the_same_runs_live_and_read_at_once(tmp_path):
    """Claude writes a reply's records together when it is whole; their times are older. The
    72 quiet seconds of the file (19:10:32 to 19:11:44) are not quiet in the records."""

    def record(s, kind, *blocks, stop=None):
        return json.dumps({
            "type": kind, "timestamp": at(s).isoformat(),
            "message": {"id": f"m{s}", "stop_reason": stop, "content": list(blocks)},
        })  # fmt: skip

    def use(id):
        return {"type": "tool_use", "id": id, "name": "Edit", "input": {"file_path": "a.py"}}

    def result(id):
        return {"type": "tool_result", "tool_use_id": id, "content": "ok"}

    text = {"type": "text", "text": "words"}
    writes = [  # when the file gets them, and what
        (0, [record(0, "user", {"type": "text", "text": "go"})]),
        (3, [record(2, "assistant", use("a"), stop="tool_use")]),
        (4, [record(4, "user", result("a"))]),
        (76, [record(5, "assistant", text, stop="tool_use"),
              record(70, "assistant", use("b"), stop="tool_use")]),
        (77, [record(77, "user", result("b"))]),
        (160, [record(160, "assistant", text, stop="end_turn")]),
    ]  # fmt: skip
    log = tmp_path / "s.jsonl"
    log.write_text("")
    live = RunWatcher("a", log, "claude_code", hooks=tmp_path / "none")
    for now in range(230):
        with log.open("a") as f:
            f.writelines(line + "\n" for when, lines in writes if when == now for line in lines)
        live.poll(at(now))
    again = RunWatcher("a", log, "claude_code", hooks=tmp_path / "none")
    again.poll(at(230))
    cut = [[(r.started_at, r.ended_at) for r in w.segmenter.runs] for w in (live, again)]
    assert cut[0] == cut[1] == [(at(0), at(160))]


def test_activity_after_idle_end_opens_a_continuation_run():
    seg = Segmenter("a")
    seg.feed(user(0, "go"))
    seg.feed(said(1))
    seg.tick(at(100))
    seg.feed(call(200))
    assert [(r.prompt, r.state) for r in seg.runs] == [("go", "ended"), ("go", "active")]


def test_hook_prompt_and_its_log_copy_make_one_run():
    seg = Segmenter("a")
    out = seg.prompt_submitted("fix it", at(0))
    out += seg.feed(user(0.1, "fix it"))
    out += seg.feed(call(1))
    assert len(seg.runs) == 1 and isinstance(out[0], RunStarted)


def test_hook_read_after_the_log_does_not_restart_the_run():
    seg = Segmenter("a")
    seg.feed(user(0, "fix it"))
    seg.feed(call(1))
    assert seg.prompt_submitted("fix it", at(0)) == []
    assert len(seg.runs) == 1


def test_late_stop_does_not_end_a_newer_run():
    seg = Segmenter("a")
    for item in (user(0, "one"), said(1), user(5, "two"), said(6)):
        seg.feed(item)
    assert seg.end(at(2), "stop") == []
    assert seg.run.prompt == "two" and seg.run.state == "active"


def test_hooks_drive_runs_through_the_watcher(tmp_path):
    log = tmp_path / "s.jsonl"
    log.write_text("")
    hooks = tmp_path / "s.ndjson"
    t = at(0).timestamp()
    lines = [
        {"at": t, "harness": "claude", "event": "UserPromptSubmit", "payload": {"prompt": "go"}},
        {"at": t + 5, "harness": "claude", "event": "Stop", "payload": {}},
    ]
    hooks.write_text("".join(json.dumps(x) + "\n" for x in lines))
    w = RunWatcher("a", log, "claude_code", hooks=hooks)
    out = w.poll(now=at(6))
    assert [type(e).__name__ for e in out] == ["RunStarted", "RunEnded"]
    assert out[1].run.end_reason == "stop"


# --- live tail ----------------------------------------------------------------------------


def test_tail_reads_only_new_bytes_of_a_50mb_log(tmp_path):
    log = tmp_path / "big.jsonl"
    line = (GOLDEN / "claude_refactor" / "session.jsonl").read_bytes().splitlines()[5] + b"\n"
    with log.open("wb") as f:
        f.write(line * (50 * 1024 * 1024 // len(line) + 1))
    size = log.stat().st_size
    tail = LineTail(log)
    tail.lines()
    assert tail.bytes_read == size
    with log.open("ab") as f:
        f.write(line)
    assert len(tail.lines()) == 1
    assert tail.bytes_read == size + len(line)
    assert tail.lines() == [] and tail.bytes_read == size + len(line)


def test_half_written_line_waits_for_its_end(tmp_path, caplog):
    src = (GOLDEN / "claude_bugfix" / "session.jsonl").read_bytes().splitlines(keepends=True)
    log = tmp_path / "s.jsonl"
    log.write_bytes(b"".join(src[:-1]))
    tail = SessionTail(log, "claude_code")
    tail.read()
    last = src[-1]
    with caplog.at_level(logging.WARNING):
        with log.open("ab") as f:
            f.write(last[:40])
        assert tail.read() == []
        with log.open("ab") as f:
            f.write(last[40:])
        tail.read()
    assert not caplog.records
    assert tail.parser.events == adapters.parse(GOLDEN / "claude_bugfix" / "session.jsonl").events


def test_truncated_replaced_or_deleted_log_starts_over(tmp_path):
    log = tmp_path / "s.jsonl"
    log.write_text("a\nb\n")
    tail = LineTail(log)
    assert tail.lines() == ["a", "b"]
    log.write_text("c\n")  # shorter: truncated and rewritten
    assert tail.lines() == ["c"] and tail.resets == 1
    log.unlink()
    assert tail.lines() == [] and tail.resets == 2
    new = tmp_path / "other"
    new.write_text("d\ne\nf\n")
    os.replace(new, log)  # a different file under the same name
    assert tail.lines() == ["d", "e", "f"]


def test_tail_events_match_a_full_parse():
    for case in EXPECTED_RUNS:
        path = GOLDEN / case / "session.jsonl"
        harness = "codex" if adapters.codex.is_rollout(path) else "claude_code"
        items = SessionTail(path, harness).read()
        assert [i for i in items if not isinstance(i, TurnEnd)] == adapters.parse(path).events


# --- new tool kinds, by value -------------------------------------------------------------


def calls(case, kind):
    return [
        e
        for e in adapters.parse(GOLDEN / case / "session.jsonl").events
        if isinstance(e, ToolCall) and e.kind == kind
    ]


def test_claude_tool_targets():
    case = "claude_plan_web_subagent"
    assert [c.target for c in calls(case, ToolKind.PLAN)][:4] == [
        "Locate discount logic via subagent",
        "Research ISBN-13 check digit",
        "Add isbn13_valid with test and run pytest",
        "#1 in_progress",
    ]
    assert [c.target for c in calls(case, ToolKind.SUBAGENT)] == ["Find discount logic"]
    assert [c.target for c in calls(case, ToolKind.WEB_SEARCH)] == ["ISBN-13 check digit algorithm"]
    assert [c.target for c in calls(case, ToolKind.WEB_FETCH)] == [
        "https://rosettacode.org/wiki/ISBN13_check_digit"
    ]
    assert [c.paths for c in calls(case, ToolKind.READ)] == [
        ["/repo/src/shelf/inventory.py"],
        ["/repo/tests/test_inventory.py"],
    ]
    assert [c.target for c in calls("claude_refactor", ToolKind.READ)][0] == "**/*.py"


def test_codex_tool_targets():
    searches = calls("codex_research", ToolKind.WEB_SEARCH)
    assert len(searches) == 3 and searches[0].target.startswith("site:pypi.org/project/isbnlib")
    assert [c.target for c in calls("codex_research", ToolKind.WEB_FETCH)] == [None, "def validate"]
    [patch] = calls("codex_feature_plan", ToolKind.EDIT)
    assert sorted(patch.paths) == ["/repo/src/shelf/inventory.py", "/repo/tests/test_inventory.py"]


# --- bus and CLI --------------------------------------------------------------------------


async def test_bus_fans_out_in_order():
    bus = EventBus()
    a, b = bus.subscribe(), bus.subscribe()
    for e in two_runs():
        bus.publish(e)
    got_a = [a.get_nowait() for _ in range(a.qsize())]
    got_b = [b.get_nowait() for _ in range(b.qsize())]
    assert got_a == got_b and isinstance(got_a[0], RunStarted)
    await asyncio.sleep(0)


def test_debug_runs_prints_boundaries():
    out = CliRunner().invoke(
        cli.app, ["debug", "runs", "--agent", str(GOLDEN / "claude_bugfix" / "session.jsonl")]
    )
    assert out.exit_code == 0, out.output
    assert "RUN session#1 started 13:34:59" in out.output
    assert "(turn_end)" in out.output and "held" in out.output
