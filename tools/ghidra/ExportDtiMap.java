// Export the MT Framework DTI class map of the current program.
//
// For every call to the MtDTI constructor:
//   MtDTI::MtDTI(this, name, parentDti, size, a4, a5, a6)
// followed by the store of the MyDTI subclass vtable into the DTI object, it
// records the class name, parent, size and the MyDTI vtable, then follows the
// MyDTI vtable's newInstance() slot to the class constructor (inlined or
// called) and the class vtable, and dumps the class vtable's slots.
//
// Usage:
//   GUI: Script Manager -> mhgu-decomp -> ExportDtiMap.java; it asks for the
//        MtDTI constructor address and the output directory.
//   Headless: -postScript ExportDtiMap.java <ctorAddr> <outDir>
//
// Classes without an instance (abstract bases) get their vtable from a `Class::vtable`
// symbol, or from the base vtables their derived constructors install (anchored at
// known ancestor vtables, unanimous). Pass --no-symbol-vtables after <outDir> to skip
// the symbols (used to score the constructor method against them).
//
// Output (deterministic, sorted by DTI address):
//   <outDir>/dti.tsv          one row per DTI
//   <outDir>/dti_vtables.tsv  one row per class vtable slot
// Output is derived from the binary: keep it under baserom/work/.
// @category mhgu-decomp

import java.io.File;
import java.io.PrintWriter;
import java.util.ArrayList;
import java.util.HashSet;
import java.util.Set;
import java.util.Iterator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.TreeMap;
import java.util.TreeSet;

import ghidra.app.decompiler.DecompInterface;
import ghidra.app.decompiler.DecompileResults;
import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.Address;
import ghidra.program.model.address.AddressSpace;
import ghidra.program.model.listing.Function;
import ghidra.program.model.mem.Memory;
import ghidra.program.model.mem.MemoryBlock;
import ghidra.program.model.pcode.HighFunction;
import ghidra.program.model.pcode.HighVariable;
import ghidra.program.model.pcode.PcodeOp;
import ghidra.program.model.pcode.PcodeOpAST;
import ghidra.program.model.pcode.Varnode;
import ghidra.program.model.symbol.Reference;
import ghidra.program.model.symbol.Symbol;

public class ExportDtiMap extends GhidraScript {

    private static final int NEW_INSTANCE_SLOT = 2;
    private static final int MAX_SLOTS = 1024;
    private static final int TIMEOUT = 120;

    private Memory mem;
    private AddressSpace ram;
    private DecompInterface ifc;
    private final Set<Address> ctors = new HashSet<>();
    private final Map<Long, HighFunction> hfCache = new TreeMap<>();
    private int unresolved;

    static class Dti {
        Address initFunc, dti, name, parent, myDtiVtable, newInstance, ctor, vtable;
        String nameStr = "", note = "";
        long size, a4, a5, a6;
        List<Address> slots = new ArrayList<>();
    }

    @Override
    public void run() throws Exception {
        mem = currentProgram.getMemory();
        ram = currentProgram.getAddressFactory().getDefaultAddressSpace();

        String[] args = getScriptArgs();
        String ctorArg;
        File outDir;
        if (args.length >= 2) {
            ctorArg = args[0];
            outDir = new File(args[1]);
        }
        else {
            ctorArg = askString("ExportDtiMap", "MtDTI constructor address, or 'auto'", "auto");
            outDir = askDirectory("ExportDtiMap", "Output directory (under baserom/work/)");
        }
        if (!outDir.isDirectory() && !outDir.mkdirs()) {
            printerr("cannot create " + outDir);
            return;
        }

        ifc = new DecompInterface();
        ifc.openProgram(currentProgram);

        Address ctorAddr = ctorArg.equals("auto") ? findCtor() : toAddr(ctorArg);
        if (ctorAddr == null) {
            printerr("could not identify the MtDTI constructor; pass its address");
            ifc.dispose();
            return;
        }

        // The constructor and every thunk of it (3DS CRO import veneers).
        ctors.add(ctorAddr);
        for (Function f : currentProgram.getFunctionManager().getFunctions(true)) {
            Function t = f.isThunk() ? f.getThunkedFunction(true) : null;
            if (t != null && t.getEntryPoint().equals(ctorAddr)) {
                ctors.add(f.getEntryPoint());
            }
        }

        // Callers of the constructor, grouped by containing function.
        TreeSet<Address> callers = new TreeSet<>();
        int orphan = 0;
        for (Address c : ctors) {
            for (Reference r : getReferencesTo(c)) {
                if (!r.getReferenceType().isCall()) {
                    continue;
                }
                Function f = getFunctionContaining(r.getFromAddress());
                if (f == null) {
                    orphan++;
                    continue;
                }
                if (!ctors.contains(f.getEntryPoint())) {
                    callers.add(f.getEntryPoint());
                }
            }
        }
        println("constructor " + ctorAddr + " (+" + (ctors.size() - 1) + " thunks): "
            + callers.size() + " calling functions, " + orphan + " calls outside any function");
        boolean useSymbols = !List.of(args).contains("--no-symbol-vtables");
        if (args.length >= 3 && args[2].matches("\\d+")) { // debug: first N calling functions
            int limit = Integer.parseInt(args[2]);
            while (callers.size() > limit) {
                callers.pollLast();
            }
        }

        TreeMap<Address, Dti> out = new TreeMap<>();
        int failedInit = 0;
        monitor.initialize(callers.size());
        monitor.setMessage("ExportDtiMap: static initializers");
        for (Address fa : callers) {
            monitor.checkCancelled();
            monitor.incrementProgress(1);
            HighFunction hf = decompile(getFunctionAt(fa));
            if (hf == null) {
                failedInit++;
                printerr("decompile failed: " + fa);
                continue;
            }
            for (Dti d : scanInitializer(hf, fa, ctorAddr)) {
                out.put(d.dti, d);
            }
        }

        monitor.initialize(out.size());
        monitor.setMessage("ExportDtiMap: newInstance / vtables");
        for (Dti d : out.values()) {
            monitor.checkCancelled();
            monitor.incrementProgress(1);
            resolveClass(d);
        }
        if (useSymbols) {
            resolveFromSymbols(out);
        }
        resolveFromDerived(out);
        ifc.dispose();

        write(outDir, out);
        int withVt = 0;
        for (Dti d : out.values()) {
            if (d.vtable != null) {
                withVt++;
            }
        }
        println(String.format("DTIs: %d, with class vtable: %d, failed initializers: %d",
            out.size(), withVt, failedInit));
        println("wrote " + new File(outDir, "dti.tsv") + " and dti_vtables.tsv");
    }

    // ---- constructor detection ----------------------------------------------

    // Candidates: the first call after each instruction that references a labelled
    // `Class::DTI` object. Confirmed by decompiling a few callers: the call's name
    // argument must be the DTI's class name.
    private Address findCtor() throws Exception {
        Map<Address, Integer> counts = new TreeMap<>();
        Map<Address, String> dtiNames = new TreeMap<>();
        for (Symbol s : currentProgram.getSymbolTable().getAllSymbols(false)) {
            String cls = dtiClass(s);
            if (cls == null) {
                continue;
            }
            dtiNames.put(s.getAddress(), cls);
            for (Address from : instructionRefs(s.getAddress())) {
                Address t = nextCallTarget(from);
                if (t != null) {
                    counts.merge(t, 1, Integer::sum);
                }
            }
        }
        println("labelled DTI objects: " + dtiNames.size());
        List<Map.Entry<Address, Integer>> ranked = new ArrayList<>(counts.entrySet());
        ranked.sort((x, y) -> y.getValue() - x.getValue());
        for (int i = 0; i < Math.min(5, ranked.size()); i++) {
            Address cand = ranked.get(i).getKey();
            int ok = 0, tried = 0;
            for (Reference r : getReferencesTo(cand)) {
                if (tried >= 20 || !r.getReferenceType().isCall()) {
                    continue;
                }
                Function f = getFunctionContaining(r.getFromAddress());
                HighFunction hf = f == null ? null : decompile(f);
                if (hf == null) {
                    continue;
                }
                tried++;
                for (Dti d : scanInitializer(hf, f.getEntryPoint(), cand)) {
                    String cls = dtiNames.get(d.dti);
                    // A labelled DTI must carry its own class name; an unlabelled one
                    // (not exported) must at least carry a class-like identifier.
                    boolean match = cls != null ? d.nameStr.endsWith(cls)
                        : d.nameStr.matches("[A-Za-z_][A-Za-z0-9_:]{2,}");
                    if (match && d.name != null) {
                        ok++;
                    }
                }
            }
            println(String.format("candidate %s: %d DTI refs, %d name matches",
                cand, ranked.get(i).getValue(), ok));
            if (ok >= 2) {
                return cand;
            }
        }
        return null;
    }

    // Unqualified class name if the symbol is a `Class::DTI` object (demangled or not).
    private static String dtiClass(Symbol s) {
        String n = s.getName();
        if (n.equals("DTI") && s.getParentNamespace() != null
            && !s.getParentNamespace().isGlobal()) {
            return s.getParentNamespace().getName();
        }
        if (n.startsWith("_ZN") && n.endsWith("3DTIE")) {
            // _ZN <len><name>... 3DTI E: the last component before DTI is the class.
            String rest = n.substring(3, n.length() - 5);
            String last = null;
            for (int i = 0; i < rest.length();) {
                int j = i;
                while (j < rest.length() && Character.isDigit(rest.charAt(j))) {
                    j++;
                }
                if (j == i) {
                    return null;
                }
                int len = Integer.parseInt(rest.substring(i, j));
                last = rest.substring(j, Math.min(rest.length(), j + len));
                i = j + len;
            }
            return last;
        }
        return null;
    }

    // Instructions referencing `a`, directly or through a literal-pool word.
    private List<Address> instructionRefs(Address a) {
        List<Address> out = new ArrayList<>();
        for (Reference r : getReferencesTo(a)) {
            Address from = r.getFromAddress();
            if (getInstructionAt(from) != null) {
                out.add(from);
            }
            else {
                for (Reference r2 : getReferencesTo(from)) {
                    if (getInstructionAt(r2.getFromAddress()) != null) {
                        out.add(r2.getFromAddress());
                    }
                }
            }
        }
        return out;
    }

    private Address nextCallTarget(Address from) {
        ghidra.program.model.listing.Instruction in = getInstructionAt(from);
        for (int i = 0; in != null && i < 12; i++, in = in.getNext()) {
            if (in.getFlowType().isCall()) {
                Address[] flows = in.getFlows();
                return flows.length == 1 ? flows[0] : null;
            }
        }
        return null;
    }

    // ---- static initializers ------------------------------------------------

    private List<Dti> scanInitializer(HighFunction hf, Address fa, Address ctorAddr) {
        List<Dti> found = new ArrayList<>();
        List<PcodeOpAST> ops = new ArrayList<>();
        hf.getPcodeOps().forEachRemaining(ops::add);
        for (int i = 0; i < ops.size(); i++) {
            PcodeOp op = ops.get(i);
            if (op.getOpcode() != PcodeOp.CALL || !ctors.contains(op.getInput(0).getAddress())) {
                continue;
            }
            Dti d = new Dti();
            d.initFunc = fa;
            d.dti = addr(eval(arg(op, 1)));
            d.name = addr(eval(arg(op, 2)));
            d.parent = addr(eval(arg(op, 3)));
            d.size = orZero(eval(arg(op, 4)));
            d.a4 = orZero(eval(arg(op, 5)));
            d.a5 = orZero(eval(arg(op, 6)));
            d.a6 = orZero(eval(arg(op, 7)));
            if (d.dti == null) {
                if (unresolved++ < 3) {
                    printerr("unresolved DTI object at call " + op.getSeqnum().getTarget()
                        + ": " + op + "\n" + dump(arg(op, 1), 0));
                }
                continue;
            }
            if (d.name != null) {
                d.nameStr = readCString(d.name);
            }
            // The MyDTI vtable is stored into the DTI object after the call: through
            // its address (clang) or through the constructor's return value (armcc).
            HighVariable ret = op.getOutput() == null ? null : op.getOutput().getHigh();
            for (int j = i + 1; j < ops.size(); j++) {
                PcodeOp s = ops.get(j);
                if (s.getOpcode() == PcodeOp.CALL && ctors.contains(s.getInput(0).getAddress())) {
                    break;
                }
                if (s.getOpcode() == PcodeOp.STORE) {
                    Long p = eval(s.getInput(1));
                    Varnode base = stripOffsetZero(s.getInput(1));
                    boolean viaReturn = ret != null && base != null && base.getHigh() == ret;
                    if (viaReturn || (p != null && p == d.dti.getOffset())) {
                        d.myDtiVtable = addr(eval(s.getInput(2)));
                        break;
                    }
                }
            }
            found.add(d);
        }
        return found;
    }

    // ---- newInstance -> constructor -> class vtable -------------------------

    /**
     * armcc: `p = BaseCtor(obj); *p = vtable;` - the base constructor returns `this`
     * (its argument is often lost on an unknown signature). The vtable stored through
     * the first call result that receives one.
     */
    private Address baseCtorResultStore(HighFunction hf) {
        for (Iterator<PcodeOpAST> it = hf.getPcodeOps(); it.hasNext();) {
            PcodeOp op = it.next();
            if (op.getOpcode() == PcodeOp.CALL && op.getOutput() != null
                && op.getOutput().getHigh() != null) {
                Set<HighVariable> res = new HashSet<>();
                res.add(op.getOutput().getHigh());
                Address vt = lastVtableStore(hf, res);
                if (vt != null) {
                    return vt;
                }
            }
        }
        return null;
    }

    private void resolveClass(Dti d) throws Exception {
        if (d.myDtiVtable == null) {
            d.note = "no MyDTI vtable store";
            return;
        }
        Address slot = d.myDtiVtable.add(4L * NEW_INSTANCE_SLOT);
        d.newInstance = readPtr(slot);
        if (d.newInstance != null) {
            ensureFunction(d.newInstance);
            d.newInstance = d.newInstance.getNewAddress(d.newInstance.getOffset() & ~1L);
        }
        if (d.newInstance == null || !isCode(d.newInstance)) {
            d.note = "newInstance slot not code";
            return;
        }
        Function ni = getFunctionAt(d.newInstance);
        if (ni == null) {
            ni = createFunction(d.newInstance, null);
        }
        HighFunction hf = decompile(ni);
        if (hf == null) {
            d.note = "newInstance decompile failed";
            return;
        }
        // The object newInstance() returns; only stores into it count (not members).
        Set<HighVariable> obj = returnedHighs(hf);
        // Inlined constructor: the last vtable store at offset 0 of the returned object.
        Address vt = lastVtableStore(hf, obj);
        if (vt == null) {
            vt = baseCtorResultStore(hf);
        }
        if (vt != null) {
            d.vtable = vt;
            d.ctor = d.newInstance;
        }
        else {
            // Called constructor: the first call whose `this` is the returned object.
            for (Iterator<PcodeOpAST> it = hf.getPcodeOps(); it.hasNext();) {
                PcodeOp op = it.next();
                if (op.getOpcode() != PcodeOp.CALL || op.getNumInputs() < 2) {
                    continue;
                }
                Varnode self = stripOffsetZero(op.getInput(1));
                if (self == null || !obj.contains(self.getHigh())) {
                    continue;
                }
                Function c = getFunctionAt(op.getInput(0).getAddress());
                if (c != null && c.isThunk() && c.getThunkedFunction(true) != null) {
                    c = c.getThunkedFunction(true); // 3DS import stub into a CRO
                }
                HighFunction chf = c == null ? null : decompile(c);
                Address cvt = chf == null ? null : lastVtableStore(chf, thisParam(chf));
                if (cvt == null && chf != null) {
                    cvt = baseCtorResultStore(chf);
                }
                if (cvt != null) {
                    d.ctor = c.getEntryPoint();
                    d.vtable = cvt;
                    break;
                }
            }
        }
        if (d.vtable == null) {
            d.note = NO_VTABLE;
            return;
        }
        readSlots(d);
    }

    // ---- classes without an instance (abstract bases) ------------------------

    private static final String NO_VTABLE = "class vtable not found (abstract or no instance)";

    // A labelled `Class::vtable` (the symbol sits on the header, 8 bytes before slot 0).
    private void resolveFromSymbols(TreeMap<Address, Dti> out) throws Exception {
        Map<String, Address> byClass = new TreeMap<>();
        for (Symbol s : currentProgram.getSymbolTable().getSymbols("vtable")) {
            byClass.putIfAbsent(s.getParentNamespace().getName(true), s.getAddress().add(8));
        }
        int found = 0;
        for (Dti d : out.values()) {
            Address vt = d.vtable == null ? byClass.get(d.nameStr) : null;
            if (vt != null && looksLikeVtable(vt)) {
                d.vtable = vt;
                d.note = "vtable from symbol";
                readSlots(d);
                found++;
            }
        }
        println("vtables from symbols: " + found);
    }

    /**
     * Abstract classes have no instance of their own, but every derived constructor
     * installs the base vtables in order (root first) before its own. The vtables
     * stored into the object, following the base-constructor call, are lined up with
     * the DTI ancestors, anchored at the ancestors whose vtable is already known: between
     * two anchors, the unknown ancestors take the chain's vtables position by position
     * when the counts agree (a store optimized away leaves the gap unused instead of
     * shifting it). A vtable is taken when all votes agree; repeated, since every new
     * vtable is another anchor.
     */
    private void resolveFromDerived(TreeMap<Address, Dti> out) throws Exception {
        Map<Dti, List<Address>> chains = new LinkedHashMap<>();
        int badTail = 0;
        monitor.initialize(out.size());
        monitor.setMessage("ExportDtiMap: base vtables from derived constructors");
        for (Dti d : out.values()) {
            monitor.checkCancelled();
            monitor.incrementProgress(1);
            if (d.vtable == null || d.ctor == null || d.note.equals("vtable from symbol")) {
                continue;
            }
            HighFunction hf = decompile(getFunctionAt(d.ctor));
            if (hf == null) {
                continue;
            }
            Set<HighVariable> obj = d.ctor.equals(d.newInstance) ? returnedHighs(hf) : thisParam(hf);
            List<Address> chain = vtableChain(hf, obj, 0);
            if (chain.isEmpty() || !chain.get(chain.size() - 1).equals(d.vtable)) {
                badTail++;
                continue;
            }
            chains.put(d, chain);
        }
        Set<Address> used = new HashSet<>();
        for (Dti d : out.values()) {
            if (d.vtable != null) {
                used.add(d.vtable);
            }
        }
        int found = 0, split = 0, rounds = 0, missingAnchor = 0;
        List<String> splitNames = new ArrayList<>();
        for (boolean more = true; more && rounds < 10; rounds++) {
            more = false;
            Map<Address, Map<Address, Integer>> votes = new TreeMap<>();
            missingAnchor = 0;
            for (var e : chains.entrySet()) {
                List<Address> chain = e.getValue();
                List<Dti> anc = new ArrayList<>(); // root first, ending with the class
                for (Dti a = e.getKey(); a != null && anc.size() < 64; a = a.parent == null ? null : out.get(a.parent)) {
                    // A known ancestor whose store was optimized away takes no position.
                    if (a.vtable == null || chain.contains(a.vtable)) {
                        anc.add(0, a);
                    }
                    else {
                        missingAnchor++;
                    }
                }
                int pa = -1, pc = -1;
                for (int i = 0; i < anc.size(); i++) {
                    Dti a = anc.get(i);
                    if (a.vtable == null) {
                        continue;
                    }
                    int ci = chain.subList(pc + 1, chain.size()).indexOf(a.vtable);
                    if (ci < 0) { // out of order
                        continue;
                    }
                    ci += pc + 1;
                    int na = i - pa - 1, nc = ci - pc - 1;
                    boolean clean = true;
                    for (int k = pa + 1; k < i; k++) {
                        clean &= anc.get(k).vtable == null;
                    }
                    if (clean && na > 0 && na == nc) {
                        for (int k = 0; k < na; k++) {
                            votes.computeIfAbsent(anc.get(pa + 1 + k).dti, x -> new TreeMap<>())
                                .merge(chain.get(pc + 1 + k), 1, Integer::sum);
                        }
                    }
                    pa = i;
                    pc = ci;
                }
            }
            split = 0;
            splitNames.clear();
            for (var e : votes.entrySet()) {
                Dti d = out.get(e.getKey());
                if (e.getValue().size() != 1) {
                    split++;
                    splitNames.add(d.nameStr + e.getValue().values());
                    continue;
                }
                var only = e.getValue().entrySet().iterator().next();
                if (used.add(only.getKey())) {
                    d.vtable = only.getKey();
                    d.note = "vtable from derived constructors (" + only.getValue() + ")";
                    readSlots(d);
                    found++;
                    more = true;
                }
            }
        }
        println(String.format("constructor chains %d (last store not the class vtable: %d, "
            + "known ancestor vtable not in chain: %d); vtables from derived constructors: %d "
            + "in %d rounds, split votes: %d %s", chains.size(), badTail, missingAnchor, found,
            rounds, split, splitNames.subList(0, Math.min(20, splitNames.size()))));
    }

    // The vtables stored at offset 0 of `obj`, in program order, preceded by those of
    // the base-constructor call (a call on `obj`, or whose result receives a vtable,
    // before the first store).
    private List<Address> vtableChain(HighFunction hf, Set<HighVariable> obj, int depth) {
        List<Address> chain = new ArrayList<>();
        if (hf == null || depth > 12) {
            return chain;
        }
        obj = new HashSet<>(obj);
        List<PcodeOpAST> ops = new ArrayList<>();
        hf.getPcodeOps().forEachRemaining(ops::add);
        ops.sort((x, y) -> x.getSeqnum().compareTo(y.getSeqnum()));
        boolean base = false;
        for (PcodeOp op : ops) {
            if (op.getOpcode() == PcodeOp.CALL && chain.isEmpty() && !base) {
                Varnode self = op.getNumInputs() >= 2 ? stripOffsetZero(op.getInput(1)) : null;
                boolean onObj = self != null && self.getHigh() != null && obj.contains(self.getHigh());
                HighVariable res = op.getOutput() == null ? null : op.getOutput().getHigh();
                boolean resVt = res != null && lastVtableStore(hf, Set.of(res)) != null;
                if (onObj || resVt) {
                    Function c = getFunctionAt(op.getInput(0).getAddress());
                    if (c != null && c.isThunk() && c.getThunkedFunction(true) != null) {
                        c = c.getThunkedFunction(true);
                    }
                    if (c != null && !ctors.contains(c.getEntryPoint())) {
                        HighFunction chf = decompile(c);
                        List<Address> sub = chf == null ? List.of() : vtableChain(chf, thisParam(chf), depth + 1);
                        if (!sub.isEmpty()) {
                            chain.addAll(sub);
                            base = true;
                        }
                    }
                    if (resVt) {
                        obj.add(res);
                    }
                }
            }
            else if (op.getOpcode() == PcodeOp.STORE) {
                Varnode b = stripOffsetZero(op.getInput(1));
                if (b == null || b.getHigh() == null || eval(b) != null || !obj.contains(b.getHigh())) {
                    continue;
                }
                Address v = addr(eval(op.getInput(2)));
                if (v != null && looksLikeVtable(v)
                        && (chain.isEmpty() || !chain.get(chain.size() - 1).equals(v))) {
                    chain.add(v);
                }
            }
        }
        return chain;
    }

    // The last vtable pointer stored at offset 0 of an object in `targets`.
    private Address lastVtableStore(HighFunction hf, Set<HighVariable> targets) {
        Address last = null;
        for (Iterator<PcodeOpAST> it = hf.getPcodeOps(); it.hasNext();) {
            PcodeOp op = it.next();
            if (op.getOpcode() != PcodeOp.STORE) {
                continue;
            }
            Varnode base = stripOffsetZero(op.getInput(1));
            if (base == null || eval(base) != null || !targets.contains(base.getHigh())) {
                continue;
            }
            Address v = addr(eval(op.getInput(2)));
            if (v != null && looksLikeVtable(v)) {
                last = v;
            }
        }
        return last;
    }

    private void readSlots(Dti d) throws Exception {
        for (int i = 0; i < MAX_SLOTS; i++) {
            Address a = d.vtable.add(4L * i);
            if (i > 0) {
                Symbol s = currentProgram.getSymbolTable().getPrimarySymbol(a);
                if (s != null && !s.isDynamic()) {
                    break; // next named object (usually the next vtable's header)
                }
            }
            Address t = readPtr(a);
            if (t == null || !isSlotTarget(t)) {
                break;
            }
            d.slots.add(t);
            ensureFunction(t);
        }
    }

    // ---- varnode evaluation -------------------------------------------------

    private String dump(Varnode v, int depth) {
        String pad = "  ".repeat(depth + 1);
        if (v == null) {
            return pad + "null\n";
        }
        PcodeOp def = v.getDef();
        StringBuilder sb = new StringBuilder(pad + v + (def == null ? "" : "  <- " + def) + "\n");
        if (def != null && depth < 6) {
            for (int i = 0; i < def.getNumInputs(); i++) {
                sb.append(dump(def.getInput(i), depth + 1));
            }
        }
        return sb.toString();
    }

    private static Varnode arg(PcodeOp call, int i) {
        return i < call.getNumInputs() ? call.getInput(i) : null;
    }

    private Long eval(Varnode v) {
        return eval(v, 0);
    }

    private Long eval(Varnode v, int depth) {
        if (v == null || depth > 16) {
            return null;
        }
        if (v.isConstant()) {
            return v.getOffset();
        }
        if (v.isAddress()) {
            // A read of memory the decompiler did not fold, typically a literal-pool
            // word (PC-relative offset) or a GOT slot: use the raw stored value.
            return v.getSize() == 4 ? readWord(ram.getAddress(v.getOffset())) : null;
        }
        PcodeOp def = v.getDef();
        if (def == null) {
            return null;
        }
        switch (def.getOpcode()) {
            case PcodeOp.COPY:
            case PcodeOp.CAST:
            case PcodeOp.INT_ZEXT:
            case PcodeOp.INDIRECT: // value before a call that "might" change it
                return eval(def.getInput(0), depth + 1);
            case PcodeOp.INT_ADD:
            case PcodeOp.PTRSUB: {
                Long x = eval(def.getInput(0), depth + 1), y = eval(def.getInput(1), depth + 1);
                return x == null || y == null ? null : (x + y) & 0xffffffffL;
            }
            case PcodeOp.PTRADD: {
                Long x = eval(def.getInput(0), depth + 1), y = eval(def.getInput(1), depth + 1);
                Long z = eval(def.getInput(2), depth + 1);
                return x == null || y == null || z == null ? null : (x + y * z) & 0xffffffffL;
            }
            case PcodeOp.MULTIEQUAL: { // phi: defined only if every path agrees
                Long first = null;
                for (int i = 0; i < def.getNumInputs(); i++) {
                    Varnode in = def.getInput(i);
                    if (in == v) {
                        continue;
                    }
                    Long x = eval(in, depth + 1);
                    if (x == null || (first != null && !first.equals(x))) {
                        return null;
                    }
                    first = x;
                }
                return first;
            }
            case PcodeOp.LOAD: { // GOT-indirect pointers
                Long p = eval(def.getInput(1), depth + 1);
                if (p == null) {
                    return null;
                }
                return readWord(ram.getAddress(p));
            }
            default:
                return null;
        }
    }

    // Returns the base varnode if v is base+0 (through casts/copies), else null.
    private Varnode stripOffsetZero(Varnode v) {
        for (int depth = 0; v != null && depth < 16; depth++) {
            PcodeOp def = v.getDef();
            if (def == null) {
                return v;
            }
            int oc = def.getOpcode();
            if (oc == PcodeOp.COPY || oc == PcodeOp.CAST) {
                v = def.getInput(0);
            }
            else if (oc == PcodeOp.PTRSUB || oc == PcodeOp.INT_ADD) {
                Long off = eval(def.getInput(1));
                if (off == null || off != 0) {
                    return null;
                }
                v = def.getInput(0);
            }
            else {
                return v;
            }
        }
        return null;
    }

    // High variables of the value(s) a function returns, through casts, copies and
    // phi nodes (e.g. `p = alloc(); if (p) {...} return p;`).
    private Set<HighVariable> returnedHighs(HighFunction hf) {
        Set<HighVariable> out = new HashSet<>();
        for (Iterator<PcodeOpAST> it = hf.getPcodeOps(); it.hasNext();) {
            PcodeOp op = it.next();
            if (op.getOpcode() == PcodeOp.RETURN && op.getNumInputs() > 1) {
                collectHighs(op.getInput(1), out, 0);
            }
            // newInstance allocates through a virtual allocator call; its result is the
            // object even when Ghidra has typed the function as returning void.
            if (op.getOpcode() == PcodeOp.CALLIND && op.getOutput() != null) {
                collectHighs(op.getOutput(), out, 0);
            }
        }
        return out;
    }

    private void collectHighs(Varnode v, Set<HighVariable> out, int depth) {
        if (v == null || depth > 8 || v.isConstant()) {
            return;
        }
        if (v.getHigh() != null && !out.add(v.getHigh())) {
            return;
        }
        PcodeOp def = v.getDef();
        if (def == null) {
            return;
        }
        int oc = def.getOpcode();
        if (oc == PcodeOp.CAST || oc == PcodeOp.COPY || oc == PcodeOp.MULTIEQUAL
            || oc == PcodeOp.INDIRECT) {
            int n = oc == PcodeOp.INDIRECT ? 1 : def.getNumInputs();
            for (int i = 0; i < n; i++) {
                collectHighs(def.getInput(i), out, depth + 1);
            }
        }
    }

    // The high variable of a constructor's first parameter (`this`).
    private Set<HighVariable> thisParam(HighFunction hf) {
        Set<HighVariable> out = new HashSet<>();
        var map = hf.getLocalSymbolMap();
        if (map.getNumParams() > 0 && map.getParam(0) != null) {
            out.add(map.getParam(0));
        }
        return out;
    }

    // ---- memory helpers -----------------------------------------------------

    private Address addr(Long off) {
        if (off == null || off == 0) {
            return null;
        }
        Address a = ram.getAddress(off);
        return mem.contains(a) ? a : null;
    }

    private Long readWord(Address a) {
        try {
            return mem.getInt(a) & 0xffffffffL;
        }
        catch (Exception e) {
            return null;
        }
    }

    private Address readPtr(Address a) {
        try {
            return addr(mem.getInt(a) & 0xffffffffL);
        }
        catch (Exception e) {
            return null;
        }
    }

    private boolean isCode(Address a) {
        MemoryBlock b = mem.getBlock(a);
        return b != null && b.isExecute() && b.isInitialized();
    }

    // A vtable is data whose first word points to code. armcc keeps read-only
    // constants (vtables included) inside the executable text segment, so the block
    // permission alone does not decide; an instruction at `a` does.
    private boolean looksLikeVtable(Address a) {
        MemoryBlock b = mem.getBlock(a);
        if (b == null || getInstructionContaining(a) != null) {
            return false;
        }
        Address first = readPtr(a);
        return first != null && isSlotTarget(first);
    }

    // A vtable slot target: in an executable block, not inside defined data (such as
    // a string in armcc's in-text constants). Bit 0 marks a Thumb function.
    private boolean isSlotTarget(Address t) {
        Address a = t.getNewAddress(t.getOffset() & ~1L);
        return isCode(a) && getDataContaining(a) == null;
    }

    // Virtual functions reached only through a vtable may not have been found by
    // analysis (no relocations to seed from on 3DS): create them, in Thumb mode when
    // the slot has bit 0 set.
    private void ensureFunction(Address t) {
        Address a = t.getNewAddress(t.getOffset() & ~1L);
        if (getFunctionAt(a) != null) {
            return;
        }
        try {
            if (getInstructionAt(a) == null) {
                if ((t.getOffset() & 1) != 0) {
                    var tmode = currentProgram.getRegister("TMode");
                    if (tmode != null) {
                        currentProgram.getProgramContext().setValue(tmode, a, a,
                            java.math.BigInteger.ONE);
                    }
                }
                disassemble(a);
            }
            createFunction(a, null);
        }
        catch (Exception e) {
            // leave it: the slot is still recorded
        }
    }

    private long orZero(Long v) {
        return v == null ? 0 : v;
    }

    private String readCString(Address a) {
        StringBuilder sb = new StringBuilder();
        try {
            for (int i = 0; i < 512; i++) {
                byte c = mem.getByte(a.add(i));
                if (c == 0) {
                    break;
                }
                sb.append((char) (c & 0xff));
            }
        }
        catch (Exception e) {
            // truncated
        }
        return sb.toString();
    }

    private HighFunction decompile(Function f) {
        if (f == null) {
            return null;
        }
        long key = f.getEntryPoint().getOffset();
        if (hfCache.containsKey(key)) {
            return hfCache.get(key);
        }
        DecompileResults r = ifc.decompileFunction(f, TIMEOUT, monitor);
        HighFunction hf = r != null && r.decompileCompleted() ? r.getHighFunction() : null;
        if (hfCache.size() > 256) {
            hfCache.clear();
        }
        hfCache.put(key, hf);
        return hf;
    }

    // ---- output -------------------------------------------------------------

    private String hex(Address a) {
        return a == null ? "" : String.format("%08x", a.getOffset());
    }

    private String sym(Address a) {
        if (a == null) {
            return "";
        }
        a = a.getNewAddress(a.getOffset() & ~1L); // Thumb bit
        Symbol s = currentProgram.getSymbolTable().getPrimarySymbol(a);
        if (s == null || s.isDynamic()) {
            Function f = getFunctionAt(a);
            return f != null && !f.getName().startsWith("FUN_") ? f.getName(true) : "";
        }
        return s.getName(true);
    }

    private void write(File dir, TreeMap<Address, Dti> out) throws Exception {
        try (PrintWriter w = new PrintWriter(new File(dir, "dti.tsv"), "UTF-8")) {
            w.println(String.join("\t", "dti", "name", "parent_dti", "parent_name", "size",
                "a4", "a5", "a6", "init_func", "mydti_vtable", "mydti_vtable_sym",
                "new_instance", "ctor", "vtable", "vtable_sym", "nslots", "note"));
            for (Dti d : out.values()) {
                Dti p = d.parent == null ? null : out.get(d.parent);
                String pname = p != null ? p.nameStr : sym(d.parent);
                w.println(String.join("\t", hex(d.dti), d.nameStr, hex(d.parent), pname,
                    String.format("0x%x", d.size), Long.toString(d.a4), Long.toString(d.a5),
                    Long.toString(d.a6), hex(d.initFunc), hex(d.myDtiVtable),
                    sym(d.myDtiVtable == null ? null : d.myDtiVtable.subtract(8)),
                    hex(d.newInstance), hex(d.ctor), hex(d.vtable),
                    sym(d.vtable == null ? null : d.vtable.subtract(8)),
                    Integer.toString(d.slots.size()), d.note));
            }
        }
        try (PrintWriter w = new PrintWriter(new File(dir, "dti_vtables.tsv"), "UTF-8")) {
            w.println(String.join("\t", "dti", "name", "slot", "target", "target_sym"));
            for (Dti d : out.values()) {
                for (int i = 0; i < d.slots.size(); i++) {
                    Address t = d.slots.get(i);
                    w.println(String.join("\t", hex(d.dti), d.nameStr, Integer.toString(i),
                        hex(t), sym(t)));
                }
            }
        }
    }
}
