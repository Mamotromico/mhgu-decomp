// Seed function starts from tools/nso/function_starts.py's starts.tsv.
//
// The starts come from binary evidence only (.ARM.exidx, relocation targets, exports,
// calls, tail branches and computed addresses; see docs/ledger.md, "Function
// boundaries"); this script only applies them, so Ghidra and the ledger share one list.
//
// Two uses:
//   * Pre-script on a fresh import, before auto-analysis: analysis then follows the
//     code from every start.
//       -import main.nso -preScript SeedFunctionStarts.java <starts.tsv>
//   * Post-script on an analysed program (tools/ghidra/inventory.py seed): a start
//     inside an existing function splits it; each split function's body is re-flowed
//     once all starts exist. Names, types and comments are kept.
//       -process main.nso -noanalysis -postScript SeedFunctionStarts.java <starts.tsv>
//
// Starts that cannot become functions (an address holding defined data, an
// undecodable instruction) are listed for review, as are functions the analysis
// created where the file has no start: those are never removed here.
// @category mhgu-decomp

import java.io.BufferedReader;
import java.io.File;
import java.io.FileReader;
import java.util.ArrayList;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Set;
import java.util.TreeSet;

import ghidra.app.cmd.function.CreateFunctionCmd;
import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.Address;
import ghidra.program.model.listing.Function;
import ghidra.program.model.listing.FunctionIterator;
import ghidra.program.model.mem.MemoryBlock;

public class SeedFunctionStarts extends GhidraScript {

    private static final int REPORT_LIMIT = 40;

    @Override
    public void run() throws Exception {
        String[] args = getScriptArgs();
        if (args.length < 1) {
            printerr("usage: SeedFunctionStarts.java <starts.tsv>");
            return;
        }
        TreeSet<Address> starts = readStarts(new File(args[0]));
        println("starts in file: " + starts.size());

        int created = 0, existed = 0;
        List<String> failed = new ArrayList<>();
        Set<Function> split = new LinkedHashSet<>();
        monitor.initialize(starts.size());
        monitor.setMessage("Seeding function starts");
        for (Address a : starts) {
            monitor.checkCancelled();
            monitor.incrementProgress(1);
            if (getFunctionAt(a) != null) {
                existed++;
                continue;
            }
            Function containing = getFunctionContaining(a);
            if (getInstructionAt(a) == null && getDataAt(a) == null) {
                disassemble(a);
            }
            if (getInstructionAt(a) == null) {
                failed.add(a + (getDataAt(a) != null ? " (defined data)" : " (no instruction)"));
                continue;
            }
            Function f = createFunction(a, null);
            if (f == null) {
                failed.add(a + " (createFunction failed)");
                continue;
            }
            created++;
            if (containing != null) {
                split.add(containing);
            }
        }

        monitor.initialize(split.size());
        monitor.setMessage("Re-flowing split functions");
        for (Function f : split) {
            monitor.checkCancelled();
            monitor.incrementProgress(1);
            if (!f.isDeleted()) {
                CreateFunctionCmd.fixupFunctionBody(currentProgram, f, monitor);
            }
        }

        List<String> unsupported = new ArrayList<>();
        FunctionIterator it = currentProgram.getFunctionManager().getFunctions(true);
        while (it.hasNext()) {
            Function f = it.next();
            Address ep = f.getEntryPoint();
            MemoryBlock b = getMemoryBlock(ep);
            if (f.isExternal() || b == null || !b.isExecute()) {
                continue;
            }
            if (!starts.contains(ep) && ep.compareTo(starts.last()) <= 0) {
                unsupported.add(ep.toString());
            }
        }

        println(String.format("created %d, already present %d, failed %d, split %d",
            created, existed, failed.size(), split.size()));
        report("failed starts", failed);
        report("functions with no start in the file (review; not removed)", unsupported);
    }

    private void report(String what, List<String> items) {
        if (items.isEmpty()) {
            return;
        }
        println(what + ": " + items.size());
        for (int i = 0; i < Math.min(items.size(), REPORT_LIMIT); i++) {
            println("  " + items.get(i));
        }
        if (items.size() > REPORT_LIMIT) {
            println("  ...");
        }
    }

    private TreeSet<Address> readStarts(File f) throws Exception {
        TreeSet<Address> out = new TreeSet<>();
        try (BufferedReader in = new BufferedReader(new FileReader(f))) {
            String header = in.readLine();
            if (header == null || !header.startsWith("addr\tevidence")) {
                throw new IllegalArgumentException(f + ": not a starts.tsv (header " + header + ")");
            }
            String line;
            while ((line = in.readLine()) != null) {
                if (line.isEmpty()) {
                    continue;
                }
                out.add(toAddr(Long.parseLong(line.substring(0, line.indexOf('\t')), 16)));
            }
        }
        return out;
    }
}
