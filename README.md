# Mnova Batch

[English](README.en.md) · [使用手册](references/workflows.md) · [技能入口](SKILL.md) · [MIT](LICENSE)

**把一个核磁数据目录交给 AI，拿回能逐个样品核对的谱图、峰表和处理记录。**

Mnova Batch 把本地 MestReNova（Mnova）的脚本接口接到 AI 客户端。给它一批实验目录或 ZIP，先清点样品，再按同一套参数处理副本。打开 `report.html` 就能查找样品、查看警告、下载汇总表，再追溯到每份原始输入。已有 Bruker `1r` 的样品可以直接离线预览。

![由 demo 生成的模拟氢谱。右侧放大 1.00 ppm 附近的三个峰。](docs/preview.svg)

*图中是示例命令生成的 400 MHz 模拟氢谱。报告里点击 1.0000 ppm 即可放大这段谱线。*

## 先跑一个例子

下载并解压 [源代码](https://github.com/huangchengzhi123/mnova-batch/archive/refs/heads/main.zip)，在含 `install.py` 的目录打开终端。需要 Python 3.10 或更高版本。Windows 可把 `python` 换成 `py -3`，macOS 和 Linux 可用 `python3`。

```sh
python scripts/mnova_batch.py demo --out "../mnova-demo"
python scripts/mnova_batch.py verify "../mnova-demo/preview"
```

打开 `../mnova-demo/preview/report.html`。左边切换氢谱和碳谱，拖动横轴放大，双击恢复全谱。`all-peaks.csv` 收录 **5 个氢谱候选峰和 4 个碳谱候选峰**。`plan/bridge.qs` 是待执行的 Mnova 脚本。示例只用 Python 标准库，全程离线。

每次选择一个新输出目录，放在输入目录和技能目录之外。保持报告与同目录的 `jobs` 文件夹在一起，下载链接就能随整个目录移动。

## 用自然语言操作

在下载目录中按客户端安装。下面的命令安装到当前用户的技能目录。加 `--project "../my-project"` 可限定到已有项目，加 `--dry-run` 可先查看位置。

```sh
python install.py --client codex
```

| 本地客户端 | `--client` | 项目内安装位置 |
| --- | --- | --- |
| [Codex](https://learn.chatgpt.com/docs/build-skills) / [Agent Skills](https://agentskills.io/specification) | `codex` 或 `agents` | `.agents/skills/mnova-batch` |
| [Claude Code](https://code.claude.com/docs/en/skills) | `claude` | `.claude/skills/mnova-batch` |
| [Cursor](https://cursor.com/docs/context/skills) | `cursor` | `.cursor/skills/mnova-batch` |
| [Gemini CLI](https://geminicli.com/docs/cli/skills/) | `gemini` | `.gemini/skills/mnova-batch` |
| [GitHub Copilot](https://docs.github.com/en/copilot/how-tos/copilot-on-github/customize-copilot/customize-cloud-agent/add-skills) | `copilot` | `.github/skills/mnova-batch` |

安装器逐文件核验，遇到不同的已有版本时停止。其他目录用 `python install.py --to "技能目录"`。让客户端重新加载技能，然后试试以下指令。将路径换成自己的数据目录。

> $mnova-batch 帮我检查 D:\NMR\本周 的所有 ZIP。按核种统计，列出缺文件的样品。预览已有 1r，标记内容重复的样品，输出合并峰表。先不启动 Mnova。

> 用 Mnova 批量处理 D:\NMR\一维氢谱 里的常规 ¹H FID。自动校相、校基线、寻峰并积分。保留原文件，逐个导出可编辑谱图和 PDF，单独列出失败样品。不要改动化学位移参考。

安装路径适配和客户端实测分开记录。已在 Windows 的 Codex 中确认技能可发现，并用官方 Python SDK 验证 MCP 通信。其余客户端完成了安装目录测试。执行需要本地文件与进程权限，纯网页对话可生成命令供本地运行。

## 选处理方式

| 任务 | 命令与选项 | 产物 |
| --- | --- | --- |
| 清点文件 | `scan` | 实验、核种、缺失文件、跳过原因 |
| 快速看谱 | `preview` | Bruker `1r` 实部谱线、候选峰、已知核种的 JCAMP-DX |
| 先审阅脚本 | `plan` | 输入副本、`bridge.qs`、计划清单 |
| 保留导入设置 | `run` 默认 `preserve` | 每份 `.mnova`、PDF、已有峰和积分表 |
| 对已处理的单条一维谱寻峰 | `run --source-mode processed --recipe peaks-1d` | 重新寻峰，适合 Bruker 一维处理谱 |
| 处理常规 ¹H / ¹³C 原始一维谱 | `run --source-mode raw --recipe routine-1d` | Global 校相、Whittaker 基线校正、Standard 寻峰。显式加 `--integrate` 才对 ¹H 自动积分 |
| 复用实验室模板 | `run --recipe template --template "lab.mnp"` | 对匹配的单谱应用可信模板 |
| 复核或重试 | `verify` / `run --retry-from` | 检查回执和文件，跳过上次已核验且条件未变的样品 |

原生导入候选包括 Bruker `fid`、`ser`、`1r`、`2rr` 及配套参数，Varian / Agilent `fid + procpar`、JEOL `.jdf`、JCAMP-DX 和 `.mnova`。默认每个 Bruker 实验优先选择一份完整原始数据。二维、编辑谱和堆叠谱请保留导入设置或单独制定方案。[手册](references/workflows.md)说明了选择规则、二维导出范围和重试条件。

### 验收本机 Mnova

使用带 NMR 和脚本功能的正版安装。先保存工作并关闭已有 Mnova 窗口。`doctor` 检查程序和会话，`smoke` 会启动本机 Mnova，用两份模拟 JCAMP-DX 测试导入、导出及重新打开。必要时加 `--mnova "程序的绝对路径"`。

```sh
python scripts/mnova_batch.py doctor
python scripts/mnova_batch.py smoke --out "../runs/native-check"
```

检查 `../runs/native-check/acceptance.json` 中的 `passed`，再用一份有代表性的原始实验试跑。下面的例子使用只含常规一维氢谱的目录。

```sh
python scripts/mnova_batch.py scan "../proton"
python scripts/mnova_batch.py run "../proton" --source-mode raw --recipe routine-1d --expect 1H --integrate --out "../runs/proton-01"
python scripts/mnova_batch.py verify "../runs/proton-01" --details
```

`--expect 1H` 会把核种冲突记为失败。限定样品用 `--include`。每份原生结果都要重新打开，比较核种、点数和谱线数，再检查 PDF 结构、CSV 行数与输出指纹。`verified` 表示文件检查通过。化学位移参考、相位、基线与积分仍需对照原谱。离线预览沿用记录的 ppm 轴，不假定加过 TMS。

**v0.1.0 为预发布版。** 原生适配器采用 [Mnova 命令行脚本接口](https://www.mestrelabcn.com/Manual_HTML_Mnova_15/new_item.htm)。已验证脚本入口与模拟宿主流程，有效 NMR 许可下的端到端原生导出待验收。

## 接入支持本地 MCP 的客户端

在独立 Python 环境中安装可选的 [MCP SDK](https://github.com/modelcontextprotocol/python-sdk)。先建立两个独立目录，一个存放谱图，一个接收结果。

```sh
python -m pip install -r scripts/requirements-mcp.txt
python scripts/mcp_server.py --input-root "../spectra" --output-root "../runs" --print-config
```

把生成的 `command` 和 `args` 按客户端格式加入本地 stdio 配置。默认提供 `mnova_status`、`mnova_scan`、`mnova_preview`、`mnova_plan`、`mnova_verify`。在生成配置时加入 `--allow-run --mnova "程序的绝对路径"` 才会开放 `mnova_run`。

## 验证与数据边界

- **独立读谱比对**　从 [6 份公开 Bruker 氢谱](https://github.com/moraesfr/bruker-1h-nmr-profiling/tree/a568baed2c23261a211fab1a6809bae2e2541fc1/Spectra_NMR) 读取 393,216 个点，全部强度与 [nmrglue 0.12](https://nmrglue.readthedocs.io/en/latest/reference/generated/nmrglue.fileio.bruker.read_pdata.html) 一致。ppm 轴最大绝对差为 3.56 × 10⁻¹⁵ ppm 以内。用 `python tests/compare_bruker.py "../Spectra_NMR"` 可复现，需另装 `nmrglue==0.12`，保留各实验的 `1r` 和 `procs`。
- **批量验证**　128 份合成输入全部完成离线预览和复核，其中 126 份与前面的样品内容相同，来源分别保留。运行 `python -m unittest discover -s tests -v` 可检查自动化用例。装好 Node.js 和可选 MCP SDK 后可覆盖脚本模拟与 stdio 通信。
- **数据保留在本地**　命令行不上传谱图。计划目录含样品副本及绝对路径。接入 AI 时，客户端会收到样品名、部分元数据和结果，请按实验室的数据规则使用。

独立开源项目，遵循 [MIT 许可](LICENSE)。MestReNova 软件、许可证和第三方实验数据由各自权利人提供，仓库不附带这些内容。
