# Human-guided execution

Human-guided steps let you copy a prompt into any external chat or tool, then bring its response back for validation. The framework does not call that external model. Use synthetic data and Mock mode when trying this flow.

## CLI

Create a run with `--mode human_guided` (or set a step's execution mode), then wait until its status is `waiting_human` with reason `execute_step` or `research`.

```sh
multiagent run --project "Guided demo" --objective "Draft a sample post" --topic "Synthetic topic" --mode human_guided
multiagent human-next RUN_ID --out prompt.txt
multiagent human-next RUN_ID --prompt-only
multiagent human-check RUN_ID --file response.json
multiagent human-submit RUN_ID --file response.json --provider external_chat --model example-model --prompt-used-file prompt.txt --notes "Reviewed locally"
```

`human-check` reports `ok`, the expected `contract`, and `problems` with a `path` and `message` for each invalid field. It does not submit or persist the response. Use `--file -` with `human-check`, `human-submit`, or `research-submit` to read standard input. For external research, `multiagent research-submit RUN_ID --file -` defaults to provider `human_web`.

A response belongs to one step. If another window may move the run on while you prepare yours, name that step as `human-next` shows it, with `--step STEP_ID --attempt N`: the response is then refused if the run is on another step or attempt, instead of being saved there.

## HTTP API

`GET /api/v1/runs/{run_id}/human-next` returns the exact `prompt`, `expected_contract`, its separate `expected_schema` JSON Schema, and `request_path` relative to the runtime's data directory. The path identifies the saved request Markdown file. It is never an absolute local path.

```sh
curl http://localhost:8000/api/v1/runs/RUN_ID/human-next
curl -X POST http://localhost:8000/api/v1/runs/RUN_ID/human-check -H 'Content-Type: application/json' -d '{"raw_response":"{\"field\":\"value\"}"}'
curl -X POST http://localhost:8000/api/v1/runs/RUN_ID/human-submit -H 'Content-Type: application/json' -d '{"raw_response":"{\"field\":\"value\"}","provider":"external_chat","model":"example-model","prompt_used":"The prompt sent","notes":"Reviewed locally"}'
```

`POST /api/v1/runs/{run_id}/research-submit` accepts the same body and defaults `provider` to `human_web`. Both submission routes use the same validation and persistence, and both take the optional `step_id` and `attempt` that `human-next` returns, to refuse the response when the run is on another step or attempt. The GUI always sends them. A stale run or attempt returns HTTP 409 with `code=invalid_state` and `details.reason=not_waiting`.

## Operator GUI

Open `/gui/`, select the waiting run, copy its prompt, and paste the external response. The screen reads `GET /gui/api/runs/{run_id}/human-next`, checks with `POST /gui/api/runs/{run_id}/human-check`, and submits with `POST /gui/api/runs/{run_id}/human-submit`; these routes require the GUI's local token. Enter the provider and optional model. The optional **Prompt used** field records edits to the prompt; when empty, the prompt shown for the step is saved. **Notes** record any context about the response. **Validate without submitting** shows field-level problems and leaves the run untouched. **Submit response** validates and records the answer, then advances the run.

An accepted submission stores the raw response, normalized output, provider, model, `prompt_used`, and `notes` with the human step. An invalid submission records the raw response and a rejection event so it can be diagnosed. A validation-only check writes neither.

## External step output

Use external output when a run waits for a `human_guided` step (`execute_step` or `research`) or at a review checkpoint. Supply a JSON object matching the step contract. Preview validates it and any evidence without changing run events, artifacts, or state. The preview expires after `EXTERNAL_PREVIEW_TTL_SECONDS` (900 by default). Confirmation requires the preview ID and an actor beginning with `user:`. A review confirmation creates a new attempt and leaves it waiting for the normal review decision.

```sh
multiagent external-output preview RUN_ID --output output.json --evidence screenshot.png
multiagent external-output confirm RUN_ID PREVIEW_ID --actor user:operator
```

The API uses `POST /api/v1/runs/{run_id}/external-output/preview` with `{"output": {...}, "evidence": [{"name": "screenshot.png", "content_base64": "..."}], "actor": "user:operator", "channel": "api"}`. Confirm with `POST /api/v1/runs/{run_id}/external-output/confirm` and `{"preview_id": "...", "actor": "user:operator", "channel": "api"}`. Evidence is stored as untrusted data; it is never interpreted or included in a prompt. Allowed types are PNG, JPEG, WebP, MP4, WebM, WAV, MP3, OGG, FLAC, M4A, UTF-8 text, JSON, and JSON Lines. `EXTERNAL_EVIDENCE_MAX_FILE_BYTES` and `EXTERNAL_EVIDENCE_MAX_TOTAL_BYTES` bound uploads. Confirmation adds each evidence file, a SHA-256 manifest, and a receipt to the run's artifacts.

The GUI has the same flow in the run detail («Salida externa»): preview, confirm, and receipt (see [GUI](GUI.md)).

## Using a web AI subscription

A web AI subscription can serve a human-guided step without an API key. Examples are a chat app, a notebook tool that answers from your own sources, or an image, video, or music studio, such as the apps included in a Google AI Pro plan. The framework prepares the prompt, you run it in the web tool by hand, and you bring the result back. The framework never calls or automates that tool.

1. Copy the prompt from `human-next` or from the waiting run in the GUI. When the step expects a JSON object, ask the tool to answer with that object only. Check the answer with `human-check` before you submit it.
2. Submit a text answer with `human-submit`, or with `research-submit` for a research step. Name the web tool as the provider and, when you know it, the model.
3. Bring generated images (PNG, JPEG, WebP), videos (MP4, WebM), or audio (WAV, MP3, OGG, FLAC, M4A) back as evidence through external output.

Before you paste anything into a web tool:

- Keep the data of a `sensitive` or `local_only` area, or of a `local_only` office, out of it. Use a local model for that work.
- Check the tool's activity, history, or training settings. A consumer web tool may keep or review what you paste unless you turn that off.
- Use the web interface by hand. Its terms may forbid scripted use, and the framework does not script it.
- Keep provenance marks on generated media, such as SynthID or C2PA metadata. Label altered content where you publish it.
- Read the tool's commercial-use terms before you deliver its output to a client.

Plans, credits, and limits change. Check them on the provider's own pages.
