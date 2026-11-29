# Isolated XAE build diagnostics

**TC-023 remains open for a compiler run on an isolated Windows worker.** The offline rehearsal verified that a disposable project copy matched the selected bytes and that a build receipt could be checked against the retained request. The engineering PC has a route to the physical CX. No designated offline XAE worker was available, so the trial produced no XAE compiler diagnostics.

## Windows rehearsal

On 29 November 2026, the checkout-side qualification helper used the installed source-server wheel to stage the public CartonCell solution at revision `172b616`. It copied the solution and all 17 files in the project manifest, including the explicitly referenced TMC. The staged graph had zero missing references. Recapturing the original and staged inputs produced these SHA-256 digests. [Qualification helper](../tools/xae_qualification.py)

| Evidence | SHA-256 |
| --- | --- |
| `CartonCell.tsproj` project manifest | `b0996c9c9e36f7de6d636e141b0696bb64f3981be065bcff059af5ce32802895` |
| `CartonCell.sln` exact bytes | `3b899c51e700a27ee589fb62c5e1b4b673ddecd76514e69f974d77665a39e353` |
| Solution and saved sources, excluding generated TMC | `b92371e9992e5579ede88e74d2540b2f1de03e443f101fd4ae8c89c36d7d4e4f` |

The installed 64-bit System Manager DLL in `Build_4026.28` reported product version `3.1.4026.28`. The 64-bit XAE Shell executable reported `17.0.0.0`. The request selected XAE `3.1.4026.28` and configuration `Release|TwinCAT RT (x64)`. The active engineering version still needs to be observed inside the build process. TwinCAT Remote Manager supports selecting the XAE version on a DTE instance. [Beckhoff Remote Manager](https://infosys.beckhoff.com/content/1033/tc3_automationinterface/2507904267.html)

## Reproducing the input and receipt checks

### Paired compiler inputs

The installed-wheel rehearsal also produced two separate requests for the same XAE version and configuration. Both staged trees contained the solution and 17 project files, with zero missing references. Comparing every staged file by relative path and SHA-256 identified one changed byte. The error case removes the closing parenthesis from `Cell.RunScan();` on implementation line 1 of `CartonPLC/MAIN.TcPOU`. Recapturing the original checkout after staging reproduced its initial hashes.

| Case | Project manifest SHA-256 | Expected compiler observation |
| --- | --- | --- |
| Baseline | `b0996c9c9e36f7de6d636e141b0696bb64f3981be065bcff059af5ce32802895` | Successful build of the reviewed CartonCell inputs |
| Deliberate syntax error | `5854d282b00aad6ceae644c96e66f6a4f8505a259485644d4c3540579ac96250` | Compiler error attributable to the call in MAIN |

To reproduce the pair, prepare the baseline as shown below. Copy its staged `source/` to a separate input directory, delete the single ASCII `)` from the call while preserving the file encoding and line endings, then run `prepare` on that copy. Retain both input directories and both requests. Verify each worker receipt against its own input and request. The diagnostic text, native location and outcome remain pending for both runs.

### Preparing and verifying a packet

From the repository root, run the helper with the project’s Python environment. Select a reviewed single-system-project solution and an existing output directory outside its source tree.

```powershell
uv run python tools/xae_qualification.py prepare --project C:/fixture/Cell.tsproj --solution C:/fixture/Cell.sln --output C:/scratch --xae-version 3.1.4026.28 --configuration 'Release|TwinCAT RT (x64)'
```

The returned directory contains `source/` and `request.json`. Retain the original request on the caller side. The `measure` subcommand takes `--project` and `--solution` and reports the hashes of the files at those paths. The input scope is the selected solution and supported manifest references. Installed libraries and compiler components are additional build inputs.

For the compiler trial, supply only the disposable source and a copy of the request to a disconnected, credential-isolated guest. In a fresh XAE instance, record the staged input measurement, active Remote Manager version, solution configuration and platform. Build the selected project, collect the current build output and error list, and record the saved-source measurement again. Preserve native diagnostic locations as reported. The worker receipt records the run ID, pre-build inputs, active version and configuration, producer, outcome, post-build saved-source digest and digest of the exact log bytes. The caller checks the returned artifacts with the retained request. [Receipt fields](../tools/xae_qualification.py) · [Beckhoff compilation interface](https://infosys.beckhoff.com/content/1033/tc3_automationinterface/21842451979.html) · [Build output and error list](https://infosys.beckhoff.com/content/1033/tc3_automationinterface/21842703115.html)

```powershell
uv run python tools/xae_qualification.py verify --project C:/fixture/Cell.tsproj --solution C:/fixture/Cell.sln --request C:/retained/request.json --receipt C:/returned/receipt.json --log C:/returned/build.log
```

Verification checks consistency with a trusted worker’s report. Synthetic tests exercised a compiler-error receipt and rejected substitutions of the run, project, solution, active version, configuration, producer and log bytes. Keep the compiler trial pending until a known-good project and a deliberate ST error both return attributable XAE output, the original sources verify after each run, and an external timeout demonstrably closes the owned worker. [Qualification tests](../tests/test_xae_qualification.py)
