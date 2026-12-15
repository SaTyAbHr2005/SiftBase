from kb.query.settings import QuerySettings


def test_verification_gets_time_for_more_than_one_wave():
    # Gold-passage traces of five runs: 148 of 219 unchecked gold passages ranked inside the verifier's own
    # 16 x 8 cap, and C18 stopped at the 30 s limit in every run. One concurrent wave of verify calls takes about
    # 30 s on the free provider, so the default must leave room for a second wave.
    assert QuerySettings().verify_min_s >= 60


def test_one_slow_verify_call_cannot_use_the_whole_window(tmp_path):
    # run_verify60_b C18: one verify call hung for the full 60 s, so its wave ended with the window and 267
    # candidates stayed unchecked. 417 successful verify calls in seven runs: p99 23.4 s, slowest 41 s.
    import time
    from tests.track_b.helpers import FakeLLM, settings
    from kb.query.runtime import QueryRuntime

    deadlines = []

    class Timed(FakeLLM):
        def scoped(self): return Timed(self.responder, self.calls)
        def set_request_deadline(self, deadline): deadlines.append(deadline)

    ctx = QueryRuntime(settings(tmp_path, query_deadline_s=300, verify_call_s=30), Timed())
    before = time.monotonic()
    ctx.call_many("verify", "system", [{"elements": []}, {"elements": []}], 100)
    assert len(deadlines) == 2 and all(before + 30 <= d <= time.monotonic() + 30 for d in deadlines)
    # A single sequential call (factoid path, split retry) keeps the whole window: nothing runs beside it.
    ctx.call("verify", "system", {"elements": []}, 100)
    assert deadlines[-1] == ctx.deadline
    ctx.deadline = time.monotonic() + 5  # the query's own deadline still wins when it is sooner
    ctx.call_many("verify", "system", [{"elements": []}, {"elements": []}], 100)
    assert deadlines[-2:] == [ctx.deadline] * 2


def test_a_failed_verify_call_does_not_end_verification(tmp_path):
    # A provider failure in one batch used to stop every later wave, even when the rest of the wave found evidence.
    from tests.track_b.test_pipeline import _wave_case
    (kept, report), batches = _wave_case(tmp_path, lambda n, e: n != 3 or 1 / 0)
    assert len(batches) == 16 and report["failed_batches"] == 1
    assert "Verification stopped after a provider/schema failure" not in report["limitations"]


def test_a_provider_that_fails_every_call_still_stops_after_one_wave(tmp_path):
    from tests.track_b.test_pipeline import _wave_case
    (kept, report), batches = _wave_case(tmp_path, lambda n, e: 1 / 0)
    assert len(batches) == 8 and not kept and report["failed_batches"] == 8 and report["stopped_early"]
