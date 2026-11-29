# TC-024 · Identifying a blocking permissive input

On the synthetic Transfer station, `MAIN.Transfer.DriveReady` was **false** at **20:36:34.765719 UTC on 29 November 2026**. The other operand, `MAIN.Transfer.MaterialPresent`, was true. The saved assignment is `CanStart := MaterialPresent AND DriveReady;` in `Cell.plcproj`, file `FB_Station.TcPOU`, implementation line 1. The independent fixture panel also indicated that Transfer could not start. [Saved function block](../tests/fixtures/permissive-instances/FB_Station.TcPOU) · [Panel and deployment record](../tests/fixtures/permissive-instances/bench.json)

| Selected instance and case | Input observations | Conclusion from the sampled inputs | Independent panel output |
| --- | --- | --- | --- |
| Feed, both available | Material present, drive ready | True | True |
| Transfer, both available | Material present, drive unready | False because the drive was unready | False |
| Transfer, drive read times out | Material present, drive readiness unknown | Unknown | False |
| Transfer, material read times out | Material unknown, drive unready | False from the observed drive input alone | False |
| Transfer, saved revision differs or deployed revision is unknown | No operand reads issued | Source attribution unavailable | False |

The installed source server located `Feed` and `Transfer` on declaration lines 3 and 4 of `MAIN.TcPOU` (SHA-256 `bef6d5283dfec09b9909761d69c2512142533d4d330e5452f11e74f4cd5a13ff`). The shared assignment in `FB_Station.TcPOU` had file SHA-256 `db288757af07cdd773aa61e1aee9064f284b71ed9f4fed3015c135d7690f165a`. The selected project snapshot was `a9eee1678fb45b7ec089770d10e105e41ddee90c7a935cc49be5fff8888293f2`. Changing the saved assignment from AND to OR changed that snapshot while preserving both symbol names. The evaluation checked it against a separately pinned synthetic deployment record before requesting values.

The observer’s `read_symbols` tool read the two allowlisted BOOL names for the selected instance through a synthetic ADS adapter. A timed-out operand retained its own timestamp and native error `0x745`. The comparison decoded each station’s separately recorded panel word, including its output bit. The panel served only as a check and did not fill missing operands. [Two instance declarations](../tests/fixtures/permissive-instances/MAIN.TcPOU) · [Qualification client](../tests/permissive_trial.py)

**Decision.** The existing tools support evidence-backed evaluation of this two-input AND assignment when the target, FB instance and deployed revision are known. Each operand has its own host observation time. A claim about both operands during one PLC scan would require a coherent runtime sample. General ST expressions, automatic deployment identification and physical-machine diagnosis remain unqualified.

To repeat the six cases and print their structured evidence, run `uv run pytest tests/test_ads_symbols.py -k permissive_qualification -q -s`. Each run records fresh host timestamps. [Qualification tests](../tests/test_ads_symbols.py)
