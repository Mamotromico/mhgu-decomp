// Export the MT Framework property declarations (field names, types and offsets).
//
// Every DTI class overrides `createProperty(MtPropertyList&)` (class vtable slot 4) to
// describe its reflected fields. Each field is an MtProperty allocated and filled in
// inline, then linked onto the list:
//   word 0  name (C string)        word 1  type code (low byte) and flags
//   word 2  owner (this)           word 3  field address (this + offset), or the
//   word 7  setter, for accessor properties (flag 0x800000), with word 3 the getter
// Further words (4..6, 8..11) are recorded raw: array counts and extra arguments.
//
// Usage (headless): -postScript ExportProperties.java <dti dir> <outDir>
//   <dti dir>  ExportDtiMap.java output (dti.tsv, dti_vtables.tsv) of this program
//
// Writes <outDir>/properties.tsv, one row per property in declaration order:
//   class, func, index, name, type, flags, offset (empty for accessors), getter,
//   setter, w4, w5, w6, w8..w11 (hex, empty when not a constant)
// and <outDir>/property_funcs.tsv (class, func, properties, calls, status).
// Output is derived from the binary: keep it under baserom/work/.
// @category mhgu-decomp

import java.io.BufferedReader;
import java.io.File;
import java.io.FileReader;
import java.io.PrintWriter;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;

import ghidra.app.decompiler.DecompInterface;
import ghidra.app.decompiler.DecompileResults;
import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.Address;
import ghidra.program.model.listing.Function;
import ghidra.program.model.mem.Memory;
import ghidra.program.model.pcode.HighFunction;
import ghidra.program.model.pcode.HighParam;
import ghidra.program.model.pcode.HighVariable;
import ghidra.program.model.pcode.PcodeOp;
import ghidra.program.model.pcode.PcodeOpAST;
import ghidra.program.model.pcode.Varnode;

public class ExportProperties extends GhidraScript {

    private static final int SLOT = 4;
    private static final int WORDS = 12;
    private Memory mem;

    /** A value: a constant, or `this` plus a constant. */
    record Val(boolean ok, boolean thisBased, long c) {
        static final Val BAD = new Val(false, false, 0);
    }

    @Override
    public void run() throws Exception {
        String[] args = getScriptArgs();
        File dti = new File(args[0]);
        File out = new File(args[1]);
        out.mkdirs();
        mem = currentProgram.getMemory();

        Map<String, String> parent = new HashMap<>(), name = new HashMap<>();
        for (Map<String, String> r : readTsv(new File(dti, "dti.tsv"))) {
            parent.put(r.get("dti"), r.get("parent_dti"));
            name.put(r.get("dti"), r.get("name"));
        }
        Map<String, Long> slot = new LinkedHashMap<>();
        for (Map<String, String> r : readTsv(new File(dti, "dti_vtables.tsv"))) {
            if (Integer.parseInt(r.get("slot")) == SLOT) {
                slot.put(r.get("dti"), Long.parseLong(r.get("target"), 16) & ~1L);
            }
        }

        DecompInterface ifc = new DecompInterface();
        ifc.openProgram(currentProgram);
        int funcs = 0, props = 0, inherited = 0, failed = 0;
        Map<Integer, Integer> types = new TreeMap<>();
        try (PrintWriter pw = new PrintWriter(new File(out, "properties.tsv"));
             PrintWriter fw = new PrintWriter(new File(out, "property_funcs.tsv"))) {
            pw.println("class\tfunc\tindex\tname\ttype\tflags\toffset\tgetter\tsetter\tw4\tw5\tw6\tw8\tw9\tw10\tw11");
            fw.println("class\tfunc\tproperties\tcalls\tstatus");
            for (Map.Entry<String, Long> e : slot.entrySet()) {
                monitor.checkCancelled();
                String d = e.getKey();
                long fa = e.getValue();
                Long pf = slot.get(parent.get(d));
                if (pf != null && pf == fa && !d.equals(parent.get(d))) {
                    inherited++;
                    continue;
                }
                Function f = getFunctionAt(toAddr(fa));
                while (f != null && f.isThunk()) {
                    f = f.getThunkedFunction(false);
                }
                String cls = name.get(d);
                if (f == null) {
                    fw.printf("%s\t%08x\t0\t0\tno function%n", cls, fa);
                    failed++;
                    continue;
                }
                DecompileResults res = ifc.decompileFunction(f, 120, monitor);
                HighFunction hf = res.getHighFunction();
                if (hf == null) {
                    fw.printf("%s\t%s\t0\t0\tdecompile failed%n", cls, f.getEntryPoint());
                    failed++;
                    continue;
                }
                funcs++;
                List<long[]> rows = new ArrayList<>();
                List<boolean[]> known = new ArrayList<>();
                List<Boolean> fieldThis = new ArrayList<>();
                int calls = collect(hf, rows, known, fieldThis);
                int idx = 0;
                for (int i = 0; i < rows.size(); i++) {
                    long[] w = rows.get(i);
                    boolean[] k = known.get(i);
                    if (!k[0] || !k[1]) {
                        continue;
                    }
                    String pname = cstring(w[0]);
                    if (pname == null) {
                        continue;
                    }
                    int type = (int) (w[1] & 0xff);
                    long flags = w[1] & ~0xffL;
                    types.merge(type, 1, Integer::sum);
                    String off = "", getter = "", setter = "";
                    if (k[3] && fieldThis.get(i)) {
                        off = String.format("0x%x", w[3]);
                    } else if (k[3]) {
                        getter = String.format("%08x", w[3]);
                        setter = k[7] && w[7] != 0 ? String.format("%08x", w[7]) : "";
                    }
                    pw.printf("%s\t%s\t%d\t%s\t0x%x\t0x%x\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s\t%s%n",
                            cls, f.getEntryPoint(), idx++, pname, type, flags, off, getter, setter,
                            hex(w, k, 4), hex(w, k, 5), hex(w, k, 6), hex(w, k, 8), hex(w, k, 9),
                            hex(w, k, 10), hex(w, k, 11));
                }
                props += idx;
                fw.printf("%s\t%s\t%d\t%d\tok%n", cls, f.getEntryPoint(), idx, calls);
            }
        }
        ifc.dispose();
        println("createProperty: " + funcs + " decompiled, " + inherited + " inherited unchanged, "
                + failed + " failed; properties: " + props);
        println("type codes: " + types);
    }

    /** Groups the STOREs into each call result (the MtProperty allocations), in order. */
    private int collect(HighFunction hf, List<long[]> rows, List<boolean[]> known, List<Boolean> fieldThis) {
        List<PcodeOpAST> ops = new ArrayList<>();
        hf.getPcodeOps().forEachRemaining(ops::add);
        ops.sort((a, b) -> a.getSeqnum().compareTo(b.getSeqnum()));
        Map<PcodeOp, Integer> slotOf = new LinkedHashMap<>();
        int calls = 0;
        for (PcodeOp op : ops) {
            if (op.getOpcode() == PcodeOp.CALL) {
                calls++;
            }
            if (op.getOpcode() != PcodeOp.STORE) {
                continue;
            }
            long[] off = new long[1];
            PcodeOp alloc = allocOf(op.getInput(1), off, 0);
            if (alloc == null || off[0] < 0 || off[0] >= WORDS * 4 || off[0] % 4 != 0) {
                continue;
            }
            Integer i = slotOf.get(alloc);
            if (i == null) {
                i = rows.size();
                slotOf.put(alloc, i);
                rows.add(new long[WORDS]);
                known.add(new boolean[WORDS]);
                fieldThis.add(false);
            }
            int w = (int) (off[0] / 4);
            Val v = eval(op.getInput(2), 0);
            if (v.ok() && !known.get(i)[w]) {
                rows.get(i)[w] = v.c();
                known.get(i)[w] = true;
                if (w == 3) {
                    fieldThis.set(i, v.thisBased());
                }
            }
        }
        return calls;
    }

    /** The CALL whose result an address is based on, with the constant offset. */
    private PcodeOp allocOf(Varnode vn, long[] off, int depth) {
        if (vn == null || depth > 8) {
            return null;
        }
        PcodeOp def = vn.getDef();
        if (def == null) {
            return null;
        }
        switch (def.getOpcode()) {
            case PcodeOp.CALL:
                return def;
            case PcodeOp.COPY:
            case PcodeOp.CAST:
                return allocOf(def.getInput(0), off, depth + 1);
            case PcodeOp.INT_ADD:
            case PcodeOp.PTRSUB:
                if (def.getInput(1).isConstant()) {
                    off[0] += def.getInput(1).getOffset();
                    return allocOf(def.getInput(0), off, depth + 1);
                }
                return null;
            case PcodeOp.PTRADD:
                if (def.getInput(1).isConstant() && def.getInput(2).isConstant()) {
                    off[0] += def.getInput(1).getOffset() * def.getInput(2).getOffset();
                    return allocOf(def.getInput(0), off, depth + 1);
                }
                return null;
            default:
                return null;
        }
    }

    private Val eval(Varnode vn, int depth) {
        if (vn == null || depth > 12) {
            return Val.BAD;
        }
        if (vn.isConstant()) {
            return new Val(true, false, vn.getOffset() & 0xffffffffL);
        }
        if (vn.isAddress()) {
            return read(vn.getAddress());
        }
        HighVariable h = vn.getHigh();
        PcodeOp def = vn.getDef();
        if (def == null) {
            if (h instanceof HighParam hp && hp.getSlot() == 0) {
                return new Val(true, true, 0);
            }
            return Val.BAD;
        }
        switch (def.getOpcode()) {
            case PcodeOp.COPY:
            case PcodeOp.CAST:
            case PcodeOp.INT_ZEXT:
            case PcodeOp.INT_SEXT:
                return eval(def.getInput(0), depth + 1);
            case PcodeOp.INT_ADD:
            case PcodeOp.PTRSUB: {
                Val a = eval(def.getInput(0), depth + 1), b = eval(def.getInput(1), depth + 1);
                if (!a.ok() || !b.ok() || (a.thisBased() && b.thisBased())) {
                    return Val.BAD;
                }
                return new Val(true, a.thisBased() || b.thisBased(), (a.c() + b.c()) & 0xffffffffL);
            }
            case PcodeOp.PTRADD: {
                Val a = eval(def.getInput(0), depth + 1), b = eval(def.getInput(1), depth + 1),
                    c = eval(def.getInput(2), depth + 1);
                if (!a.ok() || !b.ok() || !c.ok() || b.thisBased() || c.thisBased()) {
                    return Val.BAD;
                }
                return new Val(true, a.thisBased(), (a.c() + b.c() * c.c()) & 0xffffffffL);
            }
            case PcodeOp.LOAD: {
                Val a = eval(def.getInput(1), depth + 1);
                if (!a.ok() || a.thisBased()) {
                    return Val.BAD;
                }
                return read(toAddr(a.c()));
            }
            default:
                return Val.BAD;
        }
    }

    private Val read(Address a) {
        try {
            return new Val(true, false, mem.getInt(a) & 0xffffffffL);
        } catch (Exception e) {
            return Val.BAD;
        }
    }

    private String cstring(long addr) {
        try {
            StringBuilder sb = new StringBuilder();
            Address a = toAddr(addr);
            for (int i = 0; i < 256; i++) {
                int b = mem.getByte(a.add(i)) & 0xff;
                if (b == 0) {
                    return sb.length() > 0 ? sb.toString() : null;
                }
                if (b < 0x20 || b == 0x7f || b == '\t') {
                    return null;
                }
                sb.append((char) b);
            }
        } catch (Exception e) {
            return null;
        }
        return null;
    }

    private static String hex(long[] w, boolean[] k, int i) {
        return k[i] ? String.format("0x%x", w[i]) : "";
    }

    private static List<Map<String, String>> readTsv(File f) throws Exception {
        List<Map<String, String>> rows = new ArrayList<>();
        try (BufferedReader in = new BufferedReader(new FileReader(f))) {
            String[] head = in.readLine().split("\t", -1);
            String line;
            while ((line = in.readLine()) != null) {
                String[] v = line.split("\t", -1);
                Map<String, String> r = new HashMap<>();
                for (int i = 0; i < head.length; i++) {
                    r.put(head[i], i < v.length ? v[i] : "");
                }
                rows.add(r);
            }
        }
        return rows;
    }
}
