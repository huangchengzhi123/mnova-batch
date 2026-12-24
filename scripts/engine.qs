// Original QtScript adapter for MestReNova. Keep this compatible with ES5.
// Python appends a function containing the JSON-escaped batch arguments.
function mnovaBatchExecute(plan) {
    "use strict";

    function check(ok, message) {
        if (!ok) { throw new Error(message); }
    }
    function numeric(value) {
        check(typeof value === "number" && isFinite(value), "Non-finite numeric result");
        return value;
    }
    function write(path, content) {
        var handle, stream;
        check(!File.exists(path), "Destination already exists");
        handle = new File(path);
        check(handle.open(File.WriteOnly), "Cannot write result");
        try {
            stream = new TextStream(handle);
            stream.codec = "UTF-8";
            stream.write(content);
            stream.flush();
        } finally { handle.close(); }
    }
    function json(path, object) { write(path, JSON.stringify(object)); }
    function nucleus(spec, dimension) {
        var text = String(spec.nucleus(dimension, false)).replace(/[^a-z0-9]/gi, "").toUpperCase();
        return text.replace(/^([A-Z]+)([0-9]+)$/, "$2$1");
    }
    function info(s) {
        var n = [], points = [], i;
        check(s.isValid() && s.dimCount > 0 && s.specCount > 0, "Invalid or empty NMR spectrum");
        for (i = 1; i <= s.dimCount; i += 1) {
            n.push(nucleus(s, i));
            points.push(numeric(s.count(i)));
            check(points[i - 1] > 0, "Empty NMR dimension");
            check(!s.isFID(i), "Untransformed time-domain data. Review the Mnova processing settings");
        }
        return {dimensions:s.dimCount, nuclei:n, traces:s.specCount, points:points,
                solvent:String(s.solvent || ""), experiment:String(s.experimentType || "")};
    }
    function spectraOf(doc) {
        var items = doc.itemsByName("NMR Spectrum"), spectra = [], i;
        check(items && items.length > 0, "No NMR spectrum found. Check import format and NMR license");
        for (i = 0; i < items.length; i += 1) {
            spectra.push(new NMRSpectrum(items[i]));
            check(spectra[i].isValid(), "Invalid NMR item");
        }
        return spectra;
    }
    function processOne(s, job, log) {
        var p, proton, refNuc = nucleus(s, s.dimCount);
        if (job.expected) {
            check(refNuc === job.expected, "Imported nucleus differs from the requested nucleus");
        }
        if (plan.recipe === "preserve") { return; }
        check(s.specCount === 1, "Use preserve for a stacked spectrum");
        if (plan.recipe === "template") {
            p = new NMRProcessing(s.proc);
            check(p.open(plan.templateFile), "Cannot load the processing template");
            log.push("MNP");
        } else {
            check(plan.recipe === "routine-1d" || plan.recipe === "peaks-1d", "Unknown recipe");
            check(s.dimCount === 1, "Use a 1D input for this recipe");
            proton = refNuc === "1H";
            p = new NMRProcessing(s.proc);
            if (plan.recipe === "routine-1d") {
                check(job.kind === "bruker-fid" || job.kind === "varian",
                      "routine-1d requires a raw Bruker or Varian FID");
                check(String(s.experimentType) === "1D",
                      "Review edited or non-routine experiments with a dedicated template");
                check(proton || refNuc === "13C", "Routine processing supports 1H and 13C");
                p.setParameter("PC[1].Method", "Global");
                p.setParameter("PC[1].InitMode", "InitZero");
                p.setParameter("BC[1].algorithm", "Whittaker");
                p.setParameter("BC[1].Apply", true);
                log.push("Global phase", "Whittaker baseline");
            }
            p.setParameter("PP.Method", "Standard");
            p.setParameter("PP.Apply", true);
            p.setParameter("Integration.Apply", proton && plan.integrate);
            log.push("Standard peaks");
            if (proton && plan.integrate) {
                p.setParameter("Integration.Method", "Auto");
                p.setParameter("Integration.Auto.algorithm", "PeakPicking");
                log.push("Auto 1H integration");
            }
        }
        check(p.isValid !== false && s.process(p) === true, "Mnova rejected processing");
    }
    function collect(s, number, result, peaks, integrals) {
        var i, t, list, p, a, dims = s.dimCount, old = s.curSpecIndex;
        if (dims > 2) {
            result.warnings.push("Peak and integral tables omit dimensions above 2.");
            return;
        }
        if (dims === 2) { result.warnings.push("2D integrals are not exported."); }
        try {
            for (t = 0; t < s.specCount; t += 1) {
                if (s.specCount > 1) { s.curSpecIndex = t; }
                list = s.peaks();
                for (i = 0; i < list.count; i += 1) {
                    p = list.at(i);
                    peaks.push([number, t + 1, numeric(dims === 1 ? p.delta() : p.delta(1)),
                                dims === 1 ? "" : numeric(p.delta(2)), numeric(p.intensity)].join(","));
                }
                if (dims === 1) {
                    list = s.integrals();
                    for (i = 0; i < list.count; i += 1) {
                        a = list.at(i);
                        integrals.push([number, t + 1, numeric(a.rangeMin(1)), numeric(a.rangeMax(1)),
                                        numeric(a.integralValue())].join(","));
                    }
                }
            }
        } finally {
            if (s.specCount > 1) { s.curSpecIndex = old; }
        }
    }
    function exportDoc(doc, job, result) {
        var spectra = spectraOf(doc), roundTrip, readback, i, before, after,
            nativeFile = job.dir + "/spectrum.mnova", pdf = job.dir + "/spectrum.pdf",
            peaks = ["item,trace,f1_ppm,f2_ppm,intensity"],
            areas = ["item,trace,min_ppm,max_ppm,raw_integral"];
        if (plan.recipe !== "preserve") {
            check(spectra.length === 1, "Processing requires a single spectrum per document");
        }
        for (i = 0; i < spectra.length; i += 1) {
            processOne(spectra[i], job, result.operations);
            result.spectra.push(info(spectra[i]));
            collect(spectra[i], i + 1, result, peaks, areas);
        }
        result.peak_count = peaks.length - 1;
        result.integral_count = areas.length - 1;
        if (!result.peak_count) { result.warnings.push("No picked peaks in the exported tables."); }
        if (plan.integrate && result.operations.indexOf("Auto 1H integration") !== -1 &&
                result.integral_count === 0) {
            result.warnings.push("No integral regions were detected.");
        }
        check(!File.exists(nativeFile) && !File.exists(pdf), "Refusing to overwrite exported files");
        serialization.save(nativeFile, "mnova");
        check(File.exists(nativeFile), "Native save failed");
        serialization.save(pdf, "pdf");
        check(File.exists(pdf), "PDF export failed");
        write(job.dir + "/peaks.csv", peaks.join("\n") + "\n");
        write(job.dir + "/integrals.csv", areas.join("\n") + "\n");
        roundTrip = new Document(nativeFile);
        try {
            readback = spectraOf(roundTrip);
            check(spectra.length === readback.length, "Reopen spectrum count mismatch");
            for (i = 0; i < spectra.length; i += 1) {
                before = result.spectra[i];
                after = info(readback[i]);
                check(before.nuclei.join(",") === after.nuclei.join(",") &&
                      before.points.join(",") === after.points.join(",") &&
                      before.traces === after.traces, "Reopen spectrum mismatch");
            }
            result.reopened = true;
        } finally { roundTrip.destroy(); }
    }
    function item(job) {
        var doc, locked = false, response = {
            id:job.id, run:plan.run, version:version, status:"failed",
            operations:[], spectra:[], warnings:[], reopened:false
        };
        try {
            check(api, "NMR scripting API unavailable. Check the NMR plug-in and license");
            if (job.kind === "mnova") {
                doc = new Document(job.file);
            } else {
                doc = new Document();
                check(serialization.importFile(job.file, "", doc), "Mnova could not import the input");
            }
            Application.lockDocument(doc);
            locked = true;
            exportDoc(doc, job, response);
            response.status = "ok";
        } catch (err) {
            response.error = String(err);
        } finally {
            try { if (locked) { Application.unlockDocument(); } }
            finally { if (doc) { doc.destroy(); } }
        }
        json(job.dir + "/result.json", response);
    }
    var version = String(Application.version), j, count = 0,
        api = typeof NMRSpectrum !== "undefined" && typeof serialization !== "undefined" &&
              typeof Document !== "undefined";
    json(plan.dir + "/started.json", {run:plan.run, version:version, nmr_api:api});
    for (j = 0; j < plan.jobs.length; j += 1) {
        try {
            item(plan.jobs[j]);
            count += 1;
        } catch (writeError) {
            // Leave the receipt missing. Verification accounts for every job.
        }
    }
    json(plan.dir + "/done.json", {run:plan.run, receipts:count, version:version, nmr_api:api});
}
