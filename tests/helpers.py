"""Test doubles. The hidden tests use the same ones."""

import copy
import json


class Clock:
    """A clock the test moves by hand."""

    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class ScriptedModel:
    """Plays back replies in order and keeps a copy of the messages of every call."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def __call__(self, messages):
        self.calls.append(copy.deepcopy(messages))
        return self.replies[len(self.calls) - 1]


class Spy:
    """A tool function that records its calls and plays back effects; the last effect repeats."""

    def __init__(self, *effects):
        self.effects = list(effects) or [None]
        self.calls = []

    def __call__(self, **kwargs):
        self.calls.append(kwargs)
        effect = self.effects[min(len(self.calls), len(self.effects)) - 1]
        if isinstance(effect, BaseException):
            raise effect
        return effect


class Approver:
    """Answers every question with one decision and keeps a copy of each question."""

    def __init__(self, decision="approve"):
        self.decision = decision
        self.questions = []

    def __call__(self, question):
        self.questions.append(copy.deepcopy(question))
        return {"input_id": question["input_id"], "decision": self.decision}


def call(tool, **args):
    return {"tool": tool, "args": args}


def final(answer, *evidence):
    return {"final": {"answer": answer, "evidence": list(evidence)}}


def observation(messages):
    """The newest tool observation in a list of messages."""
    return json.loads(messages[-1]["content"])
