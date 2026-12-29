"""标准问答由管理员按库导入，优先于个人历史答案。"""

from dataclasses import dataclass
from io import BytesIO
from zipfile import ZipFile

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Font, PatternFill
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..core.errors import AppError, NotFoundError, ValidationError
from ..db.models import KnowledgeBase, StandardQA
from .faq import _digest, _key

MAX_BYTES = 2 * 1024 * 1024
MAX_ROWS = 1000


def template() -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "标准问答"
    sheet.append(["问题", "标准答案"])
    sheet.freeze_panes = "A2"
    sheet.row_dimensions[1].height = 28
    for cell, width in zip(sheet[1], (40, 82)):
        cell.font = Font(color="FFFFFF", bold=True, size=12)
        cell.fill = PatternFill("solid", fgColor="096E63")
        cell.alignment = Alignment(vertical="center", indent=1)
        sheet.column_dimensions[cell.column_letter].width = width
        sheet.column_dimensions[cell.column_letter].number_format = "@"
    output = BytesIO()
    workbook.save(output)
    return output.getvalue()


def _read_sheet(sheet):
    sheet.reset_dimensions()
    rows = sheet.iter_rows()
    header = next(rows, ())
    titles = [str(c.value or "").strip() for c in header]
    if titles[:2] not in (["问题", "标准答案"], ["问题", "答案"]) or any(titles[2:]):
        raise ValidationError("请使用模板，首行两列依次为“问题”和“标准答案”")
    entries, errors = {}, []
    for number, row in enumerate(rows, 2):
        if number > MAX_ROWS + 1:
            raise ValidationError("每批最多 1000 行，请删除多余空行或拆分后导入")
        cells = [str(c.value).strip() if c.value is not None else "" for c in row]
        if not any(cells):
            continue
        question, answer = (cells + ["", ""])[:2]
        key = _digest(_key(question))
        if any(c.data_type in ("f", "e") for c in row):
            reason = "不支持公式或错误值，请粘贴为纯文本"
        elif any(cells[2:]):
            reason = "只能填写问题和标准答案两列"
        elif not _key(question) or not answer:
            reason = "问题和标准答案均不能为空"
        elif len(question) > 512 or len(answer) > 8000:
            reason = "问题最多 512 字，答案最多 8000 字"
        elif key in entries:
            reason = f"问题与第 {entries[key][0]} 行重复"
        else:
            entries[key] = (number, question, answer)
            continue
        errors.append({"row": number, "reason": reason})
    if errors:
        raise AppError(f"有 {len(errors)} 行需要修正，本批未写入", data={"errors": errors})
    if not entries:
        raise ValidationError("表格没有问答，请从第 2 行开始填写")
    return entries


def parse_excel(data: bytes):
    if len(data) > MAX_BYTES:
        raise ValidationError("Excel 文件不能超过 2 MB")
    try:
        with ZipFile(BytesIO(data)) as archive:
            if sum(f.file_size for f in archive.infolist()) > 16 * 1024 * 1024:
                raise ValidationError("表格解压后过大，请拆分后导入")
        book = load_workbook(BytesIO(data), read_only=True, data_only=False, keep_links=False)
        try:
            if len(book.worksheets) != 1:
                raise ValidationError("请只保留一张标准问答工作表")
            return _read_sheet(book.worksheets[0])
        finally:
            book.close()
    except AppError:
        raise
    except Exception as exc:
        raise ValidationError("无法读取 Excel，请使用未加密的 .xlsx 模板") from exc


def import_excel(db: Session, kb_id: int, data: bytes, overwrite: bool) -> dict:
    entries = parse_excel(data)
    if not db.scalar(select(KnowledgeBase.id).where(KnowledgeBase.id == kb_id).with_for_update()):
        raise NotFoundError("知识库不存在")
    current = {item.question_key: item for item in db.scalars(select(StandardQA).where(
        StandardQA.kb_id == kb_id, StandardQA.question_key.in_(entries.keys())
    ).with_for_update())}
    counts = {"created": 0, "updated": 0, "skipped": 0}
    for key, (_, question, answer) in entries.items():
        item = current.get(key)
        if not item:
            db.add(StandardQA(kb_id=kb_id, question_key=key, question=question, answer=answer))
            counts["created"] += 1
        elif overwrite and (item.question, item.answer) != (question, answer):
            item.question, item.answer = question, answer
            counts["updated"] += 1
        else:
            counts["skipped"] += 1
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise AppError("知识库或标准问答已发生变化，请刷新后重试", code=409) from exc
    return counts


@dataclass
class StandardReply:
    content: str
    citations: list[dict]


def lookup_standard(db: Session, kb_ids: list[int], question: str) -> StandardReply | None:
    """只匹配已授权的选中库，多库同题时分别标明来源。"""
    rows = db.execute(
        select(StandardQA, KnowledgeBase.name).join(KnowledgeBase, KnowledgeBase.id == StandardQA.kb_id)
        .where(StandardQA.kb_id.in_(kb_ids), StandardQA.question_key == _digest(_key(question)))
        .order_by(StandardQA.kb_id)
    ).all()
    if not rows:
        return None
    answers, citations = [], []
    for index, (item, name) in enumerate(rows, 1):
        answers.append(item.answer if len(rows) == 1 else f"[{index}] {name}\n\n{item.answer}")
        citations.append({"index": index, "kb_id": item.kb_id, "kb_name": name, "standard_id": item.id,
                          "doc_name": "管理员标准问答", "preview": item.question, "score": None})
    return StandardReply("\n\n".join(answers), citations)
