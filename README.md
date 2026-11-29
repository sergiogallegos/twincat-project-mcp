# twincat-project-mcp

Inspect a saved Beckhoff TwinCAT 3 project from Codex, Claude Code or another local stdio MCP client. Open a system or PLC project to see which files it includes, which references could be resolved and the SHA-256 of each file and of the project manifest. The Python 3.12+ reader runs without XAE, an ADS route or a PLC.

## First read

From this checkout, use uv to install the locked development environment and exercise the actual stdio server with the bundled synthetic program.

```sh
uv sync --locked
uv run twincat-project-mcp-doctor
```

Expect a PASS with the hash of `MAIN.TcPOU`. To check your own input, pass `--project /absolute/path/to/MAIN.TcPOU`. Compare its reported digest with `Get-FileHash -Algorithm SHA256` on Windows or `sha256sum` on Linux.

Configure your client's stdio launcher with the absolute path to `.venv/Scripts/twincat-project-mcp.exe` on Windows or `.venv/bin/twincat-project-mcp` on Linux. The server captures its inputs at startup. Restart it to inspect a new saved revision.

```json
{
  "mcpServers": {
    "twincat-project": {
      "command": "C:/path/to/twincat-project-mcp/.venv/Scripts/twincat-project-mcp.exe",
      "args": ["--project", "C:/path/to/MAIN.TcPOU"]
    }
  }
}
```

This is the JSON form for clients using `mcpServers`. For Codex, register the same executable and arguments with `codex mcp add twincat-project -- <executable> --project <absolute-file>`. Ask “Where is `ready` declared and which line sets it?” when using the bundled example.

## Inspect a project

Pass a saved system or PLC project to the same launcher. To verify a project before opening your MCP client, run the doctor against it.

```sh
uv run twincat-project-mcp-doctor --project /checkout/plc/Cell.tsproj
```

References resolve relative to the declaring file. By default, capture stays inside the entry file’s directory. If the project intentionally includes a sibling folder, pass `--root /checkout` to authorize the common parent. The doctor reports the entry hash, manifest hash, captured file count and unresolved reference count. In your client, ask “Which files contributed to this snapshot, and which references could you not resolve?”

| Tool | Result |
| --- | --- |
| `get_capabilities` | Supported formats, scope and whether a comparison input was selected. |
| `get_project` | Entry identity, object kind, visible sections and direct references. For project entries, includes the manifest hash and counts of captured files and unresolved references. |
| `list_inventory` | For project entries, page through `files`, `references` or `diagnostics`. Each page identifies its manifest. |
| `read_object` | A line window in the top-level declaration or ST implementation, with its file hash and any clipped line numbers. |
| `search_project` | Case-insensitive literal matching in those sections, with one-based line numbers, excerpts and a truncation flag. |
| `compare_projects` | Enabled by `--compare-project <second-file>`. Returns both file hashes and the fields that changed in the supported projection. |

From a `.tsproj`, capture follows explicit PLC project paths. From each `.plcproj`, it follows literal, unconditional compile items for `.TcPOU`, `.TcGVL`, `.TcDUT`, `.TcTTO` and `.TcIO`. The last two contribute raw bytes. Missing members, unhandled imports and conditional compile items appear in diagnostics. The manifest covers these reference forms. System I/O configuration and split XTI branches need additional reader support. For line search or a comparison preview, select the individual source files. Cross-file lookup and comparison are on the [task board](docs/agents/board.md).

Capture accepts local regular files up to 2 MiB each, 32 MiB and 2,048 files in total. It rejects DTDs and links, and compares two captures before serving a session. Restart the server after a save to inspect the new revision. Requested source excerpts are visible to the MCP client you choose.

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
