"""LangChain 编排模型调用。权限、检索、缓存和 SSE 仍由原业务服务管理。"""

import json
from typing import Iterator, Sequence

from langchain_core.messages import convert_to_openai_messages
from langchain_core.prompt_values import ChatPromptValue
from langchain_core.runnables import RunnableLambda
from langsmith import tracing_context

from .llm import LLMClient, Message
from .prompt import CHAT_PROMPT, ContextItem, build_messages, build_rewrite_messages


def plan_json(llm: LLMClient, model: str, instructions: str, question: str) -> object:
    """检索规划与调研拆题共享同一链，各自校验结果的业务结构。"""
    def complete(prompt: ChatPromptValue) -> str:
        messages = convert_to_openai_messages(prompt.to_messages())
        return llm.complete(messages, model=model, temperature=0, max_tokens=512)

    # 保持严格 JSON 语义：截断、Markdown 包裹等情况由调用者执行原规则兜底。
    chain = CHAT_PROMPT | RunnableLambda(complete) | RunnableLambda(json.loads)
    with tracing_context(enabled=False):
        return chain.invoke({"instructions": instructions, "question": question})


def rewrite(llm: LLMClient, model: str, question: str) -> str:
    def complete(messages: list[Message]) -> str:
        return llm.complete(messages, model=model, temperature=0.1, max_tokens=256)

    chain = RunnableLambda(build_rewrite_messages) | RunnableLambda(complete)
    with tracing_context(enabled=False):
        return chain.invoke(question)


def stream_answer(
    llm: LLMClient, question: str, *, items: Sequence[ContextItem], history: Sequence[Message],
    general: bool, app_name: str, max_chars: int, model: str, temperature: float, top_p: float, max_tokens: int,
) -> Iterator[str]:
    def prepare(query: str) -> list[Message]:
        return build_messages(query, items, history, app_name, max_chars, general=general)

    def start_stream(messages: list[Message]) -> Iterator[str]:
        # 返回原始迭代器，不在链内拼接或消费回答，保留逐段输出、异常与中断处理。
        return llm.stream_chat(messages, model=model, temperature=temperature, top_p=top_p, max_tokens=max_tokens)

    chain = RunnableLambda(prepare) | RunnableLambda(start_stream)
    with tracing_context(enabled=False):
        return chain.invoke(question)
