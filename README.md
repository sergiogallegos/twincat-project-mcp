# twincat-project-mcp

Inspect a saved Beckhoff TwinCAT 3 file from Codex, Claude Code or another MCP client that supports local stdio. Each inspection identifies the selected file by its SHA-256. The Python 3.12+ core runs without XAE, an ADS route or a PLC.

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

## What the scaffold supports

| Tool | Result |
| --- | --- |
| `get_capabilities` | Supported formats, scope and whether a comparison input was selected. |
| `get_project` | Selected file identity, object kind, visible sections, direct reference count and first 100 references. |
| `read_object` | A line window in the top-level declaration or ST implementation, with its file hash and any clipped line numbers. |
| `search_project` | Case-insensitive literal matching in those sections, with one-based line numbers, excerpts and a truncation flag. |
| `compare_projects` | Enabled by `--compare-project <second-file>`. Returns both file hashes and the fields that changed in the supported projection. |

For `.TcPOU`, `.TcGVL` and `.TcDUT`, select the actual object file to read its text. For `.tsproj` and `.plcproj`, the scaffold inventories direct PLC project and compile references, respectively. These references are saved declarations. Conditional items are unevaluated. Search and comparison cover the selected files only. Nested POU members, graphical bodies, split XTI references and a recursive project-wide manifest are on the [task board](docs/agents/board.md).

The reader accepts local regular files up to 2 MiB, rejects DTDs and links, and performs no project builds, source writes or network lookups. Requested source excerpts are visible to the MCP client you choose.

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
