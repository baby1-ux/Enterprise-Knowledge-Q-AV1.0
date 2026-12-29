"""离线演示：在向量召回结果中按中文二元词组和英文单词匹配原句。"""

import re
from dataclasses import replace


def terms(text):
    text = re.sub(r"请问|怎么|如何|什么|哪些|多少|可以|需要|一下", " ", text.lower())
    pairs = re.findall(r"(?=([\u4e00-\u9fff]{2}))", text)
    return set(pairs + re.findall(r"[a-z0-9]+", text))


def extract_passages(question, chunks):
    return extract_by_terms(terms(question), chunks)


def extract_by_terms(keywords, chunks):
    """在候选分块内匹配原句，允许调研时先去除泛化问法。"""
    ranked = []
    for chunk in chunks:
        sentences = re.split(r"(?<=[。！？])|\n+", chunk.content)
        matches = [(len(keywords & terms(line)), line.strip()) for line in sentences]
        score = max(count for count, _ in matches)
        if not score:
            continue
        excerpt = " ".join(line for count, line in matches if count == score)
        ranked.append((score, replace(chunk, content=excerpt)))
    ranked.sort(key=lambda pair: pair[0], reverse=True)
    return [hit for score, hit in ranked[:3] if score == ranked[0][0]]
