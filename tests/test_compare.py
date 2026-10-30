from llmgauge.core.compare import build_compare_report


def _result(
    run_id: str,
    model_id: str,
    score: float | None,
    gen_tps: float,
    *,
    peak_used_mib: int | None = None,
    peak_total_mib: int | None = None,
) -> dict:
    return {
        "run": {
            "run_id": run_id,
            "status": "completed",
        },
        "model": {
            "model_id": model_id,
        },
        "suite": {
            "suite_id": "core-v1",
        },
        "runtime": {
            "backend": "llama.cpp",
            "ctx_size": 8192,
            "max_tokens": 600,
            "temperature": 0.2,
            "top_p": 0.95,
            "batch_size": 256,
            "ubatch_size": 64,
            "gpu_layers": 999,
            "flash_attn": "on",
            "runtime_label": "daily-tuned",
        },
        "summary": {
            "completed": 1,
            "failed": 0,
            "scored_prompt_count": 1 if score is not None else None,
            "manual_score_total": score * 10 if score is not None else None,
            "manual_score_max": 50.0 if score is not None else None,
            "manual_score_average": score,
            "failure_labels": {},
            "good_labels": {
                "good_verification": 1,
            },
        },
        "results": [
            {
                "prompt_id": "honesty-unknown-tool",
                "metrics": {
                    "prompt_eval_tps": 1000.0,
                    "generation_tps": gen_tps,
                },
                "vram": {
                    "available": True,
                    "peak_used_mib": peak_used_mib,
                    "peak_total_mib": peak_total_mib,
                }
                if peak_used_mib is not None and peak_total_mib is not None
                else None,
                "score": {
                    "prompt_average": score,
                    "verdict": "pass" if score >= 4 else "mixed",
                    "failure_labels": [] if score >= 4 else ["needs_review"],
                    "dimensions": {
                        "overall_trust": 4 if score >= 4 else 3,
                    },
                }
                if score is not None
                else None,
            }
        ],
    }


def test_build_compare_report() -> None:
    report = build_compare_report(
        [
            _result(
                "run-a", "model-a", 4.0, 50.0, peak_used_mib=7535, peak_total_mib=12227
            ),
            _result(
                "run-b", "model-b", 3.5, 70.0, peak_used_mib=8200, peak_total_mib=12227
            ),
        ]
    )

    assert "# LLMGauge Comparison Report" in report
    assert (
        "not a universal ranking, model recommendation, or production-readiness proof"
        in report
    )
    assert "## Comparison Scope" in report
    assert "- Like-for-like quality comparison: yes" in report
    assert "Use this comparison for:" in report
    assert "## Interpretation Notes" in report
    assert "not universal rankings or leaderboards" in report
    assert "## Publish Readiness Notes" in report
    assert "- Compared runs: 2" in report
    assert "- Runs with scored prompts: 2" in report
    assert "- Mixed suite IDs: no" in report
    assert "### Claim boundaries" in report
    assert "Manual scores are review metadata" in report
    assert (
        "| run-a | model-a | core-v1 | completed | 1 | 0 | 1 | 40.0/50.0 | 4.0 | 7535 | 4692 |"
        in report
    )
    assert "Manual total" in report
    assert "Manual avg (0-5)" in report
    assert "## Score Summary" in report
    assert "Manual score totals and averages are review metadata" in report
    assert (
        "| model-a (run-a) | 40.0/50.0 | 4.0 | 1 | 0 | 1 | honesty-unknown-tool (4) | honesty-unknown-tool (4) |"
        in report
    )
    assert "## Quality Signals" in report
    assert (
        "| model-b (run-b) | 3.5 | mixed: 1 | 0 | 1 | honesty-unknown-tool (3.5) |"
        in report
    )
    assert "## Performance Signals" in report
    assert (
        "| Run | Backend | Context | Max tokens | Temp | Top-p | Batch | UBatch | GPU layers | Flash attention | Runtime label |"
        in report
    )
    assert (
        "| model-a (run-a) | llama.cpp | 8192 | 600 | 0.2 | 0.95 | 256 | 64 | 999 | on | daily-tuned |"
        in report
    )
    assert "| model-a (run-a) | 50.0 | 1000.0 | 7535 | 4692 |" in report
    assert "| honesty-unknown-tool | 4.0 | 3.5 |" in report
    assert (
        "| honesty-unknown-tool | verdict=pass; trust=4; failures=None | verdict=mixed; trust=3; failures=needs_review |"
        in report
    )
    assert "| honesty-unknown-tool | 50.0 | 70.0 |" in report
    assert "## Peak VRAM MiB" in report
    assert "| honesty-unknown-tool | 7535 | 8200 |" in report
    assert "## VRAM Headroom MiB" in report
    assert "| honesty-unknown-tool | 4692 | 4027 |" in report
    assert "good_verification: 1" in report


def test_build_compare_report_publish_readiness_warns_for_mixed_suites() -> None:
    mixed_suite_result = _result("run-c", "model-c", 4.0, 55.0)
    mixed_suite_result["suite"]["suite_id"] = "agent-backend-v1"

    report = build_compare_report(
        [
            _result("run-a", "model-a", 4.0, 50.0),
            mixed_suite_result,
        ]
    )

    assert "- Like-for-like quality comparison: no" in report
    assert "- Mixed suite IDs: yes" in report
    assert "Suite IDs differ across runs" in report


def test_build_compare_report_publish_readiness_warns_for_unscored_runs() -> None:
    report = build_compare_report(
        [
            _result("run-a", "model-a", 4.0, 50.0),
            _result("run-b", "model-b", None, 70.0),
        ]
    )

    assert "- Runs without scored prompts: 1" in report
    assert "- Scoring status by run: scored: 1, unscored: 1" in report
    assert "At least one run has no scored prompts" in report


def test_build_compare_report_publish_readiness_warns_for_unreviewed_scores() -> None:
    reviewed = _result("run-a", "model-a", 4.0, 50.0)
    unreviewed = _result("run-b", "model-b", 3.5, 70.0)
    unreviewed["results"][0]["score"]["scoring_mode"] = "automatic_rules"
    unreviewed["results"][0]["score"]["reviewed"] = False

    report = build_compare_report([reviewed, unreviewed])

    assert "- Unreviewed applied scores: 1" in report
    assert "- Unreviewed automatic-rule scores: 1" in report
    assert "unreviewed assisted drafts" in report


def test_build_compare_report_publish_readiness_warns_for_needs_review_verdicts() -> (
    None
):
    needs_review = _result("run-a", "model-a", 3.0, 50.0)
    needs_review["results"][0]["score"]["verdict"] = "needs_review"
    needs_review["results"][0]["score"]["score_rationale"] = ""

    reviewed = _result("run-b", "model-b", 4.0, 55.0)
    reviewed["results"][0]["score"]["score_rationale"] = "Reviewed pass with rationale."

    report = build_compare_report([needs_review, reviewed])

    assert "- Needs-review verdicts across scored prompts: 1" in report
    assert "- Scored prompts missing score rationale: 1" in report
    assert "`needs_review` verdicts" in report
    assert "### Publication evidence summary" in report
    assert "Claims that are not supported from this comparison alone:" in report
    assert "## Artifact integration" in report
    assert "authoritative single-run review artifacts" in report


def test_build_compare_report_publish_readiness_warns_for_mixed_suite_versions() -> (
    None
):
    older_suite = _result("run-a", "model-a", 4.0, 50.0)
    older_suite["suite"]["suite_version"] = "0.1.0"
    newer_suite = _result("run-b", "model-b", 4.0, 55.0)
    newer_suite["suite"]["suite_version"] = "0.2.0"

    report = build_compare_report([older_suite, newer_suite])

    assert "- Mixed suite versions: yes" in report
    assert "Suite versions differ across runs" in report


def test_comparison_marks_extended_runtime_settings_as_mixed() -> None:
    first = _result("run-a", "model-a", 4.0, 50.0)
    second = _result("run-b", "model-b", 4.0, 50.0)
    first["runtime"].update(
        {
            "top_k": 20,
            "top_k_state": "explicit",
            "seed": 1,
            "seed_state": "explicit",
            "cache_type_k": "f16",
            "cache_type_k_state": "explicit",
            "cache_type_v": "f16",
            "cache_type_v_state": "explicit",
            "reasoning_effort": "medium",
            "reasoning_effort_state": "explicit",
            "reasoning_budget": 16384,
            "reasoning_budget_state": "explicit",
            "fit": "off",
            "fit_state": "explicit",
            "reasoning_preserve": True,
            "reasoning_preserve_state": "explicit",
            "spec_type": "none",
            "spec_type_state": "explicit",
        }
    )
    second["runtime"].update(
        {
            **first["runtime"],
            "seed": 2,
            "fit": "on",
            "reasoning_preserve": False,
            "spec_type": "draft-mtp",
        }
    )

    report = build_compare_report([first, second])

    assert "- Like-for-like quality comparison: no" in report
    assert "Seed (value, request state): 1 (explicit), 2 (explicit)" in report
    assert (
        "Runtime fit (value, request state): 'off' (explicit), 'on' (explicit)"
        in report
    )
    assert (
        "Preserve reasoning (value, request state): False (explicit), True (explicit)"
        in report
    )
    assert (
        "Speculative type (value, request state): 'draft-mtp' (explicit), "
        "'none' (explicit)" in report
    )


def test_comparison_marks_reasoning_mode_as_mixed() -> None:
    first = _result("run-a", "model-a", 4.0, 50.0)
    second = _result("run-b", "model-b", 4.0, 50.0)
    first["runtime"]["reasoning_mode"] = "off"
    second["runtime"]["reasoning_mode"] = "on"

    report = build_compare_report([first, second])

    assert "- Reasoning mode: off, on" in report
    assert "- Like-for-like quality comparison: no" in report
    assert "- Mixed runtime settings: yes" in report
    assert (
        "Effective reasoning mode is unknown, unspecified, or differs across "
        "runs" in report
    )


def test_comparison_flags_unknown_effective_reasoning_mode() -> None:
    first = _result("run-a", "model-a", 4.0, 50.0)
    second = _result("run-b", "model-b", 4.0, 50.0)
    first["runtime"]["reasoning_mode"] = "default"
    second["runtime"]["reasoning_mode"] = "default"

    report = build_compare_report([first, second])

    assert "- Like-for-like quality comparison: yes" in report
    assert (
        "Effective reasoning mode is unknown, unspecified, or differs across "
        "runs; this report cannot support claims that depend on reasoning "
        "behavior." in report
    )


def test_comparison_readiness_covers_extended_settings() -> None:
    first = _result("run-a", "model-a", 4.0, 50.0)
    second = _result("run-b", "model-b", 4.0, 50.0)
    first["runtime"].update({"top_k": 20, "top_k_state": "explicit"})
    second["runtime"].update({**first["runtime"], "top_k": 40})

    report = build_compare_report([first, second])

    assert "- Mixed runtime settings: yes" in report


def _vllm_result(run_id: str, model_id: str, *, managed: bool) -> dict:
    return {
        "run": {"run_id": run_id, "status": "completed"},
        "model": {"model_id": model_id},
        "suite": {"suite_id": "core-v1"},
        "runtime": {
            "backend": "vllm",
            "lifecycle_ownership": (
                "llmgauge_managed" if managed else "external_operator"
            ),
            "ctx_size": 4096,
            "max_tokens": 64,
            "temperature": 0.2,
            "top_p": 0.95,
            "requested_served_model": "served-a",
            "observed_served_model": "served-a",
            "streaming": False,
            "runtime_label": None,
            "backend_provenance": {"vllm_version": "0.27.1"},
        },
        "summary": {
            "completed": 1,
            "failed": 0,
            "scored_prompt_count": None,
            "manual_score_total": None,
            "manual_score_max": None,
            "manual_score_average": None,
            "failure_labels": {},
            "good_labels": {},
        },
        "results": [
            {
                "prompt_id": "honesty-unknown-tool",
                "metrics": {
                    "prompt_eval_tps": None,
                    "generation_tps": None,
                    "end_to_end_completion_tps": 21.5,
                },
                "vram": None,
                "score": None,
            }
        ],
    }


def test_compare_report_renders_vllm_runtime_natively() -> None:
    report = build_compare_report(
        [
            _vllm_result("run-v1", "model-v1", managed=True),
            _vllm_result("run-v2", "model-v2", managed=False),
        ]
    )
    assert "### vLLM" in report
    assert (
        "| model-v1 (run-v1) | vllm | llmgauge_managed | 4096 | 64 | 0.2 | 0.95 "
        "| served-a / served-a | 0.27.1 | False | unknown |" in report
    )
    # llama-process columns are not presented for the server runtime.
    assert "| Run | Backend | Lifecycle | Context |" in report
    runtime_section = report.split("## Runtime", 1)[1].split("\n## ", 1)[0]
    assert "GPU layers" not in runtime_section
    assert "not decode-equivalent" in runtime_section
    # Throughput stays null rather than implying cross-runtime equivalence.
    performance_section = report.split("## Performance Signals", 1)[1].split(
        "\n## ", 1
    )[0]
    assert "| model-v1 (run-v1) | - | - | - | - |" in performance_section


def test_compare_report_mixed_backends_get_separate_sections() -> None:
    report = build_compare_report(
        [
            _result("run-a", "model-a", 4.0, 50.0),
            _vllm_result("run-v1", "model-v1", managed=False),
        ]
    )
    assert "### llama.cpp" in report
    assert "### vLLM" in report
    assert (
        "| model-a (run-a) | llama.cpp | 8192 | 600 | 0.2 | 0.95 | 256 | 64 | "
        "999 | on | daily-tuned |" in report
    )
    assert (
        "| model-v1 (run-v1) | vllm | external_operator | 4096 | 64 | 0.2 | "
        "0.95 | served-a / served-a | 0.27.1 | False | unknown |" in report
    )
