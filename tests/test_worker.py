"""work_one: claim, heartbeat, run the agent, report only while the run is still ours."""

import pytest

from conftest import request
from helpers import Approver, ScriptedModel, Spy, call, final
from pipeline_helpers import pay_tool, search_tool
from taskline import AgentConfig, run_agent, work_one


class HookedModel(ScriptedModel):
    """A scripted model that does something while it 'thinks': after choosing its reply it
    runs on_call(n), the number of the call just made."""

    def __init__(self, replies, on_call=None):
        super().__init__(replies)
        self.on_call = on_call

    def __call__(self, messages):
        reply = super().__call__(messages)
        if self.on_call:
            self.on_call(len(self.calls))
        return reply


class QueueProxy:
    """Stands in for a Queue and lets a test watch or break one method."""

    def __init__(self, queue, heartbeat=None):
        self._queue = queue
        self._heartbeat = heartbeat
        self.reports = []  # which of complete / fail the worker called, in order

    def __getattr__(self, name):
        return getattr(self._queue, name)

    def heartbeat(self, run_id, token):
        if self._heartbeat:
            self._heartbeat()
        return self._queue.heartbeat(run_id, token)

    def complete(self, *args):
        self.reports.append("complete")
        return self._queue.complete(*args)

    def fail(self, *args, **kwargs):
        self.reports.append("fail")
        return self._queue.fail(*args, **kwargs)


def searches(count):
    return [call("search", query=f"page {n}") for n in range(count)]


# Basics


def test_with_nothing_to_claim_it_returns_none_and_never_calls_the_model(queue):
    model = ScriptedModel([])

    assert work_one(queue, model, []) is None
    assert model.calls == []


def test_it_runs_the_agent_and_stores_exactly_what_run_agent_returns(queue):
    queue.submit(request())
    replies = [call("search", query="bus"), final("22:15", 0)]

    returned = work_one(queue, ScriptedModel(replies), [search_tool(Spy("22:15"))])

    expected = run_agent(ScriptedModel(replies), [search_tool(Spy("22:15"))], "book a bus to Mysuru")
    run = queue.get("r1")
    assert returned == "r1"
    assert (run["state"], run["result"]) == ("done", expected)
    assert queue.claim() is None


def test_the_agent_gets_the_task_exactly_as_it_was_submitted(queue):
    queue.submit(request(task="  book a bus\n  to Mysuru  "))
    model = ScriptedModel([final("x")])

    work_one(queue, model, [])

    assert model.calls[0][1]["content"] == "  book a bus\n  to Mysuru  "


def test_runs_are_taken_in_the_queues_order(queue):
    queue.submit(request("low", priority=1))
    queue.submit(request("high", priority=9, user_id=2))

    assert work_one(queue, ScriptedModel([final("x")]), []) == "high"
    assert work_one(queue, ScriptedModel([final("x")]), []) == "low"


# Whatever the outcome's status, it is stored


def repeated_payment():
    payment = call("pay", amount_minor=5400, currency="INR")
    return [payment, payment]


@pytest.mark.parametrize(
    ("replies", "options", "status", "reason"),
    [
        ([call("search", query="a"), final("x", 0)], {}, "completed", "verified_answer"),
        ([final("x")], {}, "unverified", "unverified"),
        (searches(5), {"config": AgentConfig(max_steps=2)}, "partial", "step_budget"),
        (["words", 5, {"tool": 1}], {}, "failed", "invalid_replies"),
        ([call("search", query="same")] * 4, {}, "failed", "loop"),
        (repeated_payment(), {"approve": Approver("decline")}, "declined", "declined"),
    ],
)
def test_every_outcome_is_stored_with_complete_whatever_its_status(queue, replies, options, status, reason):
    queue.submit(request())

    work_one(queue, ScriptedModel(replies), [search_tool(), pay_tool()], **options)

    run = queue.get("r1")
    assert run["state"] == "done"
    assert (run["result"]["status"], run["result"]["reason"]) == (status, reason)


def test_a_tool_that_raises_does_not_fail_the_run_because_the_agent_handles_it(queue):
    queue.submit(request())
    model = ScriptedModel([call("search", query="a"), final("sorry", 0)])

    work_one(queue, model, [search_tool(Spy(ValueError("no such seat")))])

    assert queue.get("r1")["state"] == "done"
    assert queue.get("r1")["result"]["status"] == "unverified"


# Heartbeat


def test_a_heartbeat_comes_before_every_model_call(queue):
    queue.submit(request())
    events = []
    model = HookedModel([*searches(2), final("x", 0)], on_call=lambda n: events.append("model"))
    proxy = QueueProxy(queue, heartbeat=lambda: events.append("heartbeat"))

    work_one(proxy, model, [search_tool()])

    assert events == ["heartbeat", "model"] * 3


def test_a_slow_model_keeps_its_lease_because_it_heartbeats_between_calls(queue, clock):
    queue.submit(request())  # lease is 30s; five calls of 20s each take 100s in all
    model = HookedModel([*searches(4), final("x", 0)], on_call=lambda n: clock.advance(20))

    work_one(queue, model, [search_tool()])

    run = queue.get("r1")
    assert run["state"] == "done"
    assert run["result"]["status"] == "completed"
    assert run["attempts"] == 1


# What is reported to the queue, and what is not


def test_a_finished_run_is_reported_once_with_complete(queue):
    queue.submit(request())
    proxy = QueueProxy(queue)

    work_one(proxy, ScriptedModel([final("x")]), [])

    assert proxy.reports == ["complete"]


def test_a_model_failure_is_reported_once_with_fail(queue):
    queue.submit(request())
    proxy = QueueProxy(queue)

    work_one(proxy, raising(RuntimeError()), [])

    assert proxy.reports == ["fail"]


def test_a_lost_lease_means_the_queue_is_not_even_asked_to_complete_or_fail(queue, clock):
    queue.submit(request())
    proxy = QueueProxy(queue)
    model = HookedModel(searches(5), on_call=lambda n: clock.advance(31))

    work_one(proxy, model, [search_tool()])

    assert proxy.reports == []


def test_a_stopped_run_means_the_queue_is_not_even_asked_to_complete_or_fail(queue):
    queue.submit(request())
    proxy = QueueProxy(queue)
    model = HookedModel(searches(5), on_call=lambda n: queue.stop("r1"))

    work_one(proxy, model, [search_tool()])

    assert proxy.reports == []


# The lease is lost


def test_when_the_lease_is_lost_the_agent_stops_and_nothing_is_reported(queue, clock):
    queue.submit(request())
    model = HookedModel(searches(5), on_call=lambda n: clock.advance(31) if n == 1 else None)

    returned = work_one(queue, model, [search_tool()])

    run = queue.get("r1")
    assert returned == "r1"  # the work is over for this worker
    assert len(model.calls) == 1  # the next heartbeat said no, so no second call
    assert (run["state"], run["result"], run["error"]) == ("queued", None, None)


def test_another_worker_takes_over_and_the_first_workers_work_is_discarded(queue, clock):
    queue.submit(request())
    slow = HookedModel(searches(5), on_call=lambda n: clock.advance(31))
    work_one(queue, slow, [search_tool()])

    second = ScriptedModel([final("from the second worker")])
    assert work_one(queue, second, []) == "r1"

    run = queue.get("r1")
    assert (run["state"], run["attempts"]) == ("done", 2)
    assert run["result"]["answer"] == "from the second worker"


def test_a_lease_that_runs_out_during_the_last_model_call_cannot_complete(queue, clock):
    queue.submit(request())
    model = HookedModel([final("too late")], on_call=lambda n: clock.advance(31))

    returned = work_one(queue, model, [])

    run = queue.get("r1")
    assert returned == "r1"
    assert (run["state"], run["result"]) == ("queued", None)  # free for another worker


# Stopped while running


def test_a_stop_while_the_agent_works_halts_it_and_leaves_the_run_stopped(queue):
    queue.submit(request())
    model = HookedModel(searches(5), on_call=lambda n: queue.stop("r1") if n == 1 else None)

    returned = work_one(queue, model, [search_tool()])

    run = queue.get("r1")
    assert returned == "r1"
    assert len(model.calls) == 1
    assert (run["state"], run["result"]) == ("stopped", None)


def test_a_stop_during_the_final_model_call_means_the_answer_is_not_stored(queue):
    queue.submit(request())
    model = HookedModel([final("done anyway")], on_call=lambda n: queue.stop("r1"))

    work_one(queue, model, [])

    run = queue.get("r1")
    assert (run["state"], run["result"]) == ("stopped", None)


# The model raises


def raising(error):
    def model(messages):
        raise error

    return model


def test_a_model_that_raises_fails_the_run_as_retryable_with_the_class_name(queue):
    queue.submit(request())

    returned = work_one(queue, raising(RuntimeError("the API is down")), [])

    run = queue.get("r1")
    assert returned == "r1"
    assert (run["state"], run["error"], run["attempts"]) == ("queued", "RuntimeError", 1)


def test_the_error_is_the_exceptions_class_name_not_its_message(queue):
    class QuotaExceeded(Exception):
        pass

    queue.submit(request())

    work_one(queue, raising(QuotaExceeded("secret detail")), [])

    assert queue.get("r1")["error"] == "QuotaExceeded"


def test_the_failed_run_waits_out_its_backoff_and_is_dead_after_the_last_attempt(queue, clock):
    queue.submit(request())

    work_one(queue, raising(RuntimeError()), [])  # attempt 1: waits 2s
    assert work_one(queue, ScriptedModel([]), []) is None
    clock.advance(2)
    work_one(queue, raising(RuntimeError()), [])  # attempt 2: waits 4s
    clock.advance(4)
    work_one(queue, raising(RuntimeError()), [])  # attempt 3: none left

    run = queue.get("r1")
    assert (run["state"], run["error"], run["attempts"]) == ("dead", "RuntimeError", 3)


def test_a_model_that_raises_after_a_stop_changes_nothing_and_does_not_crash(queue):
    queue.submit(request())

    def stop_then_raise(messages):
        queue.stop("r1")
        raise RuntimeError("down")

    assert work_one(queue, stop_then_raise, []) == "r1"
    assert queue.get("r1")["state"] == "stopped"


def test_the_model_raising_part_way_through_a_run_still_fails_it(queue):
    queue.submit(request())
    replies = iter([call("search", query="a")])

    def model(messages):
        try:
            return next(replies)
        except StopIteration:
            raise TimeoutError from None

    work_one(queue, model, [search_tool()])

    assert queue.get("r1")["error"] == "TimeoutError"


# Only the model's errors are the model's fault


def test_a_failing_heartbeat_is_not_mistaken_for_a_model_failure(queue):
    queue.submit(request())

    def broken():
        raise RuntimeError("database is gone")

    with pytest.raises(RuntimeError, match="database is gone"):
        work_one(QueueProxy(queue, heartbeat=broken), ScriptedModel([final("x")]), [])

    assert queue.get("r1")["state"] == "running"  # not failed: it was never the model's doing


# An outcome that cannot be stored


def test_an_outcome_that_cannot_be_written_as_json_fails_the_run_for_good(queue):
    queue.submit(request())
    # A set in the args ends up in the step record, and a set is not JSON.
    model = ScriptedModel([call("search", query={1, 2}), final("x")])

    returned = work_one(queue, model, [search_tool()])

    run = queue.get("r1")
    assert returned == "r1"
    assert (run["state"], run["error"]) == ("failed", "ValidationError")
