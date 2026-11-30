// Export the slots of every exported vtable (`_ZTV*` symbols) of the current program.
//
// Usage (headless, read-only):
//   -postScript ExportVtableSlots.java <out.tsv>
//
// Writes one row per slot: vtable (the `_ZTV` symbol's address), sym, slot, target
// (function entry) and name (the function's qualified name, empty while Ghidra's
// default). Slots start after the offset-to-top and type-info words and end at the
// first word that is not a function entry, so only the primary vtable is listed.
// vtable_names.py reads it; run it after the imports whose names it should carry.
// @category mhgu-decomp

import java.io.PrintWriter;

import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.Address;
import ghidra.program.model.listing.Function;
import ghidra.program.model.listing.FunctionManager;
import ghidra.program.model.symbol.SourceType;
import ghidra.program.model.symbol.Symbol;

public class ExportVtableSlots extends GhidraScript {
    @Override
    public void run() throws Exception {
        String[] args = getScriptArgs();
        String out = args.length > 0 ? args[0] : askFile("Output TSV", "Save").getPath();
        FunctionManager fm = currentProgram.getFunctionManager();
        int vtables = 0, slots = 0;
        try (PrintWriter w = new PrintWriter(out)) {
            w.println("vtable\tsym\tslot\ttarget\tname");
            for (Symbol s : currentProgram.getSymbolTable().getAllSymbols(true)) {
                if (!s.getName().startsWith("_ZTV")) {
                    continue;
                }
                vtables++;
                Address a = s.getAddress().add(8);
                for (int i = 0; i < 1024; i++) {
                    long v;
                    try {
                        v = getInt(a.add(4L * i)) & 0xffffffffL;
                    } catch (Exception e) {
                        break;
                    }
                    Function f = fm.getFunctionAt(toAddr(v & ~1L));
                    if (f == null) {
                        break;
                    }
                    String name = f.getSymbol().getSource() == SourceType.DEFAULT ? "" : f.getName(true);
                    w.println(s.getAddress() + "\t" + s.getName() + "\t" + i + "\t" + f.getEntryPoint() + "\t" + name);
                    slots++;
                }
            }
        }
        println("vtables " + vtables + ", slots " + slots + " -> " + out);
    }
}
