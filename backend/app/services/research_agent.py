"""跨库调研：规划子问题，逐项检索，按需补查，引用原文生成报告。"""

from __future__ import annotations

import json
import re
from typing import Callable, Iterator

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from ..db.models import Chunk
from .extractive import extract_by_terms, terms
from .llm import LLMClient, LLMError
from .retriever import RetrievalError, RetrievedChunk

MAX_STEPS = 4
PLAN_PROMPT = """你是知识库调研规划员。把用户的问题拆成一到四个可以独立检索的中文子问题。
覆盖用户明确提出的各项需求，保留主体、条件、数字，不添加新主题。简单问题只列一项。
只输出 JSON 字符串数组，每项不超过 120 字。不要回答问题，不要输出分析或 Markdown。"""


def plan_questions(question: str, llm: LLMClient | None, model: str) -> tuple[str, list[str]]:
    if llm is not None:
        try:
            result = llm.complete(
                [{"role": "system", "content": PLAN_PROMPT}, {"role": "user", "content": question}],
                model=model, temperature=0, max_tokens=512,
            )
            plan = json.loads(result)
            if (
                isinstance(plan, list)
                and 1 <= len(plan) <= MAX_STEPS
                and all(isinstance(q, str) and 0 < len(q.strip()) <= 120 for q in plan)
            ):
                return "model", list(dict.fromkeys(q.strip() for q in plan))
        except (LLMError, ValueError, RecursionError):
            pass

    # 离线模式或模型未按约定返回时，按显式并列关系拆分。
    parts = re.split(r"[？?。！!；;，,、\n]+|以及|同时|另外", question)
    queries = list(dict.fromkeys(q.strip() for q in parts if q.strip()))
    return "rules", queries or [question]


def keywords(query: str) -> set[str]:
    """去掉泛化问法，避免只因同含「申请」就把无关制度当成证据。"""
    return terms(query) - {"申请", "办理", "提交", "材料", "流程", "规定", "时间", "多久", "是否", "要求"}


def plain_text(text: str) -> str:
    """以普通文本嵌入 Markdown，避免查询和原文伪造报告标题、链接或引用。"""
    return re.sub(r"([\\*_\[\]<>#|~`])", r"\\\1", " ".join(text.split()))


class ResearchAgent:
    def __init__(self, db: Session, kb_ids: list[int], search: Callable[[str], list[RetrievedChunk]]):
        self.db = db
        self.kb_ids = kb_ids
        self.search = search
        self.chunks: list[RetrievedChunk] = []
        self.steps: list[dict] = []
        self.planner = "rules"
        self._sections: list[str] = []

    def snapshot(self) -> dict:
        return {"planner": self.planner, "steps": [dict(step) for step in self.steps]}

    def _lookup(self, query: str, words: set[str]) -> list[RetrievedChunk]:
        """向量召回缺失时直接查当前库的已启用分块，不依赖向量服务。"""
        # 优先保留 VPN 等较长的独立词，再按原问题中的出现顺序选词。
        text = query.lower()
        probes = sorted(words, key=lambda word: (-len(word), text.find(word)))[:3]
        rows = self.db.scalars(
            select(Chunk).where(
                Chunk.kb_id.in_(self.kb_ids), Chunk.enabled.is_(True),
                or_(*(Chunk.content.contains(word, autoescape=True) for word in probes)),
            ).order_by(Chunk.id.desc()).limit(20)
        )
        return [RetrievedChunk(c.id, c.document_id, c.kb_id, c.content, score=None, page_no=c.page_no) for c in rows]

    def run(self, question: str, llm: LLMClient | None, model: str) -> Iterator[tuple[str, dict]]:
        if not self.kb_ids:
            return
        self.planner, queries = plan_questions(question, llm, model)
        if len(queries) > MAX_STEPS:
            return
        self.steps = [{"query": q, "status": "pending", "refs": [], "retried": False} for q in queries]
        indexes: dict[int, int] = {}
        for number, step in enumerate(self.steps, 1):
            query = step["query"]
            words = keywords(query)
            step["status"] = "searching"
            yield "agent", self.snapshot()
            failed = False
            try:
                matches = extract_by_terms(words, self.search(query))
            except RetrievalError:
                matches, failed = [], True
            if not matches and words:
                step.update(status="retrying", retried=True)
                yield "agent", self.snapshot()
                matches = extract_by_terms(words, self._lookup(query, words))

            lines = [f"**{number}. {plain_text(query)}**"]
            refs = []
            for hit in matches[:2]:
                if hit.chunk_id not in indexes:
                    self.chunks.append(hit)
                    indexes[hit.chunk_id] = len(self.chunks)
                index = indexes[hit.chunk_id]
                refs.append(index)
                lines.append(f"{plain_text(hit.content)} [{index}]")
            if refs:
                step.update(status="found", refs=refs)
            elif failed:
                step["status"] = "failed"
                lines.append("检索服务异常，未找到匹配原文。请稍后重试。")
            else:
                step["status"] = "missing"
                lines.append("未找到匹配原文，请补充资料或换用文档里的关键词。")
            self._sections.append("\n".join(lines))
        yield "agent", self.snapshot()

    def report(self) -> Iterator[str]:
        if not self.kb_ids:
            yield "请先选择一个可以访问的知识库。"
        elif not self.steps:
            yield f"一次最多调研 {MAX_STEPS} 项，请将问题分批发送。"
        else:
            for number, section in enumerate(self._sections):
                yield ("\n\n" if number else "") + section
