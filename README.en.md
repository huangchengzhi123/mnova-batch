# Mnova Batch

[中文](README.md) · [Workflow reference](references/workflows.md) · [Agent skill](SKILL.md) · [MIT](LICENSE)

**Turn a folder of NMR experiments into a searchable report with an export record for every sample.**

Mnova Batch connects AI clients to a local MestReNova installation. It inventories directories and ZIP archives, stages copies for processing and checks each export. For a quick look at processed Bruker data, the offline reader displays `1r` spectra and exports a combined table of candidate peaks.

![A synthetic 400 MHz proton spectrum from the demo and an expanded view of the three peaks near 1 ppm.](docs/preview.svg)

*Try the demo and select 1.0000 ppm to inspect the three lines in the right panel.*

## Run the offline example

Extract the [source ZIP](https://github.com/huangchengzhi123/mnova-batch/archive/refs/heads/main.zip) and open a terminal in the folder containing `install.py`. Use Python 3.10+ with `python`, `py -3` on Windows or `python3` on macOS and Linux. The CLI uses the standard library.

```sh
python scripts/mnova_batch.py demo --out "../mnova-demo"
python scripts/mnova_batch.py verify "../mnova-demo/preview"
```

Open `../mnova-demo/preview/report.html`. Switch between the two samples, drag across the plot to zoom and double-click to reset. The combined `all-peaks.csv` contains **five proton and four carbon candidate peaks**. The demo also prepares `plan/bridge.qs` for inspection. It leaves Mnova closed.

Use a fresh output folder for each run, outside the input and skill folders. Keep the report, tables and `jobs` together when moving results.

## Connect an agent

Choose your local client in the installer. Add `--project "../my-project"` for an existing project or `--dry-run` to inspect the destination. Without `--project` the installation applies to your user account.

```sh
python install.py --client codex
```

| Client | `--client` | Project location |
| --- | --- | --- |
| [Codex](https://learn.chatgpt.com/docs/build-skills) / [Agent Skills](https://agentskills.io/specification) | `codex` or `agents` | `.agents/skills/mnova-batch` |
| [Claude Code](https://code.claude.com/docs/en/skills) | `claude` | `.claude/skills/mnova-batch` |
| [Cursor](https://cursor.com/docs/context/skills) | `cursor` | `.cursor/skills/mnova-batch` |
| [Gemini CLI](https://geminicli.com/docs/cli/skills/) | `gemini` | `.gemini/skills/mnova-batch` |
| [GitHub Copilot](https://docs.github.com/en/copilot/how-tos/copilot-on-github/customize-copilot/customize-cloud-agent/add-skills) | `copilot` | `.github/skills/mnova-batch` |

The installer verifies the copied files and stops if an existing installation differs. For a custom location, use `python install.py --to "path/to/skills"`. Reload the client's skills. Try either of these requests with your own paths.

> $mnova-batch Scan the ZIP archives in D:\NMR\week-04, count experiments by nucleus and list missing parameters. Preview the available Bruker 1r spectra, flag duplicates and combine the candidate peaks. Keep Mnova closed.

> Process the routine 1D proton FIDs in D:\NMR\proton with automatic phase and baseline correction, peak picking and integration. Preserve the original data and chemical shift reference. Export editable Mnova documents and PDFs, and list any failures.

Skill discovery was checked in Codex on Windows. MCP was tested with the official Python SDK. Other client layouts were tested through the installer. Native work requires access to local files and processes. A remote chat can prepare commands for the computer running Mnova.

## Select a workflow

| Goal | Command and options | Result |
| --- | --- | --- |
| Inventory | `scan` | Datasets, available nuclei, missing files and exclusions |
| Screen a processed trace | `preview` | Real Bruker `1r` data, candidate peaks and JCAMP-DX when the nucleus is known |
| Inspect a plan | `plan` | Local copies, `bridge.qs` and a manifest |
| Use import defaults | `run` with default `preserve` | Native document, PDF, existing peaks and integral tables |
| Pick peaks on single 1D spectra | `run --source-mode processed --recipe peaks-1d` | New peak picking on processed 1D Bruker data |
| Process routine raw ¹H or ¹³C | `run --source-mode raw --recipe routine-1d` | Global phasing, Whittaker baseline and Standard picking. Add `--integrate` for automatic ¹H regions |
| Use a lab template | `run --recipe template --template "lab.mnp"` | Apply a trusted template to a matching single spectrum |
| Verify or recover | `verify` / `run --retry-from` | Check files and skip unchanged, previously verified samples |

The native importer can be given Bruker `fid`, `ser`, `1r` and `2rr` with companion parameters, Varian or Agilent `fid + procpar`, JEOL `.jdf`, JCAMP-DX and `.mnova`. Auto mode prefers one complete raw dataset per Bruker experiment. Use preserve mode for stacked documents. Review edited and multidimensional experiments separately. The [workflow reference](references/workflows.md) covers selection, 2D export limits and retry rules.

### Test your Mnova installation

Use a trusted, licensed desktop installation with NMR and scripting enabled. Save your work and close any existing Mnova session. `doctor` checks the executable and process state. `smoke` launches Mnova to import, save and reopen two synthetic JCAMP-DX traces. Specify `--mnova "absolute/path/to/executable"` if needed.

```sh
python scripts/mnova_batch.py doctor
python scripts/mnova_batch.py smoke --out "../runs/native-check"
```

Check `passed` in `../runs/native-check/acceptance.json` and pilot a representative raw dataset before scaling up. For a folder of routine 1D proton data, run the following.

```sh
python scripts/mnova_batch.py scan "../proton"
python scripts/mnova_batch.py run "../proton" --source-mode raw --recipe routine-1d --expect 1H --integrate --out "../runs/proton-01"
python scripts/mnova_batch.py verify "../runs/proton-01" --details
```

`--expect 1H` rejects conflicting nuclei. Use `--include` to select a subset. Each native document is reopened to compare nuclei, points and trace counts. The verifier also checks PDF structure, numeric CSV rows, receipts and hashes. The `verified` status covers file integrity and consistency. Review phase, baseline, referencing and integration against the original spectrum. Preview preserves the recorded ppm axis without assuming a TMS reference.

**v0.1.0 is a prerelease.** The native adapter uses the [Mnova scripting interface](https://www.mestrelabcn.com/Manual_HTML_Mnova_15/new_item.htm). The command-line entry point and simulated host paths have been exercised. End-to-end NMR exports on a licensed installation still require validation.

## Local MCP clients

Install the optional [MCP SDK](https://github.com/modelcontextprotocol/python-sdk) in a virtual environment. Create separate existing folders for spectra and outputs.

```sh
python -m pip install -r scripts/requirements-mcp.txt
python scripts/mcp_server.py --input-root "../spectra" --output-root "../runs" --print-config
```

Copy the generated `command` and `args` into the client's stdio configuration. Default tools are `mnova_status`, `mnova_scan`, `mnova_preview`, `mnova_plan` and `mnova_verify`. To enable `mnova_run`, generate the config with `--allow-run --mnova "absolute/path/to/executable"`.

## Reproducibility and privacy

- **Independent numerical check.** Across [six public Bruker proton spectra](https://github.com/moraesfr/bruker-1h-nmr-profiling/tree/a568baed2c23261a211fab1a6809bae2e2541fc1/Spectra_NMR), all 393,216 intensities matched [nmrglue 0.12](https://nmrglue.readthedocs.io/en/latest/reference/generated/nmrglue.fileio.bruker.read_pdata.html) exactly. The largest absolute axis difference was below 3.56 × 10⁻¹⁵ ppm. To reproduce, install `nmrglue==0.12` and run `python tests/compare_bruker.py "../Spectra_NMR"` on the uncompressed `1r` and `procs` pairs.
- **Batch check.** All 128 synthetic inputs passed offline preview and re-verification. The report retained all sources and flagged 126 duplicates. Run `python -m unittest discover -s tests -v` for the automated suite. Install Node.js and the optional MCP SDK to include simulated host tests and stdio integration.
- **Privacy.** The CLI keeps spectra local. Generated plans contain private copies and absolute paths. Your AI client can receive filenames, selected metadata and results. Choose clients authorized for your data.

Independent project under the [MIT license](LICENSE). MestReNova, vendor licenses and third-party experimental data are distributed separately by their owners.
