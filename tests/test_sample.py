"""Sample tests: they show the shape of the contract. The hidden tests go much further."""

import pytest

from helpers import Approver, Clock, ScriptedModel, Spy, call, final, observation
from taskline import AgentConfig, ConflictError, Queue, Tool, ValidationError, run_agent, work_one


def request(run_id="r1", **overrides):
    return {"run_id": run_id, "user_id": 1, "task": "book a bus to Mysuru", **overrides}


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def queue(tmp_path, clock):
    queue = Queue(str(tmp_path / "taskline.db"), clock)
    yield queue
    queue.close()


# Part A


def test_a_run_is_submitted_claimed_and_completed(queue):
    assert queue.submit(request(budget={"amount_minor": 5400, "currency": "INR"})) == "accepted"

    run = queue.claim()

    assert run["run_id"] == "r1"
    assert run["attempt"] == 1
    assert run["priority"] == 5
    assert run["budget"] == {"amount_minor": 5400, "currency": "INR"}
    assert queue.get("r1")["state"] == "running"
    assert queue.complete("r1", run["lease_token"], {"seat": "12A"}) is True
    stored = queue.get("r1")
    assert (stored["state"], stored["attempts"], stored["result"]) == ("done", 1, {"seat": "12A"})
    assert stored["error"] is None
    assert queue.claim() is None


def test_the_same_request_twice_is_a_duplicate_and_a_changed_one_is_a_conflict(queue):
    queue.submit(request())

    assert queue.submit(request()) == "duplicate"
    with pytest.raises(ConflictError):
        queue.submit(request(task="book a flight instead"))
    assert queue.stats()["queued"] == 1


def test_money_is_a_whole_number_of_minor_units(queue):
    with pytest.raises(ValidationError):
        queue.submit(request(budget={"amount_minor": 54.0, "currency": "INR"}))
    assert queue.get("r1") is None


def test_a_run_whose_lease_expired_goes_to_the_next_worker(queue, clock):
    queue.submit(request())
    first = queue.claim()

    clock.advance(30)
    second = queue.claim()

    assert second["attempt"] == 2
    assert queue.complete("r1", first["lease_token"], {"late": True}) is False
    assert queue.complete("r1", second["lease_token"], {"late": False}) is True


def test_a_retryable_failure_waits_before_the_next_attempt(queue, clock):
    queue.submit(request())
    run = queue.claim()

    assert queue.fail("r1", run["lease_token"], "site was down", retryable=True) is True
    assert queue.claim() is None
    clock.advance(2)
    assert queue.claim()["attempt"] == 2


def test_a_stop_that_arrives_before_its_run_refuses_the_run(queue):
    assert queue.stop("r1") == "tombstoned"

    assert queue.submit(request()) == "refused_stopped"
    assert queue.get("r1")["state"] == "stopped"
    assert queue.claim() is None


# Part B


def search_tool(spy):
    return Tool("search", spy, {"query": str})


def pay_tool(spy):
    return Tool("pay", spy, {"amount_minor": int, "currency": str}, gated=True)


def test_an_answer_backed_by_a_step_is_completed():
    search = Spy(["KSRTC 21:30", "KSRTC 22:15"])
    model = ScriptedModel([call("search", query="bus to Mysuru"), final("The last bus is at 22:15.", 0)])

    outcome = run_agent(model, [search_tool(search)], "When is the last bus to Mysuru?")

    assert outcome == {
        "status": "completed",
        "reason": "verified_answer",
        "answer": "The last bus is at 22:15.",
        "steps": [{"index": 0, "tool": "search", "args": {"query": "bus to Mysuru"}, "ok": True}],
        "model_calls": 2,
    }
    assert [message["role"] for message in model.calls[1]] == ["system", "user", "assistant", "tool"]
    assert model.calls[1][1]["content"] == "When is the last bus to Mysuru?"
    assert observation(model.calls[1]) == {"ok": True, "result": ["KSRTC 21:30", "KSRTC 22:15"]}


def test_an_answer_with_no_evidence_is_unverified():
    outcome = run_agent(ScriptedModel([final("Trust me.")]), [], "When is the last bus?")

    assert (outcome["status"], outcome["reason"]) == ("unverified", "unverified")
    assert outcome["answer"] == "Trust me."


def test_bad_args_go_back_to_the_model_and_the_tool_does_not_run():
    search = Spy("ok")
    model = ScriptedModel([call("search", query=42), call("search", query="bus"), final("done", 1)])

    outcome = run_agent(model, [search_tool(search)], "find a bus")

    assert observation(model.calls[1])["error"].startswith("bad_args")
    assert search.calls == [{"query": "bus"}]
    assert [step["ok"] for step in outcome["steps"]] == [False, True]
    assert outcome["status"] == "completed"


def test_a_gated_tool_runs_only_after_a_yes():
    pay = Spy("paid")
    approver = Approver("approve")
    model = ScriptedModel([call("pay", amount_minor=5400, currency="INR"), final("Paid ₹54.", 0)])

    outcome = run_agent(model, [pay_tool(pay)], "pay for the ticket", approve=approver)

    assert approver.questions[0]["tool"] == "pay"
    assert approver.questions[0]["args"] == {"amount_minor": 5400, "currency": "INR"}
    assert pay.calls == [{"amount_minor": 5400, "currency": "INR"}]
    assert outcome["status"] == "completed"


def test_a_no_means_the_tool_does_not_run():
    pay = Spy("paid")
    model = ScriptedModel([call("pay", amount_minor=5400, currency="INR"), final("Not paid.")])

    run_agent(model, [pay_tool(pay)], "pay for the ticket", approve=Approver("decline"))

    assert pay.calls == []
    assert observation(model.calls[1])["error"].startswith("declined")


def test_the_step_budget_ends_the_run():
    replies = [call("search", query=f"page {number}") for number in range(10)]

    outcome = run_agent(
        ScriptedModel(replies), [search_tool(Spy("more"))], "read it all", config=AgentConfig(max_steps=3)
    )

    assert (outcome["status"], outcome["reason"]) == ("partial", "step_budget")
    assert outcome["model_calls"] == 3
    assert outcome["answer"] is None


# Part C


def test_work_one_runs_the_agent_and_stores_the_outcome(queue):
    queue.submit(request())
    model = ScriptedModel([call("search", query="bus"), final("22:15", 0)])

    assert work_one(queue, model, [search_tool(Spy("22:15"))]) == "r1"

    run = queue.get("r1")
    assert run["state"] == "done"
    assert run["result"]["status"] == "completed"
    assert work_one(queue, model, []) is None
