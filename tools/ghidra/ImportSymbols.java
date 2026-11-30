// Import the symbol pipeline's names and class structure into the current program.
//
// Usage (headless, writes to the project, so not -readOnly):
//   -postScript ImportSymbols.java <symbols.tsv> <classes.tsv>
//
//   symbols.tsv  merge_names.py output (nso_dynsym.py format): defined functions and
//                data objects with mangled names
//   classes.tsv  class_table.py output: qualified class name, parent, size, DTI
//                object, MyDTI and class vtables, newInstance(), constructor
//
// Passes:
//   1. Classes: a class namespace per DTI class (outer classes too), and its structure
//      (found or created where Ghidra looks up `this` types) sized from the DTI, with the
//      parent structure embedded at offset 0 as `super_<Parent>` and the root's vtable
//      pointer. A structure that already has fields is left alone.
//   2. Names: each address gets its mangled name as a label; the demangled form is
//      applied on top (namespace, name and, for functions, the signature). Functions
//      are created where missing. Const methods (`_ZNK`) left without `this` by the
//      demangler get __thiscall.
//   3. DTI labels for addresses still unnamed: `Class::DTI`, `Class::MyDTI::vftable`,
//      `Class::vftable` (first slot), `Class::MyDTI::newInstance`, `Class::Class`.
//   4. The demangler's empty placeholder structures (/Demangler/...) that name a DTI
//      class are replaced by the class structure, so `this` and parameters are typed.
//
// Rerunning is safe: existing labels are kept, defined structures are not touched.
// @category mhgu-decomp

import java.io.BufferedReader;
import java.io.File;
import java.io.FileReader;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.HashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;

import ghidra.app.script.GhidraScript;
import ghidra.app.util.demangler.DemangledObject;
import ghidra.app.util.demangler.DemanglerOptions;
import ghidra.app.util.demangler.DemanglerUtil;
import ghidra.program.model.address.Address;
import ghidra.program.model.data.Category;
import ghidra.program.model.data.CategoryPath;
import ghidra.program.model.data.DataType;
import ghidra.program.model.data.DataTypeConflictHandler;
import ghidra.program.model.data.DataTypeManager;
import ghidra.program.model.data.PointerDataType;
import ghidra.program.model.data.Structure;
import ghidra.program.model.listing.Function;
import ghidra.program.model.listing.GhidraClass;
import ghidra.program.model.listing.VariableUtilities;
import ghidra.program.model.symbol.Namespace;
import ghidra.program.model.symbol.SourceType;
import ghidra.program.model.symbol.Symbol;
import ghidra.program.model.symbol.SymbolTable;

public class ImportSymbols extends GhidraScript {

    private SymbolTable st;
    private DataTypeManager dtm;
    private final Map<String, Namespace> nsCache = new HashMap<>();
    private final Set<String> classNames = new HashSet<>();
    private final Map<String, Structure> classStructs = new HashMap<>();

    @Override
    public void run() throws Exception {
        String[] args = getScriptArgs();
        File symbols = args.length > 0 ? new File(args[0]) : askFile("Symbol table (merge_names.py)", "Open");
        File classes = args.length > 1 ? new File(args[1]) : askFile("Class table (class_table.py)", "Open");
        st = currentProgram.getSymbolTable();
        dtm = currentProgram.getDataTypeManager();

        List<Map<String, String>> crows = readTsv(classes);
        for (Map<String, String> r : crows) {
            classNames.add(r.get("qname"));
        }
        importClasses(crows);
        importNames(readTsv(symbols));
        dtiLabels(crows);
        replacePlaceholders();
    }

    // ---- pass 4: demangler placeholders ----

    /** The demangler types `this` and parameters with empty placeholder structures under
     *  /Demangler; those naming a DTI class are replaced by the class structure. */
    private void replacePlaceholders() throws Exception {
        Category root = dtm.getCategory(new CategoryPath("/Demangler"));
        if (root == null) {
            return;
        }
        List<DataType> all = new ArrayList<>();
        collect(root, all);
        int replaced = 0;
        for (DataType d : all) {
            if (!(d instanceof Structure s) || !s.isNotYetDefined()) {
                continue;
            }
            List<String> path = new ArrayList<>(d.getCategoryPath().asList().subList(1, d.getCategoryPath().asList().size()));
            path.add(d.getName());
            Structure cls = classStructs.get(String.join("::", path));
            if (cls != null && cls != d) {
                dtm.replaceDataType(d, cls, true);
                replaced++;
            }
        }
        println("demangler placeholders replaced by class structures: " + replaced);
    }

    private static void collect(Category c, List<DataType> out) {
        out.addAll(List.of(c.getDataTypes()));
        for (Category s : c.getCategories()) {
            collect(s, out);
        }
    }

    // ---- pass 1: classes ----

    private void importClasses(List<Map<String, String>> rows) throws Exception {
        Map<String, Structure> structs = new HashMap<>();
        int created = 0, kept = 0;
        for (Map<String, String> r : rows) {
            monitor.checkCancelled();
            String q = r.get("qname");
            GhidraClass cls = (GhidraClass) namespace(q, true);
            // findOrCreateClassStruct may return a structure not yet in the program.
            Structure s = (Structure) dtm.resolve(VariableUtilities.findOrCreateClassStruct(cls, dtm),
                    DataTypeConflictHandler.KEEP_HANDLER);
            structs.put(q, s);
            classStructs.put(q, s);
            if (s.getNumDefinedComponents() > 0) {
                kept++;
                continue;
            }
            int size = (int) Long.decode(r.get("size")).longValue();
            if (s.isZeroLength() || s.isNotYetDefined()) {
                s.growStructure(size);
            } else if (s.getLength() < size) {
                s.growStructure(size - s.getLength());
            }
            String parent = r.get("parent_qname");
            Structure ps = parent.isEmpty() || parent.equals(q) ? null : structs.get(parent);
            if (ps != null && ps.getLength() > 0 && ps.getLength() <= size && !ps.isNotYetDefined()) {
                s.replaceAtOffset(0, ps, ps.getLength(), "super_" + baseName(parent), null);
            } else if (size >= 4 && (parent.isEmpty() || parent.equals(q))) {
                s.replaceAtOffset(0, new PointerDataType(dtm), 4, "vftable", null);
            }
            s.setDescription("Size from the MT Framework DTI; fields unknown.");
            created++;
        }
        println("classes: " + rows.size() + ", structures built " + created + ", kept " + kept);
    }

    // ---- pass 2: names ----

    private void importNames(List<Map<String, String>> rows) throws Exception {
        DemanglerOptions opt = new DemanglerOptions();
        opt.setApplySignature(true);
        opt.setApplyCallingConvention(true);
        opt.setDoDisassembly(false);
        int funcs = 0, data = 0, demangled = 0, failed = 0, created = 0, constFixed = 0;
        List<String> failures = new ArrayList<>();
        for (Map<String, String> r : rows) {
            monitor.checkCancelled();
            if (!"1".equals(r.get("defined")) || r.get("addr").isEmpty()) {
                continue;
            }
            String type = r.get("type");
            if (!type.equals("func") && !type.equals("object")) {
                continue;
            }
            Address a = toAddr(Long.parseLong(r.get("addr"), 16) & ~1L);
            String name = r.get("name");
            if (type.equals("func")) {
                if (getFunctionAt(a) == null) {
                    if (createFunction(a, null) == null) {
                        failures.add("no function " + a + " " + name);
                        failed++;
                        continue;
                    }
                    created++;
                }
                funcs++;
            } else {
                data++;
            }
            label(a, name, currentProgram.getGlobalNamespace(), false);
            if (!name.startsWith("_Z")) {
                Symbol p = st.getPrimarySymbol(a);
                if (p != null && !p.getName().equals(name)) {
                    st.getSymbol(name, a, currentProgram.getGlobalNamespace()).setPrimary();
                }
                continue;
            }
            try {
                List<DemangledObject> objs = DemanglerUtil.demangle(currentProgram, name, a);
                if (objs != null && !objs.isEmpty() && objs.get(0).applyTo(currentProgram, a, opt, monitor)) {
                    demangled++;
                    // A const method is never static, but the demangler sometimes leaves
                    // it without `this` (unknown convention or __stdcall).
                    Function f = getFunctionAt(a);
                    if (name.startsWith("_ZNK") && f != null && !hasThis(f)) {
                        f.setCallingConvention("__thiscall");
                        constFixed++;
                    }
                } else {
                    failures.add("demangle " + a + " " + name);
                    failed++;
                }
            } catch (Exception e) {
                failures.add("demangle " + a + " " + name + ": " + e.getMessage());
                failed++;
            }
        }
        println("names: " + funcs + " functions (" + created + " created), " + data + " data, "
                + demangled + " demangled, " + failed + " failed; const methods given this: " + constFixed);
        for (int i = 0; i < Math.min(20, failures.size()); i++) {
            println("  " + failures.get(i));
        }
    }

    // ---- pass 3: DTI labels ----

    private void dtiLabels(List<Map<String, String>> rows) throws Exception {
        int n = 0;
        for (Map<String, String> r : rows) {
            monitor.checkCancelled();
            String q = r.get("qname");
            Namespace cls = namespace(q, true);
            Namespace my = namespace(q + "::MyDTI", true);
            n += labelIfUnnamed(r.get("dti"), "DTI", cls, false);
            n += labelIfUnnamed(r.get("mydti_vtable"), "vftable", my, false);
            n += labelIfUnnamed(r.get("vtable"), "vftable", cls, false);
            n += labelIfUnnamed(r.get("new_instance"), "newInstance", my, true);
            String ctor = r.get("ctor");
            if (!ctor.isEmpty() && !ctor.equals(r.get("new_instance"))) {
                n += labelIfUnnamed(ctor, baseName(q), cls, true);
            }
        }
        println("DTI labels: " + n);
    }

    private int labelIfUnnamed(String hex, String name, Namespace ns, boolean func) throws Exception {
        if (hex == null || hex.isEmpty()) {
            return 0;
        }
        Address a = toAddr(Long.parseLong(hex, 16) & ~1L);
        if (func) {
            Function f = getFunctionAt(a);
            if (f == null) {
                f = createFunction(a, null);
            }
            if (f == null || f.getSymbol().getSource() != SourceType.DEFAULT) {
                return 0;
            }
            f.setParentNamespace(ns);
            f.setName(name, SourceType.IMPORTED);
            return 1;
        }
        Symbol p = st.getPrimarySymbol(a);
        if (p != null && p.getSource() != SourceType.DEFAULT) {
            return 0;
        }
        label(a, name, ns, true);
        return 1;
    }

    // ---- helpers ----

    private static boolean hasThis(Function f) {
        return f.getParameterCount() > 0 && "this".equals(f.getParameter(0).getName());
    }

    private void label(Address a, String name, Namespace ns, boolean primary) throws Exception {
        Symbol s = st.getSymbol(name, a, ns);
        if (s == null) {
            s = st.createLabel(a, name, ns, SourceType.IMPORTED);
        }
        if (primary && !s.isPrimary()) {
            s.setPrimary();
        }
    }

    /** The namespace for a qualified name; prefixes that are DTI classes become classes. */
    private Namespace namespace(String qname, boolean isClass) throws Exception {
        Namespace ns = nsCache.get(qname);
        if (ns != null) {
            return ns;
        }
        List<String> parts = split(qname);
        Namespace parent = currentProgram.getGlobalNamespace();
        StringBuilder path = new StringBuilder();
        for (int i = 0; i < parts.size(); i++) {
            if (i > 0) {
                path.append("::");
            }
            path.append(parts.get(i));
            String p = path.toString();
            boolean cls = (i == parts.size() - 1) ? isClass : classNames.contains(p);
            Namespace next = nsCache.get(p);
            if (next == null) {
                next = st.getNamespace(parts.get(i), parent);
                if (next == null) {
                    next = cls ? st.createClass(parent, parts.get(i), SourceType.IMPORTED)
                               : st.createNameSpace(parent, parts.get(i), SourceType.IMPORTED);
                } else if (cls && !(next instanceof GhidraClass)) {
                    next = st.convertNamespaceToClass(next);
                }
                nsCache.put(p, next);
            }
            parent = next;
        }
        return parent;
    }

    /** Splits on `::` outside template brackets. */
    static List<String> split(String q) {
        List<String> out = new ArrayList<>();
        int depth = 0, start = 0;
        for (int i = 0; i < q.length(); i++) {
            char c = q.charAt(i);
            if (c == '<') {
                depth++;
            } else if (c == '>') {
                depth--;
            } else if (depth == 0 && c == ':' && i + 1 < q.length() && q.charAt(i + 1) == ':') {
                out.add(q.substring(start, i));
                start = i + 2;
                i++;
            }
        }
        out.add(q.substring(start));
        return out;
    }

    static String baseName(String q) {
        List<String> p = split(q);
        return p.get(p.size() - 1);
    }

    private static List<Map<String, String>> readTsv(File f) throws Exception {
        List<Map<String, String>> rows = new ArrayList<>();
        try (BufferedReader in = new BufferedReader(new FileReader(f))) {
            String[] head = in.readLine().split("\t", -1);
            String line;
            while ((line = in.readLine()) != null) {
                String[] v = line.split("\t", -1);
                Map<String, String> r = new HashMap<>();
                for (int i = 0; i < head.length; i++) {
                    r.put(head[i], i < v.length ? v[i] : "");
                }
                rows.add(r);
            }
        }
        return rows;
    }
}
