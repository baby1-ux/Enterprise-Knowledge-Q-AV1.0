"""Word 97–2003 解析和上传回归测试。"""

from io import BytesIO
import struct

import pytest

from app.services.parsing import doc_parser
from app.services.parsing.base import ParseError
from app.services.parsing.factory import parse_document
from tests.conftest import create_kb
from tests.test_batch_upload_search import _upload_batch


def _word_streams(monkeypatch, flags=0x0200):
    # 仅模拟 OLE 容器，正文片段、表格分隔、附加批注均走实际解析逻辑。
    word = bytearray(512)
    struct.pack_into("<HH", word, 0, 0xA5EC, 0xC1)
    struct.pack_into("<H", word, 10, flags)
    struct.pack_into("<I", word, 76, 8)
    word.extend(b"RAG\r" + "中文\x07表批注".encode("utf-16le"))
    pieces = struct.pack("<III", 0, 4, 10)
    pieces += struct.pack("<HIH", 0, 0x40000000 | 1024, 0)
    pieces += struct.pack("<HIH", 0, 516, 0)
    clx = b"\x01\x02\x00ab\x02" + struct.pack("<I", len(pieces)) + pieces
    struct.pack_into("<II", word, 418, 2, len(clx))
    streams = {"WordDocument": word, "1Table": b"xx" + clx}

    class Container:
        def openstream(self, name):
            return BytesIO(streams[name])

    from contextlib import nullcontext
    monkeypatch.setattr(doc_parser.olefile, "OleFileIO", lambda _: nullcontext(Container()))


def test_doc_body_and_batch_upload(tmp_path, monkeypatch, client, auth_headers):
    _word_streams(monkeypatch)
    path = tmp_path / "旧版.DOC"
    path.write_bytes(b"sample")
    assert parse_document(path)[0].text == "RAG\n中文\t表"
    assert ".doc" in client.get("/api/health").json()["data"]["allowed_extensions"]
    kb = create_kb(client, auth_headers)
    result = _upload_batch(client, auth_headers, kb["id"], [(path.name, path.read_bytes())])
    assert not result["failed"]
    docs = client.get(f"/api/kb/{kb['id']}/documents", headers=auth_headers).json()["data"]
    assert docs[0]["status"] == "success" and docs[0]["chunk_count"] > 0


def test_invalid_and_encrypted_doc(tmp_path, monkeypatch):
    path = tmp_path / "损坏.doc"
    path.write_bytes(b"not a word file")
    with pytest.raises(ParseError, match="无法读取"):
        parse_document(path)
    _word_streams(monkeypatch, flags=0x0100)
    with pytest.raises(ParseError, match="加密"):
        parse_document(path)
