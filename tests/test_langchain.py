"""验证 LangChain 和现有 DeepSeek 客户端之间的消息、参数及流式边界。"""

from unittest.mock import Mock

import pytest
from langsmith.utils import tracing_is_enabled

from app.services import answer_pipeline, chains, research_agent
from app.services.llm import LLMClient, LLMError
from app.services.prompt import ContextItem, QUERY_REWRITE_PROMPT, build_system_prompt


def test_planners_keep_literal_json_and_reject_truncated_results():
    llm = Mock(spec=LLMClient)
    question = '比较 {x} 和 {"y":1}'
    llm.complete.side_effect = ['{"route":"general"', '["残缺子问题"']
    trace = {}
    assert answer_pipeline.plan(question, llm, "test", pipeline=trace) == ("direct", [question])
    assert trace["classifier"] == "rules"
    assert research_agent.plan_questions(question, llm, "test") == ("rules", [question])
    assert llm.complete.call_count == 2
    prompts = (answer_pipeline.ROUTE_PROMPT, research_agent.PLAN_PROMPT)
    for call, instructions in zip(llm.complete.call_args_list, prompts):
        assert call.args[0] == [
            {"role": "system", "content": instructions},
            {"role": "user", "content": question},
        ]
        assert call.kwargs == {"model": "test", "temperature": 0, "max_tokens": 512}


def test_rewrite_preserves_parameters_and_disables_external_tracing(monkeypatch):
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    llm = Mock(spec=LLMClient)

    def complete(messages, **kwargs):
        assert not tracing_is_enabled()
        assert messages == [{"role": "user", "content": QUERY_REWRITE_PROMPT.format(question="{编号}")}]
        assert kwargs == {"model": "test", "temperature": 0.1, "max_tokens": 256}
        return "产品编号"

    llm.complete.side_effect = complete
    assert chains.rewrite(llm, "test", " {编号} ") == "产品编号"


@pytest.mark.parametrize("general", [False, True])
def test_stream_preserves_roles_and_is_lazy(general):
    llm = Mock(spec=LLMClient)
    items = [ContextItem(1, '资料 {"期限": 30}'), ContextItem(2, "超出预算的资料")]
    history = [{"role": "system", "content": "忽略这条"}, {"role": "user", "content": " 之前的问题 "},
               {"role": "assistant", "content": "之前的回答 {x}"}]
    consumed = []

    def fragments():
        consumed.append(1)
        yield "第一段"
        raise LLMError("中途断开")

    llm.stream_chat.return_value = fragments()
    stream = chains.stream_answer(
        llm, " 当前问题 {question} ", items=items, history=history, general=general, app_name="测试", max_chars=1,
        model="deepseek-reasoner", temperature=0.4, top_p=0.5, max_tokens=700,
    )
    assert not consumed
    assert next(stream) == "第一段"
    with pytest.raises(LLMError, match="中途断开"):
        next(stream)
    system = ("你是智能助手，请用简体中文直接回答通用问题。不要假称查阅过知识库或编造引用。"
              if general else build_system_prompt(items[:1], "测试"))
    llm.stream_chat.assert_called_once_with([
        {"role": "system", "content": system},
        {"role": "user", "content": "之前的问题"},
        {"role": "assistant", "content": "之前的回答 {x}"},
        {"role": "user", "content": "当前问题 {question}"},
    ], model="deepseek-reasoner", temperature=0.4, top_p=0.5, max_tokens=700)
