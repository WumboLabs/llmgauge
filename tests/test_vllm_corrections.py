"""Focused regression tests for vLLM adapter review corrections."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import typer

from llmgauge.commands import run_helpers
from llmgauge.core.artifacts import write_json, write_text
from llmgauge.core.result_validation import validate_result_data
from llmgauge.core.run_fingerprint import (
    FingerprintUnavailable,
    resolve_contained_result_artifact,
)


def test_require_runtime_capability_allows_admitted_workflows() -> None:
    run_helpers.require_runtime_capability(
        {"backend": "llama.cpp"},
        capability="fit_ladder",
        command="fit-ladder",
    )
    for capability in ("run_batch", "context_ladder", "multi_turn"):
        run_helpers.require_runtime_capability(
            {"backend": "vllm"},
            capability=capability,
            command="run",
        )


def test_require_runtime_capability_defers_vllm_fit_ladder() -> None:
    with pytest.raises(typer.BadParameter) as exc:
        run_helpers.require_runtime_capability(
            {"backend": "vllm"},
            capability="fit_ladder",
            command="fit-ladder",
        )
    message = str(exc.value)
    assert "fit-ladder is deferred for backend=vllm with reason" in message
    assert "llmgauge run" in message


def test_batch_path_executes_vllm_children(monkeypatch, tmp_path: Path) -> None:
    calls: list[str] = []

    def fake_resolve(**kwargs: Any) -> dict[str, Any]:
        calls.append("resolve")
        return {
            "backend": "vllm",
            "model_id": "m",
            "served_model": "m",
            "vllm_endpoint": "http://127.0.0.1:9",
        }

    def fake_execute(**kwargs: Any) -> dict[str, Any]:
        calls.append("execute")
        return {
            "model": {"model_id": "m"},
            "run": {"status": "completed"},
            "summary": {"completed": 1, "failed": 0},
        }

    monkeypatch.setattr(run_helpers, "resolve_run_options", fake_resolve)
    monkeypatch.setattr(run_helpers, "execute_run", fake_execute)

    from llmgauge.commands import batch as batch_mod

    monkeypatch.setattr(
        batch_mod,
        "load_batch_manifest",
        lambda path: {
            "batch_id": "b1",
            "suite": "core-v1",
            "models": ["vllm-profile"],
            "max_tokens": 16,
            "only": None,
            "include": "all",
        },
    )
    monkeypatch.setattr(
        batch_mod,
        "resolve_suite_path",
        lambda p: tmp_path,
    )
    monkeypatch.setattr(
        batch_mod,
        "load_suite",
        lambda p: {"suite_id": "core-v1", "suite_version": "1", "prompts": []},
    )
    monkeypatch.setattr(
        batch_mod,
        "prepare_result_dir",
        lambda p: p.mkdir(parents=True, exist_ok=True),
    )
    monkeypatch.setattr(batch_mod, "write_batch_summary", lambda *a, **k: None)
    monkeypatch.setattr(batch_mod, "write_batch_report", lambda *a, **k: None)

    def fake_summary(**kwargs: Any) -> dict[str, Any]:
        child_runs = kwargs.get("child_runs", [])
        return {
            "child_runs": child_runs,
            "summary": {
                "failed": sum(1 for c in child_runs if c.get("status") == "failed"),
                "completed": sum(
                    1 for c in child_runs if c.get("status") == "completed"
                ),
            },
        }

    monkeypatch.setattr(batch_mod, "build_batch_summary", fake_summary)

    # vLLM children now flow through execute_run sequentially; a completed
    # child means the batch exits without the former rejection failure.
    out = tmp_path / "batch-out"
    batch_mod.run_batch(
        manifest=tmp_path / "manifest.yaml",
        config_path=tmp_path / "cfg.yaml",
        model_profiles_path=tmp_path / "mp.yaml",
        out=out,
    )
    assert calls == ["resolve", "execute"]


def test_ladder_fails_closed_for_external_vllm_context(
    monkeypatch, tmp_path: Path
) -> None:
    calls: list[str] = []

    def fake_resolve(**kwargs: Any) -> dict[str, Any]:
        calls.append("resolve")
        return {
            "backend": "vllm",
            "model_id": "m",
            "model_path": None,
            "llama_cli": None,
            "ctx": kwargs.get("ctx") or 1024,
            "batch": 256,
            "ubatch": 64,
            "gpu_layers": 999,
            "max_tokens": 16,
            "temp": 0.2,
            "top_p": 0.95,
            "flash_attn": "auto",
            "runtime_label": None,
            "reasoning_mode": "off",
            "served_model": "m",
            "vllm_endpoint": "http://127.0.0.1:9",
            "vllm_managed": False,
            "vllm_launch": {"max_model_len": None},
        }

    def fake_execute(**kwargs: Any) -> dict[str, Any]:
        calls.append("execute")
        raise AssertionError("execute_run must not run for vLLM ladder")

    monkeypatch.setattr(run_helpers, "resolve_run_options", fake_resolve)
    monkeypatch.setattr(run_helpers, "execute_run", fake_execute)

    from llmgauge.commands import ladders as ladders_mod

    monkeypatch.setattr(ladders_mod, "resolve_suite_path", lambda p: tmp_path)
    monkeypatch.setattr(
        ladders_mod,
        "load_suite",
        lambda p: {"suite_id": "core-v1", "suite_version": "1", "prompts": []},
    )
    monkeypatch.setattr(
        ladders_mod,
        "parse_ctx_ladder",
        lambda text, allow_extreme_context=False: [1024, 2048],
    )
    monkeypatch.setattr(
        ladders_mod,
        "prepare_result_dir",
        lambda p: p.mkdir(parents=True, exist_ok=True),
    )

    with pytest.raises(typer.BadParameter) as exc:
        # dry-run path rejects after resolve
        ladders_mod.run_ladder(
            suite=tmp_path,
            only=None,
            include="all",
            model_id="m",
            model_profile=None,
            config_path=None,
            model_profiles_path=None,
            model_path=None,
            llama_cli=None,
            ctx_ladder="1024,2048",
            max_tokens=None,
            temp=None,
            top_p=None,
            batch=None,
            ubatch=None,
            gpu_layers=None,
            flash_attn=None,
            runtime_label=None,
            reasoning_mode=None,
            allow_extreme_context=False,
            out=None,
            auto_name=False,
            runs_root=tmp_path / "results",
            run_name=None,
            dry_run=True,
        )
    assert "cannot establish each rung's requested context" in str(exc.value)
    assert "--vllm-managed" in str(exc.value)
    assert "execute" not in calls


def test_managed_ladder_rung_sets_max_model_len() -> None:
    def fresh() -> dict:
        return {
            "backend": "vllm",
            "vllm_managed": True,
            "vllm_launch": {"max_model_len": None},
        }

    for ctx_size in (1024, 2048):
        resolved = fresh()
        run_helpers.validate_vllm_ladder_contexts(resolved, contexts=[1024, 2048])
        run_helpers.apply_vllm_ladder_context(resolved, ctx_size=ctx_size)
        assert resolved["vllm_launch"]["max_model_len"] == ctx_size


def test_managed_ladder_pinned_context_mismatch_fails_closed() -> None:
    resolved = {
        "backend": "vllm",
        "vllm_managed": True,
        "vllm_launch": {"max_model_len": 4096},
    }
    with pytest.raises(typer.BadParameter) as exc:
        run_helpers.validate_vllm_ladder_contexts(resolved, contexts=[1024, 4096])
    assert "pins vllm_max_model_len" in str(exc.value)
    # A ladder entirely at the pinned value is admissible.
    run_helpers.validate_vllm_ladder_contexts(resolved, contexts=[4096])
    run_helpers.apply_vllm_ladder_context(resolved, ctx_size=4096)
    assert resolved["vllm_launch"]["max_model_len"] == 4096


def test_resolve_contained_valid_relative(tmp_path: Path) -> None:
    result_dir = tmp_path / "result"
    nested = result_dir / "request"
    nested.mkdir(parents=True)
    target = nested / "p1.json"
    target.write_text("{}", encoding="utf-8")
    resolved = resolve_contained_result_artifact(
        result_dir,
        "request/p1.json",
        label="request_evidence_path",
    )
    assert resolved == target


def test_resolve_contained_rejects_traversal(tmp_path: Path) -> None:
    result_dir = tmp_path / "result"
    result_dir.mkdir()
    (tmp_path / "secret.txt").write_text("nope", encoding="utf-8")
    with pytest.raises(FingerprintUnavailable) as exc:
        resolve_contained_result_artifact(
            result_dir,
            "../secret.txt",
            label="request_evidence_path",
        )
    assert "must be relative" in str(exc.value)


def test_resolve_contained_rejects_absolute(tmp_path: Path) -> None:
    result_dir = tmp_path / "result"
    result_dir.mkdir()
    outside = tmp_path / "outside.json"
    outside.write_text("{}", encoding="utf-8")
    with pytest.raises(FingerprintUnavailable) as exc:
        resolve_contained_result_artifact(
            result_dir,
            str(outside),
            label="runtime.vllm_runtime_evidence_path",
        )
    assert "must be relative" in str(exc.value)


def test_resolve_contained_nested_path(tmp_path: Path) -> None:
    result_dir = tmp_path / "result"
    path = result_dir / "a" / "b" / "c.json"
    path.parent.mkdir(parents=True)
    path.write_text("{}", encoding="utf-8")
    resolved = resolve_contained_result_artifact(
        result_dir,
        "a/b/c.json",
        label="nested",
    )
    assert resolved == path


def test_resolve_contained_rejects_symlink_escape(tmp_path: Path) -> None:
    result_dir = tmp_path / "result"
    result_dir.mkdir()
    outside = tmp_path / "outside.json"
    outside.write_text("{}", encoding="utf-8")
    link = result_dir / "escape.json"
    try:
        link.symlink_to(outside)
    except OSError:
        pytest.skip("symlinks not supported")
    with pytest.raises(FingerprintUnavailable) as exc:
        resolve_contained_result_artifact(
            result_dir,
            "escape.json",
            label="request_evidence_path",
        )
    assert "escapes result directory" in str(exc.value)


def test_validation_rejects_escaping_request_evidence_path(tmp_path: Path) -> None:
    result_dir = tmp_path / "result"
    (result_dir / "raw").mkdir(parents=True)
    (result_dir / "logs").mkdir(parents=True)
    write_text(result_dir / "raw/p.prompt.md", "p")
    write_text(result_dir / "raw/p.output.txt", "o")
    write_text(result_dir / "logs/p.stderr.log", "e")
    data = {
        "schema_version": "llmgauge.result.v0",
        "llmgauge_version": "0.70.0",
        "run": {"run_id": "r", "status": "completed"},
        "model": {
            "model_id": "m",
            "model_path": "redacted",
            "model_path_policy": "redacted",
        },
        "runtime": {
            "backend": "vllm",
            "vllm_runtime_evidence_captured": True,
            "vllm_runtime_evidence_path": "../escape.json",
        },
        "suite": {"suite_id": "core-v1", "prompt_count": 1},
        "summary": {"completed": 1, "failed": 0},
        "results": [
            {
                "prompt_id": "p",
                "category": "c",
                "status": "completed",
                "raw_prompt_path": "raw/p.prompt.md",
                "raw_output_path": "raw/p.output.txt",
                "stderr_log_path": "logs/p.stderr.log",
                "request_evidence_path": "../escape.json",
                "exit_status": 0,
                "metrics": {},
            }
        ],
    }
    write_json(result_dir / "llmgauge-result.json", data)
    errors = validate_result_data(result_dir, data)
    joined = "\n".join(errors)
    assert "must be relative" in joined


def test_vllm_rejects_model_path(tmp_path: Path, monkeypatch) -> None:
    cfg = tmp_path / "cfg.yaml"
    cfg.write_text(
        "schema_version: llmgauge.config.v0\n"
        "runtime:\n"
        "  backend: vllm\n"
        "  vllm_endpoint: http://127.0.0.1:8000\n"
        "  served_model: test-model\n",
        encoding="utf-8",
    )
    profiles = tmp_path / "profiles.yaml"
    profiles.write_text(
        "schema_version: llmgauge.model_profiles.v0\n"
        "models:\n"
        "  m:\n"
        "    label: m\n"
        "    backend: vllm\n"
        "    served_model: test-model\n"
        "    vllm_endpoint: http://127.0.0.1:8000\n",
        encoding="utf-8",
    )
    with pytest.raises(typer.BadParameter) as exc:
        run_helpers.resolve_run_options(
            model_id="m",
            model_profile="m",
            config_path=cfg,
            model_profiles_path=profiles,
            model_path=tmp_path / "model.gguf",
            llama_cli=None,
            ctx=None,
            max_tokens=None,
            temp=None,
            top_p=None,
            batch=None,
            ubatch=None,
            gpu_layers=None,
        )
    assert "does not accept --model-path" in str(exc.value)


def test_vllm_rejects_profile_path(tmp_path: Path) -> None:
    cfg = tmp_path / "cfg.yaml"
    cfg.write_text("schema_version: llmgauge.config.v0\n", encoding="utf-8")
    model_file = tmp_path / "weights.gguf"
    model_file.write_text("x", encoding="utf-8")
    profiles = tmp_path / "profiles.yaml"
    profiles.write_text(
        "schema_version: llmgauge.model_profiles.v0\n"
        "models:\n"
        "  m:\n"
        "    label: m\n"
        "    backend: vllm\n"
        "    path: " + str(model_file) + "\n"
        "    served_model: test-model\n"
        "    vllm_endpoint: http://127.0.0.1:8000\n",
        encoding="utf-8",
    )
    with pytest.raises(typer.BadParameter) as exc:
        run_helpers.resolve_run_options(
            model_id=None,
            model_profile="m",
            config_path=cfg,
            model_profiles_path=profiles,
            model_path=None,
            llama_cli=None,
            ctx=None,
            max_tokens=None,
            temp=None,
            top_p=None,
            batch=None,
            ubatch=None,
            gpu_layers=None,
        )
    assert "profile path" in str(exc.value)


def test_vllm_resolve_without_path_ok(tmp_path: Path) -> None:
    cfg = tmp_path / "cfg.yaml"
    cfg.write_text("schema_version: llmgauge.config.v0\n", encoding="utf-8")
    profiles = tmp_path / "profiles.yaml"
    profiles.write_text(
        "schema_version: llmgauge.model_profiles.v0\n"
        "models:\n"
        "  m:\n"
        "    label: m\n"
        "    backend: vllm\n"
        "    served_model: test-model\n"
        "    vllm_endpoint: http://127.0.0.1:8000\n",
        encoding="utf-8",
    )
    resolved = run_helpers.resolve_run_options(
        model_id=None,
        model_profile="m",
        config_path=cfg,
        model_profiles_path=profiles,
        model_path=None,
        llama_cli=None,
        ctx=None,
        max_tokens=None,
        temp=None,
        top_p=None,
        batch=None,
        ubatch=None,
        gpu_layers=None,
    )
    assert resolved["backend"] == "vllm"
    assert resolved["model_path"] is None
    assert resolved["served_model"] == "test-model"


# ---------------------------------------------------------------------------
# M1 runtime-neutral source resolution and execution capability gates
# ---------------------------------------------------------------------------


def _write_gate_profiles(tmp_path: Path) -> tuple[Path, Path, Path]:
    cfg = tmp_path / "cfg.yaml"
    cfg.write_text(
        "schema_version: llmgauge.config.v0\nruntime:\n  llama_cli: /bin/true\n",
        encoding="utf-8",
    )
    gguf = tmp_path / "model.gguf"
    gguf.write_text("x", encoding="utf-8")
    checkpoint = tmp_path / "Qwen-Native"
    checkpoint.mkdir()
    profiles = tmp_path / "profiles.yaml"
    profiles.write_text(
        "schema_version: llmgauge.model_profiles.v0\n"
        "models:\n"
        "  legacy_gguf:\n"
        "    label: Legacy GGUF\n"
        "    path: " + str(gguf) + "\n"
        "  explicit_gguf:\n"
        "    label: Explicit GGUF\n"
        "    source_kind: gguf_file\n"
        "    path: " + str(gguf) + "\n"
        "  native_ckpt:\n"
        "    label: Native Ckpt\n"
        "    source_kind: checkpoint_directory\n"
        "    path: " + str(checkpoint) + "\n"
        "  served_ref:\n"
        "    label: Served Ref\n"
        "    source_kind: served_model_reference\n"
        "    served_model: test-model\n"
        "    vllm_endpoint: http://127.0.0.1:8000/v1\n",
        encoding="utf-8",
    )
    return cfg, profiles, checkpoint


def _resolve_gate(tmp_path: Path, profile_name: str, **overrides: Any) -> dict:
    cfg, profiles, _ = _write_gate_profiles(tmp_path)
    kwargs: dict[str, Any] = {
        "model_id": None,
        "model_profile": profile_name,
        "config_path": cfg,
        "model_profiles_path": profiles,
        "model_path": None,
        "llama_cli": None,
        "ctx": None,
        "max_tokens": None,
        "temp": None,
        "top_p": None,
        "batch": None,
        "ubatch": None,
        "gpu_layers": None,
    }
    kwargs.update(overrides)
    return run_helpers.resolve_run_options(**kwargs)


def test_gate_legacy_gguf_llama_resolves(tmp_path: Path) -> None:
    resolved = _resolve_gate(tmp_path, "legacy_gguf")
    assert resolved["backend"] == "llama.cpp"
    assert resolved["model_source_kind"] == "gguf_file"


def test_gate_explicit_gguf_llama_resolves(tmp_path: Path) -> None:
    resolved = _resolve_gate(tmp_path, "explicit_gguf")
    assert resolved["backend"] == "llama.cpp"
    assert resolved["model_source_kind"] == "gguf_file"


def test_gate_checkpoint_directory_rejected_for_llama_before_runner(
    tmp_path: Path, monkeypatch
) -> None:
    def fail_if_called(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("runner must not be invoked")

    monkeypatch.setattr(run_helpers, "run_llama_cpp", fail_if_called)
    with pytest.raises(typer.BadParameter) as exc:
        _resolve_gate(tmp_path, "native_ckpt")
    message = str(exc.value)
    assert "does not support model source kind" in message
    assert "checkpoint_directory" in message
    assert "requires gguf_file" in message
    # Distinct from a misleading filesystem error.
    assert "does not exist" not in message
    assert "not a file" not in message


def test_gate_checkpoint_directory_vllm_requires_eligible_provenance_before_http(
    tmp_path: Path, monkeypatch
) -> None:
    # M3 changes exactly this capability: checkpoint_directory + vLLM is no
    # longer a blanket rejection. It is admitted only when the local
    # checkpoint yields available, fingerprint-eligible M2 provenance. The
    # gate fixture checkpoint is an empty directory, so provenance is
    # unavailable and the run must still fail closed before any HTTP call.
    def fail_if_called(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("vLLM execution must not be reached")

    monkeypatch.setattr(run_helpers, "check_readiness_and_model", fail_if_called)
    with pytest.raises(typer.BadParameter) as exc:
        _resolve_gate(
            tmp_path,
            "native_ckpt",
            backend="vllm",
            vllm_endpoint="http://127.0.0.1:8000/v1",
            served_model="explicit-served-name",
        )
    message = str(exc.value)
    assert "checkpoint_directory" in message
    assert "fingerprint-eligible" in message
    assert "unavailable" in message
    assert "served_model_reference" in message


def test_gate_served_reference_vllm_keeps_bounded_path(tmp_path: Path) -> None:
    resolved = _resolve_gate(
        tmp_path,
        "served_ref",
        backend="vllm",
    )
    assert resolved["backend"] == "vllm"
    assert resolved["model_source_kind"] == "served_model_reference"
    assert resolved["served_model"] == "test-model"
    assert resolved["model_path"] is None


def test_gate_served_reference_rejected_for_llama(tmp_path: Path) -> None:
    with pytest.raises(typer.BadParameter) as exc:
        _resolve_gate(tmp_path, "served_ref")
    assert "does not support model source kind" in str(exc.value)


def test_gate_unknown_explicit_source_kind_rejected(tmp_path: Path) -> None:
    cfg = tmp_path / "cfg.yaml"
    cfg.write_text("schema_version: llmgauge.config.v0\n", encoding="utf-8")
    profiles = tmp_path / "profiles.yaml"
    profiles.write_text(
        "schema_version: llmgauge.model_profiles.v0\n"
        "models:\n"
        "  bad:\n"
        "    label: Bad\n"
        "    path: /models/x\n"
        "    source_kind: huggingface\n",
        encoding="utf-8",
    )
    # Rejected at profile-document load, before any resolution.
    with pytest.raises(ValueError, match="source_kind must be one of"):
        run_helpers.resolve_run_options(
            model_id=None,
            model_profile="bad",
            config_path=cfg,
            model_profiles_path=profiles,
            model_path=None,
            llama_cli=None,
            ctx=None,
            max_tokens=None,
            temp=None,
            top_p=None,
            batch=None,
            ubatch=None,
            gpu_layers=None,
        )


def test_gate_checkpoint_directory_does_not_fall_through_to_llama_cli(
    tmp_path: Path,
) -> None:
    # The critical regression guard: a checkpoint_directory profile with a
    # real existing path must never resolve into a llama.cpp plan.
    with pytest.raises(typer.BadParameter):
        resolved = _resolve_gate(tmp_path, "native_ckpt")
        raise AssertionError(
            f"unexpected llama.cpp resolution: {resolved['model_path']}"
        )


def test_managed_ladder_executes_rungs_with_launch_context(
    monkeypatch, tmp_path: Path
) -> None:
    captured: list[object] = []

    def fake_resolve(**kwargs: Any) -> dict[str, Any]:
        return {
            "backend": "vllm",
            "model_id": "m",
            "model_path": None,
            "llama_cli": None,
            "ctx": kwargs.get("ctx") or 1024,
            "batch": 256,
            "ubatch": 64,
            "gpu_layers": 999,
            "max_tokens": 16,
            "temp": 0.2,
            "top_p": 0.95,
            "flash_attn": "auto",
            "runtime_label": None,
            "reasoning_mode": "off",
            "served_model": "m",
            "vllm_endpoint": "http://127.0.0.1:9",
            "vllm_managed": True,
            "vllm_launch": {"max_model_len": None},
        }

    def fake_execute(**kwargs: Any) -> dict[str, Any]:
        captured.append(kwargs["resolved"]["vllm_launch"]["max_model_len"])
        return {
            "run": {"status": "completed"},
            "summary": {"completed": 1, "failed": 0},
        }

    monkeypatch.setattr(run_helpers, "resolve_run_options", fake_resolve)
    monkeypatch.setattr(run_helpers, "execute_run", fake_execute)

    from llmgauge.commands import ladders as ladders_mod

    monkeypatch.setattr(ladders_mod, "resolve_suite_path", lambda p: tmp_path)
    monkeypatch.setattr(
        ladders_mod,
        "load_suite",
        lambda p: {"suite_id": "core-v1", "suite_version": "1", "prompts": []},
    )
    monkeypatch.setattr(
        ladders_mod,
        "prepare_result_dir",
        lambda p: p.mkdir(parents=True, exist_ok=True),
    )

    ladders_mod.run_ladder(
        suite=tmp_path,
        only=None,
        include="all",
        model_id="m",
        model_profile=None,
        config_path=None,
        model_profiles_path=None,
        model_path=None,
        llama_cli=None,
        ctx_ladder="1024,2048",
        max_tokens=None,
        temp=None,
        top_p=None,
        batch=None,
        ubatch=None,
        gpu_layers=None,
        flash_attn=None,
        runtime_label=None,
        reasoning_mode=None,
        allow_extreme_context=False,
        out=tmp_path / "ladder-out",
        auto_name=False,
        runs_root=tmp_path / "results",
        run_name=None,
        dry_run=False,
    )
    # Each managed rung launches its own server at the rung context.
    assert captured == [1024, 2048]
