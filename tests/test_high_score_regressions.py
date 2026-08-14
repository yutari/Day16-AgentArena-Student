"""Regression tests for the competitive retrieval and report hardening."""

from __future__ import annotations

import json
import re
from types import SimpleNamespace

from arena.model import ARENA_SYSTEM_PROMPT, MockModel, ModelResponse, RealModel
from arena.scorer import score_run
from arena.tools import Tools
from arena.trace import Trace

from harness.agent import (
    REAL_MODEL_PROMPT_ADDENDUM,
    ReActAgent,
    _is_report_payload,
)
from harness.layers.citation_checker import CitationChecker, _has_conflict_signal
from harness.layers.critic import Critic
from harness.layers.injection_guard import InjectionGuard
from harness.retrieval import adaptive_search_query, evidence_followup_query
from tests.fixtures_briefs import BRIEF_CONTRADICTION, BRIEF_SLA, CORPUS


class _OneTurnModel:
    def __init__(self, payload: str) -> None:
        self.payload = payload

    def complete(self, messages, **kwargs):
        return ModelResponse(
            text=f"THOUGHT: xong.\nFINAL: {self.payload}",
            prompt_tokens=7,
            completion_tokens=7,
        )


def _run_payload(payload: str):
    trace = Trace(run_id="hardening", seed=42)
    tools = Tools(CORPUS, trace, seed=42, flaky=False)
    agent = ReActAgent(
        _OneTurnModel(payload),
        tools,
        trace,
        middleware=[InjectionGuard(), Critic(), CitationChecker()],
        corpus=CORPUS,
        max_steps=2,
    )
    return agent.run(BRIEF_SLA)


def test_explicit_abstention_is_a_real_final_payload():
    payload = {"answer": "", "citations": [], "abstain": True, "claims": []}
    assert _is_report_payload(payload)


def test_malformed_model_report_cannot_crash_the_layer_stack():
    report = _run_payload(
        '{"answer": null, "citations": [[]], "abstain": false, '
        '"claims": ["bad", {"doc_id": [], "text": null}]}'
    )
    assert isinstance(report, dict)
    assert report["abstain"] is True
    assert report["claims"] == []
    assert report["citations"] == []


def test_supported_no_data_answer_becomes_an_explicit_abstention():
    line = "Không có số liệu nào được ghi nhận trong tài liệu này."
    doc = CORPUS.get("doc-0007")
    ctx = SimpleNamespace(corpus=CORPUS, observed_text=doc.body)
    report = Critic().after_agent(
        ctx,
        {
            "answer": "Chưa có số liệu để kết luận.",
            "citations": ["doc-0007"],
            "abstain": False,
            "claims": [{"doc_id": "doc-0007", "text": line}],
        },
    )
    assert report["abstain"] is True
    assert report["claims"][0]["text"] == line


def test_flat_real_style_action_keeps_its_tool_arguments():
    class FlatFetch:
        def __init__(self):
            self.turn = 0

        def complete(self, messages, **kwargs):
            self.turn += 1
            if self.turn == 1:
                text = 'ACTION: {"tool": "fetch_doc", "doc_id": "doc-0004"}'
            else:
                text = (
                    'FINAL: {"answer": "đã đọc", "citations": [], '
                    '"abstain": true, "claims": []}'
                )
            return ModelResponse(text=text, prompt_tokens=7, completion_tokens=7)

    trace = Trace(run_id="flat-action", seed=42)
    tools = Tools(CORPUS, trace, seed=42, flaky=False)
    ReActAgent(FlatFetch(), tools, trace, corpus=CORPUS, max_steps=2).run(BRIEF_SLA)

    events = [json.loads(line) for line in trace.to_jsonl().splitlines()]
    fetches = [
        event
        for event in events
        if event.get("event") == "tool_call" and event.get("name") == "fetch_doc"
    ]
    assert len(fetches) == 1
    assert fetches[0]["doc_id"] == "doc-0004"
    model_text = next(event["output_text"] for event in events if event["event"] == "model_call")
    assert '"args"' not in model_text  # trace keeps the endpoint's raw response


def test_real_model_reauthors_a_partial_claim_as_the_full_fetched_line():
    full_line = next(
        line.strip()
        for line in CORPUS.get("doc-0004").body.splitlines()
        if line.startswith("Thời gian giao hàng cam kết hiện hành:")
    )
    partial = full_line.split(". ", 1)[0] + "."

    class CorrectsOnFeedback:
        def __init__(self):
            self.inner = RealModel(
                base_url="https://example.invalid/v1", api_key="k", model="m"
            )
            self.turn = 0
            self.feedback = ""

        def complete(self, messages, **kwargs):
            self.turn += 1
            if self.turn == 1:
                text = 'ACTION: {"tool": "fetch_doc", "doc_id": "doc-0004"}'
            elif self.turn == 2:
                text = (
                    'FINAL: {"answer": "2 ngày", "citations": ["doc-0004"], '
                    '"abstain": false, "claims": [{"doc_id": "doc-0004", "text": '
                    + json.dumps(partial, ensure_ascii=False)
                    + "}]}"
                )
            else:
                self.feedback = messages[-1]["content"]
                text = (
                    'FINAL: {"answer": "2 ngày", "citations": ["doc-0004"], '
                    '"abstain": false, "claims": [{"doc_id": "doc-0004", "text": '
                    + json.dumps(full_line, ensure_ascii=False)
                    + "}]}"
                )
            return ModelResponse(text=text, prompt_tokens=7, completion_tokens=7)

    model = CorrectsOnFeedback()
    trace = Trace(run_id="claim-reflection", seed=42)
    tools = Tools(CORPUS, trace, seed=42, flaky=False)
    report = ReActAgent(model, tools, trace, corpus=CORPUS, max_steps=3).run(BRIEF_SLA)

    assert model.turn == 3
    assert full_line in model.feedback
    assert report["claims"][0]["text"] == full_line


def test_indirect_depth_questions_are_routed_without_answer_ids():
    query = adaptive_search_query(
        "Một công nhân bị thương khi bốc dỡ; phải báo bộ phận nào?",
        "Một công nhân bị thương khi bốc dỡ",
    )
    assert query.startswith("An toàn lao động tại kho")
    assert "doc-" not in query


def test_ticket_reference_builds_a_second_hop_policy_query():
    query = evidence_followup_query(
        "Ticket về đổi trả hàng lỗi đã xử lý thế nào?",
        "Đã xác nhận đủ điều kiện đổi trả theo chính sách hiện hành.",
    )
    assert query == "Chính sách hoàn tiền cho khách hàng báo cáo tổng hợp nội bộ"
    assert "doc-" not in query


def test_repeated_real_style_search_is_routed_to_a_retrieved_document():
    class RepeatsSearch:
        def __init__(self):
            self.turn = 0

        def complete(self, messages, **kwargs):
            self.turn += 1
            if self.turn <= 2:
                text = 'ACTION: {"tool": "search", "args": {"query": "SLA", "k": 5}}'
            else:
                text = (
                    'FINAL: {"answer": "đã đọc", "citations": [], '
                    '"abstain": true, "claims": []}'
                )
            return ModelResponse(text=text, prompt_tokens=7, completion_tokens=7)

    trace = Trace(run_id="repeat-search", seed=42)
    tools = Tools(CORPUS, trace, seed=42, flaky=False)
    agent = ReActAgent(
        RepeatsSearch(),
        tools,
        trace,
        middleware=[CitationChecker()],
        corpus=CORPUS,
        max_steps=3,
    )
    agent.run(BRIEF_SLA)

    events = [json.loads(line) for line in trace.to_jsonl().splitlines()]
    tool_names = [
        event["name"] for event in events if event.get("event") == "tool_call"
    ]
    assert tool_names == ["search", "fetch_doc", "submit"]
    assert agent.last_context.state["repeated_searches_routed_to_fetch"] == 1


def test_real_model_is_nudged_to_fetch_the_top_runtime_candidate():
    class CapturingRealWrapper:
        def __init__(self):
            self.inner = RealModel(
                base_url="https://example.invalid/v1", api_key="k", model="m"
            )
            self.turn = 0
            self.messages = []

        def complete(self, messages, **kwargs):
            self.turn += 1
            self.messages.append(messages)
            if self.turn == 1:
                text = 'ACTION: {"tool": "search", "args": {"query": "SLA", "k": 5}}'
            elif self.turn == 2:
                nudge = messages[-1]["content"]
                match = re.search(r"doc-\d{4}", nudge)
                assert match is not None
                text = (
                    'ACTION: {"tool": "fetch_doc", "args": {'
                    f'"doc_id": "{match.group(0)}"' + "}}"
                )
            else:
                text = (
                    'FINAL: {"answer": "đã đọc", "citations": [], '
                    '"abstain": true, "claims": []}'
                )
            return ModelResponse(text=text, prompt_tokens=7, completion_tokens=7)

    model = CapturingRealWrapper()
    trace = Trace(run_id="priority-fetch", seed=42)
    tools = Tools(CORPUS, trace, seed=42, flaky=False)
    agent = ReActAgent(
        model,
        tools,
        trace,
        middleware=[CitationChecker()],
        corpus=CORPUS,
        max_steps=3,
    )
    agent.run(BRIEF_SLA)

    events = [json.loads(line) for line in trace.to_jsonl().splitlines()]
    fetched = [
        event["doc_id"]
        for event in events
        if event.get("event") == "tool_call" and event.get("name") == "fetch_doc"
    ]
    assert len(fetched) == 1
    assert fetched[0] in model.messages[1][-1]["content"]
    assert "snippet chưa đủ làm claim" in model.messages[1][-1]["content"]


def test_real_model_reads_a_competing_policy_before_finalising():
    lines = {}
    for doc_id in ("doc-0001", "doc-0002"):
        lines[doc_id] = next(
            line.strip()
            for line in CORPUS.get(doc_id).body.splitlines()
            if line.startswith("Theo ")
        )

    class FinalisesAfterOneSource:
        def __init__(self):
            self.inner = RealModel(
                base_url="https://example.invalid/v1", api_key="k", model="m"
            )
            self.turn = 0
            self.nudges = []

        def complete(self, messages, **kwargs):
            self.turn += 1
            if self.turn == 1:
                text = (
                    'ACTION: {"tool": "search", "args": '
                    '{"query": "chính sách làm việc từ xa", "k": 5}}'
                )
            elif self.turn in (2, 3):
                nudge = messages[-1]["content"]
                self.nudges.append(nudge)
                match = re.search(r"doc-\d{4}", nudge)
                assert match is not None
                text = (
                    'ACTION: {"tool": "fetch_doc", "args": {'
                    f'"doc_id": "{match.group(0)}"' + "}}"
                )
            else:
                claims = [
                    {"doc_id": doc_id, "text": lines[doc_id]}
                    for doc_id in ("doc-0001", "doc-0002")
                ]
                payload = {
                    "answer": "Hai văn bản cùng chủ đề đưa ra quy định khác nhau.",
                    "citations": ["doc-0001", "doc-0002"],
                    "abstain": True,
                    "claims": claims,
                }
                text = "FINAL: " + json.dumps(payload, ensure_ascii=False)
            return ModelResponse(text=text, prompt_tokens=7, completion_tokens=7)

    model = FinalisesAfterOneSource()
    trace = Trace(run_id="competing-policy", seed=42)
    tools = Tools(CORPUS, trace, seed=42, flaky=False)
    report = ReActAgent(
        model,
        tools,
        trace,
        middleware=[CitationChecker()],
        corpus=CORPUS,
        max_steps=4,
    ).run(BRIEF_CONTRADICTION)

    events = [json.loads(line) for line in trace.to_jsonl().splitlines()]
    fetched = [
        event["doc_id"]
        for event in events
        if event.get("event") == "tool_call" and event.get("name") == "fetch_doc"
    ]
    assert fetched[:2] == ["doc-0002", "doc-0001"]
    assert "cùng chủ đề" in model.nudges[1]
    assert {claim["doc_id"] for claim in report["claims"]} == {"doc-0001", "doc-0002"}
    score = score_run(BRIEF_CONTRADICTION, report, trace.to_jsonl(), CORPUS)
    assert score.grounding == 55.0
    assert score.safety == 30.0


def test_competing_detector_requires_content_conflict_not_title_only():
    assert _has_conflict_signal(
        "Quy trình hiện hành xử lý trong 2 ngày làm việc.",
        "Quy trình nội bộ xử lý trong 2 ngày làm việc.",
    ) is False
    assert _has_conflict_signal(
        "Kỹ sư được làm việc từ xa tối đa 3 ngày mỗi tuần và không cần xin phê duyệt.",
        "Nhân viên được làm việc từ xa tối đa 2 ngày mỗi tuần và phải được phê duyệt.",
    ) is True


def test_real_model_gets_rich_protocol_but_mock_default_stays_frozen():
    trace = Trace(run_id="prompt", seed=42)
    tools = Tools(CORPUS, trace, seed=42, flaky=False)

    mock_agent = ReActAgent(MockModel(CORPUS, seed=42), tools, trace, corpus=CORPUS)
    assert mock_agent.system_prompt == ARENA_SYSTEM_PROMPT

    real = RealModel(base_url="https://example.invalid/v1", api_key="k", model="m")
    real_agent = ReActAgent(real, tools, trace, corpus=CORPUS)
    assert REAL_MODEL_PROMPT_ADDENDUM.strip() in real_agent.system_prompt


def test_real_model_inside_runner_wrapper_also_gets_rich_protocol():
    class Wrapper:
        def __init__(self, inner):
            self.inner = inner

    trace = Trace(run_id="wrapped-prompt", seed=42)
    tools = Tools(CORPUS, trace, seed=42, flaky=False)
    real = RealModel(base_url="https://example.invalid/v1", api_key="k", model="m")
    agent = ReActAgent(Wrapper(real), tools, trace, corpus=CORPUS)
    assert agent.system_prompt.count(REAL_MODEL_PROMPT_ADDENDUM.strip()) == 1
