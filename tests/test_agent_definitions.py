from taskline import AgentConfig, Tool, Transient


def test_a_tool_can_be_built_the_way_the_sample_tests_build_it():
    def fn(query):
        return query

    tool = Tool("search", fn, {"query": str})

    assert (tool.name, tool.fn, tool.params) == ("search", fn, {"query": str})
    assert tool.gated is False
    assert tool.secret_params == ()


def test_a_tool_can_be_gated_and_have_secret_params():
    tool = Tool("login", print, {"code": str}, gated=True, secret_params=("code",))

    assert tool.gated is True
    assert tool.secret_params == ("code",)


def test_a_tool_with_no_params_gets_its_own_empty_dict():
    first, second = Tool("a", print), Tool("b", print)

    assert first.params == {}
    assert first.params is not second.params


def test_the_agent_config_defaults():
    config = AgentConfig()

    assert (config.max_steps, config.max_invalid_replies) == (20, 3)
    assert (config.transient_retries, config.max_context_chars) == (2, 20_000)


def test_the_agent_config_takes_keyword_overrides():
    assert AgentConfig(max_steps=3).max_steps == 3


def test_transient_is_an_exception_with_a_message():
    assert str(Transient("site busy")) == "site busy"
    assert issubclass(Transient, Exception)
