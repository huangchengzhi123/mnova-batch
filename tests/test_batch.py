"""Run with python -m unittest discover -s tests -v. All inputs are generated."""

from __future__ import annotations

import csv
import hashlib
import json
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT)]
import batch
import checks
import discovery
import preview
import reports
import runner

import install

CLI = ROOT / "scripts" / "mnova_batch.py"
NODE = shutil.which("node")
HOST = ROOT / "tests" / "adapter_host.cjs"


def tree(root):
    return {
        p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in root.rglob("*")
        if p.is_file()
    }


def raw(folder, nucleus="1H", extra="", two=False):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / ("ser" if two else "fid")).write_bytes(bytes(1024))
    (folder / "acqus").write_text(
        f"##$NUC1= <{nucleus}>\n##$SOLVENT= <DMSO>\n{extra}", encoding="ascii"
    )
    if two:
        (folder / "acqu2s").write_text("##$NUC1= <13C>\n", encoding="ascii")
    return folder


def read(f):
    return json.loads(f.read_text(encoding="utf-8"))


class Workspace(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve() / "Batch 中文 #1"
        self.base.mkdir()
        self.input = self.base / "mixed"
        self.out = self.base / "result"

    def run_cli(self, *args, expected=0):
        proc = subprocess.run(
            [sys.executable, str(CLI), *map(str, args)],
            cwd=self.base,
            check=False,
            capture_output=True,
            timeout=40,
            encoding="utf-8",
        )
        self.assertEqual(proc.returncode, expected, proc.stderr + proc.stdout[:400])
        return json.loads(proc.stdout or proc.stderr)


class InventoryTests(Workspace):
    def test_auto_prefers_one_and_handles_same_names(self):
        preview.synthetic(self.input)
        for sample in self.input.iterdir():
            (sample / "1" / "fid").write_bytes(b"TEST")
            (sample / "1" / "format.temp").write_bytes(b"ignore")
        auto = discovery.discover(self.input)
        self.assertEqual([d.kind for d in auto.items], ["bruker-fid"] * 2)
        self.assertEqual(len(auto.skipped), 2)
        self.assertEqual(len({d.id for d in auto.items}), 2)
        self.assertEqual(len(discovery.discover(self.input, "all").items), 4)
        self.assertEqual(len(discovery.discover(self.input, "processed").items), 2)
        self.assertEqual(len(discovery.discover(self.input, "raw", "A*").items), 1)
        self.assertFalse(any("format.temp" in k for item in auto.items for k in item.parts))

    def test_single_file_and_varian(self):
        exp = raw(self.input / "a")
        (exp / "also.jdx").write_text("##TITLE=Other")
        self.assertEqual(len(discovery.discover(exp / "fid").items), 1)
        varian = self.input / "b.fid"
        varian.mkdir()
        for name in ["fid", "procpar", "text", "README.md"]:
            (varian / name).write_bytes(b"x")
        v = discovery.discover(varian).items[0]
        self.assertEqual(v.kind, "varian")
        self.assertEqual(
            sorted(v.parts), ["sample.fid/fid", "sample.fid/procpar", "sample.fid/text"]
        )

    def test_missing_companions_do_not_abort_siblings(self):
        raw(self.input / "ok")
        (self.input / "fid").write_bytes(b"xx")
        r = self.run_cli("plan", self.input, "--out", self.out, expected=1)
        self.assertEqual(r["counts"], {"failed": 1, "planned": 1})
        self.assertIn("acqus", r["failures"][0]["error"])

    def test_empty_fid_does_not_mask_valid_pdata(self):
        preview.synthetic(self.input)
        (self.input / "A - proton" / "1" / "fid").touch()
        self.assertTrue(all(v.kind == "bruker-1r" for v in discovery.discover(self.input).items))

    def test_zip_mixed_and_no_unrelated_files(self):
        preview.synthetic(self.input)
        target = self.base / "收到的数据.zip"
        with zipfile.ZipFile(target, "w") as z:
            for f in self.input.rglob("*"):
                if f.is_file():
                    z.write(f, f.relative_to(self.input))
            z.writestr("note.txt", "private")
        before = tree(self.input)
        summary = batch.execute("preview", target, self.out)
        self.assertEqual(summary["counts"], {"preview": 2})
        self.assertEqual(tree(self.input), before)
        self.assertFalse(list(self.out.rglob("note.txt")))
        self.assertTrue(all("!/" in s["source"] for s in summary["items"]))

    def test_rejects_unsafe_zip_names(self):
        for name in ["../file", "c:/a/fid", "/a", "test:stream", "foo/CON.txt", "a\\..\\q"]:
            with self.subTest(name=name), self.assertRaises(discovery.BatchError):
                discovery.safe_member(name)

    def test_zip_links_duplicate_corrupt_and_oversize(self):
        self.input.mkdir()
        with zipfile.ZipFile(self.input / "bad.zip", "w") as z:
            i = zipfile.ZipInfo("sample/fid")
            i.external_attr = (stat.S_IFLNK | 0o777) << 16
            z.writestr(i, "target")
        with zipfile.ZipFile(self.input / "duplicate.zip", "w") as z:
            z.writestr("A/fid", "1")
            z.writestr("a/FID", "2")
        (self.input / "corrupt.zip").write_bytes(b"invalid")
        with zipfile.ZipFile(self.input / "huge.zip", "w") as z:
            z.writestr("a/fid", "x" * 40)
        with patch.object(discovery, "MAX_MEMBER", 25):
            self.assertEqual(len(discovery.discover(self.input).issues), 4)

    def test_nucleus_mismatch_and_edited_data(self):
        raw(self.input / "a", "13C", "##$PULPROG= <dept135>")
        raw(self.input / "b", "1H")
        r = batch.execute("plan", self.input, self.out, recipe="routine-1d")
        self.assertEqual(r["counts"], {"failed": 1, "planned": 1})
        r2 = batch.execute("plan", self.input, self.base / "reject", expect="H1")
        self.assertEqual(r2["counts"], r["counts"])

    def test_filesystem_no_overwrite(self):
        p = raw(self.input / "raw")
        before = tree(self.input)
        batch.execute("plan", p, self.out)
        for target in [self.out, p, p / "out", ROOT / "runs" / "batch"]:
            with self.subTest(path=target), self.assertRaises(discovery.BatchError):
                batch.execute("plan", p, target)
        self.assertEqual(before, tree(self.input))

    def test_plan_detects_changed_staged_data(self):
        raw(self.input)
        r = self.run_cli("plan", self.input, "--out", self.out)
        self.assertFalse(r["ok"])
        self.assertTrue(r["prepared"])
        next(self.out.rglob("fid")).write_bytes(b"bad")
        self.assertEqual(batch.verify(self.out)["counts"], {"failed": 1})

    def test_template_hash(self):
        raw(self.input)
        tpl = self.base / "method.mnp"
        tpl.write_bytes(b"dummy-template")
        with self.assertRaises(discovery.BatchError):
            batch.execute("plan", self.input, self.out, template=tpl)
        batch.execute("plan", self.input, self.out, template=tpl, recipe="template")
        self.assertEqual((self.out / "processing.mnp").read_bytes(), tpl.read_bytes())
        (self.out / "processing.mnp").write_bytes(b"changed")
        with self.assertRaises(discovery.BatchError):
            batch.verify(self.out)


class PreviewTests(Workspace):
    def test_duplicate_source_and_merged_table(self):
        preview.synthetic(self.input)
        shutil.copytree(self.input / "A - proton", self.input / "A - repeated")
        summary = batch.execute("preview", self.input, self.out)
        self.assertEqual(summary["counts"], {"preview": 3})
        self.assertEqual(summary["items"][1]["duplicate_of"], summary["items"][0]["id"])
        with (self.out / "all-peaks.csv").open(encoding="utf-8-sig", newline="") as f:
            table = list(csv.DictReader(f))
        self.assertEqual(len(table), 14)
        self.assertEqual({i["nucleus"] for i in table}, {"1H", "13C"})

    def test_no_false_native_acceptance(self):
        report = self.run_cli(
            "smoke", "--out", self.out, "--mnova", self.base / "no-binary", expected=3
        )
        self.assertFalse(report["ok"])
        self.assertEqual(report["acceptance"], {"1H.jdx": False, "13C.jdx": False})
        self.assertFalse(read(self.out / "acceptance.json")["passed"])

    def test_demo_subprocess_and_peaks(self):
        self.run_cli("demo", "--out", self.out)
        p = self.out / "preview"
        summary = self.run_cli("verify", p, "--details")
        self.assertEqual(summary["counts"], {"preview": 2})
        self.assertEqual([i["peak_count"] for i in summary["items"]], [5, 4])
        self.assertTrue((self.out / "plan" / "bridge.qs").read_text().isascii())
        self.assertFalse(list(p.rglob("*.mnova")))
        self.assertIn(
            "0.98242188",
            next((p / "jobs" / summary["items"][0]["id"]).glob("peaks.csv")).read_text(),
        )
        self.assertTrue((p / "report.html").is_file())
        self.assertEqual(
            self.run_cli("verify", self.out / "plan", expected=1)["counts"], {"pending": 2}
        )

    def test_scaling_axis_and_jcamp(self):
        preview.synthetic(self.input)
        item = discovery.discover(self.input).items[0]
        t = preview.read_trace(item)
        self.assertAlmostEqual(t.ppm(2048), 7.0)
        src = item.parts["1/pdata/1/procs"].path
        src.write_text(src.read_text().replace("NC_proc= 0", "NC_proc= -3"))
        scaled = preview.read_trace(discovery.discover(self.input).items[0])
        self.assertEqual(scaled.values[2048], t.values[2048] / 8)
        jdx = self.base / "test.jdx"
        preview.write_jcamp(jdx, scaled, "1H")
        self.assertIn("##NPOINTS=8192", jdx.read_text())
        self.assertTrue(jdx.read_bytes().endswith(b"##END=\n"))

    def test_negative_lines_and_flat_data(self):
        t = preview.Trace(10.0, 0.1, 400.0, [0.0] * 50 + [-20.0, -30.0, -18.0] + [0.0] * 50, [])
        r = preview.detect(t)
        self.assertEqual(r["peaks"][0]["intensity"], -30)
        self.assertTrue(any("negative" in w for w in r["warnings"]))
        preview.synthetic(self.input)
        d = discovery.discover(self.input).items[0]
        src = d.parts[d.entry]
        src.path.write_bytes(bytes(src.size))
        with self.assertRaises(discovery.BatchError):
            preview.read_trace(d)

    def test_invalid_length_and_parameters(self):
        preview.synthetic(self.input)
        d = discovery.discover(self.input).items[0]
        src = d.parts["1/pdata/1/procs"].path
        template = src.read_text()
        for key, wrong in [
            ("STSR= 0", "STSR= 100"),
            ("DTYPP= 0", "DTYPP= 1"),
            ("SF= 400.0", "SF= 0"),
            ("OFFSET= 10.0", "OFFSET= nan"),
        ]:
            src.write_text(template.replace(key, wrong))
            with self.subTest(key=key), self.assertRaises(discovery.BatchError):
                preview.read_trace(discovery.discover(self.input).items[0])
        src.write_text(template)
        d.parts[d.entry].path.write_bytes(b"truncated")
        r = batch.execute("preview", self.input, self.out)
        self.assertEqual(r["counts"], {"failed": 1, "preview": 1})

    def test_modified_jcamp_and_untrusted_label(self):
        preview.synthetic(self.input)
        report = batch.execute("preview", self.input, self.out)
        next(self.out.rglob("*.jdx")).write_bytes(b"x" * 1000)
        self.assertFalse(batch.verify(self.out)["ok"])
        report["items"][0]["source"] = "</script><img src=x>"
        self.assertNotIn("</script><img", reports.render(report))
        for dirty in ["=1+1", " +1", "-cmd", "@x", "\ttext"]:
            self.assertTrue(reports.csv_value(dirty).startswith("'"))

    def test_no_data_exit(self):
        self.input.mkdir()
        self.assertEqual(self.run_cli("scan", self.input, expected=1)["selected"], 0)
        self.run_cli("preview", self.input, "--out", self.out, expected=2)
        self.assertFalse(self.out.exists())


class PlatformTests(Workspace):
    def test_installer_no_overwrite(self):
        for client in install.CLIENTS:
            folder = install.location(client, self.base)
            result = install.install(folder)
            self.assertIn(result["status"], {"installed", "already installed"})
            self.assertEqual(install.install(folder)["status"], "already installed")
        local = self.base / "project" / "skills"
        target = Path(install.install(local)["directory"])
        (target / "SKILL.md").write_text("custom")
        with self.assertRaises(ValueError):
            install.install(local)
        self.assertEqual((target / "SKILL.md").read_text(), "custom")

    def test_doctor_block_and_run_record(self):
        raw(self.input)
        r = self.run_cli(
            "run", self.input, "--out", self.out, "--mnova", self.base / "no-file", expected=3
        )
        self.assertEqual(r["counts"], {"blocked": 1})
        self.assertTrue((self.out / "bridge.qs").is_file())

    def test_untrusted_binary_not_started(self):
        exe = self.base / "MestReNova.exe"
        exe.write_bytes(b"not an app")
        with (
            patch.object(runner, "WIN", True),
            patch.object(
                runner,
                "_windows_inspect",
                return_value={"signature": "HashMismatch", "publisher_ok": True},
            ),
        ):
            self.assertFalse(runner.doctor(exe)["ready"])

    def test_timeout_does_not_close_mnova(self):
        with patch("runner.subprocess.Popen") as create:
            proc = create.return_value
            proc.pid = 123
            proc.wait.side_effect = subprocess.TimeoutExpired(["test"], 1)
            r = runner.launch(self.base / "app", self.base / "my file.qs", 1)
            self.assertEqual(r["status"], "timeout")
            proc.kill.assert_not_called()
            proc.terminate.assert_not_called()
            self.assertFalse(create.call_args.kwargs["shell"])
            self.assertEqual(create.call_args.args[0][-3:], ["-sf", "mnovaBatch", "-w"])


@unittest.skipUnless(NODE, "Node.js is required for the ES5 adapter contract tests")
class AdapterTests(Workspace):
    def emulate(self, folder=None, mode="ok", **kwargs):
        folder = folder or self.out
        batch.execute("plan", self.input, folder, **kwargs)
        subprocess.run([NODE, str(HOST), str(folder / "bridge.qs"), mode], check=True, timeout=20)
        return batch.verify(folder, refresh=True)

    def test_peak_only_does_not_request_phase_or_baseline(self):
        preview.synthetic(self.input)
        report = self.emulate(mode="peaks", recipe="peaks-1d")
        self.assertEqual(report["counts"], {"verified": 2})
        self.assertEqual(report["items"][0]["operations"], ["Standard peaks"])

    def test_controlled_integrals_and_2d(self):
        raw(self.input / "h")
        raw(self.input / "c", "13C")
        r = self.emulate(recipe="routine-1d", integrate=True)
        self.assertEqual(r["counts"], {"verified": 2})
        self.assertEqual([i["integral_count"] for i in r["items"]], [0, 1])
        self.assertIn("all-integrals.csv", r["tables"])
        with (self.out / "all-integrals.csv").open(encoding="utf-8-sig", newline="") as f:
            self.assertEqual([v["nucleus"] for v in csv.DictReader(f)], ["1H"])
        raw(self.input / "2d", two=True)
        r = self.emulate(self.base / "two")
        self.assertEqual(r["counts"], {"verified": 3})
        self.assertEqual(r["items"][0]["spectra"][0]["dimensions"], 2)

    def test_failures_do_not_hide_siblings_retry_changed(self):
        raw(self.input / "a", "1H", "MOCK-FAIL")
        raw(self.input / "b")
        a = self.emulate()
        self.assertEqual(a["counts"], {"failed": 1, "verified": 1})
        (self.input / "a" / "acqus").write_text("##$NUC1= <1H>")
        b = self.emulate(self.base / "rerun", retry_from=self.out)
        self.assertEqual(b["counts"], {"verified": 1, "previously_verified": 1})
        (self.input / "b" / "fid").write_bytes(b"changed")
        c = batch.execute("plan", self.input, self.base / "changed", retry_from=self.out)
        self.assertEqual(c["counts"], {"planned": 2})

    def test_native_document_with_stack_and_2d(self):
        self.input.mkdir()
        (self.input / "x.mnova").write_bytes(b"test")
        r = self.emulate()
        self.assertTrue(r["ok"])
        self.assertEqual(r["items"][0]["peak_count"], 3)

    def test_rejections_cannot_pass(self):
        raw(self.input)
        for mode in (
            "time-domain",
            "rejected",
            "reopen-fail",
            "no-pdf",
            "import-fail",
            "no-api",
            "edited",
        ):
            with self.subTest(mode=mode):
                report = self.emulate(self.base / mode, mode=mode, recipe="routine-1d")
                self.assertEqual(report["counts"], {"failed": 1})
                self.assertFalse(report["ok"])

    def test_template_accept_and_reject(self):
        raw(self.input)
        p = self.base / "approved.mnp"
        p.write_text("fixture")
        self.assertTrue(self.emulate(template=p, recipe="template")["ok"])
        self.assertFalse(
            self.emulate(self.base / "bad", "bad-template", template=p, recipe="template")["ok"]
        )

    def test_header_only_csv_and_tamper_detection(self):
        raw(self.input)
        r = self.emulate(mode="no-peaks")
        self.assertTrue(r["ok"])
        self.assertEqual(r["items"][0]["peak_count"], 0)
        self.assertTrue(r["items"][0]["warnings"])
        result = next(self.out.rglob("result.json"))
        body = read(result)
        body["run"] = "a" * 32
        result.write_text(json.dumps(body))
        self.assertFalse(batch.verify(self.out)["ok"])

    def test_numeric_csv_validation(self):
        raw(self.input)
        self.emulate()
        peaks = next(self.out.rglob("peaks.csv"))
        with peaks.open("w", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(checks.PEAK_HEADER)
            writer.writerow([1, 1, "NaN", "", 0])
        issue = batch.verify(self.out)["items"][0]["error"]
        self.assertIn("Non-finite", issue)

    def test_incomplete_pdf_and_receipts(self):
        raw(self.input)
        self.emulate()
        pdf = next(self.out.rglob("spectrum.pdf"))
        pdf.write_bytes(pdf.read_bytes()[:-8])
        self.assertIn("PDF", batch.verify(self.out)["items"][0]["error"])
        finish = self.out / "done.json"
        finish.write_text("{}")
        self.assertTrue(batch.verify(self.out)["issues"])


if __name__ == "__main__":
    unittest.main()
