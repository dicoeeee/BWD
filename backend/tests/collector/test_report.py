import pytest

from bwd.domains.collector._internal.report import parse_report
from bwd.kernel.settings import ROOT


@pytest.mark.parametrize(
    ("product", "outcome", "category", "banned"),
    [
        ("alpha", "local_verified", "build/toolchain", False),
        ("beta", "local_verified", "build/dependency-resolution", False),
        ("gamma", "repair_advised", "build/dependency-resolution", True),
    ],
)
def test_six_chapters_from_ba(product, outcome, category, banned):
    path = ROOT / "fixtures/ba_and_mr_samples" / product / "analysis-fix.md"
    report = parse_report(path.read_bytes())
    assert list(report.sections) == list("123456")
    assert report.outcome == outcome
    (obj,) = report.classifications
    assert (obj.profile_id, obj.profile_version) == ("demo-build", "v1")
    assert obj.initial_path == obj.final_path == obj.primary_category == category
    assert obj.all_categories == [category] and obj.policy_banned is banned
    assert obj.selected_disposition == ("case_lookup_only" if banned else "standard_flow")


MULTI = """| 处理结果 | `unresolved` |
| 绑定 Profile | quality v2；流水线注入 |
## 1. 处理结论
上轮 local_verified。
## 2. 失败与根因
### 失败对象：上传
| 初始分类 | Q1 质量检查 | 原始报错 |
| 最终分类 | Q1 质量检查 → Q1.1 鉴权；Q1.2 上传 | 复核 |
处置值分别为 case_lookup_only 和 diagnose_then_handoff。
最终流程为 `diagnose_then_handoff_with_cases`。
### 失败对象：编译
| 最终分类 | build/toolchain | 复核 |
处置方式：`standard_flow`。
## 4. 实际修改
修改 pom.xml。
## 5. 验证结果
失败。
"""


def test_independent_objects_and_coexisting_categories():
    report = parse_report(MULTI.encode())
    assert report.outcome == "unresolved"
    assert set(report.sections) == set("1245")
    first, second = report.classifications
    assert (first.failure_object_idx, second.failure_object_idx) == (1, 2)
    assert first.primary_category == "Q1.1"
    assert first.all_categories == ["Q1.1", "Q1.2"]
    assert first.final_path == "Q1 质量检查 → Q1.1 鉴权；Q1.2 上传"
    assert first.selected_disposition == "diagnose_then_handoff_with_cases"
    assert second.initial_path is None
    assert second.primary_category == "build/toolchain"
    assert second.selected_disposition == "standard_flow"


@pytest.mark.parametrize("result", ["", "success", "local_verified 或 unresolved"])
def test_partial_report_ignores_quoted_results_and_fenced_chapters(result):
    report = parse_report(
        f"""| 处理结果 | {result} |
## 5. 验证结果
```md
## 2. 失败与根因
| 处理结果 | local_verified |
```
""".encode()
    )
    assert report.outcome is None
    assert set(report.sections) == {"5"}
    assert not report.classifications


def test_unbound_profile_and_ambiguous_disposition_preserve_raw_sections():
    for data in (
        MULTI.replace("quality v2", "未绑定"),
        MULTI.split("处置值")[0] + "允许值 standard_flow、case_lookup_only。",
    ):
        report = parse_report(data.encode())
        assert not report.classifications
        assert "Q1.1" in report.sections["2"]


@pytest.mark.parametrize("binding", ["upload（版本 1）", "upload，Version 1", "upload 版本 1"])
def test_profile_version_in_chinese_and_english(binding):
    report = parse_report(MULTI.replace("quality v2", binding).encode())
    first = report.classifications[0]
    assert (first.profile_id, first.profile_version) == ("upload", "1")


def test_routes_in_chapter_three_follow_the_named_object_even_when_reordered():
    report = parse_report(
        """| 绑定 Profile | upload v1 |
## 2. 失败与根因
### 失败对象：上传
| 初始分类 | Q1 质量检查 → Q1.1 鉴权；并存 Q1.2 上传；Q1.3 排除 | 日志 |
| 最终分类 | 同初始（无变化）：Q1.1 与 Q1.2 并存确认 | 复核 |
### 失败对象：编译
| 最终分类 | build/toolchain | 复核 |
## 3. 目标行为与修复依据
### 失败对象：编译
处置方式 standard_flow。未命中禁修规则。
### 失败对象：上传
可信宿主策略（policy.txt）禁止修改凭据。本轮执行 case_lookup_only。
""".encode()
    )
    upload, build = report.classifications
    assert upload.selected_disposition == "case_lookup_only" and upload.policy_banned
    assert upload.all_categories == ["Q1.1", "Q1.2"]
    assert build.selected_disposition == "standard_flow" and not build.policy_banned


@pytest.mark.parametrize(
    ("chapter_two", "expected"),
    [
        ("该分类默认处置为 `standard_flow`。", ["case_lookup_only"]),
        ("本轮执行 `standard_flow`。最终流程为 `diagnose_then_handoff`。", []),
    ],
    ids=["explicit-over-default", "conflicting-explicit-decisions"],
)
def test_gamma_explicit_disposition_precedence(chapter_two, expected):
    path = ROOT / "fixtures/ba_and_mr_samples/gamma/analysis-fix.md"
    report = parse_report(path.read_text().replace("## 3.", f"{chapter_two}\n\n## 3.").encode())
    assert [obj.selected_disposition for obj in report.classifications] == expected


@pytest.mark.parametrize(
    ("build_section", "build_summary", "expected_build"),
    [
        ("处置方式：`standard_flow`。", "", "standard_flow"),
        ("处置方式：`standard_flow`。", "编译对象本轮执行 case_lookup_only。", "standard_flow"),
        ("", "", None),
        ("", "编译对象本轮执行 standard_flow。", "standard_flow"),
        ("允许值 standard_flow、diagnose_then_handoff。", "编译对象本轮执行 standard_flow。", None),
    ],
    ids=["sibling-summary", "own-over-summary", "no-own-route", "scoped-fallback", "ambiguous-own"],
)
def test_object_disposition_precedes_scoped_summary(build_section, build_summary, expected_build):
    report = parse_report(
        f"""| 绑定 Profile | demo-build v1 |
## 1. 处理结论
上传对象本轮执行 `case_lookup_only`。{build_summary}
## 2. 失败与根因
### 失败对象：上传
| 最终分类 | deploy/upload | 凭据 |
### 失败对象：编译
| 最终分类 | build/toolchain | 编译目标 |
{build_section}
""".encode()
    )
    expected = {"deploy/upload": "case_lookup_only"}
    if expected_build:
        expected["build/toolchain"] = expected_build
    assert {c.primary_category: c.selected_disposition for c in report.classifications} == expected


@pytest.mark.parametrize(
    ("summary", "edits", "expected"),
    [
        (
            "",
            "### 故障对象：编译\n修改 pom.xml。\n### 故障对象：上传\n策略禁止修改凭据。",
            (True, False),
        ),
        (
            "",
            "### 失败对象：上传\n宿主策略禁止修改编译产物的上传凭据。\n"
            "### 失败对象：编译\n修改 pom.xml。",
            (True, False),
        ),
        ("", "上传禁修、编译按 standard_flow 修改 pom.xml。", (True, False)),
        (
            "本轮上传命中禁修策略，编译按 standard_flow 修改 pom.xml。",
            "修改 pom.xml。",
            (True, False),
        ),
        ("上传按禁修流程交接。", "上传受策略禁止修改凭据；编译已修改 pom.xml。", (True, False)),
        ("", "所有故障对象均命中禁修策略。", (True, True)),
        ("", "策略禁止修改凭据。", (False, False)),
    ],
    ids=[
        "named-edits",
        "named-ban-mentions-sibling",
        "unnamed-edits",
        "summary-only",
        "mixed-summary-and-edits",
        "round-wide",
        "unspecified-scope",
    ],
)
def test_multi_object_policy_ban_uses_only_scoped_evidence(summary, edits, expected):
    report = parse_report(
        f"""| 绑定 Profile | demo-build v1 |
## 1. 处理结论
{summary}
## 2. 失败与根因
### 失败对象：上传
| 最终分类 | deploy/upload | 凭据 |
### 失败对象：编译
| 最终分类 | build/toolchain | 编译目标 |
## 3. 目标行为与修复依据
### 失败对象：上传
本轮执行 case_lookup_only。
### 失败对象：编译
本轮执行 standard_flow。
## 4. 实际修改
{edits}
""".encode()
    )
    upload, build = report.classifications
    assert (upload.selected_disposition, build.selected_disposition) == (
        "case_lookup_only",
        "standard_flow",
    )
    assert (upload.policy_banned, build.policy_banned) == expected


def test_single_named_object_verb_comma_and_negated_ban():
    # Single failure object with an explicit ### heading still uses round-level explicit choice.
    gamma = (ROOT / "fixtures/ba_and_mr_samples/gamma/analysis-fix.md").read_text()
    headed = gamma.replace(
        "## 2. 失败与根因\n",
        "## 2. 失败与根因\n\n### 失败对象：依赖解析\n该分类默认处置为 `standard_flow`。\n",
    )
    (obj,) = parse_report(headed.encode()).classifications
    assert obj.selected_disposition == "case_lookup_only"

    # Ordinary verb "处置" must not block summary fallback; negated policy ban stays False.
    negated = parse_report(
        """| invocation_id | inv-1 |
| 绑定 Profile | demo-build v1 |
## 1. 处理结论
对于上传对象，本轮执行 case_lookup_only。
## 2. 失败与根因
### 失败对象：上传
由凭据管理员处置。
| 最终分类 | Q1.1.1 | 凭据 |
### 失败对象：编译
项目策略未禁止修改源码，已修改 pom.xml。
| 最终分类 | build/toolchain | 编译 |
""".encode()
    )
    assert negated.invocation_id == "inv-1"
    (upload,) = negated.classifications
    assert upload.primary_category == "Q1.1.1"
    assert upload.selected_disposition == "case_lookup_only"
    assert not upload.policy_banned

    allowed = parse_report(
        """| 绑定 Profile | demo-build v1 |
## 2. 失败与根因
### 失败对象：编译
项目策略未禁止修改源码，已修改 pom.xml。本轮执行 standard_flow。
| 最终分类 | build/toolchain | 编译 |
""".encode()
    )
    assert not allowed.classifications[0].policy_banned
