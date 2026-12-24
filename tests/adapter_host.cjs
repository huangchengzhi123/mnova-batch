/* Contract double only. No Mnova software or experimental data are bundled.
 * Run on the fresh synthetic scripts created by test_batch.py, never on arbitrary files.
 */
"use strict";
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const [file, mode = "ok"] = process.argv.slice(2);
const root = path.dirname(file);
const snapshots = new Map();
let locked = null, documents = 0;
const safe = value => {
    const rel = path.relative(root, value);
    assert.ok(!rel.startsWith("..") && !path.isAbsolute(rel));
    return value;
};
class File {
    constructor(location) { this.path = safe(location); }
    static exists(location) { return fs.existsSync(safe(location)); }
    open() { return true; }
    close() {}
}
class TextStream {
    constructor(file) { this.file = file; }
    write(content) { fs.writeFileSync(this.file.path, content, {flag:"wx"}); }
    flush() {}
}
function collection(values) {
    return {count:values.length, at: i => values[i]};
}
class Spectrum {
    constructor(info = {}) {
        this.dimCount = info.dimCount || 1;
        this.specCount = info.specCount || 1;
        this.experimentType = info.experimentType || "1D";
        this.nuc = info.nuc || "1H";
        this.solvent = "unspecified";
        this.proc = {};
        this.curSpecIndex = 0;
        this.area = false;
    }
    count(d) { return d === 1 ? 4096 : 2048; }
    isValid() { return true; }
    isFID() { return mode === "time-domain"; }
    nucleus(d) {return this.dimCount === 2 && d === 1 ? "13C" : this.nuc;}
    process(p) {
        if(mode === "rejected") return false;
        if(p.filename) return true;
        if(mode==="peaks"){
            assert.equal(p["PC[1].Method"],undefined);
            assert.equal(p["BC[1].algorithm"],undefined);
        }else{
            assert.equal(p["PC[1].Method"],"Global");
            assert.equal(p["BC[1].algorithm"],"Whittaker");
        }
        assert.equal(p["PP.Apply"],true);
        this.area = p["Integration.Apply"];
        if(this.nuc !== "1H") assert.equal(this.area,false);
        return true;
    }
    peaks() {
        return collection(mode === "no-peaks" ? [] : [{delta:d=>d===2?4.2:7.1,intensity:123}]);
    }
    integrals() {
        return collection(this.area ? [{rangeMin:()=>7,rangeMax:()=>7.2,integralValue:()=>620}] : []);
    }
}
class Document {
    constructor(input) {
        documents++;
        this.items = [];
        if(input) {
            safe(input);
            if (snapshots.has(input)) {
                this.items = mode === "reopen-fail" ? [] : snapshots.get(input);
            } else {
                this.items = [new Spectrum({specCount:2}), new Spectrum({dimCount:2})];
            }
        }
    }
    itemsByName(name) {assert.equal(name,"NMR Spectrum");return this.items;}
    destroy() { documents--; }
}
class NMRProcessing {
    constructor() {this.isValid = true;}
    open(file) {this.filename = safe(file);return fs.existsSync(file) && mode!=="bad-template";}
    setParameter(key,value) {this[key]=value;}
}
const Application = {
    version:"TEST-DOUBLE",
    lockDocument(doc) {assert.equal(locked,null); locked=doc; },
    unlockDocument() {assert.ok(locked);locked=null;}
};
const serialization = {
    importFile(input, filter, doc) {
        assert.equal(filter,""); safe(input);
        const folder = path.dirname(input);
        const acq = path.basename(input)==="1r" ? path.join(folder,"../../acqus") : path.join(folder,"acqus");
        const content=fs.existsSync(acq)?fs.readFileSync(acq,"utf8"):"";
        if(content.includes("MOCK-FAIL") || mode==="import-fail") return false;
        doc.items=[new Spectrum({nuc:content.includes("13C")?"13C":"1H",
                                 dimCount:input.endsWith("/ser")?2:1,
                                 experimentType:mode==="edited"?"1D-APT":"1D"})];
        return true;
    },
    save(location,kind) {
        safe(location);assert.ok(locked);
        if(kind==="mnova") {
            fs.writeFileSync(location,"TEST-DOUBLE-ONLY".repeat(10),{flag:"wx"});
            snapshots.set(location, locked.items);
        } else {
            assert.equal(kind,"pdf");
            if(mode!=="no-pdf") fs.writeFileSync(location,"%PDF-1.5\n"+"TEST-DOUBLE-ONLY".repeat(12)+"\n%%EOF\n",{flag:"wx"});
        }
    }
};
const sandbox = {Document, Application, File, TextStream, NMRProcessing, serialization};
if(mode !== "no-api") sandbox.NMRSpectrum = function(item){return item;};
const context=vm.createContext(sandbox, {codeGeneration:{strings:false,wasm:false}});
vm.runInContext(fs.readFileSync(file,"utf8")+"\nmnovaBatch();",context,{timeout:10000});
assert.equal(documents,0);
assert.equal(locked,null);
