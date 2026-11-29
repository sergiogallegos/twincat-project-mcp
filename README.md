# twincat-project-mcp

Inspect a saved Beckhoff TwinCAT 3 project from Codex, Claude Code or another local stdio MCP client. Open a system or PLC project to see which files it includes, which references could be resolved and the SHA-256 of each file and of the project manifest. The Python 3.12+ reader runs without XAE, an ADS route or a PLC.

## Quick start for coding agents

Use Python 3.12+ and uv. Clone the repository if needed, then run these commands from its root. The default installation is sufficient for offline work.

```sh
git clone https://github.com/sergiogallegos/twincat-project-mcp.git
cd twincat-project-mcp
```

```sh
uv sync --locked --no-dev
uv run --no-sync twincat-project-mcp-doctor --json
```

Exit code zero with `ok: true` and `example_verified: true` means the installed server found and read both Packaging source lines. The result includes the package version and the seven-file snapshot’s hash. Omit `--json` for human-readable output. To verify a real input, pass `--project <absolute-path>` and inspect the reference counts.

Configure your client's stdio launcher with the absolute path to `.venv/Scripts/twincat-project-mcp.exe` on Windows or `.venv/bin/twincat-project-mcp` on Linux. The server captures its inputs at startup. Restart it to inspect a new saved revision.

```json
{
  "mcpServers": {
    "twincat-project": {
      "command": "C:/path/to/twincat-project-mcp/.venv/Scripts/twincat-project-mcp.exe",
      "args": ["--example"]
    }
  }
}
```

Ask **“In the packaging PLC, where is the start permissive declared, and which condition sets it?”** For your own checkout, replace `--example` with `--project` and the absolute entry path. The walkthrough covers wheel installation, Codex and Claude Code registration, expected evidence, and how to recognize an incomplete answer. [Client and agent walkthrough](docs/client-walkthrough.md)

## Inspect a project

Pass a saved system or PLC project to the same launcher. To verify a project before opening your MCP client, run the doctor against it.

```sh
uv run twincat-project-mcp-doctor --project /checkout/plc/Cell.tsproj
```

By default, capture stays inside the entry file’s directory. If the project includes a sibling folder, pass `--root /checkout` to authorize the common parent. The doctor reports the entry hash, manifest hash, captured file count and unresolved reference count.

| Tool | Result |
| --- | --- |
| `get_capabilities` | Supported formats, scope and whether a comparison input was selected. |
| `get_project` | Entry identity, object kind, visible sections and direct references. For project entries, includes the manifest hash and counts of captured files and unresolved references. |
| `list_inventory` | Page through files, references, diagnostics, projects, instances, tasks, libraries, objects or coverage notes. Each page identifies its manifest. |
| `read_object` | For project entries, pass the object ID from a search or inventory result. Returns the requested section lines, owning PLC, file hash and locator. For a single source file, select its top-level section directly. |
| `search_project` | Paged literal search in captured declarations and ST bodies. Filter by PLC path, object kind or section. Each project hit identifies its owner, object, file hash and one-based section line. |
| `compare_projects` | Compares the two inputs selected at launch. For two projects, reports file hashes, membership changes, source differences and coverage for each revision. Single-file comparisons return the entry hashes and changed fields. |

From a `.tsproj`, capture follows explicit PLC project paths and recognized split PLC descriptors. For example, a PLC project with `File="Cell.xti"` resolves under `_Config/PLC`. Its `PrjFilePath` resolves relative to that XTI. From each `.plcproj`, capture follows literal, unconditional compile items for POUs, GVLs, DUTs, PLC tasks and interfaces. Task inventory distinguishes system tasks, PLC tasks and their saved program calls. Library rows show saved references and placeholder resolutions.

For example, from the demo system project, call `search_project` with the following arguments to find uses of the status buffer in method bodies.

```json
{"request":{"query":"StatusBuffer[","plc":"CartonPLC/CartonPLC.plcproj","kind":"Method","section":"implementation","limit":5}}
```

To continue, repeat the request with the returned `next_cursor` in `request.cursor`. The query and filters must match. You can change the page size (1–100). A null cursor marks the last page. On an empty project search, `searched_objects` counts objects eligible under the filters. The unresolved-reference and coverage counts describe the entire capture. Use `list_inventory` with `diagnostics` or `coverage` to inspect those gaps.

Check `isError` before interpreting a tool response. An inspection failure carries `error.code`, `hint`, `retryable` and the selected source identity in both structured content and JSON text. After `invalid_cursor`, reuse the original query or start a new search. After `snapshot_mismatch`, repeat the lookup on the current snapshot. For a project `read_object`, pass the hit’s `object_id` and optional `snapshot_sha256` to verify the revision.

### Compare two saved revisions

Launch the server with `--project /baseline/Cell.tsproj --compare-project /candidate/Cell.tsproj` and call `compare_projects` with `{}`. Both inputs can also be PLC projects. Check `same_snapshot` for manifest equality. The existing `same_bytes` and `changed_fields` fields describe the entry files, which can stay identical after a POU edit.

Each changed declaration cites its owning PLC, relative file, XML locator and source hash. Source objects match by PLC, file and the sequence of enclosing object kinds and names. Reordering uniquely named methods preserves the match. Renames and moves can appear as one-sided observations. Duplicate identities in changed files carry `ambiguous_identity`. Check each side’s coverage for missing references and unsupported bodies before interpreting a one-sided result as a removal.

For each changed declaration or ST section of a matched object, the preview trims identical leading and trailing lines and returns the one-based start and full span length on each side. Separate edits can share a span. Each excerpt includes up to six lines of 256 characters each. A zero-length span marks an insertion point. Each evidence list reports its total. To continue, pass the returned `next_offset` in `request.offset`, optionally setting `request.limit` from 1 to 20.

### Try the public CartonPLC demo

Open `plc/CartonCell.tsproj` and ask **“Where is the status array declared, where does the heartbeat advance, and where is the array published?”** In revision `172b616`, the declaration is on line 5 of the `GVL_HMI` declaration. In the `PublishStatus` method, implementation line 13 advances word 9 and line 17 publishes the array. These are section-relative lines. The links open the corresponding XML lines. Starting at `plc/CartonPLC/CartonPLC.plcproj` yields the same three source locations. [Public demo repository](https://github.com/sergiogallegos/demo-twincat) · [Status declaration](https://github.com/sergiogallegos/demo-twincat/blob/172b616/plc/CartonPLC/GVL_HMI.TcGVL#L8) · [Heartbeat and publication](https://github.com/sergiogallegos/demo-twincat/blob/172b616/plc/CartonPLC/FB_CartonCell.TcPOU#L308-L312)

Capture accepts local regular files up to 2 MiB each, 32 MiB and 2,048 files in total. It rejects DTDs and links, and compares two captures before serving a session. Restart the server after a save to inspect the new revision. Requested source excerpts are visible to the MCP client you choose.

## Optional ADS observer

On a Windows engineering PC with an existing TwinCAT route, run `uv sync --locked --extra ads`. Add `.venv/Scripts/twincat-ads-observer.exe` as a separate stdio server in your MCP client. Use the executable’s absolute path and replace the example Net ID, runtime port and symbol with the ones you intend to inspect.

```json
{
  "command": "C:/checkout/twincat-project-mcp/.venv/Scripts/twincat-ads-observer.exe",
  "args": ["--net-id", "192.0.2.9.1.1", "--port", "851", "--allow-symbol", "MAIN.Status"]
}
```

If a Windows stdio client reports `local_setup` at `load_library` and pyads imports in the engineering shell, check `$env:TWINCAT3DIR` in that shell. Pass its value as `TWINCAT3DIR` in the observer's launch environment. On the tested host, pyads 3.6.0 used this path to locate the native ADS library.

Call `get_observer_config` with `{}` to check the target and allowlist locally. Repeat `--allow-symbol` at launch for each permitted ASCII name, up to 64. Omit it for device diagnostics alone. Call `inspect_symbol_type` with `{"symbol":"MAIN.Status"}` to request its declared type and storage size in bytes. The lookup uses the configured route and returns the target, symbol and UTC observation time. Names match exactly, including case. The live MCP tools share a limit of one active tool call and one start per second, with a five-second timeout per ADS service request.

Call `read_symbols` with `{"symbols":["MAIN.Status"]}` to read one to four allowed names in order. The observer checks every name before contacting ADS. For each symbol it fetches fresh metadata, then checks the layout and reported byte size before requesting the value. Supported scalar types are BOOL, SINT, USINT, BYTE, INT, UINT, WORD, DINT, UDINT, DWORD, LINT, ULINT, LWORD, REAL and LREAL. One-dimensional fixed DINT arrays return values in PLC index order. The limit is 1,024 bytes per symbol (256 DINTs), which includes the demo’s 106-element, 424-byte status block. For LINT, ULINT and LWORD, the client’s JSON parser must preserve 64-bit integers to display the full range. [ADS symbol metadata fields](https://pyads.readthedocs.io/en/latest/_modules/pyads/structs.html#SAdsSymbolEntry)

Each `samples` entry carries the target, name, type and size when available, UTC observation time, value, quality and any error. A successful read has `good` quality. A failed read returns `unavailable` with a null value. A valid value followed by a cleanup failure returns `uncertain` with the error. These sequential reads have individual timestamps. Inspect every entry for partial failures. When every entry has an error, MCP sets `isError` and preserves the entries in the structured result.

Call `watch_symbol` with `{"symbol":"MAIN.Status","sample_count":5,"interval_ms":1000}` for five timestamped polls of one allowed name. These are the default count and interval. The server allows 1–10 polls, waits at least 1,000 ms after each completed poll, and enforces a 30-second deadline. Set `duration_ms` for a shorter deadline. The requested intervals must fit within it. The watch returns one report at completion. Check `stop_reason` for `sample_count`, `duration_limit` or `response_limit`. The serialized MCP tool result is capped at 32 KiB across its text and structured representations. If a poll would exceed that budget, `omitted_poll_started_at` identifies it.

Each poll records its UTC start time and the named-read evidence. `fresh` marks a successful first, changed or recovered reading. `unchanged` means two consecutive successful polls returned the same layout and value. A failed read leaves the current value null. `stale` points to an earlier reliable reading via `last_good_at`. A poll marked `missing` has no applicable reading. An invalidated symbol or incompatible layout clears the comparison history. `uncertain` preserves a value whose cleanup failed. Cancellation, stdin closure and the deadline stop subsequent reads. An in-flight native call can finish and release its handle while the observer keeps other ADS work blocked.

Call `get_device_info` with `{}` for the addressed ADS service’s name, version, revision and build. Call `get_device_state` with `{}` for the ADS state code, its label when recognized, and the device-specific state word. Each result carries the configured target and UTC observation time. A missing reply leaves `value` null. Diagnostic failures return `isError` and include the operation, failing stage, error kind and native ADS code when available. [ADS state definitions](https://github.com/Beckhoff/ADS/blob/master/AdsLib/standalone/AdsDef.h) · [Beckhoff return codes](https://infosys.beckhoff.com/content/1033/tcadscommon/374277003.html)

To check both services from the command line, explicitly select the live probe and target.

```sh
twincat-ads-observer --live-doctor --net-id <six-octet-net-id> --port <runtime-port>
```

The live doctor makes one device-info request and one state request and prints a single JSON report. Exit code 0 means both checks succeeded, including when the service reports STOP. Exit code 1 means a check failed and the report retains any successful observation. Exit code 2 indicates invalid CLI usage. Use `twincat-project-mcp-doctor --json` for the offline project check.

## Optional physical CX check

On a Windows engineering PC with the TwinCAT ADS library and an existing route to a CX running the CartonPLC demo, install the extra and explicitly select the target. In XAE, **SYSTEM → Routes** lists remote AMS Net IDs. Use the PLC instance’s AMS port. The demo uses 851.

```sh
uv sync --locked --extra ads
uv run --no-sync twincat-carton-probe --net-id <six-octet-net-id> --port 851
```

This separate CLI reads only `GVL_HMI.Status`. It checks the declared 106-DINT array, transfer length and signature 51003 before reporting two host-timestamped state and heartbeat samples. An unchanged heartbeat is reported as observed. PLC writes, subscriptions and route creation are outside the probe. [Physical bench result](docs/bench-verification.md)

## Development

```sh
uv run ruff format --check .
uv run ruff check .
uv run pyright
uv run pytest
uv build --wheel
```

CI tests the built wheel on Windows and Linux with Python 3.12 and 3.13. The automated tests use synthetic data and local stdio. [Architecture and design](docs/architecture.md) · [Peer feature analysis](docs/feature-inventory.md) · [Contributor rules](AGENTS.md)
