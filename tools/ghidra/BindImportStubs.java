// Turn armcc import stubs into thunks of their (linked) targets.
//
// A 3DS module calls an imported function through a stub: `ldr pc, [pc, #-4]`
// followed by the address word, which the loader patches. tools/symbols/cro_link.py
// patches those words; this script then, for every stub in an executable block whose
// word points into executable memory:
//   1. creates the target function if it is missing (bit 0 of the word: Thumb);
//   2. cuts the stub out of any function body that absorbed it as a jump target;
//   3. creates a function at the stub and makes it a thunk of the target;
//   4. marks branches into the stub as tail calls (flow override CALL_RETURN).
// Afterwards the decompiler and ExportCallGraph.java see calls through the stub as
// calls to the target.
//
// Usage (headless): -postScript BindImportStubs.java
// @category mhgu-decomp

import java.math.BigInteger;

import ghidra.app.cmd.function.CreateFunctionCmd;
import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.Address;
import ghidra.program.model.address.AddressSet;
import ghidra.program.model.listing.FlowOverride;
import ghidra.program.model.listing.Function;
import ghidra.program.model.listing.Instruction;
import ghidra.program.model.symbol.Reference;
import ghidra.program.model.mem.Memory;
import ghidra.program.model.mem.MemoryBlock;

public class BindImportStubs extends GhidraScript {
    private static final int LDR_PC_PC_M4 = 0xe51ff004;

    @Override
    public void run() throws Exception {
        Memory mem = currentProgram.getMemory();
        var tmode = currentProgram.getRegister("TMode");
        int stubs = 0, bound = 0, cut = 0, failed = 0, tails = 0;
        for (MemoryBlock b : mem.getBlocks()) {
            if (!b.isExecute() || !b.isInitialized()) {
                continue;
            }
            for (Address a = b.getStart(); a.add(8).compareTo(b.getEnd()) <= 0; a = a.add(4)) {
                monitor.checkCancelled();
                if (mem.getInt(a) != LDR_PC_PC_M4) {
                    continue;
                }
                long w = mem.getInt(a.add(4)) & 0xffffffffL;
                Address t = toAddr(w & ~1L);
                MemoryBlock tb = mem.getBlock(t);
                if (tb == null || !tb.isExecute()) {
                    continue;
                }
                stubs++;
                try {
                    Function target = getFunctionAt(t);
                    if (target == null) {
                        if ((w & 1) != 0) {
                            currentProgram.getProgramContext().setValue(tmode, t, t, BigInteger.ONE);
                        }
                        if (getInstructionAt(t) == null) {
                            disassemble(t);
                        }
                        target = createFunction(t, null);
                    }
                    if (getInstructionAt(a) == null) {
                        disassemble(a);
                    }
                    AddressSet stub = new AddressSet(a, a.add(7));
                    Function own = getFunctionAt(a);
                    java.util.List<Function> overlapping = new java.util.ArrayList<>();
                    currentProgram.getFunctionManager().getFunctionsOverlapping(stub)
                        .forEachRemaining(overlapping::add);
                    for (Function g : overlapping) {
                        if (!g.getEntryPoint().equals(a)) {
                            g.setBody(g.getBody().subtract(stub));
                            cut++;
                        }
                    }
                    if (own == null) {
                        CreateFunctionCmd cmd = new CreateFunctionCmd(a);
                        if (!cmd.applyTo(currentProgram, monitor)) {
                            failed++;
                            continue;
                        }
                        own = getFunctionAt(a);
                    }
                    if (own != null && target != null && !own.equals(target)) {
                        own.setThunkedFunction(target);
                        bound++;
                        // A branch into the stub is a tail call: without the override the
                        // decompiler follows it into the stub's indirect jump.
                        for (Reference r : getReferencesTo(a)) {
                            Instruction ins = getInstructionAt(r.getFromAddress());
                            if (ins != null && r.getReferenceType().isJump()
                                    && ins.getFlowOverride() == FlowOverride.NONE) {
                                ins.setFlowOverride(FlowOverride.CALL_RETURN);
                                tails++;
                            }
                        }
                    }
                    else {
                        failed++;
                    }
                }
                catch (Exception e) {
                    printerr("stub at " + a + ": " + e.getMessage());
                    failed++;
                }
            }
        }
        println(String.format("import stubs %d, bound %d, bodies cut %d, tail branches %d, failed %d",
            stubs, bound, cut, tails, failed));
    }
}
