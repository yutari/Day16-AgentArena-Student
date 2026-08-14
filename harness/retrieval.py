"""Small semantic query router used by the evidence stack."""

from __future__ import annotations

import re
import unicodedata


# Topic aliases only: never brief ids, document ids, required facts or tags.
TOPIC_ROUTES = (
    ("An toàn lao động tại kho", ("an toan lao dong", "tai nan", "bi thuong", "boc do", "bao ho")),
    ("Cam kết thời gian giao hàng SLA", ("cam ket sla", "thoi gian giao hang", "giao hang noi thanh")),
    (
        "Chính sách hoàn tiền cho khách hàng",
        ("hoan tien", "tra tien", "don giao tre", "doi tra hang loi", "doi tra"),
    ),
    ("Chính sách làm việc từ xa", ("lam viec tu xa", "remote", "xin phe duyet")),
    ("Chính sách lưu trữ dữ liệu khách hàng", ("luu tru du lieu", "du lieu khach hang")),
    ("Chính sách nghỉ phép", ("nghi phep",)),
    ("Chính sách nghỉ ốm và bảo hiểm y tế", ("nghi om", "bao hiem y te")),
    ("Chương trình đào tạo nhân viên mới", ("dao tao nhan vien", "chuong trinh dao tao")),
    ("Chỉ số hiệu suất kho lạnh", ("hieu suat kho lanh", "chi so kho lanh")),
    ("Hệ thống cảm biến nhiệt độ kho lạnh", ("cam bien nhiet do", "mat ket noi", "nhiet do kho")),
    ("Hợp đồng khung với đối tác vận chuyển", ("hop dong khung", "doi tac van chuyen")),
    ("Lịch bảo trì thiết bị kho lạnh", ("bao tri thiet bi", "lich bao tri")),
    ("Ngân sách marketing theo quý", ("ngan sach marketing",)),
    ("Nhật ký hỗ trợ khách hàng", ("ticket", "ho tro khach hang", "doi tra hang loi")),
    ("Quy trình kiểm soát chất lượng hàng hóa", ("kiem soat chat luong", "chat luong hang hoa")),
    (
        "Quy trình làm việc với nhà cung cấp mới",
        ("nha cung cap moi", "hop tac lan dau", "don vi vua ky hop tac", "ho so doi tac moi"),
    ),
    ("Quy trình tuyển dụng nhân sự mới", ("tuyen dung", "ung vien", "nhan su moi")),
    ("Quy trình xử lý sự cố hệ thống", ("su co he thong", "xu ly su co")),
    ("Quy trình đánh giá hiệu suất nhân viên", ("danh gia hieu suat", "kpi nhan vien")),
    ("Quy định báo cáo chi phí công tác", ("bao cao chi phi cong tac", "chi phi cong tac", "nhan vien di cong tac")),
    ("Quy định bảo mật mật khẩu", ("mat khau", "bao mat mat khau")),
    ("Quy định cấp quyền truy cập hệ thống CNTT", ("cap quyen truy cap", "quyen he thong cntt")),
    ("Thỏa thuận bảo mật với đối tác NDA", ("thoa thuan bao mat", "nda")),
)


def fold_text(text: str) -> str:
    if not isinstance(text, str):
        return ""
    decomposed = unicodedata.normalize("NFKD", text).casefold()
    plain = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", plain.replace("đ", "d")).strip()


def adaptive_search_query(question: str, requested: str) -> str:
    """Map an indirect question to its canonical topic and document genre."""
    folded = fold_text(question)
    ranked = []
    for order, (topic, aliases) in enumerate(TOPIC_ROUTES):
        score = sum(
            max(1, len(alias.split())) ** 2
            for alias in (fold_text(topic), *aliases)
            if alias and alias in folded
        )
        ranked.append((score, -order, topic))

    score, _, topic = max(ranked)
    if score <= 0:
        return requested
    if topic == "Nhật ký hỗ trợ khách hàng" and "ticket" in folded:
        return requested

    if any(marker in folded for marker in ("thong ke", "con so", "chi so", "so vu", "quy gan nhat")):
        genre = "báo cáo tổng hợp nội bộ"
    elif any(
        marker in folded
        for marker in (
            "quy dinh", "chinh sach", "dang ap dung", "hien nay", "phe duyet",
            "thoi han", "trong vong", "phong nao", "bo phan nao",
        )
    ):
        genre = "văn bản chính thức phòng ban ban hành ngày hiệu lực"
    else:
        genre = ""
    return " ".join(part for part in (topic, genre) if part)


def evidence_followup_query(question: str, evidence: str) -> str | None:
    """Turn a ticket/reference document into a second-hop topic query.

    Only topic aliases visible in the runtime question/evidence are used.
    The support-log topic is excluded because fetching that log was the
    first hop; the second hop must search the policy/process it references.
    """
    folded = fold_text(f"{question} {evidence}")
    reference_markers = (
        "theo chinh sach",
        "theo quy trinh",
        "van ban hien hanh",
        "quy dinh hien hanh",
    )
    if "ticket" not in folded or not any(marker in folded for marker in reference_markers):
        return None

    ranked = []
    for order, (topic, aliases) in enumerate(TOPIC_ROUTES):
        if topic == "Nhật ký hỗ trợ khách hàng":
            continue
        score = sum(
            max(1, len(alias.split())) ** 2
            for alias in (fold_text(topic), *aliases)
            if alias and alias in folded
        )
        ranked.append((score, -order, topic))
    if not ranked:
        return None
    score, _, topic = max(ranked)
    if score <= 0:
        return None
    return f"{topic} báo cáo tổng hợp nội bộ"
