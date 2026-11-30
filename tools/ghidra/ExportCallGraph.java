// Export every function's ordered references for cross-build function matching.
//
// Usage (headless): -postScript ExportCallGraph.java <outDir>
//
// Writes:
//   <outDir>/funcs.tsv  entry, size (bytes), instructions, thumb, name, thunk target
//                       (entry address of the thunked function)
//   <outDir>/refs.tsv   entry, index, kind, target, text
//
// Kinds, in instruction order within each function:
//   call  direct call (bl/blx), target is the callee entry
//   tail  unconditional branch to another function's entry
//   fptr  reference to a function address (directly or through a pool/GOT word)
//   str   reference to a C string; text holds it (escaped)
//   data  reference to any other initialized or .bss address outside the function
//
// Pool and GOT words are dereferenced once, so a load of a vtable or DTI address
// through a literal pool reports the vtable or DTI itself. Output is derived from the
// game: write it under baserom/work/.
//
// @category MHGU

import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.Address;
import ghidra.program.model.address.AddressSetView;
import ghidra.program.model.listing.*;
import ghidra.program.model.mem.Memory;
import ghidra.program.model.mem.MemoryBlock;
import ghidra.program.model.symbol.FlowType;
import ghidra.program.model.symbol.Reference;

import java.io.File;
import java.io.PrintWriter;
import java.util.LinkedHashSet;
import java.util.Set;

public class ExportCallGraph extends GhidraScript {
    private Memory mem;
    private Listing listing;
    private FunctionManager fm;

    @Override
    public void run() throws Exception {
        String[] args = getScriptArgs();
        File out = args.length > 0 ? new File(args[0]) : askDirectory("Output directory", "Export");
        out.mkdirs();
        mem = currentProgram.getMemory();
        listing = currentProgram.getListing();
        fm = currentProgram.getFunctionManager();
        var tmode = currentProgram.getRegister("TMode");

        int nf = 0;
        long nr = 0;
        try (PrintWriter pf = new PrintWriter(new File(out, "funcs.tsv"), "UTF-8");
             PrintWriter pr = new PrintWriter(new File(out, "refs.tsv"), "UTF-8")) {
            pf.println("entry\tsize\tinstructions\tthumb\tname\tthunk");
            pr.println("entry\tindex\tkind\ttarget\ttext");
            for (Function f : fm.getFunctions(true)) {
                monitor.checkCancelled();
                if (f.isExternal()) {
                    continue;
                }
                Address entry = f.getEntryPoint();
                AddressSetView body = f.getBody();
                int ninstr = 0;
                int idx = 0;
                for (Instruction ins : listing.getInstructions(body, true)) {
                    ninstr++;
                    Set<String> rows = new LinkedHashSet<>();
                    FlowType ft = ins.getFlowType();
                    if (ft.isCall() && !ft.isComputed()) {
                        for (Address t : ins.getFlows()) {
                            rows.add("call\t" + hex(t) + "\t");
                        }
                    } else if (ft.isJump() && !ft.isConditional() && !ft.isComputed()) {
                        for (Address t : ins.getFlows()) {
                            Function g = fm.getFunctionAt(t);
                            if (g != null && !g.equals(f)) {
                                rows.add("tail\t" + hex(t) + "\t");
                            }
                        }
                    }
                    for (Reference r : ins.getReferencesFrom()) {
                        if (r.getReferenceType().isFlow() || !r.getToAddress().isMemoryAddress()) {
                            continue;
                        }
                        String row = classify(r.getToAddress(), body, true);
                        if (row != null) {
                            rows.add(row);
                        }
                    }
                    for (String row : rows) {
                        pr.println(hex(entry) + "\t" + (idx++) + "\t" + row);
                        nr++;
                    }
                }
                boolean thumb = tmode != null
                    && currentProgram.getProgramContext().getValue(tmode, entry, false) != null
                    && currentProgram.getProgramContext().getValue(tmode, entry, false).intValue() == 1;
                Function thunked = f.isThunk() ? f.getThunkedFunction(true) : null;
                if (thunked != null && thunked.isExternal()) {
                    thunked = null; // an import with no address (Switch PLT)
                }
                pf.println(hex(entry) + "\t" + body.getNumAddresses() + "\t" + ninstr + "\t"
                    + (thumb ? 1 : 0) + "\t" + clean(f.getName(true)) + "\t"
                    + (thunked == null ? "" : hex(thunked.getEntryPoint())));
                nf++;
            }
        }
        println("functions: " + nf + ", refs: " + nr + " -> " + out);
    }

    /** Classifies a referenced address; derefs pool/GOT words once when allowed. */
    private String classify(Address t, AddressSetView body, boolean deref) {
        MemoryBlock b = mem.getBlock(t);
        if (b == null) {
            return null;
        }
        Function g = fm.getFunctionAt(t);
        if (g != null) {
            return "fptr\t" + hex(t) + "\t";
        }
        if (b.isExecute() && listing.getInstructionContaining(t) != null) {
            return null; // a reference into code that is not a function entry
        }
        if (deref && b.isInitialized() && (t.getOffset() & 3) == 0) {
            try {
                long w = mem.getInt(t) & 0xffffffffL;
                Address p = t.getNewAddress(w);
                if (mem.contains(p)) {
                    Function h = fm.getFunctionAt(p);
                    if (h == null && (w & 1) == 1) {
                        h = fm.getFunctionAt(t.getNewAddress(w & ~1L));
                    }
                    if (h != null) {
                        return "fptr\t" + hex(h.getEntryPoint()) + "\t";
                    }
                    if (body.contains(t) || isPoolWord(t)) {
                        String r = classify(p, body, false);
                        if (r != null) {
                            return r;
                        }
                    }
                }
            } catch (Exception e) {
                // unreadable word: fall through to a plain data reference
            }
        }
        String s = readString(t);
        if (s != null) {
            return "str\t" + hex(t) + "\t" + s;
        }
        if (body.contains(t)) {
            return null; // the function's own literal pool
        }
        return "data\t" + hex(t) + "\t";
    }

    /** A word in an executable block (literal pool) or a pointer-typed defined datum (GOT). */
    private boolean isPoolWord(Address t) {
        if (mem.getBlock(t).isExecute()) {
            return true;
        }
        Data d = listing.getDefinedDataAt(t);
        return d != null && d.isPointer();
    }

    /** A NUL-terminated printable string of at least 4 characters, escaped for TSV. */
    private String readString(Address t) {
        Data d = listing.getDefinedDataAt(t);
        if (d != null && d.hasStringValue()) {
            Object v = d.getValue();
            return v == null ? null : clean(v.toString());
        }
        if (d != null && !d.getDataType().getName().startsWith("undefined")) {
            return null;
        }
        StringBuilder sb = new StringBuilder();
        try {
            for (int i = 0; i < 512; i++) {
                int c = mem.getByte(t.add(i)) & 0xff;
                if (c == 0) {
                    return sb.length() >= 4 ? clean(sb.toString()) : null;
                }
                if (c == '\n' || c == '\t' || c == '\r') {
                    sb.append((char) c);
                } else if (c < 0x20 || c > 0x7e) {
                    if (c < 0x80) {
                        return null;
                    }
                    sb.append(String.format("\\x%02x", c)); // Shift-JIS / UTF-8 bytes
                } else {
                    sb.append((char) c);
                }
            }
        } catch (Exception e) {
            return null;
        }
        return null;
    }

    private static String clean(String s) {
        return s.replace("\\", "\\\\").replace("\t", "\\t").replace("\n", "\\n").replace("\r", "\\r");
    }

    private static String hex(Address a) {
        return String.format("%08x", a.getOffset());
    }
}
