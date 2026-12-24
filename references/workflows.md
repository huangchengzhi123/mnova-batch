# Working with local NMR batches

Run the examples from the skill folder or replace `scripts/mnova_batch.py` with its absolute path. Use a Python 3.10+ interpreter, for example `py -3` on Windows or `python3` on macOS and Linux. Use a separate new output directory for each plan, native run and preview.

## Choosing data

`scan` is read-only. `--include` matches a case-sensitive relative path with forward slashes, including the archive name and `!/` when applicable. Quote the pattern to protect it from the shell. The script stages recognized companions under short per-sample paths. Use a short output path on Windows.

| Inputs | Selection |
| --- | --- |
| Bruker `fid` + `acqus` or `ser` + `acqus` + `acqu2s` | Default preference for native processing. Use `--source-mode raw` for raw experiments including Varian. |
| Bruker `pdata/N/1r` + `procs` or `2rr` + `procs` + `proc2s` | Use `--source-mode processed` for all processed Bruker datasets. `preview` selects one `1r` per experiment by default. |
| Varian or Agilent `fid` + `procpar` | Passed to the local Mnova importer. |
| `.mnova`, `.jdf`, `.dx`, `.jdx`, `.jcamp`, `.jcm` | Native document or importer candidates. Each file is counted separately in auto mode. Verify that Mnova returns NMR items. |
| ZIP | Single level. Archive paths never become output paths. Unsupported or unsafe archives appear in the diagnostics. |

`auto` takes one structurally complete representation per Bruker experiment, preferring raw then the lowest numeric processing folder. `all` includes each representation. A ZIP and its extracted directory are different inputs. Use the relevant folder to avoid counting both. The inventory checks names and required companions. The importer decides whether their contents are usable.

`--expect` checks the direct dimension and fails conflicting samples. It does not select matching files. Use `--include` or a narrower input folder to select a subset. Treat solvents from acquisition metadata as recorded values. A missing solvent stays unknown.

## Native recipes

```sh
python scripts/mnova_batch.py doctor
python scripts/mnova_batch.py smoke --out "../runs/check-installation"
python scripts/mnova_batch.py scan "../spectra"
python scripts/mnova_batch.py plan "../spectra" --out "../runs/review"
python scripts/mnova_batch.py run "../spectra" --out "../runs/converted"
python scripts/mnova_batch.py run "../spectra" --source-mode processed --recipe peaks-1d --out "../runs/picked"
python scripts/mnova_batch.py run "../proton" --source-mode raw --recipe routine-1d --expect 1H --integrate --out "../runs/proton"
python scripts/mnova_batch.py run "../spectra" --recipe template --template "../approved.mnp" --out "../runs/custom"
python scripts/mnova_batch.py verify "../runs/converted" --details
```

Set `MNOVA_EXE` or use `--mnova` for an absolute binary path. `doctor` checks discovery, process state and platform-specific integrity checks. Windows requires a valid Mestrelab signature. macOS checks codesign. On Linux, select an installation you have independently verified. Native execution needs a desktop session and the appropriate licenses. Startup dialogs, custom importer settings or unavailable plug-ins can interrupt processing.

The launcher invokes the vendor's `-sf` function and `-w` waiting mode on a fresh batch. It avoids a detected open Mnova session. On a timeout, it leaves the application untouched. Check for a dialog before issuing another command. The default timeout is 600 s, adjustable with `--timeout`. The adapter creates private documents, imports staged input, saves and reopens the native output, and destroys its own documents.

- `preserve` uses the import behavior configured in Mnova. Empty peak or integral tables retain their headers. Read the warning rather than assuming that peak picking occurred.
- `peaks-1d` requests Standard peak picking on one 1D spectrum per input. It leaves Mnova's phase and baseline parameters in place. Reprocessing can change existing annotations. Add `--integrate` for new ¹H regions.
- `routine-1d` requests Global phase, Whittaker baseline and Standard peak picking for ordinary 1D ¹H / ¹³C raw spectra. Integration is opt-in for ¹H. Review edited experiments separately. Integral values are raw values without a presumed proton count.
- `template` accepts a trusted `.mnp` processing template for one spectrum. Check acquisition type and nucleus before applying it. Template settings may alter referencing. Stacks and multi-spectrum documents use preserve mode.

For manual execution on the **same machine**, inspect the generated script, close or save unrelated work yourself, then use the following argument order with a trusted binary. On PowerShell use the call operator `&` before a quoted executable path.

```text
MestReNova.exe "absolute/path/to/review/bridge.qs" -sf mnovaBatch -w
python scripts/mnova_batch.py verify "../runs/review" --refresh
```

The script contains absolute paths. Rebuild it after moving a plan. Never execute a downloaded batch script without reviewing it. Use `run` with a new output location for unattended execution.

## Result checks and recovery

`smoke` explicitly launches Mnova on two generated JCAMP-DX files. Check `acceptance.json` for two matching 8,192-point single traces (¹H and ¹³C), verified native reopens and structural PDF and table checks. This assesses the local interchange and export path. Validate actual FIDs and lab templates on a representative pilot separately.

Read `summary.csv` for the overview, `summary.json` for file hashes and per-sample metadata, and `report.html` for the searchable local view. `all-peaks.csv` and the native `all-integrals.csv` collect checked rows across samples with the source, nucleus and solvent. A header-only file indicates no checked rows. The report uses local relative links. Keep the folder intact. The scientific files reside under `jobs/s-…/`. Identical input and companion files are flagged by `duplicate_of` and retained separately.

A successful native sample needs a matching run ID, stage fingerprints, a reopened native document with matching nuclei, point counts and trace counts, a nonempty PDF with header and EOF, plus numeric CSVs consistent with the receipt. The launcher's record, start and finish receipts give batch-level context. PDF checks are structural. Inspect the visual output before publication. `checksums.json` detects later changes to previously checked outputs. The receipts are local consistency checks, not proof against deliberate forgery.

```sh
python scripts/mnova_batch.py verify "../runs/converted" --refresh
python scripts/mnova_batch.py run "../spectra" --out "../runs/retry" --retry-from "../runs/converted"
```

Use the same selection root, recipe and processing flags for retry. Samples with identical paths, input hashes, adapter and template whose earlier exports still verify are marked `previously_verified`. Their files stay in the earlier run. New, changed and failed samples go into the fresh directory. An unsealed result is reprocessed. A plan returns exit 0 when prepared, with `prepared=true`. Its native work remains incomplete. Other codes are 1 for partial or incomplete work, 2 for input or argument errors, and 3 for an unavailable installation.

## Independent screening

```sh
python scripts/mnova_batch.py preview "../spectra" --threshold 8 --out "../runs/quick"
```

The preview reads full-range Bruker 1r with explicit byte order and data type (int32 or float64). For zero-based index `i`, the axis is `OFFSET − i × SW_p / (SF × SI)`. Intensities are scaled by `2^NC_proc`. Missing scale is reported. Stripped ranges, mismatched lengths, nonfinite values and flat spectra are rejected. The preview supports up to 2,097,152 points per trace.

Candidate extrema need both a rise and a fall. The cutoff is the greater of a noise multiple and 0.5% of the strongest deviation from the median. The noise estimate uses median absolute first differences. Dense data, broad signals, smoothing or phase artifacts can bias it. At most 2,000 candidate peaks are retained. The preview HTML preserves extrema for large spectra. For full data use the original 1r or `trace.jdx`, written when the nucleus is known. JCAMP-DX carries the observed frequency and ppm grid with rescaled intensity. Native peak tables come from Mnova itself.

## MCP and privacy

Prefer `mnova_scan` then `mnova_plan` or `mnova_preview`. `mnova_run` appears only if the host set `--allow-run` and `--mnova`. `mnova_verify` takes the returned `run_id`. The server accepts paths relative to the configured input folder. A host-provided template is required for template mode. Keep input and output roots separate. The assistant receives sample names, selected metadata, warnings and results. Use a client approved for those data.

Trusted local files only. Authorize source and destination directories narrowly. The CLI does not upload spectra or retain credentials. Generated plans include sample copies, absolute paths and metadata. Keep them private. ZIP limits are 50,000 entries, 2 GiB per member, 4 GiB expanded per archive and 12 GiB total selected data per batch. Split larger batches.
