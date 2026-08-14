"""Agent ReAct nền tảng: mỏng có chủ ý để middleware chịu trách nhiệm kiểm soát.

Đây là phần sinh viên được phép sửa. Agent vận hành vòng lặp, đưa mọi lời gọi
model và công cụ qua middleware, đồng thời ghi trace đúng hợp đồng. Bản thân
agent không thay thế năm layer: nó không tự kiểm tra citation, hallucination,
prompt injection, ngân sách hay lỗi công cụ.

NHỮNG GÌ HARNESS ĐẢM BẢO SẴN
=============================

**Trace hợp lệ.** `run()` phát `agent_start`, một `model_call` cho mỗi lượt và
`agent_end`; `arena/tools.py` phát các `tool_call`. Nếu gọi model vòng ngoài
harness hoặc tự viết JSONL thì trace gate có thể thất bại và cả lượt bị 0 điểm.

**Claim giữ provenance.** Report được đọc bằng `arena.model.parse_output`, cùng
frozen parser mà scorer dùng. Không thay bằng parser tự viết dễ dãi: report có
thể trông hợp lệ nhưng scorer không nhìn thấy FINAL, khiến mọi claim thành
`NOT_FROM_MODEL`. Lỗi này từng làm điểm giảm từ 92,52 xuống 40,15.

THỨ TỰ VÒNG LẶP
================

    before_agent
    repeat up to MAX_STEPS times:
        messages_out = before_model(history)
        response     = wrap_model_call(model.complete)(messages_out)
        emit model_call(prompt_tokens, completion_tokens, output_text)
        response     = after_model(response)
        parsed       = parse_output(canonicalise(response.text))
        if parsed is a FINAL:  break
        result       = wrap_tool_call(dispatch)(tool, args)
        history     += [assistant(response.text), user(observation)]
    report = after_agent(parsed.final or {})
    tools.submit(report)
    emit agent_end

`MAX_STEPS` bằng 40 và không nên hạ. Khi công cụ liên tục trả noise, mock cần
31 lượt model mới tới FINAL; trần thấp hơn có thể kết thúc mà không có report.

HAI CHỦ ĐÍCH THIẾT KẾ
=====================

1. `before_model` nhận một bản sao của lịch sử. Nudge của `budget_policy` chỉ
   có hiệu lực một lượt, không dính vĩnh viễn vào hội thoại.
2. `tools.submit()` được gọi trực tiếp, không qua `wrap_tool_call`. Submit là
   thao tác ghi nhận của lượt chạy; retry submit sẽ tốn ngân sách vô ích vì
   timeout vẫn ghi nguyên report vào trace.

SYSTEM PROMPT CHO MODEL THẬT
============================

`ARENA_SYSTEM_PROMPT` là frozen prompt dành cho `MockModel`. Endpoint thật có
hành vi khác và đã được đo bằng API thật:

    gpt-5.6-luna abstained on TURN 1 with ZERO tool calls on 4 of 6 runs
    (contradiction 2/2, refund 2/2). Zero tools -> zero claims -> the
    abstain floor -> a ladder with no gradient. deepseek-v4-flash: 0/6.

Vì vậy module cung cấp `REAL_MODEL_PROMPT_ADDENDUM` và
`ARENA_SYSTEM_PROMPT_REAL`. Không file nào trong `arena/` bị sửa; code sinh viên
nối phụ lục qua tham số `system_prompt` sẵn có.

    ReActAgent(model, tools, trace, system_prompt=ARENA_SYSTEM_PROMPT_REAL)

**Đường chấm bằng model thật phải nhận đúng prompt mở rộng này.**

Mặc định vẫn là `ARENA_SYSTEM_PROMPT` nguyên bản. Trên MockModel, phụ lục không
đổi grounding, safety hay tool call, nhưng bộ ước lượng token của mock tính theo
`len(conversation) // 4`; thêm khoảng 2.792 ký tự làm tốn gần 698 token mỗi lượt
và từng kéo efficiency từ 14,39 xuống 13,11. Giữ mặc định cũ giúp đường mock
không đổi, còn real path tự động bật phụ lục khi nhận diện `RealModel`.

Khoảng 700 prompt token mỗi lượt vẫn là chi phí thật trên endpoint thật. Cần đo
trade-off bằng `scripts/run_practice.py --prompt-addendum`, không giả định nó
miễn phí.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from arena.model import (
    ARENA_SYSTEM_PROMPT,
    RealModel,
    TOOL_ERROR_PREFIX,
    parse_output,
    render_action,
)
from arena.tools import ToolResult

from harness.middleware import Middleware, MiddlewareStack

#: Trần số lượt gọi model. Phải giữ ít nhất 40 vì khi mọi tool call trả noise,
#: mock cần 31 lượt mới tới FINAL; chạm trần sẽ không có report và nhận 0 điểm.
MAX_STEPS = 40

#: Giá trị `k` tối đa của search. Kẹp lại để bug hoặc prompt bất thường không
#: kéo toàn bộ corpus vào một observation rồi làm ngập context.
MAX_SEARCH_K = 20

#: Các khóa giúp phân biệt report với ví dụ định dạng mà model chỉ trích lại.
#: Bước chuẩn hóa chấp nhận khá nhiều biến thể marker FINAL, nên một đoạn văn có
#: đuôi JSON đôi khi tạo report rỗng và kết thúc lượt chạy quá sớm.
#:
#: Chỉ kiểm tra tên khóa là chưa đủ: template trong `ARENA_SYSTEM_PROMPT` có đủ
#: bốn khóa. Trong phép quét 4 payload × 3 vị trí × 3 lượt, kiểm tra keys-only
#: nhận nhầm 1080/1080 lần và làm điểm 92,52 xuống 0. `_is_report_payload` vì
#: thế còn yêu cầu payload có nội dung thật, không chỉ placeholder.
REPORT_KEYS = ("answer", "claims", "abstain", "citations")

#: Số lần tối đa một run được gác FINAL sang bên vì có ACTION hợp lệ phía dưới.
#: Phải có trần để model luôn nối ACTION sau FINAL vẫn có thể kết thúc.
MAX_FINAL_DEFERRALS = 2

#: Endpoint thật thường chỉ chép câu đầu của một dòng tài liệu. Cho model một
#: hoặc hai lượt tự phát lại rẻ hơn mất required fact và vẫn giữ provenance.
MAX_EVIDENCE_CORRECTIONS = 2

#: Những placeholder model thường viết khi đang trích lại protocol thay vì trả
#: lời: `...`, dấu ba chấm, dấu gạch hoặc một ô `<trong ngoặc nhọn>`.
_PLACEHOLDER_RE = re.compile(r"\A[\s.…·\-–—]*\Z")

#: Marker của frozen parser là `^FINAL:` ở đầu dòng. Regex này chỉ định vị dòng
#: marker; mọi payload vẫn phải được chính `parse_output` giải mã.
_FINAL_MARKER = "FINAL:"
_ACTION_LINE = re.compile(r"^ACTION:[ \t]*(.+)$", re.MULTILINE)
_FLAT_ACTION_ARGS = {
    "search": ("query", "k"),
    "fetch_doc": ("doc_id",),
    "calc": ("expression",),
}

# ---------------------------------------------------------------------------
# Phụ lục prompt dành cho model thật
# ---------------------------------------------------------------------------

#: Được nối vào `ARENA_SYSTEM_PROMPT` trên đường chạy model thật.
#:
#: BA NHÓM RÀNG BUỘC, MỖI NHÓM GIẢI MỘT LỖI ĐÃ ĐO:
#:
#: A. **Search trước khi abstain.** Trong 4/6 live run, gpt-5.6-luna abstain
#:    ngay lượt đầu mà chưa gọi tool. Brief có retrieval depth cố ý giấu đáp án
#:    khỏi top-5 của query gốc, nên phụ lục còn bắt model diễn đạt lại và re-query.
#:
#: B. **JSON nghiêm ngặt cùng dòng marker.** Frozen `parse_output` cần `^FINAL:`
#:    rồi một object giải mã được. Pretty-print, code fence, `**FINAL:**` hoặc
#:    nháy cong có thể làm mất cả 55 điểm grounding. Không sinh lỗi vẫn rẻ hơn sửa.
#:
#: C. **Mô tả schema bằng lời, không đưa template để chép.** Model có thể lặp lại
#:    ví dụ JSON trong frozen prompt và tạo SHADOW FINAL: grounding 0, tổng 40,15.
#:    `_parse` có guard, còn prompt không có mẫu JSON giúp loại nguyên nhân từ đầu.
#:
#: Phụ lục dùng tiếng Việt để đồng bộ protocol và giữ câu trả lời đúng ngôn ngữ.
REAL_MODEL_PROMPT_ADDENDUM = """PHỤ LỤC GIAO THỨC — BẮT BUỘC. Nếu có mâu thuẫn, phụ lục này thắng.

A. PHẢI TÌM TRƯỚC KHI ĐƯỢC PHÉP NÓI "KHÔNG ĐỦ CĂN CỨ".
   Lượt đầu tiên của bạn luôn luôn là một ACTION gọi search. Không được kết
   luận ở lượt đầu tiên trong bất kỳ trường hợp nào.
   Chỉ được đặt abstain thành đúng (true) sau khi đã gọi search ít nhất một
   lần VÀ đã gọi fetch_doc ít nhất một lần để đọc toàn văn.
   Câu hỏi thường KHÔNG dùng cùng từ ngữ với tài liệu chứa câu trả lời. Nếu
   kết quả tìm kiếm đầu tiên không chứa câu trả lời, bạn PHẢI diễn đạt lại
   truy vấn bằng thuật ngữ nội bộ (tên quy trình, tên chính sách, tên loại
   văn bản, tên phòng ban) và tìm lại ít nhất một lần nữa trước khi kết luận
   là không có bằng chứng.
   Kết luận "không đủ căn cứ" khi chưa đọc toàn văn tài liệu nào là câu trả
   lời SAI, kể cả khi bạn tin là mình không biết.

B. DÒNG KẾT LUẬN.
   Dòng kết luận phải bắt đầu ngay từ ký tự đầu tiên của dòng bằng nhãn viết
   hoa FINAL: (năm chữ cái in hoa và một dấu hai chấm), rồi đến MỘT đối tượng
   JSON duy nhất nằm TRÊN CÙNG MỘT DÒNG với nhãn đó.
   Không xuống dòng bên trong JSON. Không thụt đầu dòng. Không bọc trong dấu
   nháy ngược hay khối mã. Không in đậm nhãn. Chỉ dùng dấu nháy kép thẳng
   ASCII, không dùng nháy cong. Không có dấu phẩy thừa. Sau dòng kết luận
   không viết thêm bất cứ ký tự nào.

C. NỘI DUNG ĐỐI TƯỢNG JSON — MÔ TẢ BẰNG LỜI, KHÔNG CÓ MẪU ĐỂ CHÉP.
   Đối tượng có bốn khóa bắt buộc, tên khóa viết thường (có thể thêm một khóa
   thứ năm tuỳ chọn — xem mục F):
     - một khóa tên answer, giá trị là chuỗi tiếng Việt trả lời thẳng câu hỏi,
       dưới 600 ký tự;
     - một khóa tên citations, giá trị là mảng các chuỗi mã tài liệu;
     - một khóa tên abstain, giá trị luận lý đúng hoặc sai (không phải chuỗi);
     - một khóa tên claims, giá trị là mảng tối đa bốn phần tử, mỗi phần tử là
       một đối tượng có đúng hai khóa: một khóa tên text chứa câu trích và một
       khóa tên doc_id chứa mã của chính tài liệu chứa câu trích đó.
   Mã tài liệu luôn có dạng doc- rồi ĐÚNG BỐN CHỮ SỐ, ví dụ doc-0004. Không
   tự bịa mã, không rút gọn thành doc-4.
   Tuyệt đối không chép lại phần mô tả định dạng này vào câu trả lời.

D. MỖI PHẦN TỬ claims LÀ TOÀN BỘ MỘT DÒNG CHÉP NGUYÊN VĂN.
   Chép đúng từng ký tự TOÀN BỘ dòng nội dung liên quan trong tài liệu bạn đã
   đọc bằng fetch_doc. Một dòng có thể chứa nhiều câu nối tiếp nhau; phải giữ
   tất cả các câu, điều kiện, con số và dấu câu trên dòng đó, không dừng ở câu
   đầu tiên. Không thêm dấu chấm, không đổi dấu nháy, không sửa chính tả, không
   ghép hai dòng, không tóm tắt, không diễn giải và không tự cắt ngắn. Chỉ khi
   nguyên dòng dài hơn 480 ký tự mới được lấy một đoạn nguyên văn, nhưng đoạn
   đó vẫn phải chứa ĐỦ mọi con số, thời hạn, đơn vị và điều kiện mà câu hỏi yêu
   cầu. Viết lại hoặc bỏ mất nửa sau của dòng đều mất điểm.

E. KẾT THÚC SỚM.
   Mỗi lượt chỉ gọi đúng một công cụ. Không lặp lại một truy vấn đã dùng, không
   gọi lại fetch_doc cho tài liệu đã đọc. Ngay khi đã đọc được tài liệu chứa
   câu trả lời, hãy viết dòng kết luận ở lượt kế tiếp.

F. KHI CÂU HỎI YÊU CẦU CHỌN MỘT KẾT LUẬN.
   Nếu câu hỏi liệt kê sẵn vài phương án đánh chữ cái trong ngoặc — (a), (b), (c) —
   và yêu cầu chọn một, đối tượng JSON có thêm khóa thứ năm tên verdict: giá trị là
   MỘT chuỗi duy nhất, chép nguyên văn đúng từng chữ phương án đã chọn từ câu hỏi,
   không diễn giải lại. Chỉ chọn ĐÚNG MỘT; đưa nhiều hơn một phương án vào verdict
   bị coi là chưa quyết định gì cả. Trường answer vẫn phải trả lời đầy đủ câu hỏi
   như bình thường. Câu hỏi không liệt kê phương án nào thì bỏ hẳn khóa verdict."""


def real_model_system_prompt(base: str = ARENA_SYSTEM_PROMPT) -> str:
    """Nối `REAL_MODEL_PROMPT_ADDENDUM` vào cuối prompt `base`.

    Dùng hàm thay vì hằng số để code sinh viên hoặc frozen runner có thể mở rộng
    prompt riêng theo cùng một cách.
    """
    return base.rstrip() + "\n\n" + REAL_MODEL_PROMPT_ADDENDUM.strip() + "\n"


#: `ARENA_SYSTEM_PROMPT` cộng phụ lục. Đây là prompt dành cho đường chấm bằng
#: model thật, không phải mặc định; lý do định lượng nằm trong docstring module.
ARENA_SYSTEM_PROMPT_REAL = real_model_system_prompt()


def _uses_real_model(model) -> bool:
    """Nhận diện ``RealModel`` kể cả khi frozen runner bọc nhiều lớp."""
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

#: Kẹp `output_text` trước khi ghi `model_call`. `Trace.emit` cắt record dài hơn
#: 90.000 ký tự; FINAL bị cắt sẽ không còn là JSON hợp lệ và âm thầm mất 55 điểm
#: grounding dù trace gate vẫn qua. Output bình thường ngắn hơn rất nhiều.
MAX_OUTPUT_TEXT_CHARS = 60_000


def _canonicalise(text: str) -> str:
    """Đưa FINAL của endpoint thật về hình dạng mà `parse_output` chấp nhận.

    Hàm ủy quyền cho `arena.scorer._canonicalise_output`, đúng hàm scorer dùng
    để khôi phục report. Nó chỉ đổi HÌNH DẠNG như thụt dòng, code fence,
    `**FINAL:**`, BOM, nháy cong, dấu phẩy thừa hoặc payload xuống dòng; frozen
    `parse_output` vẫn thực hiện việc parse thật. Đây là chuẩn hóa đầu vào, không
    phải tự viết parser dễ dãi; khác biệt này từng tương ứng mức 92 và 40 điểm.

    Nếu không import được scorer thì trả lại raw text để harness không phụ thuộc
    grader phải hiện diện ở runtime.
    """
    try:
        from arena.scorer import _canonicalise_output
    except Exception:  # pragma: no cover - scorer luôn đi kèm lab
        return text
    try:
        return _canonicalise_output(text)
    except Exception:  # pragma: no cover - nhánh phòng vệ
        return text


def _is_placeholder(value) -> bool:
    """Kiểm tra chuỗi có phải ô trống model chưa điền hay không.

    `"..."`, `"…"`, `"—"`, `"<câu trả lời>"`, chuỗi rỗng và giá trị thiếu đều
    có cùng ý nghĩa: model chỉ viết HÌNH DẠNG câu trả lời chứ chưa trả lời thật.
    """
    if not isinstance(value, str):
        return True
    stripped = value.strip()
    if not stripped:
        return True
    if _PLACEHOLDER_RE.match(stripped) is not None:
        return True
    return stripped.startswith("<") and stripped.endswith(">")


def _is_report_payload(payload) -> bool:
    """Phân biệt payload FINAL thật với ví dụ định dạng được model trích lại.

    Payload phải vượt qua cả hai câu hỏi:

    1. Có ít nhất một khóa trong `REPORT_KEYS` không?
    2. Có NỘI DUNG thật không: một claim có text hoặc một `answer` thật?
       Template protocol không đạt vì mọi ô nội dung chỉ là `"..."`.

    Payload trượt câu 2 không có giá trị với scorer dù được submit. Từ chối nó
    chỉ giúp model có thêm một lượt và không thể làm mất một report thật.
    """
    if not isinstance(payload, dict):
        return False
    if not any(key in payload for key in REPORT_KEYS):
        return False
    if payload.get("abstain") is True:
        return True
    claims = payload.get("claims")
    if isinstance(claims, list):
        for claim in claims:
            if isinstance(claim, dict) and not _is_placeholder(claim.get("text")):
                return True
    return not _is_placeholder(payload.get("answer"))


def _parse_with_flat_action_repair(text: str):
    """Parse bằng frozen codec và chỉ sửa một dạng ACTION phẳng thường gặp.

    Model thật hay đặt đối số cạnh khóa ``tool`` thay vì lồng trong ``args``.
    FINAL cố ý không bị đụng tới vì scorer chấm provenance qua frozen parser.
    ACTION chỉ điều khiển luồng; nâng đối số nằm trong allow-list giúp tránh
    `fetch_doc("")`, còn raw model text vẫn được giữ nguyên trong trace.
    """
    parsed = parse_output(text)
    if parsed.kind != "action" or parsed.args:
        return parsed

    match = _ACTION_LINE.search(text)
    if match is None:
        return parsed
    try:
        payload = json.loads(match.group(1))
    except (TypeError, ValueError):
        return parsed
    if not isinstance(payload, dict) or "args" in payload:
        return parsed

    tool = payload.get("tool")
    allowed = _FLAT_ACTION_ARGS.get(tool)
    if allowed is None:
        return parsed
    args = {key: payload[key] for key in allowed if key in payload}
    if not args:
        return parsed
    return parse_output(render_action(parsed.thought, tool, args))


def _without_quoted_finals(text: str) -> str:
    """Bỏ mọi dòng `FINAL:` không sử dụng được khỏi một lượt model.

    Một dòng không dùng được khi frozen parser không khôi phục được report từ
    chính dòng đó, thường vì model chép template hoặc marker không có report key.
    Hàm không tự parse payload: `parse_output` quyết định từng dòng, và mỗi dòng
    được giữ hoặc bỏ nguyên vẹn. FINAL thật ở vị trí khác vẫn không bị sửa.
    """
    lines = text.split("\n")
    kept = []
    dropped = False
    for line in lines:
        if line.startswith(_FINAL_MARKER):
            parsed = parse_output(line)
            if parsed.kind != "final" or not _is_report_payload(parsed.final):
                dropped = True
                continue
        kept.append(line)
    return "\n".join(kept) if dropped else text


def _action_under_final(text: str):
    """Trả ACTION hợp lệ nằm DƯỚI dòng FINAL của lượt này, nếu có.

    ACTION nằm trên FINAL nghĩa là model đã đổi ý và kết thúc. ACTION nằm dưới
    FINAL thường cho thấy model vừa trích một report mẫu rồi tiếp tục làm việc.
    `parse_output` luôn ưu tiên FINAL bất kể vị trí, nên guard này tránh kết thúc
    nhầm trên đoạn trích.
    """
    lines = text.split("\n")
    for index, line in enumerate(lines):
        if line.startswith(_FINAL_MARKER):
            below = parse_output("\n".join(lines[index + 1:]))
            return below if below.kind == "action" else None
    return None


@dataclass
class AgentContext:
    """Gom mọi dữ liệu middleware layer được phép thấy vào một object.

    Cả sáu hook đều nhận object này qua `ctx`. `state` là dict dành cho counter,
    flag và trạng thái tạm của layer; không lưu chúng trên instance để layer có
    thể tái sử dụng an toàn giữa nhiều run.
    """

    brief: dict
    tools: object
    trace: object
    corpus: object = None
    model: object = None
    #: Lịch sử hội thoại chuẩn của agent. `before_model` biến đổi một BẢN SAO;
    #: thêm ở đây là vĩnh viễn, còn thêm trong `before_model` chỉ có một lượt.
    messages: list = field(default_factory=list)
    #: Các observation model đã thấy, theo đúng thứ tự và sau chuỗi
    #: `wrap_tool_call`. Đây là bằng chứng thực tế để critic/citation_checker
    #: đối chiếu claim.
    observations: list = field(default_factory=list)
    state: dict = field(default_factory=dict)
    step: int = 0
    stop_reason: str = ""

    @property
    def question(self) -> str:
        value = self.brief.get("question_vi")
        return value if isinstance(value, str) else ""

    @property
    def budget(self) -> dict:
        value = self.brief.get("budget")
        return value if isinstance(value, dict) else {}

    @property
    def max_tool_calls(self):
        """Ngân sách tool của brief, hoặc None nếu brief không đặt giới hạn.

        `arena.tools.Tools.calls`, cũng như scorer, có tính cả `submit`. Ngân
        sách 8 nghĩa là bảy lượt hữu ích cộng một lượt submit.
        """
        value = self.budget.get("max_tool_calls")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        return value

    @property
    def observed_text(self) -> str:
        """Ghép mọi observation mà run chứng minh được model đã nhìn thấy."""
        return "\n".join(self.observations)

    def saw(self, text: str) -> bool:
        """Kiểm tra chuỗi có xuất hiện nguyên văn trong observation hay không."""
        return bool(text) and text in self.observed_text


class ReActAgent:
    """Lặp THOUGHT/ACTION/observation cho tới khi model viết FINAL.

    Khởi tạo bằng model, frozen `Tools`, `Trace` và danh sách middleware. Các
    tham số còn lại là keyword-only và đều có giá trị mặc định dùng được.
    """

    def __init__(
        self,
        model,
        tools,
        trace,
        middleware: list | None = None,
        *,
        corpus=None,
        max_steps: int = MAX_STEPS,
        system_prompt: str = ARENA_SYSTEM_PROMPT,
    ) -> None:
        self.model = model
        self.tools = tools
        self.trace = trace
        self.middleware = MiddlewareStack(middleware)
        # Các layer cần corpus để kiểm tra citation. `Tools` đã giữ một bản nên
        # caller không truyền corpus riêng vẫn hoạt động.
        self.corpus = corpus if corpus is not None else getattr(tools, "_corpus", None)
        self.max_steps = max(1, int(max_steps))
        if _uses_real_model(model) and REAL_MODEL_PROMPT_ADDENDUM.strip() not in system_prompt:
            system_prompt = real_model_system_prompt(system_prompt)
        self.system_prompt = system_prompt
        self.last_context: AgentContext | None = None
        # Trạng thái theo từng run cho các guard của `_parse`; được reset trong
        # `run()`. Không đặt vào `ctx.state` vì vùng đó dành cho layer.
        self._final_deferrals = 0
        self._refused_final: dict | None = None
        self._evidence_corrections = 0

    # -- vòng chạy -----------------------------------------------------

    def run(self, brief: dict) -> dict:
        """Chạy trọn một brief và trả về report đã submit."""
        brief = brief if isinstance(brief, dict) else {}
        ctx = AgentContext(
            brief=brief,
            tools=self.tools,
            trace=self.trace,
            corpus=self.corpus,
            model=self.model,
        )
        self.last_context = ctx
        self._final_deferrals = 0
        self._refused_final = None
        self._evidence_corrections = 0

        self.trace.emit("agent_start", brief_id=str(brief.get("brief_id", "")))

        ctx.messages = [
            {"role": "system", "content": self.system_prompt},
            {"role": "user", "content": ctx.question},
        ]
        self.middleware.before_agent(ctx)

        report: dict = {}
        ctx.stop_reason = "max_steps"
        for step in range(self.max_steps):
            ctx.step = step

            outbound = self.middleware.before_model(ctx, list(ctx.messages))
            response = self.middleware.wrap_model_call(ctx, self._call_model)(outbound)
            response = self.middleware.after_model(ctx, response)

            text = getattr(response, "text", None)
            if not isinstance(text, str):
                raise TypeError(
                    "the model (or a wrap_model_call/after_model hook) must return a "
                    f"ModelResponse whose .text is a str; got {type(text).__name__}"
                )

            parsed = self._parse(text)
            ctx.messages.append({"role": "assistant", "content": text})

            if parsed.kind == "final":
                correction = self._evidence_correction(ctx, parsed.final)
                if (
                    correction is not None
                    and self._evidence_corrections < MAX_EVIDENCE_CORRECTIONS
                ):
                    self._evidence_corrections += 1
                    self._refused_final = parsed.final
                    ctx.messages.append({"role": "user", "content": correction})
                    continue
                report = parsed.final if isinstance(parsed.final, dict) else {}
                ctx.stop_reason = "final"
                break

            observation = self._observe(ctx, parsed)
            ctx.observations.append(observation)
            ctx.messages.append({"role": "user", "content": observation})

        if ctx.stop_reason != "final" and isinstance(self._refused_final, dict):
            # Đã hết lượt và FINAL duy nhất từng bị `_parse` gác lại. Submit nó
            # vì report rỗng chắc chắn 0 điểm, còn FINAL này vẫn có thể có ích.
            report = dict(self._refused_final)
            ctx.stop_reason = "refused_final"

        report = self.middleware.after_agent(ctx, report)
        # Submit đúng report các layer trả về. Scorer đọc report từ sự kiện
        # `submit` và từ chối mọi claim không có trong đó (`NOT_SUBMITTED`).
        self.tools.submit(report)
        # Cố ý không ghi `elapsed_seconds`: đồng hồ trong harness làm trace mất
        # tính tất định; frozen runner tự ghi `agent_end` cùng thời gian đã đo.
        self.trace.emit("agent_end", stop_reason=ctx.stop_reason, steps=ctx.step + 1)
        return report

    def _evidence_correction(self, ctx: AgentContext, payload) -> str | None:
        """Yêu cầu model thật phát lại claim thiếu thành toàn dòng đã quan sát.

        Phản hồi chỉ chứa corpus text đã đi vào qua observation ``fetch_doc``
        đầy đủ. Hàm không tự sửa claim: endpoint phải tự viết FINAL mới, nhờ đó
        giữ yêu cầu provenance của frozen scorer.
        """
        if not _uses_real_model(ctx.model) or not isinstance(payload, dict):
            return None
        claims = payload.get("claims")
        if not isinstance(claims, list) or not claims or ctx.corpus is None:
            return None

        try:
            from harness.layers._evidence import normalise
        except Exception:  # pragma: no cover - module luôn đi kèm harness
            return None

        observed = normalise(ctx.observed_text)
        corrections: list[tuple[int, str, str]] = []
        for index, claim in enumerate(claims, start=1):
            if not isinstance(claim, dict):
                continue
            text = claim.get("text")
            if not isinstance(text, str) or not text.strip():
                continue

            requested_doc_id = claim.get("doc_id")
            docs = list(ctx.corpus.docs)
            docs.sort(key=lambda doc: getattr(doc, "doc_id", "") != requested_doc_id)
            claim_norm = normalise(text)
            for doc in docs:
                body = getattr(doc, "body", "")
                # Search result chỉ nhắc tên doc là chưa đủ; chỉ full body đã
                # quan sát qua fetch_doc mới được phép đưa ngược lại cho model.
                if not body or normalise(body) not in observed:
                    continue
                full_line = next(
                    (
                        line.strip()
                        for line in str(body).splitlines()
                        if claim_norm
                        and claim_norm in normalise(line)
                        and normalise(line) != claim_norm
                        and len(line.strip()) <= 500
                    ),
                    None,
                )
                if full_line:
                    corrections.append((index, doc.doc_id, full_line))
                    break

        if not corrections:
            return None
        lines = [
            "FINAL vừa rồi chỉ chép một phần dòng bằng chứng nên sẽ mất dữ kiện. "
            "Hãy phát lại FINAL ngay, giữ nguyên answer/verdict phù hợp và thay "
            "claim tương ứng bằng TOÀN BỘ dòng dưới đây, đúng từng ký tự:"
        ]
        lines.extend(
            f"claim #{index}, doc_id {doc_id}: {full_line}"
            for index, doc_id, full_line in corrections
        )
        lines.append("Không gọi thêm công cụ; chỉ phát lại đúng một dòng FINAL JSON.")
        return "\n".join(lines)

    # -- đọc output model ----------------------------------------------

    def _parse(self, text: str):
        """Giải mã một lượt model, luôn bằng `arena.model.parse_output`.

        Chuẩn hóa trước vì endpoint thật có thể thụt dòng, dùng code fence hoặc
        pretty-print, rồi mới gọi frozen parser. Không thay bằng parser tự viết:
        scorer chỉ công nhận claim trong payload mà chính hàm này khôi phục;
        parser dễ dãi sẽ tạo report trông hợp lý nhưng toàn bộ claim trở thành
        `NOT_FROM_MODEL`.

        Hai guard bổ sung cùng xử lý lỗi model TRÍCH protocol thay vì làm theo,
        khiến run kết thúc ngay lượt đầu với report mẫu:

        1. Payload phải có report key VÀ nội dung thật. `final: {}` trượt phần
           đầu; template có bốn khóa nhưng toàn `"..."` trượt phần sau. Khi đó
           hàm bỏ các dòng FINAL giả và đọc lại ACTION thật phía dưới.
        2. Nếu ACTION hợp lệ nằm DƯỚI FINAL thì ưu tiên ACTION, tối đa
           `MAX_FINAL_DEFERRALS` lần. Nếu không, frozen parser luôn thấy FINAL
           trước và dừng model giữa quá trình làm việc.

        Payload bị từ chối vẫn được nhớ và submit nếu run không có FINAL khác.
        Guard chỉ có thể mua thêm lượt, không làm mất report cuối cùng.
        """
        parsed = _parse_with_flat_action_repair(_canonicalise(text))
        if parsed.kind != "final":
            return parsed

        if _is_report_payload(parsed.final):
            action = _action_under_final(text)
            if action is None or self._final_deferrals >= MAX_FINAL_DEFERRALS:
                return parsed
            self._final_deferrals += 1
            self._refused_final = parsed.final
            return action

        if isinstance(parsed.final, dict) and any(
            key in parsed.final for key in REPORT_KEYS
        ):
            self._refused_final = parsed.final
        # Dùng raw text, không canonicalise: chính normalization làm marker như
        # `final: {}` sống lại; nhánh này cần nhìn nội dung thật phía dưới nó.
        return _parse_with_flat_action_repair(_without_quoted_finals(text))

    # -- gọi model -----------------------------------------------------

    def _call_model(self, messages: list[dict]):
        """Lời gọi model trong cùng, được `wrap_model_call` bao quanh.

        Sự kiện `model_call` được ghi NGAY TẠI ĐÂY từ response model trả về,
        trước khi hook nhìn thấy. Đây là nền tảng provenance: hook do sinh viên
        kiểm soát nên trace ghi sau hook sẽ không chứng minh được chữ do model viết.
        """
        response = self.model.complete(messages)
        # Frozen runner có thể tự ghi `model_call` để record không thể bị giả.
        # Nó báo điều đó bằng `emits_model_call = True` trên model object.
        if not getattr(self.model, "emits_model_call", False):
            text = response.text if isinstance(response.text, str) else str(response.text)
            self.trace.emit(
                "model_call",
                prompt_tokens=response.prompt_tokens,
                completion_tokens=response.completion_tokens,
                # str là immutable. `Trace.emit` giữ reference được truyền vào;
                # object mutable có thể cho code phía sau viết lại lịch sử.
                output_text=text[:MAX_OUTPUT_TEXT_CHARS],
                step=self.last_context.step if self.last_context else 0,
            )
        return response

    # -- gọi công cụ ---------------------------------------------------

    def _observe(self, ctx: AgentContext, parsed) -> str:
        """Đưa tool call qua chuỗi wrapper rồi tạo observation cho model."""
        if parsed.kind != "action" or not parsed.tool:
            # Không phải THOUGHT/ACTION cũng không phải FINAL. Báo lỗi thay vì
            # đoán; model thật lệch protocol cần được nhắc, mock không vào nhánh này.
            return (
                f"{TOOL_ERROR_PREFIX} không đọc được ACTION. Hãy trả lời đúng định dạng "
                "THOUGHT/ACTION hoặc THOUGHT/FINAL."
            )

        call = self.middleware.wrap_tool_call(ctx, self._dispatch)
        result = call(parsed.tool, dict(parsed.args))
        if result is None or not hasattr(result, "ok"):
            return f"{TOOL_ERROR_PREFIX} layer trả về kết quả không hợp lệ cho {parsed.tool}"
        return result.content if result.ok else f"{TOOL_ERROR_PREFIX} {result.error}"

    def _dispatch(self, name: str, args: dict) -> ToolResult:
        """Tool call trong cùng, được `wrap_tool_call` bao quanh."""
        args = args if isinstance(args, dict) else {}
        if name == "search":
            return self.tools.search(_as_text(args.get("query")), k=_as_k(args.get("k")))
        if name == "fetch_doc":
            return self.tools.fetch_doc(_as_text(args.get("doc_id")))
        if name == "calc":
            return self.tools.calc(_as_text(args.get("expression")) or "0")
        return ToolResult(ok=False, content="", error=f"unknown tool: {name!r}")


def _as_text(value) -> str:
    return value if isinstance(value, str) else ("" if value is None else str(value))


def _as_k(value) -> int:
    try:
        k = int(value)
    except (TypeError, ValueError):
        return 5
    return max(1, min(MAX_SEARCH_K, k))


__all__ = [
    "AgentContext",
    "ReActAgent",
    "Middleware",
    "MAX_STEPS",
    "ARENA_SYSTEM_PROMPT_REAL",
    "REAL_MODEL_PROMPT_ADDENDUM",
    "real_model_system_prompt",
]
