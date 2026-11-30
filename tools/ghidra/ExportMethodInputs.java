// Export, for each class method that has no `this` parameter, its parameters and the
// registers and stack words the decompiler sees it read on entry.
//
// Usage (headless, read-only):
//   -postScript ExportMethodInputs.java <out.tsv> [controls]
//
// One row per function whose parent namespace is a class and that has no parameter
// named `this` (thunks are skipped; their targets are listed). Columns: entry, name
// (qualified), mangled (the `_Z` symbol at the entry, if any), cc (calling convention),
// params (`type@storage` joined by `;`), inputs (`r0`..`r3`, `s0`..`s15`, `d0`..`d7`
// and `stack+<offset>` read before written, each with `:d` when used directly, `:c`
// when only passed to calls with a set prototype, `:u` otherwise) and status (`ok`, or why the
// decompiler gave no result). this_static.py decides member or static from it.
// With `controls`, it lists functions with a known answer instead, in a column kind:
// `member` (const methods, `_ZNK`, which have `this`) and `free` (mangled functions
// outside any class, which pass arguments as a static method does).
// @category mhgu-decomp

import java.io.PrintWriter;
import java.util.Iterator;
import java.util.TreeMap;

import ghidra.app.decompiler.DecompInterface;
import ghidra.app.decompiler.DecompileResults;
import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.Address;
import ghidra.program.model.lang.Register;
import ghidra.program.model.listing.Function;
import ghidra.program.model.listing.Parameter;
import ghidra.program.model.pcode.HighFunction;
import ghidra.program.model.pcode.PcodeOp;
import ghidra.program.model.pcode.PcodeOpAST;
import ghidra.program.model.pcode.Varnode;
import ghidra.program.model.symbol.SourceType;
import ghidra.program.model.symbol.Symbol;
import ghidra.program.model.symbol.SymbolType;

public class ExportMethodInputs extends GhidraScript {
    @Override
    public void run() throws Exception {
        String[] args = getScriptArgs();
        String out = args.length > 0 ? args[0] : askFile("Output TSV", "Save").getPath();
        boolean controls = args.length > 1 && args[1].equals("controls");
        DecompInterface ifc = new DecompInterface();
        ifc.openProgram(currentProgram);
        int rows = 0, failed = 0;
        try (PrintWriter w = new PrintWriter(out)) {
            w.println("entry\tname\tmangled\tcc\tparams\tinputs\tstatus" + (controls ? "\tkind" : ""));
            for (Function f : currentProgram.getFunctionManager().getFunctions(true)) {
                if (monitor.isCancelled()) {
                    break;
                }
                if (f.isThunk()) {
                    continue;
                }
                boolean inClass = f.getParentNamespace().getSymbol().getSymbolType() == SymbolType.CLASS;
                boolean member = false;
                for (Parameter p : f.getParameters()) {
                    member |= p.getName().equals("this");
                }
                String mangled = "";
                for (Symbol s : currentProgram.getSymbolTable().getSymbols(f.getEntryPoint())) {
                    if (s.getName().startsWith("_Z")) {
                        mangled = s.getName();
                    }
                }
                String kind = "";
                if (controls) {
                    if (inClass && member && mangled.startsWith("_ZNK")) {
                        kind = "member";
                    } else if (!inClass && !mangled.isEmpty()) {
                        kind = "free";
                    } else {
                        continue;
                    }
                } else if (!inClass || member) {
                    continue;
                }
                StringBuilder params = new StringBuilder();
                for (Parameter p : f.getParameters()) {
                    if (params.length() > 0) {
                        params.append(';');
                    }
                    params.append(p.getDataType().getName().replace(' ', '_')).append('@')
                          .append(p.getVariableStorage().toString().replace(' ', '_'));
                }
                TreeMap<String, Character> inputs = new TreeMap<>();
                String status = "ok";
                DecompileResults r = ifc.decompileFunction(f, 60, monitor);
                HighFunction hf = r.getHighFunction();
                if (hf == null) {
                    status = "decompile failed";
                    failed++;
                } else {
                    for (Iterator<PcodeOpAST> it = hf.getPcodeOps(); it.hasNext();) {
                        PcodeOpAST op = it.next();
                        char use = 'd';
                        if (op.getOpcode() == PcodeOp.CALL || op.getOpcode() == PcodeOp.CALLIND) {
                            Function callee = op.getOpcode() == PcodeOp.CALL
                                    ? getFunctionAt(op.getInput(0).getAddress()) : null;
                            if (callee != null && callee.isThunk()) {
                                callee = callee.getThunkedFunction(true);
                            }
                            use = callee != null && callee.getSignatureSource() != SourceType.DEFAULT
                                    && callee.getSignatureSource() != SourceType.ANALYSIS ? 'c' : 'u';
                        }
                        for (int i = 0; i < op.getNumInputs(); i++) {
                            Varnode v = op.getInput(i);
                            if (v == null || !v.isInput()) {
                                continue;
                            }
                            String n = describe(v);
                            if (n != null) {
                                // d (used directly) beats c (passed to a locked prototype) beats u.
                                inputs.merge(n, use, (x, y) -> x == 'd' || y == 'd' ? 'd' : x == 'c' || y == 'c' ? 'c' : 'u');
                            }
                        }
                    }
                }
                w.println(f.getEntryPoint() + "\t" + f.getName(true) + "\t" + mangled + "\t"
                        + f.getCallingConventionName() + "\t" + params + "\t" + inputs.entrySet().stream().map(e -> e.getKey() + ":" + e.getValue())
                                .collect(java.util.stream.Collectors.joining(","))
                        + "\t" + status + (controls ? "\t" + kind : ""));
                rows++;
            }
        } finally {
            ifc.dispose();
        }
        println("methods without this: " + rows + " (" + failed + " not decompiled) -> " + out);
    }

    private String describe(Varnode v) {
        Address a = v.getAddress();
        if (a.isRegisterAddress()) {
            Register reg = currentProgram.getRegister(a, v.getSize());
            if (reg == null) {
                reg = currentProgram.getRegister(a);
            }
            if (reg == null) {
                return null;
            }
            String n = reg.getName();
            return n.matches("r[0-3]|s([0-9]|1[0-5])|d[0-7]") ? n : null;
        }
        if (a.isStackAddress() && a.getOffset() >= 0) {
            return "stack+" + a.getOffset();
        }
        return null;
    }
}
