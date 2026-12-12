"""work_one: take one run from the queue, run the agent on it, report the result."""

from taskline.agent import run_agent
from taskline.errors import ValidationError


def work_one(queue, model, tools, *, config=None, approve=None):
    """Work one run. Return None if there was none, else its run_id once the work is over."""
    run = queue.claim()
    if run is None:
        return None
    run_id, token = run["run_id"], run["lease_token"]
    lease = _LeaseWatch(queue, run_id, token)
    try:
        outcome = run_agent(
            _guard(model), tools, run["task"],
            config=config, approve=approve, should_stop=lease.should_stop,
        )
    except _ModelRaised as raised:
        queue.fail(run_id, token, raised.error_name, retryable=True)
        return run_id
    if not lease.lost:  # a lost lease means someone else owns the run now: report nothing
        _store(queue, run_id, token, outcome)
    return run_id


class _LeaseWatch:
    """The agent's should_stop hook: a heartbeat before every model call.

    A heartbeat that says no means the run was stopped or the lease was lost, so
    the agent must stop and nothing may be reported.
    """

    def __init__(self, queue, run_id, token):
        self._queue, self._run_id, self._token = queue, run_id, token
        self.lost = False

    def should_stop(self):
        if not self._queue.heartbeat(self._run_id, self._token):
            self.lost = True
        return self.lost


class _ModelRaised(Exception):
    """The model raised. Only the model's errors take this path to queue.fail."""

    def __init__(self, error):
        super().__init__(type(error).__name__)
        self.error_name = type(error).__name__


def _guard(model):
    """Wrap the model so its exceptions, and only its exceptions, become _ModelRaised.

    An error from the queue or a bug elsewhere must not be reported as a model failure.
    """

    def guarded(messages):
        try:
            return model(messages)
        except Exception as error:
            raise _ModelRaised(error) from error

    return guarded


def _store(queue, run_id, token, outcome):
    """Save the outcome. One that cannot be written as JSON is failed for good: retrying
    would only produce the same outcome again."""
    try:
        queue.complete(run_id, token, outcome)
    except ValidationError:
        queue.fail(run_id, token, "ValidationError", retryable=False)
