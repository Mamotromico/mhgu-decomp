// Seed function starts from binary evidence, before auto-analysis.
//
// Sources (see docs/binary.md, "Function boundaries"):
//   1. .ARM.exidx, located through the MOD0 header's eh_frame_hdr fields.
//   2. R_ARM_RELATIVE relocation targets that land in an executable block
//      (vtable slots, function-pointer tables).
//
// Run it on a freshly imported, unanalysed program, then run auto-analysis.
// GUI: Script Manager -> category mhgu-decomp -> SeedFunctionStarts.java
// Headless: -noanalysis -postScript SeedFunctionStarts.java, then analyse.
// @category mhgu-decomp

import java.util.TreeSet;

import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.Address;
import ghidra.program.model.listing.Function;
import ghidra.program.model.mem.Memory;
import ghidra.program.model.mem.MemoryBlock;
import ghidra.program.model.reloc.Relocation;

public class SeedFunctionStarts extends GhidraScript {

    private static final int R_ARM_RELATIVE = 23;

    @Override
    public void run() throws Exception {
        Memory mem = currentProgram.getMemory();
        Address base = currentProgram.getMinAddress();

        TreeSet<Address> exidx = collectExidx(mem, base);
        TreeSet<Address> relocs = collectRelocTargets(mem);

        TreeSet<Address> all = new TreeSet<>(exidx);
        all.addAll(relocs);
        int onlyReloc = all.size() - exidx.size();
        println(String.format("exidx starts: %d, reloc targets: %d, union: %d (%d only from relocs)",
            exidx.size(), relocs.size(), all.size(), onlyReloc));

        int created = 0, existed = 0, failed = 0;
        monitor.initialize(all.size());
        monitor.setMessage("Seeding function starts");
        for (Address a : all) {
            monitor.checkCancelled();
            monitor.incrementProgress(1);
            if (getFunctionAt(a) != null) {
                existed++;
                continue;
            }
            if (getInstructionAt(a) == null) {
                disassemble(a);
            }
            Function f = createFunction(a, null);
            if (f != null) {
                created++;
            }
            else {
                failed++;
            }
        }
        println(String.format("created %d, already present %d, failed %d", created, existed, failed));
    }

    // MOD0 layout (offsets relative to MOD0 itself): magic, dynamic, bss_start,
    // bss_end, eh_frame_hdr_start, eh_frame_hdr_end, module_object.
    private TreeSet<Address> collectExidx(Memory mem, Address base) throws Exception {
        TreeSet<Address> out = new TreeSet<>();
        Address mod0 = base.add(mem.getInt(base.add(4)) & 0xffffffffL);
        if (mem.getInt(mod0) != 0x30444f4d) { // "MOD0"
            printerr("MOD0 header not found at " + mod0 + "; skipping .ARM.exidx");
            return out;
        }
        Address start = mod0.add(mem.getInt(mod0.add(16)));
        Address end = mod0.add(mem.getInt(mod0.add(20)));
        println(".ARM.exidx: " + start + " - " + end);

        for (Address e = start; e.compareTo(end) < 0; e = e.add(8)) {
            int word = mem.getInt(e);
            int off = (word << 1) >> 1; // PREL31, sign-extended
            Address target = e.add(off);
            if (isExecutable(mem, target)) {
                out.add(target);
            }
        }
        return out;
    }

    private TreeSet<Address> collectRelocTargets(Memory mem) throws Exception {
        TreeSet<Address> out = new TreeSet<>();
        java.util.Map<Integer, Integer> types = new java.util.TreeMap<>();
        var it = currentProgram.getRelocationTable().getRelocations();
        while (it.hasNext()) {
            Relocation r = it.next();
            types.merge(r.getType(), 1, Integer::sum);
            if (r.getType() != R_ARM_RELATIVE) {
                continue;
            }
            MemoryBlock src = mem.getBlock(r.getAddress());
            if (src == null || src.isExecute()) {
                continue; // only pointers stored in data count
            }
            long value = mem.getInt(r.getAddress()) & 0xffffffffL;
            Address target = r.getAddress().getNewAddress(value);
            if ((value & 3) == 0 && isExecutable(mem, target)) {
                out.add(target);
            }
        }
        println("relocation types seen (type=count): " + types);
        return out;
    }

    private static boolean isExecutable(Memory mem, Address a) {
        MemoryBlock b = mem.getBlock(a);
        return b != null && b.isExecute() && b.isInitialized();
    }
}
