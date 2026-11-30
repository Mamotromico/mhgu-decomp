// Create functions at every entry of a self-relative init table.
//
// armcc (3DS) emits the C++ static-initializer table as 32-bit words holding
// `function - entry_address`; the runtime walks it at start-up. Analysis does not
// follow it, so the initializers (which call the MtDTI constructor) are otherwise
// left undisassembled. Thumb entries have bit 0 set.
//
// Usage (headless): -postScript SeedInitArray.java <tableStart> <tableEnd>
//   (tableEnd exclusive). For MHX 3DS: 0xdaf288 0xdb0f60.
// @category mhgu-decomp

import java.math.BigInteger;

import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.Address;
import ghidra.program.model.mem.Memory;
import ghidra.program.model.mem.MemoryBlock;

public class SeedInitArray extends GhidraScript {

    @Override
    public void run() throws Exception {
        String[] args = getScriptArgs();
        if (args.length < 2) {
            printerr("usage: SeedInitArray.java <tableStart> <tableEnd>");
            return;
        }
        Address start = toAddr(args[0]);
        Address end = toAddr(args[1]);
        Memory mem = currentProgram.getMemory();
        var tmode = currentProgram.getRegister("TMode");
        int entries = 0, created = 0, existed = 0, skipped = 0;
        for (Address e = start; e.compareTo(end) < 0; e = e.add(4)) {
            entries++;
            long raw = (e.getOffset() + mem.getInt(e)) & 0xffffffffL;
            Address f = toAddr(raw & ~1L);
            MemoryBlock b = mem.getBlock(f);
            if (b == null || !b.isExecute()) {
                skipped++;
                continue;
            }
            if (getFunctionAt(f) != null) {
                existed++;
                continue;
            }
            try {
                if (getInstructionAt(f) == null) {
                    if ((raw & 1) != 0 && tmode != null) {
                        currentProgram.getProgramContext().setValue(tmode, f, f, BigInteger.ONE);
                    }
                    disassemble(f);
                }
                if (createFunction(f, null) != null) {
                    created++;
                }
            }
            catch (Exception ex) {
                printerr("entry " + e + " -> " + f + ": " + ex.getMessage());
            }
        }
        println(String.format("init table %s-%s: %d entries, created %d, existed %d, skipped %d",
            start, end, entries, created, existed, skipped));
    }
}
