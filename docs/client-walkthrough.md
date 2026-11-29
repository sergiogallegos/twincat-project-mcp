# Inspect a saved project from an MCP client

The bundled `PermissiveCell` has Packaging and Transfer PLCs. Each has a `MAIN` program and a `Signals` global variable list. Both declare a start permissive, and each PLC computes it differently. The example is synthetic and intended for offline inspection.

## Install and check the wheel

From this checkout with Python 3.12+ and uv, build the wheel and install it into a fresh environment. Use the following commands in Windows PowerShell.

```powershell
uv build --wheel
uv venv .venv-example --python 3.12
$wheel = (Get-Item dist/twincat_project_mcp-0.1.0a1-py3-none-any.whl).FullName
uv pip install --python .venv-example/Scripts/python.exe $wheel
$server = (Get-Item .venv-example/Scripts/twincat-project-mcp.exe).FullName
& .venv-example/Scripts/twincat-project-mcp-doctor.exe
```

Use these commands on Linux.

```sh
uv build --wheel
uv venv .venv-example --python 3.12
uv pip install --python .venv-example/bin/python dist/twincat_project_mcp-0.1.0a1-py3-none-any.whl
server="$(pwd)/.venv-example/bin/twincat-project-mcp"
.venv-example/bin/twincat-project-mcp-doctor
```

The default doctor launches a child over stdio and verifies both source excerpts against manifest `a08b012b49e6fd9b08b0d5284e8bd8dd49c1a50a31820f029507399c30870b40`. Installation may fetch dependencies. Once installed, this probe works with network access disabled.

## Connect a client

The following commands use the `server` variable set above. Run the command for your client from the workspace where you intend to ask the question.

| Client | Register the installed executable | Check registration | Remove after testing |
| --- | --- | --- | --- |
| Codex CLI | `codex mcp add twincat-example -- "$server" --example` | `codex mcp get twincat-example` | `codex mcp remove twincat-example` |
| Claude Code | `claude mcp add --scope local --transport stdio twincat-example -- "$server" --example` | `claude mcp get twincat-example` | `claude mcp remove --scope local twincat-example` |

Start a new client session and use the prompt below. Registration alone checks configuration. A successful call should include saved-source evidence. For a real project, register the same launcher with `--project <absolute-path-to-.tsproj-or-.plcproj>`. [OpenAI MCP configuration](https://developers.openai.com/codex/mcp/) · [Claude Code stdio configuration](https://code.claude.com/docs/en/mcp)

## Ask the same question in both clients

> Use the TwinCAT MCP to inspect the saved project. In the packaging PLC, where is the start permissive declared, and which condition sets it? Cite the relative files, sections and line numbers. Identify any missing evidence.

| Evidence | Expected result |
| --- | --- |
| Owning PLC | `Packaging/Packaging.plcproj` |
| Declaration | `Packaging/Signals.TcGVL`, declaration line 3, `StartPermissive : BOOL;` |
| Assignment | `Packaging/MAIN.TcPOU`, implementation line 2, `Signals.StartPermissive := Signals.CartonPresent AND Signals.ConveyorReady;` |
| Assignment file SHA-256 | `8c293d5a87aa49487b022d672a354035f503f68e19f908d5ad2a76b419bc30e1` |

**For agents.** Use `get_project` for the snapshot, then `list_inventory` with `kind="projects"` for the owning PLC path. Search for the literal `StartPermissive` with that PLC filter. Pass each hit’s object ID, section, line and snapshot hash to `read_object`. Cite the section-relative line and file hash. Inspect `diagnostics` when references are unresolved and `coverage` when a body was skipped.

**Check incomplete evidence.** Copy the sample directory to a disposable location, leaving out `Packaging/MAIN.TcPOU`. Register the copied `Cell.tsproj` with `--project` and restart the client session. Repeat the same question. The Packaging declaration remains visible, and the missing compile item appears in diagnostics. The condition for Packaging is now unknown. Transfer’s assignment belongs to a different PLC. [Example sources](../src/twincat_project_mcp/samples/PermissiveCell)

**Safety and freshness.** The stdio reader works on saved files inside the selected root. A source expression describes the saved logic. A current Boolean value requires a separate runtime observation. The client receives excerpts and may send them to its model provider. Choose a checkout appropriate for that client and restart the server to capture a new revision.

## Client verification

The Windows checks on 28 November 2026 used the installed Python 3.12 wheel, an empty client working directory and a temporary stdio configuration. The clients were given the same question. No PLC was required.

| Client | Complete example | Missing Packaging implementation |
| --- | --- | --- |
| Codex CLI 0.172.0 | Passed. Its MCP calls found and read Packaging declaration line 3 and implementation line 2. | Passed. It cited declaration line 3, identified the missing compile item and reported the assignment condition as unknown. |
| Claude Code 2.1.195 | Pending. The CLI reported that sign-in was required before answering. | Pending. |
