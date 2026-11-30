// Prepare a raw-imported 3DS static module (code.bin) for analysis.
//
// Run as a -preScript right after importing code.bin with the BinaryLoader at its
// load address (0x100000) and an ARM v6 language. It:
//   1. splits the single raw block into text / rodata / data using the segment
//      table recorded in the CRS symbol dump, and sets their permissions;
//   2. labels every static.crs export with its mangled name (the demangler
//      analyzer turns these into namespaced names);
//   3. creates a function at every exported text address, in Thumb mode when the
//      exported address has bit 0 set;
//   4. turns off the Decompiler Parameter ID analyzer (slow, not needed).
//
// Usage (headless):
//   analyzeHeadless <projDir> <proj>/<folder> -import code.bin \
//       -loader BinaryLoader -loader-baseAddr 0x100000 -processor ARM:LE:32:v6 \
//       -scriptPath tools/ghidra -preScript Setup3dsStatic.java <3ds_symbols.tsv> \
//       <textEnd> <rodataStart> <rodataEnd> <dataStart> <dataEnd>
// For MHX: 0xc01404 0xc02000 0xdb0f60 0xdb1000 0xe5cfac (static.crs segment table).
// armcc places read-only constants (strings, vtables) after the code, inside the
// text segment.
// The TSV is the output of tools/symbols/cro_symbols.py.
// @category mhgu-decomp

import java.io.BufferedReader;
import java.io.FileReader;
import java.math.BigInteger;

import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.Address;
import ghidra.program.model.lang.Register;
import ghidra.program.model.listing.Function;
import ghidra.program.model.mem.Memory;
import ghidra.program.model.mem.MemoryBlock;
import ghidra.program.model.symbol.SourceType;
import ghidra.program.model.symbol.SymbolTable;

public class Setup3dsStatic extends GhidraScript {

    @Override
    public void run() throws Exception {
        String[] args = getScriptArgs();
        if (args.length < 6) {
            printerr("usage: Setup3dsStatic.java <tsv> <textEnd> <rodataStart> <rodataEnd> "
                + "<dataStart> <dataEnd>");
            return;
        }
        Address textEnd = toAddr(args[1]);
        Address roStart = toAddr(args[2]);
        Address roEnd = toAddr(args[3]);
        Address dataStart = toAddr(args[4]);
        Address dataEnd = toAddr(args[5]);

        splitBlocks(textEnd, roStart, roEnd, dataStart);
        // code.bin stores only the initialized part of the data segment; the rest of
        // the segment's size (per the CRS segment table) is .bss.
        Address fileEnd = currentProgram.getMaxAddress().add(1);
        if (dataEnd.compareTo(fileEnd) > 0) {
            MemoryBlock bss = currentProgram.getMemory().createUninitializedBlock(".bss",
                fileEnd, dataEnd.subtract(fileEnd), false);
            bss.setRead(true);
            bss.setWrite(true);
            println("block .bss " + bss.getStart() + "-" + bss.getEnd());
        }
        setAnalysisOption(currentProgram, "Decompiler Parameter ID", "false");

        SymbolTable st = currentProgram.getSymbolTable();
        Register tmode = currentProgram.getRegister("TMode");
        Memory mem = currentProgram.getMemory();
        int labels = 0, funcs = 0, thumb = 0, failed = 0;
        java.util.List<Address> starts = new java.util.ArrayList<>();
        try (BufferedReader r = new BufferedReader(new FileReader(args[0]))) {
            String[] cols = r.readLine().split("\t");
            int iModule = idx(cols, "module"), iKind = idx(cols, "kind"), iName = idx(cols, "name");
            int iSeg = idx(cols, "seg_type"), iAddr = idx(cols, "addr");
            for (String line; (line = r.readLine()) != null;) {
                String[] f = line.split("\t", -1);
                if (!f[iModule].equals("static") || !f[iKind].equals("export")) {
                    continue;
                }
                long raw = Long.parseLong(f[iAddr], 16);
                boolean isThumb = f[iSeg].equals("text") && (raw & 1) != 0;
                Address a = toAddr(raw & ~1L);
                if (!mem.contains(a)) {
                    failed++;
                    continue;
                }
                st.createLabel(a, f[iName], SourceType.IMPORTED);
                labels++;
                if (!f[iSeg].equals("text")) {
                    continue;
                }
                // Set every Thumb start before disassembling anything, so no earlier
                // flow has already decoded these addresses as ARM.
                if (isThumb) {
                    currentProgram.getProgramContext().setValue(tmode, a, a, BigInteger.ONE);
                    thumb++;
                }
                starts.add(a);
            }
        }
        for (Address a : starts) {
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
                printerr("function at " + a + ": " + e.getMessage());
                failed++;
            }
        }
        println(String.format("labels %d, functions %d (thumb %d), failed %d",
            labels, funcs, thumb, failed));
    }

    private void splitBlocks(Address textEnd, Address roStart, Address roEnd, Address dataStart)
            throws Exception {
        Memory mem = currentProgram.getMemory();
        // Cut points in ascending order; each split leaves the tail as a new block.
        for (Address cut : new Address[] { textEnd, roStart, roEnd, dataStart }) {
            MemoryBlock blk = mem.getBlock(cut);
            if (blk != null && !blk.getStart().equals(cut)) {
                mem.split(blk, cut);
            }
        }
        for (MemoryBlock blk : mem.getBlocks()) {
            Address s = blk.getStart();
            String name;
            boolean x = false, w = false;
            if (s.compareTo(textEnd) < 0) {
                name = ".text";
                x = true;
            }
            else if (s.compareTo(roStart) < 0) {
                name = ".pad_text";
            }
            else if (s.compareTo(roEnd) < 0) {
                name = ".rodata";
            }
            else if (s.compareTo(dataStart) < 0) {
                name = ".pad_rodata";
            }
            else {
                name = ".data";
                w = true;
            }
            blk.setName(name);
            blk.setRead(true);
            blk.setWrite(w);
            blk.setExecute(x);
            println("block " + name + " " + blk.getStart() + "-" + blk.getEnd());
        }
    }

    private static int idx(String[] cols, String name) {
        for (int i = 0; i < cols.length; i++) {
            if (cols[i].equals(name)) {
                return i;
            }
        }
        throw new IllegalArgumentException("missing column " + name);
    }
}
