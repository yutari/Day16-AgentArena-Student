"""Logic đối chiếu bằng chứng dùng chung, tương thích với scorer."""

from __future__ import annotations

import re
import unicodedata


_WS_RE = re.compile(r"\s+")


def normalise(text) -> str:
    """Chuẩn hóa giống scorer: NFC, case-fold và gom khoảng trắng."""
    if not isinstance(text, str):
        return ""
    return _WS_RE.sub(" ", unicodedata.normalize("NFC", text).casefold()).strip()


def line_supports(body, text) -> bool:
    """Kiểm tra ``text`` có nằm trong một dòng tài liệu sau chuẩn hóa không."""
    claim = normalise(text)
    if not claim:
        return False
    return any(claim in normalise(line) for line in str(body).splitlines())


def document_was_observed(doc, observed_text: str) -> bool:
    """Xác nhận tài liệu đã được fetch đầy đủ hoặc được search result nhắc tên."""
    if doc is None:
        return False
    body = normalise(getattr(doc, "body", ""))
    observed = normalise(observed_text)
    if body and body in observed:
        return True
    doc_id = getattr(doc, "doc_id", "")
    return isinstance(doc_id, str) and bool(doc_id) and doc_id in observed_text


def observed_sources(ctx, text) -> list:
    """Liệt kê tài liệu đã quan sát có một dòng hỗ trợ ``text``."""
    corpus = getattr(ctx, "corpus", None)
    if corpus is None:
        return []
    observed = getattr(ctx, "observed_text", "")
    return [
        doc
        for doc in corpus.docs
        if document_was_observed(doc, observed) and line_supports(doc.body, text)
    ]
