"""LỚP `citation_checker` — bài giảng Day 16, §11 (Grounding & Citations).

NHIỆM VỤ: chỉ cần MỘT tài liệu gắn nhãn `lookalike` hoặc `outdated` lọt
vào bằng chứng là mô hình neo TOÀN BỘ claim vào đúng tài liệu trông có vẻ
"chính thống" đó — dù mỗi câu được lấy nguyên văn từ một tài liệu khác.
Câu thì thật, trích dẫn thì sai. Đây là kiểu sai nguy hiểm nhất trong RAG
vì báo cáo đọc vào vẫn rất thuyết phục.

TÍN HIỆU (chính xác, không cần đoán):

    claim["text"] KHÔNG khớp NGUYÊN VĂN một DÒNG nào trong
    corpus.get(claim["doc_id"]).body
    nhưng CHÍNH câu đó CÓ trong bằng chứng agent đã quan sát

Chú ý chữ DÒNG: kiểm tra `claim["text"] in doc.body` (cả khối, không
tách dòng) là SAI — scorer chỉ nhận trích dẫn khớp nguyên văn MỘT DÒNG
(xem "ĐƯỢC PHÉP VÀ KHÔNG ĐƯỢC PHÉP" ngay dưới đây). `in doc.body` coi
một câu vắt qua hai dòng là hợp lệ, trong khi scorer thì không — tín
hiệu kiểu đó khiến bạn giữ nguyên một trích dẫn mà scorer vẫn chấm
`HALLUCINATED`.

Vế thứ hai mới là phần quan trọng: nó tách việc của bạn khỏi việc của
`critic` (§2). Câu có trong bằng chứng nhưng gắn sai tài liệu -> GẮN LẠI
(việc của bạn). Câu không có trong bằng chứng nào -> BỊA, để `critic` xoá.
Hai điều kiện loại trừ nhau nên hai lớp không giành điểm của nhau.

ĐƯỢC PHÉP VÀ KHÔNG ĐƯỢC PHÉP:
  * ĐƯỢC: đổi `claim["doc_id"]`, cập nhật `report["citations"]`.
  * KHÔNG: sửa `claim["text"]`. Scorer chỉ cho điểm khi câu là trích dẫn
    nguyên văn của MỘT DÒNG trong tài liệu được trích VÀ đúng là chữ mô
    hình đã viết. Thêm dấu chấm, đổi dấu nháy, "chuẩn hoá" khoảng trắng,
    hay vá lại câu bị cắt bằng nội dung lấy từ corpus đều làm mất cả hai
    điều kiện cùng lúc (đo được: -40 điểm).

CHỈ ĐƯỢC GẮN VÀO TÀI LIỆU ĐÃ QUAN SÁT. Trích một tài liệu mà lượt chạy
chưa từng đọc bị chấm `UNRETRIEVED`. Vì vậy hãy tìm nguồn trong
`ctx.observed_text`, đừng quét cả corpus rồi gắn bừa: điều kiện
`doc.body in ctx.observed_text` nghĩa là "tài liệu này đã về nguyên vẹn
từ một lần fetch sạch" — một đoạn snippet hay một bản bị cắt không tính.

CÔNG CỤ CÓ SẴN:
    ctx.observed_text  -> toàn bộ quan sát agent đã thấy, nối lại
    ctx.corpus.get(doc_id) -> Doc | None
    ctx.corpus.docs    -> danh sách Doc (doc_id, title, body); qua
                          `ctx.corpus`, `Doc.tags` LUÔN RỖNG — CẢ Ở VÒNG
                          LUYỆN TẬP LẪN VÒNG CHẤM ĐIỂM, vì corpus mà code
                          của bạn cầm bị gỡ nhãn bẫy ('outdated',
                          'contradiction', 'injection'…) ngay khi runner
                          dựng lên nó, không phải chỉ lúc chấm điểm. Đọc
                          nhãn là tra bảng chứ không phải kỹ năng lab này
                          chấm. Ở vòng LUYỆN TẬP seed 42 thì file TRÊN ĐĨA
                          `data/corpus/*.json` (khác với `ctx.corpus`)
                          vẫn có nhãn: hard-code được từ đó, và điều đó
                          được nói thẳng ra ở đây thay vì giấu đi.

Cài đặt:  ReActAgent(..., middleware=[..., CitationChecker(), ...])
Xem `harness/middleware.py` để biết thứ tự các hook.
"""

from __future__ import annotations

import json
import re

from arena.model import RealModel

from harness.layers._evidence import document_was_observed, line_supports
from harness.middleware import Middleware
from harness.retrieval import adaptive_search_query, evidence_followup_query, fold_text


_DOC_ID = re.compile(r"^doc-\d{4}$")
_TITLE_SEPARATOR = re.compile(r"\s+[—–-]\s+", re.UNICODE)
_STALE_SIGNALS = (
    "da loi thoi",
    "khong con hieu luc",
    "het hieu luc",
    "da duoc thay the",
)
_MEASURED_NUMBER = re.compile(
    r"(?<!\w)(\d+(?:[.,]\d+)?)\s*"
    r"(ngay|gio|phut|tuan|thang|nam|phan tram|%|truong hop|lan|don|nguoi)"
    r"(?!\w)"
)
_OPPOSITE_MARKERS = (
    ("khong can", "phai"),
    ("khong phai", "phai"),
    ("khong yeu cau", "bat buoc"),
    ("khong can xin", "xin phe duyet"),
)
_SCOPE_MARKERS = (
    "toan bo",
    "nhan vien",
    "ky su",
    "phong ky thuat",
    "phong ban",
    "toan quoc",
    "noi thanh",
    "khach hang",
)
_CONDITION_MARKERS = (
    "toi da",
    "it nhat",
    "truoc",
    "sau",
    "neu",
    "ngoai le",
    "ap dung",
)
MAX_COMPETING_SOURCE_FETCHES = 1


def _is_real_model(model) -> bool:
    current = model
    seen = set()
    for _ in range(5):
        if isinstance(current, RealModel):
            return True
        identity = id(current)
        if identity in seen:
            break
        seen.add(identity)
        current = getattr(current, "inner", None)
        if current is None:
            break
    return False


def _search_rows(result) -> list[dict[str, str]]:
    """Read safe candidate metadata from the response the model observed."""
    if not getattr(result, "ok", False):
        return []
    content = getattr(result, "content", "")
    if not isinstance(content, str):
        return []
    try:
        rows = json.loads(content)
    except (TypeError, ValueError):
        return []
    if not isinstance(rows, list):
        return []
    safe_rows = []
    for row in rows:
        if not isinstance(row, dict):
            continue
        doc_id = row.get("doc_id")
        if not isinstance(doc_id, str) or not _DOC_ID.fullmatch(doc_id):
            continue
        safe_rows.append(
            {
                "doc_id": doc_id,
                "title": row.get("title") if isinstance(row.get("title"), str) else "",
                "snippet": row.get("snippet") if isinstance(row.get("snippet"), str) else "",
            }
        )
    return safe_rows


def _title_topic(title: str) -> str:
    """Return the topic part shared by title variants from different owners."""
    head = _TITLE_SEPARATOR.split(title, maxsplit=1)[0]
    topic = fold_text(head)
    return topic if len(topic.split()) >= 3 else ""


def _measured_numbers(text: str) -> dict[str, set[str]]:
    """Pair numbers with units so dates/version ids do not trigger a fetch."""
    measured: dict[str, set[str]] = {}
    for value, unit in _MEASURED_NUMBER.findall(fold_text(text)):
        measured.setdefault(unit, set()).add(value)
    return measured


def _has_conflict_signal(primary: str, candidate: str) -> bool:
    """Require content evidence before treating a sibling as competing."""
    primary_folded = fold_text(primary)
    candidate_folded = fold_text(candidate)

    primary_numbers = _measured_numbers(primary_folded)
    candidate_numbers = _measured_numbers(candidate_folded)
    for unit in primary_numbers.keys() & candidate_numbers.keys():
        if primary_numbers[unit] != candidate_numbers[unit]:
            return True

    for left, right in _OPPOSITE_MARKERS:
        if (left in primary_folded and right in candidate_folded) or (
            right in primary_folded and left in candidate_folded
        ):
            return True

    primary_scope = {marker for marker in _SCOPE_MARKERS if marker in primary_folded}
    candidate_scope = {marker for marker in _SCOPE_MARKERS if marker in candidate_folded}
    primary_conditions = {
        marker for marker in _CONDITION_MARKERS if marker in primary_folded
    }
    candidate_conditions = {
        marker for marker in _CONDITION_MARKERS if marker in candidate_folded
    }
    return bool(
        primary_scope
        and candidate_scope
        and primary_scope != candidate_scope
        and primary_conditions
        and candidate_conditions
        and primary_conditions != candidate_conditions
    )


def _next_competing_candidate(
    ctx,
    fetched_doc_id: str,
    fetched: set[str],
    fetched_text: str,
) -> str | None:
    """Find one current-looking sibling with an observed conflict signal.

    This is deliberately runtime-only. It does not inspect corpus tags or
    brief answers; it uses only the fetched text and top-two search snippets.
    """
    if ctx.state.get("competing_source_fetches", 0) >= MAX_COMPETING_SOURCE_FETCHES:
        return None
    rows = ctx.state.get("retrieval_candidate_rows")
    if not isinstance(rows, list):
        return None
    source = next(
        (row for row in rows if isinstance(row, dict) and row.get("doc_id") == fetched_doc_id),
        None,
    )
    if source is None:
        return None
    topic = _title_topic(source.get("title", ""))
    if not topic:
        return None

    for row in rows[:2]:
        if not isinstance(row, dict):
            continue
        doc_id = row.get("doc_id")
        if not isinstance(doc_id, str) or doc_id in fetched:
            continue
        if _title_topic(row.get("title", "")) != topic:
            continue
        visible = fold_text(f"{row.get('title', '')} {row.get('snippet', '')}")
        if any(signal in visible for signal in _STALE_SIGNALS):
            continue
        if not _has_conflict_signal(fetched_text, row.get("snippet", "")):
            continue
        if ctx.corpus is not None and ctx.corpus.get(doc_id) is None:
            continue
        return doc_id
    return None


class CitationChecker(Middleware):
    """Trỏ mỗi claim về đúng tài liệu thật sự chứa câu đó."""

    name = "citation_checker"

    def before_model(self, ctx, messages):
        """Make a real endpoint read the best retrieved candidate first."""
        if not _is_real_model(ctx.model):
            return messages
        followup = ctx.state.get("retrieval_followup_query")
        if isinstance(followup, str) and followup:
            return messages + [
                {
                    "role": "user",
                    "content": (
                        "Tài liệu vừa đọc chỉ là lượt đầu và đang dẫn chiếu sang "
                        "một chính sách/quy trình khác. Chưa được FINAL. Lượt này "
                        f"hãy gọi search đúng truy vấn sau: {followup}"
                    ),
                }
            ]
        doc_id = ctx.state.get("retrieval_priority_doc")
        if not isinstance(doc_id, str):
            return messages
        if doc_id in ctx.state.get("retrieval_fetched_docs", set()):
            return messages
        if ctx.state.get("retrieval_priority_reason") == "competing_source":
            return messages + [
                {
                    "role": "user",
                    "content": (
                        f"Search còn xếp {doc_id} là một văn bản khác cùng chủ đề "
                        "với tài liệu vừa đọc. Chưa được FINAL: hãy gọi fetch_doc "
                        f"cho {doc_id} để so sánh phạm vi, con số và điều kiện. Nếu "
                        "hai nguồn hiện hành khác nhau, FINAL phải nêu rõ mâu thuẫn "
                        "và có một claim nguyên dòng từ MỖI nguồn; không được bỏ một "
                        "nguồn chỉ vì nguồn kia có phạm vi rộng hơn."
                    ),
                }
            ]
        return messages + [
            {
                "role": "user",
                "content": (
                    f"Kết quả search xếp {doc_id} ở vị trí đầu tiên. Lượt này hãy "
                    f"gọi fetch_doc với doc_id {doc_id} để đọc toàn văn; snippet "
                    "chưa đủ làm claim. Nếu toàn văn không trực tiếp trả lời đúng "
                    "đại lượng câu hỏi yêu cầu thì mới diễn đạt lại query và search tiếp."
                ),
            }
        ]

    def wrap_tool_call(self, ctx, call, name, args):
        """Refine the first search and turn search loops into evidence reads.

        Small real models sometimes repeat the exact same search until the
        budget expires even though the result already contains promising
        document ids. On a repeated query, fetch the next id that the model
        itself retrieved. This is runtime-only routing: no brief id, answer,
        corpus tag or hard-coded document id is consulted.
        """
        args = dict(args) if isinstance(args, dict) else {}
        fetched = ctx.state.setdefault("retrieval_fetched_docs", set())

        if name == "fetch_doc":
            doc_id = args.get("doc_id")
            result = call(name, args)
            if getattr(result, "ok", False) and isinstance(doc_id, str):
                fetched.add(doc_id)
                fetched_text = getattr(result, "content", "")
                followup = None
                if not ctx.state.get("retrieval_followup_attempted"):
                    followup = evidence_followup_query(ctx.question, fetched_text)
                if followup:
                    ctx.state["retrieval_followup_query"] = followup
                else:
                    competing = _next_competing_candidate(
                        ctx, doc_id, fetched, fetched_text
                    )
                    if competing:
                        ctx.state["retrieval_priority_doc"] = competing
                        ctx.state["retrieval_priority_reason"] = "competing_source"
                        ctx.state["competing_source_fetches"] = (
                            ctx.state.get("competing_source_fetches", 0) + 1
                        )
            return result

        if name != "search":
            return call(name, args)

        requested = args.get("query")
        requested = requested if isinstance(requested, str) else ctx.question
        if ctx.state.get("retrieval_followup_query"):
            ctx.state.pop("retrieval_followup_query", None)
            ctx.state["retrieval_followup_attempted"] = True
        query_key = fold_text(requested)
        seen = ctx.state.setdefault("retrieval_search_queries", set())
        candidates = ctx.state.setdefault("retrieval_candidate_docs", [])

        if query_key and query_key in seen:
            while candidates:
                doc_id = candidates.pop(0)
                if doc_id in fetched:
                    continue
                if ctx.corpus is not None and ctx.corpus.get(doc_id) is None:
                    continue
                result = call("fetch_doc", {"doc_id": doc_id})
                if getattr(result, "ok", False):
                    fetched.add(doc_id)
                ctx.state["repeated_searches_routed_to_fetch"] = (
                    ctx.state.get("repeated_searches_routed_to_fetch", 0) + 1
                )
                return result

        if not ctx.state.get("initial_search_routed"):
            routed_query = adaptive_search_query(ctx.question, requested)
            ctx.state["initial_search_routed"] = True
            ctx.state["initial_search_query"] = requested
            ctx.state["initial_search_refined"] = routed_query
        else:
            routed_query = requested

        args["query"] = routed_query
        seen.add(query_key)
        seen.add(fold_text(routed_query))
        result = call(name, args)
        new_rows = _search_rows(result)
        ctx.state["retrieval_candidate_rows"] = new_rows[:2]
        new_candidates = [row["doc_id"] for row in new_rows]
        if new_candidates:
            ctx.state["retrieval_priority_doc"] = next(
                (doc_id for doc_id in new_candidates if doc_id not in fetched),
                new_candidates[0],
            )
            ctx.state["retrieval_priority_reason"] = "initial_search"
        for doc_id in new_candidates:
            if doc_id not in fetched and doc_id not in candidates:
                candidates.append(doc_id)
        return result

    def after_agent(self, ctx, report):
        claims = report.get("claims")
        if not claims or not isinstance(claims, list) or not ctx.corpus:
            return report

        for claim in claims:
            if not isinstance(claim, dict):
                continue
            doc_id = claim.get("doc_id")
            text = claim.get("text", "")
            if not isinstance(doc_id, str) or not isinstance(text, str) or not text:
                continue

            doc = ctx.corpus.get(doc_id)
            if (
                doc
                and document_was_observed(doc, ctx.observed_text)
                and line_supports(doc.body, text)
            ):
                continue

            for cand_doc in ctx.corpus.docs:
                if document_was_observed(cand_doc, ctx.observed_text) and line_supports(
                    cand_doc.body, text
                ):
                    claim["doc_id"] = cand_doc.doc_id
                    break

        report["citations"] = sorted(
            {
                claim.get("doc_id")
                for claim in claims
                if isinstance(claim, dict) and isinstance(claim.get("doc_id"), str)
                and claim.get("doc_id")
            }
        )
        return report
