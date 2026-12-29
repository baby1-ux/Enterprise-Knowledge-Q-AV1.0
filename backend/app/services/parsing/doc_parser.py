"""读取 Word 97–2003 的正文流，不启动 Office 或执行宏。"""

import re
import struct
from pathlib import Path

import olefile

from .base import BaseParser, ParsedBlock, ParseError


def _read_body(word: bytes, clx: bytes) -> str:
    # MS-DOC §2.9.38 Clx：跳过可选的格式记录，定位正文片段表 PlcPcd。
    pos = 0
    while clx[pos] == 1:
        pos += 3 + struct.unpack_from("<H", clx, pos + 1)[0]
    kind, size = struct.unpack_from("<BI", clx, pos)
    count, remainder = divmod(size - 4, 12)
    if kind != 2 or remainder or count < 1 or pos + 5 + size > len(clx):
        raise ValueError("无效的 Word 片段表")
    table = memoryview(clx)[pos + 5:pos + 5 + size]
    # FibRgLw97.ccpText 只计正文，排除页眉、批注等附加内容。
    length = struct.unpack_from("<I", word, 76)[0]
    if length > len(word):
        raise ValueError("无效的正文长度")
    parts = []
    for i in range(count):
        start, end = struct.unpack_from("<II", table, i * 4)
        if start >= length:
            break
        if end <= start or (i == 0 and start != 0):
            raise ValueError("无效的片段位置")
        # 每条 Pcd 的 FcCompressed 高位标明单字节或 UTF-16LE 编码。
        fc = struct.unpack_from("<I", table, 4 * (count + 1) + 8 * i + 2)[0]
        compressed = bool(fc & 0x40000000)
        offset = (fc & 0x3fffffff) // 2 if compressed else fc
        stop = offset + (min(end, length) - start) * (1 if compressed else 2)
        if stop > len(word):
            raise ValueError("正文片段超出文件范围")
        parts.append(word[offset:stop].decode("cp1252" if compressed else "utf-16le", errors="replace"))
        if end >= length:
            return "".join(parts)
    raise ValueError("正文片段不完整")


class DocParser(BaseParser):
    extensions = (".doc",)

    def parse(self, path: Path) -> list[ParsedBlock]:
        self._ensure_exists(path)
        try:
            with olefile.OleFileIO(str(path)) as doc:
                word = doc.openstream("WordDocument").read()
                magic, version = struct.unpack_from("<HH", word)
                if magic != 0xA5EC or version < 0xC1:
                    raise ParseError("仅支持 Word 97–2003 的 .doc 文件，请另存为 .docx 后上传")
                flags = struct.unpack_from("<H", word, 10)[0]
                if flags & 0x8100:
                    raise ParseError("该 .doc 文件已加密，请解除密码保护后再上传")
                table = doc.openstream("1Table" if flags & 0x0200 else "0Table")
                offset, size = struct.unpack_from("<II", word, 418)  # fcClx, lcbClx
                table.seek(offset)
                text = _read_body(word, table.read(size))
        except ParseError:
            raise
        except Exception as exc:
            raise ParseError("无法读取 .doc 文件，请检查文件是否损坏或另存为 .docx 后上传") from exc

        # 去掉域代码，保留显示文字；表格单元格和手动换行转换为文本分隔符。
        text = re.sub(r"\x13[^\x13-\x15]*[\x14\x15]", "", text)
        text = text.replace("\x07", "\t").replace("\x0b", "\n").replace("\x0c", "\n")
        text = self._clean_text(re.sub(r"[\x00-\x08\x0e-\x1f]", "", text))
        if not text:
            raise ParseError("未从 .doc 文档中提取到正文，请确认文件包含可复制的文字")
        return [ParsedBlock(text=text, meta={"source": path.name})]
