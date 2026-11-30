// Add linked 3DS CRO modules to a program holding the static module.
//
// Run as a -preScript after Setup3dsStatic.java, on the code.bin and cro.bin written
// by tools/symbols/cro_link.py. It:
//   1. creates one memory block per CRO segment (text rx, rodata r, data rw,
//      bss rw uninitialized), named <module>.<type>;
//   2. labels every CRO export with its mangled name;
//   3. creates functions at exported CRO text addresses and at the relocation
//      seeds (bit 0 set: Thumb).
//
// Usage (headless):
//   analyzeHeadless <projDir> <proj>/<folder> -import <linked>/code.bin \
//       -loader BinaryLoader -loader-baseAddr 0x100000 -processor ARM:LE:32:v6 \
//       -scriptPath tools/ghidra \
//       -preScript Setup3dsStatic.java <3ds_symbols.tsv> <segment bounds...> \
//       -preScript LoadCroImage.java <linked dir> <cro base>
// @category mhgu-decomp

import java.io.BufferedReader;
import java.io.ByteArrayInputStream;
import java.io.File;
import java.io.FileReader;
import java.io.RandomAccessFile;
import java.math.BigInteger;
import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;

import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.Address;
import ghidra.program.model.lang.Register;
import ghidra.program.model.listing.Function;
import ghidra.program.model.mem.Memory;
import ghidra.program.model.mem.MemoryBlock;
import ghidra.program.model.symbol.SourceType;
import ghidra.program.model.symbol.SymbolTable;

public class LoadCroImage extends GhidraScript {

    @Override
    public void run() throws Exception {
        String[] args = getScriptArgs();
        if (args.length < 2) {
            printerr("usage: LoadCroImage.java <linked dir> <cro base>");
            return;
        }
        File dir = new File(args[0]);
        long base = Long.decode(args[1]);
        Memory mem = currentProgram.getMemory();
        int blocks = 0;
        try (RandomAccessFile img = new RandomAccessFile(new File(dir, "cro.bin"), "r");
             BufferedReader r = new BufferedReader(new FileReader(new File(dir, "layout.tsv")))) {
            r.readLine();
            for (String line; (line = r.readLine()) != null;) {
                String[] f = line.split("\t", -1);
                String type = f[2];
                long addr = Long.parseLong(f[3], 16);
                long size = Long.parseLong(f[4], 16);
                Address a = toAddr(addr);
                MemoryBlock b;
                if (type.equals("bss")) {
                    b = mem.createUninitializedBlock(f[0] + ".bss", a, size, false);
                }
                else {
                    byte[] bytes = new byte[(int) size];
                    img.seek(addr - base);
                    img.readFully(bytes);
                    b = mem.createInitializedBlock(f[0] + "." + type, a,
                        new ByteArrayInputStream(bytes), size, monitor, false);
                }
                b.setRead(true);
                b.setWrite(type.equals("data") || type.equals("bss"));
                b.setExecute(type.equals("text"));
                blocks++;
            }
        }

        SymbolTable st = currentProgram.getSymbolTable();
        Set<Long> starts = new LinkedHashSet<>();
        int labels = 0;
        try (BufferedReader r = new BufferedReader(new FileReader(new File(dir, "labels.tsv")))) {
            r.readLine();
            for (String line; (line = r.readLine()) != null;) {
                String[] f = line.split("\t", -1);
                if (f[3].equals("static")) {
                    continue; // labelled by Setup3dsStatic.java
                }
                long raw = Long.parseLong(f[0], 16);
                Address a = toAddr(raw & ~1L);
                if (!mem.contains(a)) {
                    continue;
                }
                st.createLabel(a, f[1], SourceType.IMPORTED);
                labels++;
                if (f[4].equals("text")) {
                    starts.add(raw);
                }
            }
        }
        try (BufferedReader r = new BufferedReader(new FileReader(new File(dir, "seeds.tsv")))) {
            r.readLine();
            for (String line; (line = r.readLine()) != null;) {
                starts.add(Long.parseLong(line.trim(), 16));
            }
        }

        Register tmode = currentProgram.getRegister("TMode");
        List<Address> todo = new ArrayList<>();
        for (long raw : starts) {
            Address a = toAddr(raw & ~1L);
            MemoryBlock b = mem.getBlock(a);
            if (b == null || !b.isExecute()) {
                continue;
            }
            if ((raw & 1) != 0) {
                currentProgram.getProgramContext().setValue(tmode, a, a, BigInteger.ONE);
            }
            todo.add(a);
        }
        int funcs = 0, failed = 0;
        for (Address a : todo) {
            try {
                if (getInstructionAt(a) == null) {
                    disassemble(a);
                }
                Function fn = getFunctionAt(a);
                if (fn == null) {
                    fn = createFunction(a, null);
                }
                if (fn != null) {
                    funcs++;
                }
                else {
                    failed++;
                }
            }
            catch (Exception e) {
                failed++;
            }
        }
        println(String.format("CRO blocks %d, labels %d, functions %d, failed %d",
            blocks, labels, funcs, failed));
    }
}
