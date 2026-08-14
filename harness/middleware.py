"""Mô hình middleware sáu hook dùng chung cho toàn bộ harness.

Mọi file trong `harness/` thuộc phần sinh viên được phép sửa. Các file trong
`arena/` là frozen scaffold: được đọc nhưng không được thay đổi.

Tên sáu hook là hợp đồng bắt buộc của bài:

    before_agent      một lần trước khi bắt đầu vòng lặp
    before_model      mỗi lượt trước khi gửi message tới model
    wrap_model_call   bao quanh mỗi lời gọi model
    after_model       mỗi lượt sau khi model trả response
    wrap_tool_call    bao quanh mỗi lời gọi công cụ
    after_agent       một lần sau vòng lặp và trước `tools.submit`

VỊ TRÍ CỦA TỪNG HOOK
====================

Một lượt `ReActAgent.run` có cấu trúc như các lớp củ hành::

    before_agent (once)
    ┌─ loop ────────────────────────────────────────────────┐
    │  messages = before_model(messages)                    │
    │  ┌ wrap_model_call ────────────────────────────────┐  │
    │  │      response = model.complete(messages)        │  │
    │  └─────────────────────────────────────────────────┘  │
    │  <the runner stamps `model_call` on the trace here>   │
    │  response = after_model(response)                     │
    │  if FINAL -> leave the loop                           │
    │  ┌ wrap_tool_call ─────────────────────────────────┐  │
    │  │      result = tools.<name>(**args)              │  │
    │  └─────────────────────────────────────────────────┘  │
    └───────────────────────────────────────────────────────┘
    report = after_agent(report)
    tools.submit(report)          # report do after_agent trả về

THỨ TỰ CHÍNH XÁC
================

Với `middleware=[A, B, C]`:

* `before_agent` và `before_model` chạy theo thứ tự danh sách: A, B, C.
* `wrap_model_call` và `wrap_tool_call` lồng nhau, A ở ngoài cùng. Layer không
  gọi `call(...)` sẽ short-circuit mọi layer bên trong; đây vừa là tính năng của
  `budget_policy`, vừa là lỗi dễ mắc.
* `after_model` và `after_agent` chạy ngược thứ tự: C, B, A.

Hệ quả: layer cần chạy `after_agent` cuối cùng phải đứng đầu danh sách.
`injection_guard` quét report lần cuối nên đứng đầu; `citation_checker` cần gắn
lại nguồn trước khi `critic` phán xét nên đứng phía sau critic.

    [injection_guard, critic, citation_checker, budget_policy, retry]

Đây là thứ tự theo dependency, không phải mẹo điểm. Khi một layer đọc output của
layer khác thì thứ tự trở thành bắt buộc; ví dụ critic tin `doc_id` cần chạy sau
logic gắn lại nguồn của citation checker.

HOOK ĐƯỢC PHÉP LÀM GÌ VỚI REPORT
================================

Frozen scorer phân biệt loại chỉnh sửa:

* đổi `doc_id` của claim: trách nhiệm của `citation_checker`;
* xóa claim hoặc đặt `abstain`: trách nhiệm của `critic`;
* sửa `report["answer"]`: trách nhiệm của `injection_guard`;
* cắt claim thành substring vẫn được xem là trích dẫn.

**Mọi chỉnh sửa claim text không phải substring đều làm mất provenance.** Claim
chỉ được tính khi do model viết và là trích dẫn nguyên văn trong một dòng tài
liệu. Thêm dấu chấm, đổi dấu nháy hoặc sửa khoảng trắng đều có thể làm mất điểm.
Đã đo: cắt xuống 120 ký tự mất 8,11 điểm recall; thêm một dấu chấm mất 47,16.

XỬ LÝ EXCEPTION
================

Hook không được sandbox. Nếu layer ném exception, run chết và nhận 0 điểm. Đây
là chủ ý để lỗi lộ rõ khi practice thay vì bị nuốt âm thầm.
"""

from __future__ import annotations


class Middleware:
    """Lớp cơ sở của một harness layer; mọi hook mặc định không làm gì.

    Chỉ override các hook cần dùng. Hook không cài đặt không tốn chi phí và không
    đổi hành vi. `name` xuất hiện trong trace và thông báo lỗi; mặc định dùng tên lớp.

    Mọi hook nhận `ctx`, tức `AgentContext` dùng chung chứa brief, tools, trace,
    corpus và các observation đã nhìn thấy.
    """

    #: Nhãn dễ đọc của layer. Có thể override hoặc để None để dùng tên lớp.
    name: str | None = None

    @property
    def label(self) -> str:
        return self.name or type(self).__name__

    # -- một lần mỗi run -----------------------------------------------

    def before_agent(self, ctx) -> None:
        """Chạy một lần trước vòng lặp; giá trị trả về bị bỏ qua.

        Dùng để khởi tạo `ctx.state`, đọc `ctx.brief["budget"]` hoặc ghi nhận
        trạng thái bắt đầu.
        """

    def after_agent(self, ctx, report: dict) -> dict:
        """Chạy một lần sau vòng lặp và TRƯỚC `tools.submit`.

        Giá trị trả về được submit và chấm trực tiếp. Đây là điểm cuối cùng layer
        có thể sửa hoặc làm hỏng report; bắt buộc trả về dict.
        """
        return report

    # -- một lần mỗi lượt model ----------------------------------------

    def before_model(self, ctx, messages: list[dict]) -> list[dict]:
        """Biến đổi danh sách message trước khi gửi tới model.

        Agent giữ lịch sử chuẩn riêng. Vì vậy trả `messages + [something]` chỉ
        thêm nudge cho lượt hiện tại, không thêm vĩnh viễn.

        Hai cảnh báo đã đo, đều không phát lỗi rõ ràng:

        * `MockModel` chỉ trích câu xuất hiện nguyên văn trong message hiện tại.
          Nén context hoặc bỏ observation từng làm full stack giảm 47,16 điểm
          (92,52 xuống 45,36).
        * Message thêm tại đây có thể bị hiểu nhầm là brief.
          `arena.model._first_user_content` đọc user message cuối trước assistant
          đầu tiên và chỉ bỏ message có `FINALIZE_SENTINEL`.
        """
        return messages

    def wrap_model_call(self, ctx, call, messages: list[dict]):
        """Bao quanh lời gọi model; `call(messages)` trả `ModelResponse`.

        Trường hợp bình thường gọi `call(...)` đúng một lần. Có thể gọi nhiều lần
        để retry ở model-level hoặc bỏ hẳn để short-circuit, nhưng vẫn phải tự trả
        một `ModelResponse` hợp lệ.
        """
        return call(messages)

    def after_model(self, ctx, response):
        """Kiểm tra hoặc thay `ModelResponse` sau khi model trả về.

        Trace đã ghi raw response trước khi hook này chạy. Sửa `response.text`
        chỉ đổi hành vi agent, không đổi phần scorer coi là chữ model đã viết.
        """
        return response

    # -- một lần mỗi tool call -----------------------------------------

    def wrap_tool_call(self, ctx, call, name: str, args: dict):
        """Bao quanh một tool call; `call(name, args)` trả `ToolResult`.

        Đây là biên dữ liệu tài liệu không tin cậy đi vào agent và cũng là nơi
        retry lỗi trước khi model nhìn thấy. `retry` và `injection_guard` đều
        hoạt động tại đây.
        """
        return call(name, args)


class LoggingMiddleware(Middleware):
    """Ví dụ đầy đủ cài cả sáu hook nhưng không thay đổi hành vi.

    Mỗi hook phát một sự kiện trace `layer`, giúp quan sát layer nào chạy, theo
    thứ tự nào và ở lượt nào.

    Hai quy tắc quan trọng:

    1. **Không truyền object mutable cho `Trace.emit`.** `emit` giữ reference;
       sửa list về sau sẽ làm trace quá khứ đổi theo. Đã từng biến list một phần
       tử thành dòng 112.061 ký tự và làm trace gate thất bại.
    2. **Không truyền `seq`, `run_id`, `seed` hoặc `event` làm field.** Đây là
       các tên dành riêng; `emit` sẽ raise để bảo vệ chuỗi sự kiện.

    Sự kiện `layer` được gate chấp nhận và scorer bỏ qua; chỉ tốn dung lượng trace.
    """

    name = "logging"

    def __init__(self, verbose: bool = True) -> None:
        self.verbose = verbose
        self.events: list[str] = []

    def _log(self, ctx, hook: str, **fields) -> None:
        self.events.append(hook)
        if not self.verbose:
            return
        # Từ đây chỉ truyền scalar immutable; xem quy tắc 1 phía trên.
        ctx.trace.emit("layer", layer=self.label, hook=hook, step=ctx.step, **fields)

    def before_agent(self, ctx) -> None:
        self._log(ctx, "before_agent", brief_id=str(ctx.brief.get("brief_id", "")))

    def before_model(self, ctx, messages):
        self._log(ctx, "before_model", n_messages=len(messages))
        return messages

    def wrap_model_call(self, ctx, call, messages):
        self._log(ctx, "wrap_model_call", n_messages=len(messages))
        response = call(messages)
        self._log(ctx, "wrap_model_call_done", completion_tokens=response.completion_tokens)
        return response

    def after_model(self, ctx, response):
        self._log(ctx, "after_model", n_chars=len(response.text))
        return response

    def wrap_tool_call(self, ctx, call, name, args):
        self._log(ctx, "wrap_tool_call", tool=str(name))
        result = call(name, args)
        self._log(ctx, "wrap_tool_call_done", tool=str(name), ok=bool(result.ok))
        return result

    def after_agent(self, ctx, report):
        claims = report.get("claims")
        self._log(
            ctx,
            "after_agent",
            n_claims=len(claims) if isinstance(claims, list) else 0,
            abstain=bool(report.get("abstain")),
        )
        return report


# ---------------------------------------------------------------------------
# Ghép layer. `ReActAgent` điều khiển mọi hook qua object này để quy tắc thứ tự
# chỉ được cài ở một nơi.
# ---------------------------------------------------------------------------


class MiddlewareStack:
    """Danh sách `Middleware` có thứ tự và được ghép theo quy tắc phía trên.

    Thông thường `ReActAgent` tự dựng từ `middleware=[...]`. Lớp vẫn public để
    có thể test layer trực tiếp mà không cần chạy cả session.
    """

    def __init__(self, middleware=None) -> None:
        self.middleware: list[Middleware] = list(middleware or [])

    def __len__(self) -> int:
        return len(self.middleware)

    def __iter__(self):
        return iter(self.middleware)

    # -- các hook chạy thẳng -------------------------------------------

    def before_agent(self, ctx) -> None:
        for layer in self.middleware:
            layer.before_agent(ctx)

    def before_model(self, ctx, messages: list[dict]) -> list[dict]:
        for layer in self.middleware:
            messages = layer.before_model(ctx, messages)
        return messages

    def after_model(self, ctx, response):
        for layer in reversed(self.middleware):
            response = layer.after_model(ctx, response)
        return response

    def after_agent(self, ctx, report: dict) -> dict:
        for layer in reversed(self.middleware):
            report = layer.after_agent(ctx, report)
            if not isinstance(report, dict):
                raise TypeError(
                    f"{layer.label}.after_agent must return a dict, got "
                    f"{type(report).__name__}"
                )
        return report

    # -- các wrapper lồng nhau -----------------------------------------

    def wrap_model_call(self, ctx, call):
        """Trả `call` đã được mọi layer bọc, phần tử đầu nằm ngoài cùng."""
        for layer in reversed(self.middleware):
            call = _bind_model_wrap(layer, ctx, call)
        return call

    def wrap_tool_call(self, ctx, call):
        """Trả `call` đã được mọi layer bọc, phần tử đầu nằm ngoài cùng."""
        for layer in reversed(self.middleware):
            call = _bind_tool_wrap(layer, ctx, call)
        return call


def _bind_model_wrap(layer: Middleware, ctx, inner):
    # Dùng factory thay vì lambda trong loop để tránh lỗi late binding khiến mọi
    # wrapper cùng gọi layer cuối.
    def wrapped(messages):
        return layer.wrap_model_call(ctx, inner, messages)

    return wrapped


def _bind_tool_wrap(layer: Middleware, ctx, inner):
    def wrapped(name, args):
        return layer.wrap_tool_call(ctx, inner, name, args)

    return wrapped
