# Kingdom Bundled Starter Vision-LM (`SmolVLM2-2.2B-Instruct`)

**Status:** Proposed for v1.3.0 (PR #302)
**Default model:** `HuggingFaceTB/SmolVLM2-2.2B-Instruct` (`Q4_K_M`, **Apache 2.0**)
**Runtime:** Bundled `llama.cpp` `llama-server` sidecar bound strictly to loopback `127.0.0.1`
**Goal:** Work out of the box with images, OCR/document reading, smoke testing, and scoped computer use on **2–4 GB RAM** machines — with zero Ollama install, zero extra download, and zero API key.

## 1. Why `SmolVLM2-2.2B-Instruct` (Q4_K_M)
- **Permissive license:** Apache 2.0 allows bundling and commercial redistribution inside Kingdom installers. Avoid bundling `Qwen2.5-VL-3B-Instruct`, which uses the more restrictive Qwen Research License Agreement.
- **Right-sized footprint:** ~1.0–1.2 GB GGUF weights (`Q4_K_M`) plus vision projector (`mmproj`) fits a 4 GB RAM baseline when context size is capped (`-c 2048` / `-c 4096`).
- **Multimodal out of the box:** Reads screenshots, UI dialogs, error logs, receipts, and charts directly on CPU (GPU-accelerated automatically when available).

## 2. Two Installer Tracks
- **Full Offline Installer (`kingdom-offline`):** Bundles `llama-server` + `SmolVLM2-2.2B-Instruct Q4_K_M` + `mmproj` inside the app resources folder. Works offline immediately after install.
- **Standard Light Installer (`kingdom-lite`):** Keeps the desktop download small; downloads the exact same verified manifest on first run with SHA-256 verification and automatic retry.

## 3. Keeping Long Computer-Use Sessions Inside 2–4 GB RAM
1. **Tier 1 — Bounded KV Window (RAM):** Keep only the last 8–12 turns plus the active screenshot digest in `llama-server` (`--ctx-size 2048`).
2. **Tier 2 — Episodic Summaries (SQLite WAL `FULL`):** Compress older turns into durable summary rows before dropping them from RAM.
3. **Tier 3 — Pinned Facts & Preferences (SQLite WAL `FULL`):** Always inject pinned user preferences, Knight roles, and Zero-Trust constraints into whichever model is active.

## 4. Swap-Anytime Model Contract
Kingdom talks to the bundled `llama-server` through the standard local OpenAI-compatible chat-completions interface on `127.0.0.1` port `18080` — the same interface used for Ollama, LM Studio, or custom endpoints. Users can trade `SmolVLM2-2.2B-Instruct` for any stronger model anytime without losing tasks, receipts, or persistent memory.

## 5. Security Boundaries
- Bind `llama-server` strictly to `127.0.0.1` (never `0.0.0.0`).
- Verify SHA-256 checksums of bundled/downloaded weights and `llama-server` binary before launch.
- Model output never grants execution authority — all filesystem writes, process runs, and scoped computer-use actions remain gated by Kingdom's lease, capability allowlist, and Zero-Trust approval UI (`[Y] Allow Once`, `[N] Deny`, `[Shift+Y] Trust`).
