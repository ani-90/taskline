"""Small builders shared by the pipeline tests."""

from helpers import Spy
from taskline import AgentConfig, Tool
from taskline.pipeline import ToolPipeline
from taskline.replies import ToolCall


def search_tool(spy=None):
    return Tool("search", spy if spy is not None else Spy("found"), {"query": str})


def pay_tool(spy=None):
    return Tool(
        "pay",
        spy if spy is not None else Spy("paid"),
        {"amount_minor": int, "currency": str},
        gated=True,
    )


def make_pipeline(tools, approve=None, **config):
    return ToolPipeline(tools, AgentConfig(**config), approve)


def search(query="bus"):
    return ToolCall("search", {"query": query})


def pay(amount=5400, currency="INR"):
    return ToolCall("pay", {"amount_minor": amount, "currency": currency})


def error_of(turn):
    return turn.observation["error"]


def oks(pipeline):
    return [step["ok"] for step in pipeline.steps]
