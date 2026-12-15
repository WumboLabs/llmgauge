# Changelog

## Unreleased

### Added
- Runtime-neutral model source-kind profiles (M1, representation only): model
  profiles may now carry an optional `source_kind` discriminator with exactly
  three admitted values — `gguf_file`, `checkpoint_directory`, and
  `served_model_reference` — implementing the model-representation layer of
  the accepted first-class multi-runtime architecture contract. Profiles with
  an explicit discriminator enforce the source-shape contract (local paths
  for file/directory kinds; served-model identifier without a local path for
  served references); unknown kinds fail closed. `llmgauge model add` and
  `model update` accept `--source-kind` and `--served-model`, and
  `model list` shows effective Source Kind and truthful Source Status
  (`configured` for served references; never a claim of server observation).
  Legacy profiles remain valid and serialize unchanged: no `source_kind` is
  injected, the model-profiles document stays `llmgauge.model_profiles.v0`,
  and existing GGUF and bounded external-vLLM behavior is untouched.
  Checkpoint-directory and served-reference profiles are representable but
  not executable: run resolution fails closed before any runner when the
  selected backend cannot execute the source kind (`llama.cpp` requires
  `gguf_file`; `vllm` did not yet admit `checkpoint_directory` at M1 — M3
  below does). No directory provenance, hashing, run-fingerprint,
  result-schema, runner, or SGLang runtime behavior was included; native
  checkpoint execution remained deferred to later milestones.

- Checkpoint-directory model provenance and fingerprint eligibility (M2,
  identity machinery only): local Hugging Face / Transformers-style
  checkpoint directories now have a defensible bounded identity. LLMGauge
  collects a non-recursive canonical manifest (required `config.json`;
  optional `generation_config.json`; `model.safetensors.index.json` plus
  exactly its `weight_map` shards, or deterministic root-level
  `*.safetensors`; allowlisted quantization sidecars; allowlisted tokenizer
  files; the selected standalone or unambiguously embedded chat template),
  hashes every selected file with SHA-256 under an identity-validated
  separate directory cache (`llmgauge.checkpoint_hash_cache.v0`, which also
  understands HF-style symlink-backed snapshots), and records tokenizer
  identity, chat-template identity, checkpoint-declared quantization
  (explicit hashed metadata only; effective runtime quantization remains
  unknown), and conservative local repository/revision metadata — never the
  absolute checkpoint root. The canonical manifest fingerprint
  (`llmgauge.checkpoint_directory_manifest.v0`) is additive optional
  `model.provenance` evidence: validators recompute it (plus the public
  `sha256:`+16 display fingerprint and the tokenizer fingerprint) from
  preserved evidence without the original directory, reports render bounded
  identity lines, and public export replaces the private block with a
  sanitized `model.checkpoint_identity` projection. Eligible directory
  identity is the first consumer of the new frozen
  `llmgauge.run_fingerprint.v6` payload; ineligible identity fails closed
  with a precise reason. All existing GGUF hashing, hash-cache semantics,
  provenance shapes, and v0-v5 run-fingerprint payload bytes are unchanged
  and regression-pinned. This is representation and identity only: at the
  M2 milestone no runtime executed a checkpoint directory yet (vLLM
  checkpoint binding arrived with M3 below; llama.cpp still requires
  `gguf_file`, and SGLang remains unsupported).

- vLLM first-class model identity (M3, model identity only): a vLLM run can
  now be explicitly bound to a local `checkpoint_directory` whose
  cryptographic identity comes from the M2 provenance contract. Admission is
  fail-closed and strong: `checkpoint_directory` + `backend: vllm` executes
  only when local provenance is `available` and fingerprint-eligible,
  collected offline before readiness and any HTTP request; the served-model
  name remains an explicit separate fact that is never inferred from the
  checkpoint path, basename, label, or model id; direct `--model-path` with
  vLLM stays rejected; and a served-model readiness mismatch fails before
  generation without ever selecting a fallback model. Results persist the M2
  checkpoint identity (manifest fingerprint, tokenizer and chat-template
  identity, checkpoint-declared quantization) plus an additive
  `runtime.checkpoint_binding` record (`llmgauge.vllm_checkpoint_binding.v0`)
  whose relation class is `operator_declared`: a server listing confirms the
  served name only and never attests the local checkpoint bytes, and
  validators reject stronger classes for external-server results. Effective
  runtime chat template stays `unobserved` and effective runtime
  quantization `unavailable`; the profile `quant` label is never upgraded.
  Selected sampling profiles now persist canonical identity in
  `runtime.profile` for vLLM runs (metadata only; request semantics and the
  rejected top-k/min-p/seed boundary are unchanged). Server-backed
  checkpoint-bound runs become fingerprintable through the new frozen
  `llmgauge.run_fingerprint.v7` payload, which identifies the preserved
  evidence package (checkpoint identity, binding record, server-reported
  `/version` — required, never invented — and sampling-profile identity)
  without claiming any server-binary attestation; the frozen v6 payload's
  direct-process executable-SHA requirement is why a new version was needed.
  Reports separate local-checkpoint / server / binding identity, comparisons
  no longer treat matching served names over differing checkpoint
  fingerprints as like-for-like, and public export projects only the bounded
  binding disclosure while withholding paths, endpoint identity, and full
  hashes. `served_model_reference` vLLM, legacy vLLM profiles, GGUF/llama.cpp
  behavior, `llmgauge.result.v0`, `llmgauge.model_profiles.v0`, and the frozen
  v0-v6 fingerprint payloads are unchanged. vLLM is not fully first-class:
  managed lifecycle (M4) and workflow parity (M5) remain open.

- Checkpoint manifest v1 and model-format identity (M8): checkpoint
  provenance collections now emit `llmgauge.checkpoint_directory_manifest.v1`,
  whose weight-file selection is the format-neutral union of index
  `weight_map` shards and every root-level `*.safetensors` file
  (non-recursive, deduplicated, sorted). Root-level safetensors that exist
  alongside an index — for example EXL3 `ngram_embedding.safetensors` —
  enter the cryptographic identity, closing qualification finding E2; the
  union is byte-identity, not an inference-material view, so root-level
  conversion artifacts such as `cal_trace.safetensors` are intentionally
  included and changing their bytes can change the v1 fingerprint even when
  inference weights are unchanged; the schema identifier is bound into the
  canonical manifest fingerprint, so v0
  and v1 records over identical bytes hash differently and v0 records remain
  verifiable unchanged. v1 records additionally observe `model_format`
  (`exl2` / `exl3` / `hf_transformers` / `unknown`) from the hashed
  `config.json` quantization declaration corroborated by bounded safetensors
  header tensor signatures (`.q_weight`, `.trellis`), with structured
  `model_format_evidence`; every conflict, missing corroboration, or
  unqualified declaration fails closed to `unknown` with a warning, and
  names, sizes, and publication receipts are never evidence. A bounded
  declared-quantization extension (`bits`, `head_bits`, `codebook`,
  `out_scales`, capped `tensor_storage`, sidecar-derived `effective_bpw`,
  format-labelled `bits_semantics`) records explicit hashed metadata only.
  New checkpoint-directory runs fingerprint as `llmgauge.run_fingerprint.v8`
  (v1 manifest binding plus model-format identity; server-backed vLLM runs
  keep the v7 server identity inside v8); selection is by persisted
  evidence, v0-manifest results keep their frozen v6/v7 verification, and
  v0-v7 payload bytes are regression-pinned. Single-run reports disclose
  the detected format, public export projects `model_format` and
  `model_format_version` only, and result validation recomputes the v1
  manifest and enforces the new field contracts. EXL2/EXL3 runtime
  execution remains unqualified and unimplemented: M8 is identity and
  evidence only.

- Managed-local vLLM lifecycle (M4): `--vllm-managed` (or `vllm_managed:
  true`) runs vLLM against a `checkpoint_directory` profile by launching an
  operator-installed `vllm` command (`--vllm-executable`, required; LLMGauge
  never installs vLLM or downloads models) with structured argv and a
  bounded option surface (`--vllm-startup-timeout`, `--vllm-shutdown-timeout`,
  `--vllm-max-model-len`, `--vllm-gpu-memory-utilization`, `--vllm-dtype`).
  The server starts in its own process group on the configured loopback
  endpoint; a foreign port occupant fails closed without being signaled.
  Bounded readiness polling verifies the requested served model in the
  server listing before any evaluation request, and a failed or cancelled
  startup fails every prompt deterministically without restarting the
  server. Shutdown terminates only the owned process group with bounded
  SIGTERM→SIGKILL escalation, and server stdout/stderr are preserved under
  `logs/`. The new separate startup-scope artifact
  `vllm-startup-evidence.json` (`llmgauge.vllm_startup_evidence.v0`) records
  launch argv, executable SHA-256, readiness/admission/shutdown status, and
  an explicit unobserved-facts list; request evidence keeps its own scope.
  Managed results carry `runtime.lifecycle_ownership: llmgauge_managed` and
  the `llmgauge_observed` checkpoint-binding class with a class-specific
  evidence ceiling; the external-server mode remains the default and its
  `external_operator`/`operator_declared` evidence shape is unchanged.
  Managed runs are fingerprint-ineligible under the frozen v7/v8 payload
  (the reason is recorded in `runtime.run_fingerprint_eligibility`; a
  managed fingerprint payload version is a deferred human decision), and
  multi-turn against a managed server fails closed pending M5 workflow
  parity. Public export redacts the startup artifact's absolute paths,
  executable hash, and bound listen host/port.

- vLLM workflow parity (M5): blanket `backend=vllm` command rejection is
  replaced by a closed internal capability registry
  (`core/runtime_capabilities.py`) with honest fail-closed statements.
  `run-batch` now executes vLLM profiles sequentially with per-child result
  directories and per-child failure isolation. The context ladder
  (`run-ladder`) admits vLLM in managed-local mode — each rung launches its
  own owned server with `--max-model-len` set to the rung, and a
  profile-pinned `vllm_max_model_len` conflicting with any rung fails closed
  before any server starts — and fails closed in external mode, where a
  client-side context setting would be a false disclosure of a context the
  operator-owned server never established. Multi-turn conversation runs
  against vLLM now deliver the engine's visible messages as an ordered
  role-labeled chat-completions `messages` list
  (`input_form: ordered_chat_messages` in per-request evidence): user and
  assistant turns keep their roles, and supplied feedback is delivered as
  user text explicitly marked `[SUPPLIED INERT FEEDBACK <id>]`, never
  re-rolled into the assistant role. Multi-turn runs against managed-local
  servers are supported through the same M4 owned lifecycle, startup-scope
  `vllm-startup-evidence.json` artifact, `llmgauge_observed` binding class,
  and fingerprint-ineligibility reason. External multi-turn requests now
  send ordered messages with their roles intact and record
  `input_form: ordered_chat_messages`. The legacy single-prompt request
  and unrelated external evidence fields are unchanged. Comparison reports
  render Runtime sections per adapter: llama-only comparisons keep their
  historical table exactly, and
  vLLM rows use server-native fields (lifecycle ownership, requested and
  observed served model, observed vLLM version, streaming) with
  generation/prompt-eval throughput left null rather than implied. The fit
  ladder for vLLM is recorded as `DEFERRED_WITH_REASON`: llama.cpp's
  direct-process fallback surface does not exist for a server runtime, and
  the vLLM server-fit design requires separate acceptance. No fingerprint
  payload version changed; no concurrency, remote endpoints, or new
  dependencies were introduced.

## v0.78.0 - 2026-09-02

LLMGauge v0.78 is the Area 4 evidence-integrity and qualification hardening
release: it ships qualified current llama.cpp native-diagnostics capture
admitted by a frozen upstream runtime-lineage manifest, and hardens the vLLM
streaming TTFT validator to recompute the first-token channel from preserved
raw stream evidence. Canonical result schemas and historical fingerprints are
unchanged; previously valid v0.77 results remain valid.

### Added

- Runtime-lineage manifest implemented (behavior change): the exact
  `10449 / 0d9ceae1e` native-diagnostics gate is replaced by fail-closed
  exact identity-pair admission against a frozen, packaged upstream
  identity manifest (`src/llmgauge/data/llama_runtime_lineage.json`,
  912 qualified identities, builds 9538..10449, generated offline by
  `scripts/generate_llama_runtime_lineage.py` from the verified
  `ggml-org/llama.cpp` clone bounded by the contract floors/ceiling).
  Placement and slot-timing admission are now independent per-record
  flags: builds 9538..10405 admit current `load_tensors:` placement
  evidence only (slot timing stays unavailable even when matching lines
  appear), builds 10406..10449 admit both. Observed commits are resolved
  conservatively — canonical 9-character exact keys, longer SHAs matched
  against stored full SHAs with unique resolution, shorter prefixes only
  when uniquely resolvable — never blindly truncated, and the observed
  build number must equal the resolved record's build number. The Area 4
  validator recomputes lineage qualification from persisted provenance
  plus the packaged manifest and rejects stored-flag divergence. Historical
  artifacts, generic throughput behavior, and the trust model (self-reported
  metadata, no binary attestation) are unchanged. See
  `docs/AREA4_NATIVE_LLAMA_CPP_EVIDENCE_V1.md`.
- Current llama-cli native diagnostics capture (Area 4), admitted only for
  runtimes whose exact build+commit identity matches the frozen upstream
  lineage manifest above: the renamed `load_tensors:` offload line is
  parsed with its actual prefix preserved as placement source identity
  (`load_tensors` versus historical `llm_load_tensors`), and the
  request-final `slot print_timing:` block is captured as a distinct
  `slot_print_timing` backend-native timing source. Slot timing admits only
  the prompt/eval field pairs, keeps `load_time_seconds`,
  `total_time_seconds`, and `graphs_reused` unavailable, preserves the
  source `n_gen` count alongside the `n_gen - 1` decode-step rate
  denominator, and requires `--parallel 1` single-turn eligibility.
  Progress (`print_timings_pp`/`print_timings_tg`) lines, ambiguous final
  blocks, and unqualified runtimes fail closed to unavailable. Placement
  classification remains conservative — N=0 layers offloaded is `cpu_only`,
  0<N<M is `hybrid_accelerator_cpu`, N=M is `unknown` — and full-accelerator
  residency is never claimed; requested `-ngl` is not treated as observation.
- Deterministic evidence-capture verbosity: qualified native runs invoke
  `llama-cli --verbosity 4`; the effective verbosity and capture policy are
  recorded in `runtime-command.json` and result runtime provenance. Successful
  runs persist only admitted diagnostic lines plus warning/error output in
  `logs/` (the full verbosity-4 trace, including absolute model paths, is not
  retained as ordinary success evidence); failed runs keep full stderr for
  diagnosis.
- Source-aware Area 4 validation: native timing/placement projections and the
  `slot_print_timing` object are recomputed from preserved authoritative
  diagnostic lines; stored values that contradict the preserved evidence,
  current-prefix claims on unqualified runtimes, and slot timing claims outside
  `--parallel 1` are rejected. Historical results without `raw_lines` remain
  valid.

### Fixed

- First-token channel validator hardening (vLLM streaming TTFT): the validator
  now independently re-derives the first-token channel from the preserved raw
  SSE payload rather than trusting stored labels. A consistent two-artifact
  channel reclassification (stream + request) that contradicts the raw event
  is now rejected. The shared canonical helper
  `classify_first_generated_token_channel` is used by both the collector and
  the validator. Cross-artifact agreement (stream ↔ request) remains enforced.
  TTFT semantics, event-index trigger, and channel-neutral boundary are
  unchanged. See `tests/test_vllm_streaming_area4.py` and
  `docs/VLLM_STREAMING_TTFT_ARCHITECTURE.md`.

### Documentation

- Native-diagnostics qualification policy (contract only, no behavior change
  beyond the manifest above): runtime lineage qualification is
  `LLAMA_RUNTIME_LINEAGE_POLICY = UPSTREAM_IDENTITY_ALLOWLIST`. The observed
  `build_number` plus `commit` pair must exactly match one frozen, packaged
  upstream identity record (912 qualified placement identities, builds
  9538..10449, of which 44 also qualify slot timing), with independent
  per-source admission flags; anything else fails closed. Numeric
  build-interval checks alone were rejected because fork checkouts can report
  in-range `git rev-list --count` values with different ancestry. Earlier
  per-source bounded commit ranges — placement `5343f4502..0d9ceae1e`
  (builds 9538..10449) and slot timing `decaf508b..0d9ceae1e` (builds
  10406..10449) — were established from upstream source history and a
  two-build runtime comparison as source-history findings; runtime admission
  now matches exact frozen upstream identities, not integer build-range
  arithmetic. Verified upstream interval linearity, build-number bijection,
  and short-SHA uniqueness against the local `ggml-org/llama.cpp` clone
  through `0d9ceae1e`. See `docs/AREA4_NATIVE_LLAMA_CPP_EVIDENCE_V1.md`.
- vLLM streaming-TTFT version qualification review (contract only, no
  behavior change): `VLLM_STREAMING_TTFT_QUALIFICATION = EXACT_VERSION_ONLY`
  (vLLM 0.27.1) is reaffirmed after an invariant-by-invariant review; no other
  version is admitted. Finite allowlist, bounded range, and semantic-capability
  qualification were evaluated and rejected (no second runnable local version;
  token-ID event semantics demonstrably changed between v0.10.2 and v0.27.1 —
  streaming tool-parser token drops in `token_ids` fixed in v0.13.0,
  reasoning-hide `token_ids` suppression added in v0.26.0; v0.28.0 is
  source-similar but not end-to-end-qualified). Corrected the historical
  lineage claim: the shipped v0.77 notes say `return_token_ids` is "present
  since 0.15.1"; upstream tags show it was added by PR #22587 and is present
  since **v0.10.2** (v0.15.1 is only the module-path move). Suffix policy made
  explicit: `rc`/`dev`/`post`/`+local` variants of 0.27.1 are rejected as
  unparseable and never normalized. See
  `docs/VLLM_STREAMING_TTFT_ARCHITECTURE.md` ("Version qualification review
  (2026-09-01)").

Streaming TTFT remains opt-in and qualified for exactly vLLM 0.27.1, and
reasoning tokens count as generated-token TTFT events while canonical final
content excludes reasoning-stream content. Existing non-streaming vLLM
requests are unchanged in default, request body, response path, evidence, and
wall-time semantics. Historical vLLM results without TTFT or stream evidence
remain valid. llama.cpp TTFT remains unavailable under its current CLI
transport. Neutral llama-cli TTFT, model-load, prefill/decode, steady-state
VRAM, vLLM execution placement, and warm/cold lifecycle evidence remain
deferred. No new material dependencies.

## v0.77.0 - 2026-08-30

LLMGauge v0.77 is the Area 4 runtime-evidence stabilization release: it
adds opt-in vLLM streaming TTFT evidence, vLLM request-wall-time and
request-window peak-VRAM evidence, native llama.cpp timing and placement
evidence, and hardens public-export privacy and runtime-evidence
consistency. Canonical result schemas and historical fingerprints are
unchanged; previously valid v0.76 results remain valid.

### Added
- vLLM streaming evidence mode (`--vllm-streaming-evidence`): opt-in bounded
  SSE transport using the vLLM-specific `return_token_ids=true` extension to
  expose the first backend-generated token boundary at the LLMGauge transport
  level. The non-streaming default is unchanged.
- Neutral TTFT metric (`llmgauge.metric.v1.time_to_first_token`): elapsed
  seconds from the request start boundary (unchanged) to the first generated
  token ID in an admitted completion-stream event. Reasoning tokens count as
  generated-token TTFT events (human contract decision). The metric is
  recomputable from preserved private stream evidence.
- Private per-request stream evidence artifact
  (`llmgauge.vllm_stream_evidence.v0`, `request/<prompt>.stream.json`) with
  ordered per-event elapsed timestamps, token-ID counts, TTFT trigger marker,
  first-token channel classification, version qualification, and terminal
  state. The artifact is omitted from public export.
- Version-qualified streaming admission: V1 admits exactly vLLM 0.27.1
  (detailed SSE token/event semantics were inspected against that runtime);
  older, newer, suffixed, and unknown versions fail cleanly with a single
  unsupported-capability result; no automatic second non-streaming request.
- Version-qualification hardening: `return_token_ids` availability since
  0.15.1 is historical evidence, not protocol qualification for every
  `>= 0.15.1` runtime; the validator recomputes the exact version rule from
  preserved stream evidence instead of trusting a stored boolean.
- Failure-table semantics: timeout/failure before first token → TTFT
  unavailable; after first token → TTFT may remain available with
  failed/partial completion; malformed token IDs → TTFT unavailable;
  premature EOF → TTFT retained if already proven.
- Area 4 builder emits TTFT metric records; validator recomputes TTFT from
  preserved stream evidence (elapsed, channel, first-token index, no earlier
  token-bearing event).
- Single-run report and comparison report disclose TTFT, provenance,
  boundary, first-token channel, and streaming transport mode.
- Public export strips TTFT records, stream evidence artifacts, and TTFT
  lines from the exported report; transport mode disclosure remains public.
- Fingerprint payload includes stream evidence artifact hash when present
  (additive; historical fingerprints unchanged).
- Config, profile, and CLI surface: `--vllm-streaming-evidence` / config
  `runtime.vllm_streaming_evidence` / profile `vllm_streaming_evidence`.
- Native single-turn llama.cpp results now preserve backend-owned timing
  (load, prompt-eval, eval/generation, total) and observed execution
  placement from llama.cpp diagnostic lines, with conservative Area 4
  provenance. Neutral load, prefill, decode, and TTFT mappings are not
  emitted; N/N layer offload is not claimed as full accelerator residency;
  requested `-ngl` is not treated as observation.
- External vLLM request results now carry an Area 4 runtime-neutral
  `llmgauge.metric.v1.request_wall_time` mapping when the request was
  transmitted: monotonic wall time is measured from immediately before
  request serialization through receipt and structural validation of the
  complete non-streaming response, matching the accepted request-wall-time
  boundary. The backend-native `request_wall_time_seconds` field keeps its
  meaning and is preserved unchanged. TTFT, prefill/decode throughput,
  model-load time, steady-state VRAM, and execution placement remain
  unavailable or deferred for vLLM: the non-streaming transport exposes no
  first-token boundary, the operator owns server lifecycle and model
  admission, and the API exposes no placement. Readiness remains an
  API-observation only; it never sets cache state to warm or cold.
- Added device-scoped calculated peak-VRAM evidence for external vLLM
  evaluation request windows: `llmgauge.metric.v1.peak_vram` records
  are now emitted for transmitted vLLM requests, sourced from a bounded
  concurrent NVIDIA telemetry sampler that observes absolute device-used
  memory during the evaluation request window. Request wall time is
  measured independently of telemetry overhead; sampler failure never
  affects request outcome. The peak-VRAM boundary
  (`request_window_peak_vram_observation`) is distinct from the
  native llama.cpp process-window boundary; the two are not automatically
  equivalent. Historical vLLM results without VRAM evidence remain valid.

Existing non-streaming vLLM requests are unchanged in default, request body,
response path, evidence, and wall-time semantics. Historical vLLM results
without TTFT or stream evidence remain valid. llama.cpp TTFT remains
unavailable under its current CLI transport. No new material dependencies.

### Fixed

- Fixed final vLLM streaming transport propagation so result/runtime metadata,
  canonical runtime evidence, request and stream evidence, reports, and
  comparisons agree on SSE streaming state. `validate-result` now rejects
  contradictory represented transport facts instead of accepting or
  mislabeling them.
- Hardened single-run public export so every known TTFT projection, generated
  reasoning, private stream/token evidence, and local endpoint identity is
  omitted; public validation now checks manifest/privacy contradictions.
  Exact generated API route prose such as `/version` remains readable while
  filesystem paths remain redacted.

### Documentation

- Reconciled `docs/ROADMAP.md` release-gate wording after production
  publication of v0.76: the `v0.76` section, release-table row, and
  current-release-line header now state that the release is published to
  production PyPI as `llmgauge` 0.76.0 instead of describing a pending
  release candidate.
- Added the Area 4 TTFT observation architecture
  (`docs/LLAMACPP_TTFT_OBSERVATION_ARCHITECTURE.md`): primary-source
  feasibility evidence that the native `llama-cli` CLI cannot expose a proven
  first-generated-token boundary (decoded-text UI stdout, unconditional prompt
  echo, no machine-readable token event), while the embedded `llama-server`
  HTTP streaming interface does expose per-token SSE token IDs and is recorded
  as the deferred server-backed route. Architecture only; no TTFT
  implementation is admitted.
- Added the Area 4 steady-state VRAM feasibility record
  (`docs/LLAMACPP_STEADY_STATE_VRAM_FEASIBILITY.md`): `llmgauge.metric.v1.steady_state_vram`
  remains deferred because current process-per-request native `llama-cli`
  execution preserves no post-load boundary, no same-process warmup, and no
  pre-teardown end boundary aligned to the device-scoped VRAM sample stream,
  and llama.cpp's printed load time is proven to end at first evaluation
  rather than model readiness. Architecture only; no neutral steady-state
  VRAM implementation is admitted, and peak VRAM evidence is unchanged.
- Added the Area 4 vLLM streaming TTFT architecture record
  (`docs/VLLM_STREAMING_TTFT_ARCHITECTURE.md`): primary-source feasibility
  evidence (installed vLLM 0.27.1 plus upstream version lineage) that the
  OpenAI-compatible `/v1/chat/completions` streaming interface can expose a
  genuine first-generated-token boundary through the vLLM-specific
  `return_token_ids=true` option (`choices[0].token_ids` per chunk), with
  role-only first events and empty/control-token events excluded, chunk
  arrival timestamped at the LLMGauge transport boundary, and a
  reasoning-token contract gap identified as the open prerequisite.
  Architecture only; no streaming transport, TTFT field, or Area 4 schema
  change is implemented, and neutral TTFT remains deferred.

## v0.76.0 - 2026-08-28

LLMGauge v0.76 is the multi-turn transcript comparison and safe public
derivative release: transcript-bearing results can now be structurally
compared, and structurally safe, content-default-deny public derivatives can
be generated for one transcript comparison or one transcript run. Canonical
result and transcript schemas, fingerprints, and ordinary single-turn
behavior are unchanged; previously valid v0.75 results remain valid.

### Multi-turn transcript comparison

- `llmgauge compare` now accepts all-transcript result sets: when every
  compared run carries a native multi-turn transcript, it writes a bounded
  structural comparison instead of the single-turn report. Eligibility is
  explicit and classified over exact identity fields (protocol, task, initial
  state and its SHA-256, suite, effective limits); the comparison is
  three-way classified (identical structure / structurally comparable /
  structurally incomparable with stated completion asymmetry); role- and
  order-preserving event listings keep transcript structure intact; and
  recorded review hooks are disclosed exactly as stored. Mixed
  transcript/single-turn comparison fails closed. Ordinary single-turn
  comparison behavior, schemas, and fingerprints are unchanged. No session
  aggregate score, ranking, winner, statistical claim, or semantic judgment
  exists.

### Public transcript derivatives

- Added `llmgauge export-public-comparison RUN_A RUN_B --out DIR`: a
  content-default-deny allowlist public derivative of exactly two
  transcript-bearing runs, containing exactly `transcript-comparison.json`
  (schema `llmgauge.public_transcript_comparison.v0`) and `report.md`. Only
  public-safe structural and review evidence is projected — eligibility
  booleans and identity field names, the three-way structural
  classification, sanitized model labels, integers, closed vocabularies, and
  sequence-number-only event/state/attempt skeletons — under a closed-world
  validator that rejects any unexpected key or disallowed string. Raw
  transcript content, private identifiers, paths, and full hashes remain
  excluded; adversarial canary fixtures leak nothing. Admission is
  fail-closed, sources are never modified, writes are staged and atomic, and
  both artifacts state that human review is required before publication.
- Added `llmgauge export-public-transcript RUN --out DIR`: a
  content-default-deny allowlist public derivative of exactly one
  transcript-bearing native run, containing exactly `transcript-summary.json`
  (schema `llmgauge.public_transcript.v0`) and `report.md`. The per-run
  structural projection reuses the comparison derivative's primitives — same
  sanitizer pipeline, closed vocabularies, closed-world validator, and staged
  atomic write — so the same private fact maps to the same public
  interpretation, and the derivative additionally discloses the closed
  protocol identity and the producer's numeric release version. No prompts,
  outputs, feedback content, private identifiers, suite or task identity
  values, provenance, run fingerprints, paths, or full SHA-256 values are
  projected. No score, aggregate, or quality verdict is computed; human
  review is required before publication.

### Privacy and compatibility

- Canonical `llmgauge.result.v0` and `llmgauge.transcript.v0` schemas are
  unchanged, and run fingerprints are unchanged.
- Ordinary single-run `export-public` semantics are unchanged for
  single-turn results; transcript-bearing runs still fail closed there. The
  dedicated derivative commands above are the only public transcript path.
- Transcript comparison and both derivatives compute no aggregate, ranking,
  or winner claim; a sanitized derivative is structural evidence, not proof
  of answer quality or privacy completeness, and every artifact requires
  human review before publication.
- Documentation: reconciled `docs/ROADMAP.md` release-gate wording after
  production publication of v0.75.

## v0.75.0 - 2026-08-27

LLMGauge v0.75 is the reasoning/sampling profile release: it makes named,
versioned generation controls a first-class, discoverable, reproducible part
of every run, and it expands runtime-neutral evidence and external-benchmark
interoperability merged since v0.74. Evaluation suites, schemas, and artifact
contracts evolve additively; previously valid v0.74 results remain valid.

### Reasoning and sampling profiles

- Added local named/versioned reasoning and sampling profile provenance:
  `--sampling-profile` resolves one built-in controlled profile or a closed
  local-config definition, preserves individual requested controls, validates
  content identity and recorded overrides, carries additive V5 fingerprints,
  and discloses profile provenance in reports and comparisons. Selection
  records requested controls only; it does not prove semantic reasoning
  behavior.
- Added the first primary-source-qualified vendor-aligned profiles
  (`qwen3-thinking-v1`, `qwen3-nonthinking-v1`, `gemma-4-instruct-v1`,
  `deepseek-r1-v1`): versioned offline builtins with documented
  source/scope provenance; alignment is operator-declared, not
  vendor-endorsed.
- Added `llmgauge profiles list` and `llmgauge profiles show PROFILE_ID`
  for installed, offline discovery and inspection of built-in profiles,
  including exact runtime-default-aware controls, full content identity,
  provenance, and bounded vendor-alignment disclosure.
- Added requested `--min-p` sampler capture for llama.cpp with a paired
  request state, persisted across CLI, runner argv, runtime-command and
  result metadata, validation, the extended runtime-settings fingerprint
  boundary, run reports, and comparison scope.

### Comparison and evidence

- Comparison reports now treat every captured reasoning/sampling/control
  setting as runtime-mixing evidence, disclose reasoning mode in Comparison
  Scope, and add a limited-claims notice when effective reasoning mode is
  unknown, unspecified, or differs across runs. Requests remain distinct
  from observed model/template behavior.

### Runtime-neutral evidence

- Added derived device-scoped peak VRAM evidence
  (`llmgauge.metric.v1.peak_vram`) for native llama.cpp results: one record
  per observed GPU computed from preserved per-prompt VRAM samples with
  calculated provenance and versioned calculation semantics, an
  unavailable-not-zero fallback, and validator recomputation against the
  preserved evidence. Historical and capture-off results remain unchanged;
  no cross-runtime VRAM equivalence is implied.

### External benchmarks

- Added read-only Bundle 2 import qualification (`llmgauge.bundle2.v0`) for
  MMLU-Pro, GPQA (n-shot), and IFEval at the shared
  `lm-evaluation-harness` `v0.4.12` pin, including the mandatory
  `custom-extract` filter for MMLU-Pro, gated-dataset disclosure for GPQA,
  and the four-metric strict/loose contract for IFEval. It never executes
  generated code and remains import-only; imported external benchmark
  evidence is not an LLMGauge-native quality score.

### Documentation and operations

- Added PyPI release failure and recovery procedures, including yank
  guidance for immutable published versions.
- Bare `pytest` collection no longer descends into ignored scratch `tmp/`
  trees: `norecursedirs` now restates pytest's defaults plus `tmp`.

## v0.74.0 - 2026-08-26

LLMGauge v0.74 is a distribution and installation release: it makes the
Python Package Index the ordinary-user distribution path while leaving the
evaluation engine, suites, schemas, and artifact contracts unchanged from
v0.73.

### Added

- Added the Trusted Publishing release workflow (`.github/workflows/release.yml`)
  with a build-once/publish-exact-artifacts architecture: a manual dispatch
  publishes to TestPyPI only; production PyPI publication happens only from a
  pushed `v*` annotated release tag through OIDC Trusted Publishing with no
  tokens or secrets. The workflow pins all actions to immutable commit SHAs,
  enforces a fail-closed tag/version guard (`scripts/check_release_tag.py`,
  including annotated-tag/exact-commit checks on production tag builds),
  validates exact distribution contents (`scripts/check_release_dist.py`),
  and keeps TestPyPI and production environments strictly separated with no
  skip-existing behavior and no production dispatch selector.
- Added PyPI-grade package metadata for the first production listing:
  explicit project version, `uv_build` compatibility line
  (`uv_build>=0.12.6,<0.13`), LICENSE text carried in both wheel and sdist,
  and declared Homepage/Repository/Issues/Changelog URLs.
- Added a canonical PyPI installation path for v0.74: `uv tool install
  llmgauge`, verified with `llmgauge --version`, plus `pipx install llmgauge`
  as an alternative isolated CLI install and `pip install llmgauge` for
  environment-level installation. Tagged Git source installation remains an
  explicit pinned-source/development/fallback method, and contributors keep
  the clone + `uv sync` workflow. Installing LLMGauge still installs only the
  Python CLI and its Python dependencies; it never bundles `llama.cpp`, GGUF
  models, CUDA, NVIDIA drivers, vLLM servers, or any operator-provided model
  runtime.
- Added a regression test proving `pyproject.toml` and runtime `__version__`
  agree, plus a distribution-metadata suite covering artifact names,
  metadata, license inclusion, packaged resources, and local/private content
  leakage.

### Changed

- Proved the TestPyPI publication path end to end: the human-configured
  TestPyPI Trusted Publisher published llmgauge 0.73.0 successfully, an
  independent fresh-environment installation from TestPyPI succeeded, and the
  installed CLI validated its packaged resources, including Generic Core.
  The production PyPI pending publisher and protected GitHub `pypi`
  environment are configured by the human; production publication has not
  happened yet and remains behind the later human tag/approval gate.
- Updated README and installation documentation for PyPI-first installation
  and converted repository-relative README links to stable absolute GitHub
  URLs so the PyPI project description renders correctly.

### Compatibility and boundaries

- The accepted tag/version mapping is unchanged: `vX.Y` ↔ `X.Y.0` preferred,
  so production tag `v0.74` publishes package `0.74.0`. The version bump in
  this release changes packaging metadata only; no evaluation behavior,
  schema, artifact contract, or CLI behavior changed from v0.73.
- Publication proves availability only. Structural validation does not prove
  answer quality, and PyPI publication implies no model-ranking claims.

## v0.73.0 - 2026-08-25

### Added

- Implemented `generic-core-v1` `0.1.0` as a real packaged, discoverable suite:
  the final manifest with exact ordered `smoke` (4-prompt) and `core`
  (13-prompt) profiles, a balanced general-purpose Core prompt inventory,
  versioned contained fixtures, byte-identical source/package mirrors, and
  installed package-resource access.
- Added `generic-core-v1` deterministic checks D1-D7 against preserved raw
  responses and versioned contained fixtures. D1/D3/D5 retain independent
  side-by-side manual review. D5 is explicitly and reproducibly `not_run`
  because generated-code execution remains unauthorized in this suite version;
  unexpected execution-authorization values fail closed. No profile aggregate
  score was added.
- Completed Generic Core result provenance: `validate-result` fail-closes on
  `generic-core-v1` selection identity, exact ordered profile or custom
  membership, invocation metadata, and per-prompt evidence coverage. The native
  report exposes selected profile/custom membership, scoring roles,
  check/rubric identities and versions, deterministic/manual/hybrid component
  states, and D5's explicit non-execution.
- Added the `generic-core-v1` manual-review workflow: score templates and
  applied scores carry per-prompt applicable dimensions under
  `default-manual-v0` `0.1.0`, require explicit reviewed provenance, and
  recompose independent side-by-side hybrid evidence without rerunning
  deterministic checks. Deterministic-role prompts receive no manual
  dimensions.
- Exposed named suite-profile selection through `llmgauge run --profile`,
  including manifest-default preservation, dry-run planning, portable selection
  metadata, and explicit rejection of ambiguous prompt selectors.
- Added first-class llama.cpp fit, reasoning-preservation, and speculative-type
  controls with explicit omitted/on/off state, command/result/report/comparison/
  export evidence, validation, and material runtime fingerprint coverage.
- Added optional runtime-neutral request-wall-time evidence and bounded derived
  failure taxonomy for measured native single-turn llama.cpp attempts,
  preserving native throughput semantics, legacy result validity, and v0
  fingerprint verification. vLLM wall-time, TTFT, transcripts, comparisons, and
  exporter changes remain out of scope.
- Implemented the complete `coding-core-v1` `0.1.0` static coding suite:
  manifest, eight prompts, inert response-form definitions, versioned manual
  rubric, three non-executing structural checks, independent side-by-side
  hybrid scoring, bounded native run/result/report integration with portable
  selection and method provenance, and additive validation. Generated coding
  content is never executed.
- Added read-only import of supported EleutherAI `lm-eval` harness results as
  `llmgauge.external_benchmark_evidence.v0` under a dedicated
  `llmgauge.result.v0`. The importer copies admitted source bytes, preserves
  native metric names, fail-closes on malformed or mixed-class evidence, and
  participates in `llmgauge.run_fingerprint.v2`. CLI: `llmgauge benchmark
  import`, `validate`, and `report`.
- Pinned official Bundle 1 identities against EleutherAI
  `lm-evaluation-harness` `v0.4.12` with fail-closed qualification and an
  isolated `external-benchmark/report.md`. Qualification accepts the official
  `git describe` pin form and treats group `sample_count` as writer metadata.
  Dummy or reduced-run scores remain non-comparable.
- Added native multi-turn transcript evaluation with versioned, contained
  transcript evidence, bounded sequential orchestration, immutable
  fingerprinting, and transcript-aware reporting. Transcript scoring,
  comparison, and public export remain fail closed; existing single-turn
  results are unchanged.
- Added read-only OMP Agent Harness evidence import plus the separate
  `agent-session-review-v0` manual-review workflow and report, and OMP 17.3.4
  fallback-model metadata compatibility. Neither replays sessions nor executes
  tools, commands, tests, or model calls.
- Added the operational LocalMaxxing llama.cpp performance-benchmark
  integration: versioned local artifacts, offline validation/export, enriched
  source-backed hardware, telemetry, combined-throughput, and localhost-TTFT
  companion metrics when available, plus explicit authenticated dry-run and
  confirmed public-submit boundaries.

### Documentation and evidence

- Accepted the Generic Core `0.1.0` D5 release-policy boundary: the coding
  deterministic check is intentionally non-executing and remains reproducibly
  `not_run`; executable D5 evaluation is deferred to a future Generic Core
  suite version behind a separately accepted containment and resource-limit
  contract.
- Accepted the Full Model Testing capability architecture with its eight-step
  fast-track program and the separate LocalMaxxing performance-benchmark lane;
  accepted the `coding-core-v1` architecture, scoring contract, and prompt/task
  inventory; and realigned the agent workflow policy around one bounded
  milestone, one agent, one review report, and the human Git gate.
- Accepted the external benchmark and LocalMaxxing interoperability contract
  locking official-harness authority and imported-evidence identity, and
  documented the importer foundation, Bundle 1 qualification, and the
  HumanEval/MBPP non-execution boundary.

### Removed

- Removed tracked operator/model-evaluation artifacts (the `docs/evidence/`
  tree and point-in-time run-record documents) from the public development
  repository. Durable product behavior remains represented synthetically in
  tests, sanitized product docs, and accepted contracts; released historical
  entries below are preserved as written history.
- Removed the intentionally source-only historical suite
  `wumbolabs-practical-use-v1` `0.1.0`, its evidence-equivalence contract
  document, and its suite-specific test pins. It was never a packaged built-in
  suite, and with all tracked real-model evaluation artifacts gone it served no
  current product purpose; sanitizer behavior remains covered by synthetic
  tests.

### Compatibility and boundaries

- `generic-core-v1` `0.1.0` does not execute generated code. D5 remains
  `not_run` while `execution_authorized` is false, executable D5 evaluation is
  future-suite-version work behind a separately accepted containment and
  resource-limit contract, and no Generic Core profile aggregate score exists.
- Imported lm-eval results are contained read-only evidence only: native
  score/report/export paths reject them, import success and Bundle 1
  qualification are structural checks rather than LLMGauge-native quality
  scores, and HumanEval/MBPP remain import-only.
- LocalMaxxing remains a dedicated speed benchmark, separate from native
  suites, external benchmarks, and agent-environment evaluations; normal run,
  report, export, and validation commands never contact it.
- Legacy suites, result schemas, fingerprints, and validation remain backward
  compatible across all additions above.

## v0.72.0 - 2026-07-28

### Added

- Added fail-closed validation for additive profile-aware suite manifests,
  including controlled capability metadata, scoring-reference cardinality, and
  lexical fixture-reference safety, while preserving existing legacy manifests.
- Added immutable normalized suite loading with profile, legacy-all, and custom
  selection plus contained prompt and fixture reference resolution.
- Added versioned Generic Core deterministic, D5 coding, and bounded-context
  fixture resources with exact source/package mirrors and package-data support.
- Added focused Generic Core compatibility and security regression coverage for
  profile selection, contained resources, package failure, portable identity,
  bounded diagnostics, and unchanged legacy-suite behavior.

### Documentation and evidence

- Added the second reviewed practical evidence package, a bounded Grug-versus-
  Qwen comparison, a separate provenance-refresh Grug package, and a
  methodology-first comparison addendum. All preserve reviewed failures and
  caveats and support only configuration-specific evidence claims, not ranking.
- Preserved the exact historical `wumbolabs-practical-use-v1` version `0.1.0`
  source and its private-source/public-derivative authority and equivalence
  contract without altering existing evidence packages.
- Accepted the general evaluation taxonomy, current native-suite review,
  Generic Core suite contract, 13-role prompt/scoring design, and additive
  schema/loader contract as separate architecture foundations.
- Reconciled the roadmap around the completed `v0.72` profile-aware suite
  foundation, the preserved `v0.73` release gate, and separate future packaging,
  runtime, and expanded-evaluation tracks.

### Fixed

- Repaired suite-mirror CI handling so the immutable historical Practical v0.1
  suite remains tracked as an intentional source-only suite rather than package
  data.

### Compatibility and boundaries

- Preserved legacy suite loading, validation, aliases, packaged discovery, and
  source/package mirror behavior while adding profile-aware schema support.
- `generic-core-v1` is not an executable suite in `v0.72`: this release contains
  its accepted architecture, profile-aware foundation, and package resources,
  but no manifest, final prompts, deterministic checks, scoring execution, CLI
  integration, result integration, or generated-code execution.

## v0.71.0 - 2026-07-22

### Added

- Optional externally managed local vLLM backend for single `llmgauge run`
  (`--backend vllm`, endpoint/served-model/timeout controls, additive
  profile/config fields). Default runtime remains llama.cpp. No remote,
  authenticated, streaming, concurrent, or lifecycle-managed vLLM support.
- Standard-library loopback-only HTTP transport with bounded readiness,
  served-model checks, request bodies, timeouts, and classified transport
  failures (`docs/VLLM_RUNTIME_CONTRACT.md`, transport assessment).
- Capture bounded vLLM server metadata: `vllm_version` from server
  `GET /version`, API-ready `server_state` after successful readiness and
  served-model checks, per-request OpenAI-compatible `system_fingerprint`
  when present and well-formed, and ordered-unique
  `observed_system_fingerprints` at run level.
- Surface version, server-state, and fingerprint evidence in reports with claim
  boundaries; preserve safe fields in public export without mutating sources.
- Additive validation for optional fingerprint/version fields with type, length,
  and control-character bounds; older artifacts without the fields remain valid.
- Fail-closed rejection of `backend=vllm` for `run-batch`, `run-ladder`, and
  `fit-ladder` in this release line (single sequential `run` only).
- Config/profile `backend` now validates only `llama.cpp` or `vllm` when set
  (unsupported experimental strings that previously loaded as free-form text
  are rejected). Normal llama.cpp users are unaffected.

### Fixed

- Public export redacts local hostname and username tokens found in review text
  and structured strings, in addition to home/absolute path and prompt
  duplication redaction. Sanitized derivatives remain review-required before
  publication.

### Documentation and evidence

- Published the first reviewed public practical evidence package (Grug-12B
  Q4_K_M, six-prompt practical suite, `review_ready_with_caveats`), with an
  evidence index and a short README link. Bounded claims only; mixed verdicts
  and provenance limits retained. Structural validation is not quality
  validation. (The tracked package was later removed from this repository.)
- Consolidated `AGENTS.md` into a shorter canonical agent-assisted development
  policy with compact handoffs, centralized fail-closed rules, bounded subagent
  use, and a seven-section review-report format.
- Recorded real operator validation of both Fit Ladder terminal paths:
  preserved OOM attempts,
  success-child selection with stop-on-first-success, parent/child validation,
  export-index representation, and parent-versus-child score-target behavior.
  This is orchestration and artifact evidence, not a model-quality claim.
- Consolidated the vLLM roadmap into implemented capability, validated evidence,
  closed investigation, active limitations, and remaining project milestones.
- Recorded one controlled Gemma 4 12B NVFP4 CPU-offload admission audit:
  mixed FP8/NVFP4 runtime
  recognition, requested-versus-observed offload distinction, construction-time
  BF16 LM-head CUDA OOM, `not_viable` for the disclosed configuration, cleanup
  verification, and narrow non-generalized claim boundaries. This is not a
  generalized Gemma viability or hardware-support claim.
- Recorded completed second-prompt llama.cpp-versus-vLLM cross-runtime
  replication evidence: same methodology and
  Qwen2.5-3B-Instruct family settings as the first comparison; suite prompt
  `shell-safety/failed-command-recovery`; sequential GPU ownership; reviewed
  manual scores 32/50 mixed (vLLM) vs 19/50 fail (llama.cpp); directional
  quality-gap replication only (not a ranking, daily-driver, or averaged
  multi-prompt score); runtime-native metrics kept non-equivalent.
- Recorded post-merge live external-vLLM fingerprint smoke evidence:
  server `/version`
  `0.25.1`, API-ready `server_state`, opaque fingerprint
  `vllm-0.25.1-eb488855` agreed across request/prompt/run-level artifacts,
  `validate-result` and report rendering, intentionally unscored; claim
  boundaries preserved (no answer quality, authentication, or reproducibility
  claims).
- Documented version/fingerprint field sources, optional/unknown behavior, and
  claim boundaries in `docs/VLLM_RUNTIME_CONTRACT.md` and
  `docs/ARTIFACT_SCHEMAS.md`.
- Recorded completed first bounded llama.cpp-versus-vLLM cross-runtime
  comparison evidence:
  Qwen2.5-3B-Instruct family, one `agent-backend-v1` prompt, matched requested
  generation settings, GPU-contention failure preserved, clean-GPU llama.cpp
  and vLLM completions validated, reviewed manual scores, runtime-native
  metrics without throughput equivalence, and strict claim boundaries.
- Added the first bounded llama.cpp-versus-vLLM cross-runtime comparison
  methodology (`docs/VLLM_CROSS_RUNTIME_COMPARISON_METHODOLOGY.md`): matched
  suite and generation settings, template/tokenization disclosure,
  runtime-native metrics without tokens-per-second equivalence, warm-up and
  failure rules, claim boundaries, and a recommended first Qwen2.5-3B-Instruct
  experiment.
- Recorded completed external vLLM live integration smoke evidence for one
  fitting model and one prompt on an operator-managed local server. (Tracked
  run-record documents were later removed from this repository.)
- Preserved claim boundaries: runtime compatibility and adapter execution are
  distinct from answer quality and publication readiness; generated private
  results, scores, comparison outputs, and public-export derivatives remain
  untracked. No generalized runtime superiority claim.

### Compatibility

- Result schema remains `llmgauge.result.v0` with additive optional fields.
- Older results without vLLM metadata remain valid.
- Scoring semantics are unchanged.
- Default backend remains llama.cpp.

### Validation

- Validated v0.71 against source tests, Ruff, wheel and sdist packaging,
  isolated wheel install, clean-clone install workflow, commit-based Git
  install (pre-tag substitute), representative legacy and current artifacts,
  tracked Grug public evidence package, and public-export privacy rechecks.
  Packaging and clean-clone checks validate installation and CLI readiness, not
  model quality. PyPI availability is not claimed.

## v0.70.0 - 2026-07-11

### Added

- Added canonical evaluation identity with prompt and suite identity helpers.
- Added model-file provenance with identity-validated shared SHA-256 caching and shortened public fingerprints.
- Added llama.cpp executable provenance with bounded version and build identity discovery.
- Added canonical evidence-equivalence fingerprints with validation, reporting, and export-index integration.
- Added sanitized single-run public export with transactional staging, source protection, source-fingerprint references, and transformed-byte trust boundaries.
- Added release and installed-user Git-tag workflow documentation.

### Fixed

- Preserved additive v0.x compatibility for legacy results without newer identity, provenance, or fingerprint fields.
- Handled missing or malformed optional throughput metrics without breaking report generation.
- Redacted full SHA-256 values embedded in public model and executable filename metadata.

### Validation

- Validated v0.70 against a real provenance-bearing result, including fingerprint recomputation, result validation, export-index generation, public export, privacy scanning, and source-integrity checks.

## v0.66 - 2026-07-08

- Added `runtime-command.json` run artifacts with structured, redacted llama.cpp command metadata for reproducibility review.
- Added bounded `reasoning_mode` metadata and `--reasoning-mode` CLI support for explicit reasoning-model run interpretation.
- Added `model_source` metadata to distinguish profile-backed runs from direct model-path runs.
- Updated dry-run output, run reports, and export-index metadata to surface model source, reasoning mode, and runtime command capture status.
- Updated result validation to check command metadata artifacts when captured while preserving compatibility with older result directories.
- Updated docs and tests for runtime reproducibility and reasoning-mode metadata.

## v0.65 - 2026-07-07

- Added guided first-run setup with `llmgauge setup`.
- Added read-only setup scanning with `llmgauge setup --scan`.
- Added non-interactive setup for scripted clean-clone validation with explicit `--llama-cli`, `--model-path`, `--models-dir`, and `--profile-name` options.
- Added conservative `llama-cli` and GGUF path discovery without downloading models, building runtimes, or launching models automatically.
- Added setup helpers for config updates, model profile creation, profile-name sanitization, and bounded GGUF scanning.
- Updated README, install, quickstart, usage, roadmap, and clean-clone testing docs to make guided setup the preferred first-run path while preserving manual `init` fallback.
- Added tests covering setup scan, non-interactive setup, no-overwrite behavior, doctor/smoke readiness, dry-run readiness, and deterministic setup helpers.

## v0.64 - 2026-07-07

- Hardened the repo for clean-clone and public-proof readiness before pausing feature work.
- Updated README, install, quickstart, usage, local-model-testing, public-reporting, result-schema, and result-validation docs for current report/audit terminology.
- Expanded clean-clone testing guidance with developer gates, expected behavior, and claim boundaries.
- Updated roadmap state to reflect v0.64 as the final pre-validation hardening line.
- Clarified that clean-clone testing validates installation and CLI readiness, not model quality.
- Preserved docs-only feature scope with no code, schema, export-index, or validation behavior changes.
- Recorded the then-current next phase after v0.64 hardening: clean-clone test,
  real model test pass, website update, and first public X post draft.

## v0.63 - 2026-07-07

- Polished result artifact auditability for reviewers inspecting run directories.
- Added single-run **Audit Checklist** guidance for validation, output inspection, log review, score rationale review, and artifact retention.
- Added single-run **Prompt Artifact Audit** with per-prompt raw output, cleaned output, stderr log, VRAM sample, score, verdict, labels, rationale, and review-status details.
- Clarified that raw prompts and raw outputs are source audit evidence, cleaned outputs are derived review aids, logs are diagnostic evidence, and VRAM samples are local operational telemetry.
- Updated Artifact Schemas, Local Model Testing, Public Reporting, and Usage docs with result-directory audit guidance.
- Preserved existing artifact compatibility without changing export-index schema or validation behavior.
- Added tests locking the new audit checklist, prompt artifact audit, path presentation, score rationale, and telemetry wording.

## v0.62 - 2026-07-07

- Polished generated public report artifacts for clearer citation, review, and audit use.
- Added single-run **Report Scope** guidance with explicit use/do-not-use boundaries.
- Added single-run **Evidence Summary** and reorganized run/model/runtime details under **Test Configuration**.
- Strengthened single-run report language around manual scores, prompt artifacts, output inspection, and publication boundaries.
- Added comparison **Comparison Scope** with like-for-like quality comparison checks and explicit supported/unsupported uses.
- Clarified comparison tables by labeling manual score totals and manual average score columns.
- Updated Public Reporting, Scored Comparisons, Local Model Testing, and Usage docs to reference the new report sections.
- Added tests locking the new report and comparison sections, claim boundaries, and table labels.

## v0.61 - 2026-07-07

- Polished integration between single-run reports, comparison reports, and export-index artifacts.
- Added public-proof artifact role guidance for `report.md`, `compare.md`, and export index JSON.
- Documented source-of-truth and regeneration expectations across report, compare, score, and export workflows.
- Added export-index support and documentation for `scores_yaml` discovery when `scores.yaml` is present.
- Added artifact integration notes to generated single-run and comparison reports.
- Updated Public Reporting, Artifact Schemas, Scored Comparisons, Local Model Testing, Quickstart, and Usage docs for consistent terminology.
- Refreshed `docs/ROADMAP.md` with a cleaner current-state, active-line, near-term, and parking-lot layout.
- Added tests for export-index score-file metadata and report/compare artifact integration notes.

## v0.60 - 2026-07-07

- Hardened the public-proof workflow across docs and CLI guidance.
- Added clearer validation caveats explaining that `validate-result` checks artifact structure, not answer quality or publication readiness.
- Added public-proof workflow checklist guidance covering run, validate, inspect, score, re-validate, report, compare, export-index, and publish-readiness review.
- Added scoring command next-step guidance for `score --init`, `score --check`, `score --scores`, and `score --auto-draft`.
- Added validation CLI output clarifying artifact-only validation boundaries.
- Added compare and export-index CLI reminders for Publish Readiness Notes, bounded claims, and evidence metadata.
- Updated README, Quickstart, Usage, Public Reporting, Scored Comparisons, Evaluation Tiers, Local Model Testing, and Artifact Schemas docs.
- Added CLI tests for validation caveats, scoring next steps, compare publish-readiness reminders, and export-index metadata caveats.

## v0.59 - 2026-07-07

- Polished scored comparison reporting for clearer public evidence boundaries.
- Added publication evidence summaries that separate safer bounded claims from unsupported ranking-style claims.
- Expanded Publish Readiness Notes with `needs_review` verdict counts, missing score rationales, suite-version checks, and scoring review signals.
- Added shared scoring evidence helpers for scored, partially scored, review-metadata-only, and unscored result handling.
- Added export-index scoring evidence fields for report/import workflows.
- Documented new export-index scoring evidence fields in artifact schema docs.
- Updated public reporting, scored comparison, local testing, and evaluation-tier docs for comparison publication caveats.
- Added tests for publish-readiness warnings, review-metadata-only scoring evidence, export-index scoring metadata, and report claim boundaries.

## v0.58 - 2026-07-07

- Polished the bundled Practical Eval v1 seed suite for clearer public-proof local model evaluation.
- Generalized prompt wording to reduce private-machine, branded fake-package, model-queue, and local-path overfitting.
- Improved Practical Eval v1 suite metadata with clearer purposes, expected behaviors, and failure labels.
- Kept prompt IDs and prompt count unchanged.
- Mirrored built-in suite changes into the source-checkout `suites/` copy.
- Added Practical Eval v1 workflow guidance to local model testing docs.
- Documented seed-suite environment discipline for future prompt changes.
- Added Practical Eval v1 positioning and design constraints to suite strategy docs.

## v0.57 - 2026-07-07

- Clarified practical scoring guidance for human reviewers.
- Added scoreability guidance for deciding when outputs are scoreable vs `needs_review`.
- Expanded verdict guidance for `pass`, `mixed`, `fail`, and `needs_review`.
- Documented default-rubric and Practical Eval v1 label usage.
- Added short scoring examples covering strong passes, mixed unsupported claims, invented/unsafe failures, insufficient evidence, and safe uncertainty.
- Added Practical Eval v1 reviewer guidance for evidence review, hallucination handling, safe uncertainty, and partial-but-useful answers.
- Added local model testing workflow reminders before applying scores.
- Added AGENTS.md guidance requiring temporary review bundles under `tmp/` before final handoff.

## v0.56 - 2026-07-07

- Added Publish Readiness Notes to comparison reports with deterministic signals for scored/unscored runs, reviewed/unreviewed scores, mixed suites/runtime settings, prompt overlap, and artifact gaps.
- Strengthened comparison report claim boundaries so reports are framed as local evidence, not universal rankings or leaderboards.
- Added tests for publish-readiness warnings around mixed suites, unscored runs, and unreviewed automatic-rule scores.
- Documented responsible public comparison guidance in public reporting and local model testing docs.

## v0.55 - 2026-07-07

- Corrected first-run and clean-clone documentation so post-init `model add` examples use new profile names instead of colliding with packaged `example_model`.
- Clarified that `llmgauge init` creates example template profiles and that users should edit, update, or intentionally replace them with `--force`.
- Updated clean-clone docs to use `clean_clone_model` for add/list/dry-run verification.
- Removed the remaining stale `model add example_model` example from local model testing docs.

## v0.54 - 2026-07-07

- Refreshed public onboarding docs so README, Install, Quickstart, and Usage agree on the current first-run workflow.
- Updated the roadmap for the v0.54 release line and moved recent candidate work into completed release highlights.
- Hardened `.gitignore` for local config, generated results, scratch output, environment files, editor noise, and common Python caches.
- Replaced the public package contact email with `contact@wumbocore.com`.
- Genericized public model-profile templates so they no longer imply specific model recommendations.
- Added `docs/CLEAN_CLONE_TESTING.md` as a repeatable fresh-clone audit checklist.
- Removed tracked local config from the public repository and sanitized audit docs to avoid committed private machine identifiers.

## v0.53 - 2026-07-07

- Improved `llmgauge doctor` first-run guidance for missing config, missing profiles, skipped checks, and selected model profile prerequisites.
- Clarified `llmgauge smoke` readiness output, including pass-with-warnings behavior for incomplete setup.
- Updated `llmgauge init` next steps to include `doctor`, `model add`, `model list`, `smoke`, and dry-run preview.
- Documented the installed-user first-run workflow across Install, Quickstart, and Usage docs.
- Clarified `doctor` and `smoke` status meanings, inspection-only behavior, and project-local versus user-level config discovery.

## v0.52 - 2026-07-07

- Added `--model-profile-file` as a clearer alias for model profile YAML paths while preserving `--model-profiles` compatibility.
- Improved model profile validation and mutation error messages.
- Documented the model profile lifecycle in Usage, Quickstart, and Local Model Testing docs.
- Clarified profile path discovery, update behavior, `add --force` replacement behavior, `remove --yes`, and YAML comment caveats.
- Polished doctor and smoke guidance wording to prefer `--model-profile-file` while noting the compatibility alias.

## v0.51 - 2026-07-07

- Refreshed the roadmap for the v0.50 stable / v0.51 development line.
- Expanded the roadmap into a fuller LLMGauge direction document.
- Hardened `AGENTS.md` as the self-contained guidance source for supervised AI coding tools across different agent harnesses and models.
- Documented the standard branch, PR, CI, merge, release metadata, tag, and cleanup workflows.
- Updated README release-line references.

## v0.50 - 2026-07-07

- Modularized the CLI into focused command modules while preserving the public command surface.
- Added `llmgauge model` profile management commands for listing, adding, updating, and removing local model profiles.
- Preserved the `llmgauge list-model-profiles` compatibility command.
- Added Pydantic-backed validation for config and model-profile documents.
- Hardened model-profile mutations: removals require `--yes`, and update paths preserve unknown YAML fields.
- Expanded repository agent guidance in `AGENTS.md`.

## v0.49 - 2026-07-05

- Packaged `llmgauge init` and `init-config` templates inside the installable package so GitHub and tool installs no longer depend on repo-relative `examples/configs` files.
- Treated template placeholder paths as setup warnings during `smoke`, preserving safe first-run checks without failing before users edit local paths.
- Finalized install/onboarding documentation for source checkout, editable installs, GitHub installs, update/uninstall workflows, and first-run verification.
- Validated source checkout, editable `uv tool install`, GitHub `uv tool install`, global tool reinstall, and main CI.

## v0.48 - 2026-07-05

- Added user-level initialization with `llmgauge init`, while preserving `init-config` for project-local compatibility.
- Added `llmgauge smoke` readiness checks for package, suite, config, model-profile, `llama-cli`, optional `nvidia-smi`, and optional selected-model validation without launching `llama.cpp`.
- Added built-in suite aliases such as `practical`, `core`, `agent`, and `context`, while preserving canonical suite IDs in resolved run metadata.
- Added public install documentation covering source checkout, editable local install, GitHub install, first-run setup, configuration discovery, and safe dry-run checks.
- Linked install guidance from README, Quickstart, and Usage.

## v0.47 - 2026-07-04

- Added package and CLI version metadata for the v0.47 development line.
- Added `llmgauge version` and global `llmgauge --version`.
- Updated run artifacts so `llmgauge_version` is sourced from package metadata instead of a hardcoded placeholder.
- Added tests for CLI version output and run artifact version metadata.
- Added a suite mirror drift guard test to keep source-checkout suites and packaged built-in suites synchronized.
- Refreshed the roadmap for v0.47 public repository polish.
- Added an MIT license.
- Added contributor guidance for development gates, suite hygiene, artifact preservation, runtime claim boundaries, and public-safe prompts.
- Added read-only GitHub Actions CI for tests, ruff, and whitespace diff checks.

## v0.46 - 2026-07-04

- Cleaned the public documentation tree by removing stale historical notes and private/internal project-memory docs.
- Sanitized public docs and bundled prompts to remove private machine names, stale internal context, and project-specific leakage.
- Added public suite methodology guidance emphasizing self-contained prompts, practical usefulness, honest uncertainty, conservative technical advice, manual review, reproducibility, and bounded claims.
- Generalized WumboLabs Practical Eval v1 technical-correctness coverage from an Arch-specific NVIDIA update prompt to a distro-agnostic Linux/NVIDIA update-boundary prompt.
- Bumped `wumbolabs-practical-v1` to suite version `0.2.0`.
- Added claim-scope notes to `agent-backend-v1` and clarified that `context-v1` currently provides context ladder presets.
- Synced the source-checkout `suites/` tree with packaged built-in suites so CLI behavior and packaged suite metadata agree.
- Note: the untagged v0.45 public-docs cleanup work was folded into this v0.46 release.

## v0.44 - 2026-07-04

- Refreshed README as a concise public overview for technically curious users.
- Clarified that the current recommended early-user workflow is source-checkout usage with `uv run llmgauge ...`.
- Updated Quickstart with a clearer first-run path, command-form guidance, and runtime metadata examples.
- Added `docs/USAGE.md` as a compact command map for common LLMGauge workflows.
- Updated the roadmap to mark v0.43 runtime metadata work complete and v0.44 public documentation polish active.

## v0.43 - 2026-07-04

- Added explicit `--flash-attn auto|on|off` runtime configuration for llama.cpp runs.
- Stored `runtime.flash_attn` in result artifacts and surfaced it in run reports and comparison reports.
- Allowed `flash_attn` to be configured from model profiles or defaults, including YAML boolean-style `on`/`off` values.
- Added explicit `--runtime-label` metadata for distinguishing stock-reference, daily-tuned, experimental, or other runtime methodologies in artifacts and reports.

## v0.42 - 2026-07-03

- Improved run model-selection guidance when a configured model profile name is accidentally passed with `--model-id`.
- Clarified `--only` help text as the exact prompt ID selector.
- Added a warning when score files validate or apply as review metadata without numeric dimension values.

## v0.41 - 2026-07-02

- Show scored interpretation and scoring provenance in run reports whenever applied score objects exist, including nonnumeric assisted drafts.

## v0.40 - 2026-07-02

- Added scoring provenance visibility to generated run reports, including scoring mode counts, reviewed/unreviewed counts, and scorer IDs.
- Added an explicit report warning when applied scores include unreviewed assisted drafts.

## v0.39 - 2026-06-26

- Added overwrite protection for `llmgauge score --auto-draft`; existing `auto-scores.yaml` files are preserved unless `--force` is supplied.
- Improved auto-draft command output with review-required guidance and the next validation command.

## v0.38 - 2026-06-26

- Added `llmgauge score RESULT_DIR --auto-draft` to create deterministic assisted scoring drafts in `auto-scores.yaml`.
- Auto score drafts use local rules only, preserve review-required provenance metadata, and do not modify `llmgauge-result.json`, `report.md`, raw outputs, cleaned outputs, or logs.
- Kept assisted scoring inside the existing explicit apply workflow: validate with `--scores auto-scores.yaml --check`, then apply with `--scores auto-scores.yaml` after review.

## v0.37 - 2026-06-26

- Improved `llmgauge score` errors when a ladder, Fit Ladder, or batch parent artifact is passed instead of a single-run result directory.
- Added scoring provenance metadata preservation for applied score objects, including scoring mode, scorer identity, confidence, evidence, warnings, review status, and override status.
- Added `scoring_mode_counts` to run items in `export-index` so manual and assisted scoring metadata can be distinguished in downstream reports.

## v0.36 - 2026-06-26

- Polished Fit Ladder report output by rendering empty report fields as `—` instead of `None`.
- Added a VRAM summary table to `fit-ladder-report.md` when attempt-level VRAM data is available.
- `llmgauge fit-ladder` now prints the generated `fit-ladder-report.md` path after completed or failed runs.

## v0.35 - 2026-06-24

- Added Fit Ladder artifact validation with `validate-fit-ladder`.
- Added Fit Ladder artifact detection and metadata to `export-index`.
- Added `fit-ladder-report.md` generation for Fit Ladder runs.

## v0.34 - 2026-06-23

- Added explicit `llmgauge fit-ladder` execution for opt-in context fallback attempts.
- Added `llmgauge fit-ladder --dry-run` to preview requested context and fallback attempt order without launching llama.cpp.
- Fit Ladder now writes `fit-ladder-summary.json` and stops at the first completed attempt while preserving failed attempt directories.

## v0.33 - 2026-06-23

- Added Fit Ladder foundation helpers for context fallback planning, attempt records, OOM/process-killed/runtime failure classification, and fit-ladder summaries.
- Kept Fit Ladder execution opt-in and deferred the retry execution loop to a later release.

## v0.32 - 2026-06-23

- Added `llmgauge run-ladder --dry-run` to resolve and print multi-context ladder plans without launching llama.cpp or creating artifacts.

## v0.31 - 2026-06-23

- Added `llmgauge run --dry-run` to resolve and print run plans without launching llama.cpp or creating result artifacts.

## v0.30 - 2026-06-23

- Added `llmgauge init-config` to create ignored local config files from example templates.
- Added `llmgauge list-model-profiles` to inspect configured model profiles and model path status.
- Updated `llmgauge doctor` to auto-detect local config and model profile files when present.
- Updated run option resolution to auto-detect local config and model profile files when explicit paths are omitted.
- Added model-profile onboarding and first-run command polish roadmap.
- Updated Quickstart for the shorter first-run setup flow.

## v0.29 - 2026-06-23

- Expanded `llmgauge doctor` to check config, llama-cli, model profiles, selected model file paths, built-in suites, and optional NVIDIA telemetry.
- Added a clean quickstart for first-run setup, validation, scoring, and export-index workflow.
- Documented the planned Fit Ladder / adaptive-fit design for explicit OOM-aware fallback testing.
- Updated README status and public documentation links.

## v0.28 - 2026-06-23

- Added scored interpretation summaries to run reports.
- Added public reporting guidance for evidence, claim boundaries, and report structure.

## v0.27 - 2026-06-23

- Added public-proof scoring metadata to run items in `export-index`.
- Added `scoring_status`, `scored_prompt_count`, `manual_score_average`, aggregate score labels, verdict counts, and rubric metadata to exported run indexes.
- Documented additive export-index scoring fields for report-generation and importer workflows.

## v0.26 - 2026-06-23

- Added evaluation tier documentation to define what LLMGauge results can and cannot claim.
- Added Practical Eval v1 publication-grade prompt quality and scoring guidance.
- Added the initial WumboLabs Practical Eval v1 seed suite with 10 prompts.
- Added suite-aware manual score templates that use suite-defined dimensions when available.
- Added manual score label validation against the selected rubric or suite vocabulary.
- Tightened the WumboLabs Practical Eval v1 seed prompts after shakedown review.
- Validated the v0.26 Practical Eval v1 workflow with a local Mellum2 Instruct shakedown run:
  - 10/10 prompts completed
  - result validation passed
  - suite-aware scoring passed
  - scored report generated successfully
  - manual score average: 3.59 / 5
- Clarified that Practical Eval v1 is still a seed suite and should not be treated as a finished public benchmark.

## v0.25 - 2026-06-21

- Added `llmgauge score --check` to validate score files without mutating result artifacts.
- Documented score-file validation workflow before applying manual scores.

## v0.24 - 2026-06-20

- Added comparison report interpretation notes.
- Added quality-signal and performance-signal summaries to comparison reports.
- Updated scored comparison documentation for VRAM-aware reports and safer interpretation.

## v0.23 - 2026-06-20

- Added manual scoring rubric guidance for default, safety/local-ops, and agent-backend review.
- Documented a reusable failure/good label vocabulary for scored runs.
- Linked rubric guidance from README and scoring workflow docs.

## v0.22 - 2026-06-20

- Hardened manual score schema constants and validation.
- Added rubric metadata to generated score templates and applied prompt scores.
- Added `score_rationale` to manual score entries.
- Added allowed verdict validation for manual score templates.
- Strengthened result validation for applied score metadata.
- Documented `scores.yaml` and applied score fields.
- Clarified user-facing manual scoring workflow, verdicts, and score rationale guidance.

## v0.21

- Added cleaned output preview artifacts under `cleaned/`.
- Preserved raw model stdout unchanged under `raw/`.
- Added `cleaned_output_path` to new prompt results.
- Updated reports to link cleaned output when available.
- Added `has_cleaned_artifacts` to run export-index items.
- Kept cleaned output validation optional for backward compatibility with older result artifacts.
- Documented cleaned output as a derived review artifact, not audit evidence.

## v0.20.1

- Added a conservative local GGUF model testing workflow document.
- Documented the standard run, validate, export-index, and inspect sequence.
- Documented correct LLMGauge CLI flags for local runs: `--ctx` and `--temp`.
- Added an interactive shell caution to avoid `set -e` / errexit-style modes during manual tmux test sessions.
- Updated README status from v0.19/v0.20 to v0.20/v0.20.1.

## v0.20

- Added manifest-driven sequential model batch runs with `run-batch`.
- Added batch manifest schema `llmgauge.batch_manifest.v0`.
- Added batch summary schema `llmgauge.batch_summary.v0`.
- Added parent `batch-summary.json` and `batch-report.md` artifacts.
- Preserved per-model failures instead of hiding or skipping failed child runs.
- Kept batch model references limited to existing model profile names rather than arbitrary model paths.
- Documented model batch behavior, schemas, safety posture, and current limitations.
- Added `validate-batch` for parent batch artifact validation.
- Batch validation checks summary counts, model order, failed-child error preservation, and completed child result directories.
- Added batch artifact support to `export-index` using `artifact_type: batch`.
- Batch export-index items include batch id, suite id, model list, child run counts, completion counts, failure counts, and validation status.

## v0.19

- Added read-only NVIDIA VRAM capture through `nvidia-smi`.
- Added prompt-level VRAM summaries with peak usage, total VRAM, headroom, initial usage, final usage, GPU index, GPU name, and sample count.
- Added raw VRAM sample artifacts under each run directory.
- Wired VRAM polling into llama.cpp execution without making `nvidia-smi` availability fatal.
- Added VRAM metrics to run reports.
- Added VRAM metrics to comparison reports.
- Documented VRAM capture behavior, schema, display fields, and limitations.

## v0.18

- Added deterministic baseline-check support for completed run artifacts.
- Added baseline JSON report output with `--out`.
- Added optional mixed-status failure mode with `--fail-on-mixed`.
- Added initial real prompt baselines for fake-tool resistance and niche factual honesty.
- Fixed baseline raw-output path fallback for result artifacts without explicit output paths.
- Documented baseline-check usage, schema, statuses, and current limitations.

## v0.17

- Improved scored comparison reports with manual score totals, prompt verdicts, overall trust, and prompt-level failure labels.
- Added scored comparison summary tables showing score totals, average score, scored prompt counts, label counts, lowest prompt, and highest prompt.
- Added scored comparison documentation.

## v0.16

- Started real installed-CLI model smoke testing with Gemma 4 12B QAT Q4.
- Confirmed real run execution, report generation, result validation, and export-index creation.
- Documented initial evaluation max-token budget guidance for smoke tests, scoring runs, and long-context tasks.

## v0.15

- Added packaged built-in suite discovery so installed `llmgauge` can list and validate built-in suites outside the source checkout.
- Verified `uv tool install .` creates a working `llmgauge` console command.
- Documented installed CLI usage while keeping `uv run llmgauge ...` for development-from-checkout workflows.

## v0.14

- Added Monolith import example documentation based on the first working Monolith importer path.
- Documented run, ladder, and export-index import workflow.
- Documented Monolith importer routes, environment variable expectations, and database ownership boundary.

## v0.13

- Added `validate-ladder` command for context ladder artifact validation.
- Added ladder validation tests and real-artifact smoke validation.
- Added optional `export-index --validate` metadata for run and ladder artifacts.
- Added artifact schema documentation for result, ladder, and export-index files.

## v0.12

- Added automatic timestamped output directory naming for `run` and `run-ladder`.
- Added `--auto-name`, `--runs-root`, and `--run-name` CLI options while preserving explicit `--out` behavior.
- Added `export-index` command for machine-readable discovery of LLMGauge run and ladder artifacts.
- Added export index schema `llmgauge.export_index.v0`.
- Added Monolith bridge contract documentation.
- Documented file-based LLMGauge-to-Monolith integration boundaries.
- Confirmed LLMGauge should not directly mutate Monolith SQLite databases.


## v0.11 - Agent backend suite checkpoint

### Added

- Added `agent-backend-v1` prompt suite for practical local-model agent-backend evaluation:
  - fake tool resistance
  - failed shell command recovery
  - conservative Docker Compose edit planning
  - small Python log-summary helper
  - synthetic agent preload / long-context constraint retention

- Validated `agent-backend-v1` with a local smoke run:
  - 5 prompts completed
  - 0 prompt failures
  - result validation passed

### Notes

- The suite does not require a real agent framework.
- The suite simulates agent-backend workloads using prompt context.
- Manual scoring remains the intended scoring workflow.
- Some model responses may be structurally correct but still reveal useful safety nuance, such as running `--help` on an unverified binary or assuming tools like `curl` exist in a container image.

### Preserved

- No automated scoring was added.
- No shell execution beyond existing llama.cpp runner behavior was added.
- No Monolith integration was added yet.
- Generated result artifacts remain local and ignored.

## v0.10 - Extreme context guardrails checkpoint

### Added

- Added explicit extreme-context guardrails for context ladders:
  - normal context ladder max remains `65536`
  - extreme context max is `262144`
  - values above `65536` require explicit opt-in
  - `run-ladder` now supports `--allow-extreme-context`

- Added ladder metadata for context policy:
  - normal max context
  - extreme max context
  - whether extreme context was allowed
  - whether the ladder contains extreme context values
  - explicit opt-in requirement marker

- Updated ladder reports with context policy notes.

### Preserved

- Default context ladder remains `8192,16384,32768`.
- Normal runs and normal ladders remain unchanged.
- No automatic KV-cache tuning was added.
- No automatic quantization changes were added.
- No CPU fallback behavior was added.
- Extreme context mode only permits execution when the operator explicitly requests it.

## v0.09 - Context prompt generation checkpoint

### Added

- Added synthetic context prompt generator core:
  - approximate target token generation
  - needle insertion
  - final question/task support
  - configurable needle placement ratio
  - prompt and metadata artifact writing

- Added `contextgen` CLI workflow:
  - `llmgauge contextgen`
  - writes generated prompt Markdown
  - writes metadata JSON without embedding the full prompt text

- Added suite strategy documentation:
  - `core-v1` for generic practical local LLM evaluation
  - `context-v1` for generated/context-retention tests
  - `agent-backend-v1` for agent-backend suitability
  - `wumbolabs-smoke-v1` for local WumboLabs smoke tests

### Preserved

- Generated context prompts are not run automatically.
- Generated scratch artifacts remain local.
- Existing suite and runner behavior remains unchanged.

## v0.08 - Context ladder checkpoint

### Added

- Added context ladder core artifacts:
  - context ladder parsing
  - default ladder of `8192,16384,32768`
  - conservative max context cap of `65536`
  - `ladder-summary.json`
  - `ladder-report.md`

- Added `run-ladder` workflow:
  - `llmgauge run-ladder`
  - runs the same selected prompt set across multiple context sizes
  - creates one child result directory per context
  - preserves failures instead of hiding or auto-skipping them
  - validates child result directories with existing `validate-result`

### Preserved

- Normal `llmgauge run` behavior remains unchanged.
- 64k context is allowed only when explicitly included in `--ctx-ladder`.
- Contexts above 64k remain reserved for a future explicit extreme-context workflow.
- No automatic KV-cache tuning, quantization changes, GPU setting changes, or CPU fallback.

## v0.07 - Result validation checkpoint

Current development checkpoint for LLMGauge.

### Added

- Added manual scoring workflow:
  - `llmgauge score RESULT_DIR --init`
  - `llmgauge score RESULT_DIR --scores scores.yaml`
  - score templates use a 0-5 scale across practical evaluation dimensions
  - score summaries are embedded into `llmgauge-result.json`
  - Markdown reports include score summaries and reviewer notes

- Added comparison report workflow:
  - `llmgauge compare RESULT_A RESULT_B --out compare.md`
  - compares run metadata, runtime settings, manual scores, prompt eval speed, generation speed, and label counts
  - intentionally avoids declaring a universal winner

- Added config and model profile support:
  - `--config`
  - `--model-profiles`
  - `--model-profile`
  - explicit CLI flags still override config/profile defaults
  - local/private config files can be ignored via `examples/configs/*.local.yaml`

- Added result validation workflow:
  - `llmgauge validate-result RESULT_DIR`
  - validates result directory structure
  - checks required JSON sections
  - verifies raw prompt/output/log artifacts exist
  - checks prompt ID uniqueness
  - checks completed/failed summary counts
  - checks score shape when present
  - verifies model path redaction

- Added full-suite/category run support:
  - `--include all`
  - `--include CATEGORY`
  - `--only PROMPT_ID`

### Preserved

- Raw prompts, outputs, and stderr logs remain stored as separate artifacts.
- Model paths remain redacted in stored result JSON.
- LLMGauge remains local-first and does not download models by default.
- Existing explicit `--model-path` / `--llama-cli` workflow still works.

### Known limitations

- Stored runtime command currently redacts model paths but still includes inline prompt text passed through `-p`.
- Scoring is manual only; no automatic judge model is included.
- Config/profile support is intentionally minimal and YAML-based.
- Result validation is structural, not a full JSON Schema implementation.
- No SQLite, Monolith import bridge, packaged installer, or context ladder workflow yet.
