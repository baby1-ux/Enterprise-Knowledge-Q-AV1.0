"""高频问答索引。Redis 仅存消息编号，原文和引用始终从当前权限范围内读取。"""

import hashlib
import json
import math
import re
from collections import Counter
from functools import lru_cache

from redis import Redis
from redis.exceptions import RedisError
from redis.backoff import NoBackoff
from redis.retry import Retry
from sqlalchemy import select
from sqlalchemy.orm import aliased

from ..db.models import ChatMessage, ChatSession, Chunk, Document, KnowledgeBase, QuestionAnswer
from .embedding import _tokenize


def bm25(query: str, texts: list[str], *, normalize=True) -> list[float]:
    """Okapi BM25，采用正 IDF。用查询与候选各自的自匹配分数归一化。"""
    docs = [Counter(_tokenize(text)) for text in texts]
    terms = Counter(_tokenize(query))
    avg = sum(map(Counter.total, docs)) / max(1, len(docs)) or 1
    df = Counter(term for doc in docs for term in doc)

    def score(q, doc):
        k = 1.2 * (0.25 + 0.75 * doc.total() / avg)
        return sum(
            math.log1p((len(docs) - df[t] + 0.5) / (df[t] + 0.5)) * doc[t] * 2.2 / (doc[t] + k)
            for t in q if t in doc
        )

    if not normalize:
        return [score(terms, doc) for doc in docs]
    base = score(terms, terms)
    return [score(terms, doc) / max(base, score(doc, doc), 1e-9) for doc in docs]


def _digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False).encode()).hexdigest()


def _key(question):
    return re.sub(r"^(请问一下|请问|麻烦问一下)|[？?。！!]+$", "", question.strip()).strip()


@lru_cache(maxsize=2)
def _redis(url):
    return Redis.from_url(url, socket_connect_timeout=0.25, socket_timeout=0.25,
                          retry=Retry(NoBackoff(), 0), decode_responses=True)


class FAQ:
    def __init__(self, db, session, question, url):
        self.db = db
        self.url = url
        self.kbs = sorted(session.kb_ids_list)
        versions = db.execute(
            select(Document.id, Document.revision, Document.filename, Document.status,
                   Document.chunk_count, KnowledgeBase.name)
            .join(KnowledgeBase, KnowledgeBase.id == Document.kb_id)
            .where(Document.kb_id.in_(self.kbs)).order_by(Document.id)
        )
        self.scope = _digest([session.user_id, self.kbs, session.model, session.retrieval_mode,
                              session.temperature, session.top_p, session.max_tokens, list(map(tuple, versions))])
        self.question = _key(question)
        self.key = "rag:faq:" + _digest([self.scope, question])
        self.repeat = False
        q = aliased(ChatMessage)
        self.rows = (
            select(QuestionAnswer.answer_id, q.content, ChatMessage.feedback)
            .join(q, q.id == QuestionAnswer.question_id)
            .join(ChatMessage, ChatMessage.id == QuestionAnswer.answer_id)
            .join(ChatSession, ChatSession.id == ChatMessage.session_id)
            .where(QuestionAnswer.scope == self.scope, ChatSession.user_id == session.user_id)
            .order_by(QuestionAnswer.answer_id.desc())
        )

    def remember(self, answer_id):
        if self.url:
            try:
                _redis(self.url).setex(self.key, 3600, answer_id)
            except (RedisError, ValueError):
                pass  # 缓存不可用时保留数据库路径

    def _read(self, answer_id):
        answer = self.db.get(ChatMessage, answer_id)
        if not answer or not answer.citations or answer.feedback == "dislike":
            return None
        refs = {(c["chunk_id"], c["kb_id"], c["doc_id"]) for c in answer.citations}
        current = self.db.execute(select(Chunk.id, Chunk.kb_id, Chunk.document_id).where(
            Chunk.id.in_([r[0] for r in refs]), Chunk.kb_id.in_(self.kbs), Chunk.enabled.is_(True)
        ))
        return answer if refs == set(map(tuple, current)) else None

    def lookup(self):
        if self.url:
            try:
                pointer = _redis(self.url).get(self.key)
                if pointer and pointer.isdecimal() and len(pointer) <= 10:
                    row = self.db.execute(self.rows.where(QuestionAnswer.answer_id == int(pointer))).first()
                    if row and _equivalent(row.content, self.question) and (answer := self._read(row.answer_id)):
                        return answer, "redis"
            except (RedisError, ValueError):
                pass

        # 按当前范围加载最近的独立问答，重复两次或获赞才作为高频候选。
        groups = {}
        for row in self.db.execute(self.rows.limit(500)):
            groups.setdefault(_key(row.content), []).append(row)
        self.repeat = self.question in groups
        candidates = {
            key: rows[0] for key, rows in groups.items()
            if rows[0].feedback != "dislike" and (len(rows) >= 2 or rows[0].feedback == "like")
        }
        scores = bm25(self.question, list(candidates))
        for key, score in sorted(zip(candidates, scores), key=lambda x: -x[1]):
            if score <= 0.85:
                break
            # 长问题只改数字、对象或否定词也可能高分。只接受语气词与标点差异。
            if not _equivalent(key, self.question):
                continue
            answer = self._read(candidates[key].answer_id)
            if answer:
                self.remember(answer.id)
                return answer, "bm25"
        return None, ""


def _equivalent(left, right):
    def canonical(text):
        text = re.sub(r"[，,、\s]|[吗呢呀啊]$", "", _key(text))
        return text.replace("如何", "怎么").replace("多长时间", "多久").replace("需要", "需")

    return canonical(left) == canonical(right)
