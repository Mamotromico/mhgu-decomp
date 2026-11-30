// Import virtual function names (virtual_names.py or vtable_names.py output) into the
// current program.
//
// Usage (headless, writes to the project, so not -readOnly):
//   -postScript ImportVirtualNames.java <virtual_names.tsv | vtable_names.tsv | this_static.tsv>
//
// Run after ImportSymbols.java, which creates the class namespaces and names the source
// functions. For each `ok` row whose function still has a default name, the function
// moves into its class namespace under the method name and gets __thiscall. Its
// return and parameter types are copied from the row's source function (the named
// override of the same slot), or, for a hand-seeded slot, parsed from the row's
// signature (`void ()`, `bool (MtStream *, uint)`; `const` is not represented). Thunks are renamed only, since a thunk
// shares its target's signature. A comment records the slot. Rows with status `named`
// (vtable targets ImportSymbols already named, and members found by this_static.py)
// get __thiscall when the demangler left them without `this`: a vtable target is never
// static. A `named` row's signature, when present, is its parameter list without a
// return type (` (uint, float)`) and replaces the parameters; without one, a guessed
// first parameter in r0 is dropped, as it was `this`. Rows with status `class`
// (vtable_names.py: class known, method not) become `Class::func_<addr>` with
// __thiscall. Missing class namespaces are created. A `func_<addr>` placeholder is
// replaced when a later table names the function. Rerunning is safe.
// @category mhgu-decomp

import java.io.BufferedReader;
import java.io.File;
import java.io.FileReader;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

import ghidra.app.script.GhidraScript;
import ghidra.app.services.DataTypeManagerService;
import ghidra.program.model.address.Address;
import ghidra.program.model.data.DataType;
import ghidra.program.model.data.DataTypeManager;
import ghidra.program.model.listing.Function;
import ghidra.program.model.listing.Function.FunctionUpdateType;
import ghidra.program.model.listing.GhidraClass;
import ghidra.program.model.listing.Parameter;
import ghidra.program.model.listing.ParameterImpl;
import ghidra.program.model.listing.ReturnParameterImpl;
import ghidra.program.model.symbol.Namespace;
import ghidra.program.model.symbol.SourceType;
import ghidra.program.model.symbol.SymbolTable;
import ghidra.util.data.DataTypeParser;
import ghidra.util.data.DataTypeParser.AllowedDataTypes;

public class ImportVirtualNames extends GhidraScript {

    private SymbolTable st;
    private DataTypeManager dtm;
    private DataTypeParser parser;
    private final Map<String, DataType> parsed = new HashMap<>();

    @Override
    public void run() throws Exception {
        String[] args = getScriptArgs();
        File table = args.length > 0 ? new File(args[0]) : askFile("Virtual names (virtual_names.py)", "Open");
        st = currentProgram.getSymbolTable();
        dtm = currentProgram.getDataTypeManager();
        parser = new DataTypeParser(dtm, dtm, (DataTypeManagerService) null, AllowedDataTypes.ALL);

        int named = 0, typed = 0, thunks = 0, kept = 0, noClass = 0, failed = 0, thisFixed = 0, attributed = 0;
        Map<String, Namespace> nsCache = new HashMap<>();
        List<String> failures = new ArrayList<>();
        for (Map<String, String> r : readTsv(table)) {
            monitor.checkCancelled();
            Address a = toAddr(Long.parseLong(r.get("addr"), 16));
            if ("named".equals(r.get("status"))) {
                Function f = getFunctionAt(a);
                if (f != null && !f.isThunk() && !hasThis(f)) {
                    String sig = r.getOrDefault("signature", "");
                    List<Parameter> params = signatureParams(sig);
                    SourceType source = SourceType.IMPORTED;
                    if (params == null) {
                        params = formalParams(f);
                        source = f.getSignatureSource();
                        // Without a signature, a guessed parameter in r0 is the missing `this`.
                        if (sig.isEmpty() && !params.isEmpty() && f.getParameter(0).isRegisterVariable()
                                && f.getParameter(0).getRegister().getName().equals("r0")) {
                            params.remove(0);
                        }
                    }
                    f.setCustomVariableStorage(false);
                    f.updateFunction("__thiscall", null, params,
                            FunctionUpdateType.DYNAMIC_STORAGE_FORMAL_PARAMS, true, source);
                    thisFixed++;
                }
                continue;
            }
            boolean classOnly = "class".equals(r.get("status"));
            if (!"ok".equals(r.get("status")) && !classOnly) {
                continue;
            }
            Function f = getFunctionAt(a);
            if (f == null) {
                f = createFunction(a, null);
            }
            if (f == null) {
                failures.add("no function " + a);
                failed++;
                continue;
            }
            // Default names and our own `func_<addr>` placeholders may be replaced.
            if (f.getSymbol().getSource() != SourceType.DEFAULT && !f.getName().startsWith("func_")) {
                // Already named as this row: fill in a signature the last run could not parse.
                if (!classOnly && f.getName(true).equals(r.get("class") + "::" + r.get("method"))
                        && !f.isThunk() && f.getSignatureSource() != SourceType.IMPORTED
                        && applySignature(f, r)) {
                    typed++;
                }
                kept++;
                continue;
            }
            if (classOnly && f.getName().startsWith("func_")) {
                kept++;
                continue;
            }
            Namespace ns = nsCache.computeIfAbsent(r.get("class"), this::classNamespace);
            if (ns == null) {
                noClass++;
                continue;
            }
            try {
                f.setParentNamespace(ns);
                String intro = r.get("intro");
                if (classOnly) {
                    f.setName("func_" + r.get("addr"), SourceType.IMPORTED);
                    f.setComment("Virtual: vtable slot " + r.get("slot") + " (class from vtable_names.py)");
                    if (!f.isThunk()) {
                        f.setCallingConvention("__thiscall");
                    }
                    attributed++;
                    continue;
                }
                f.setName(r.get("method"), SourceType.IMPORTED);
                f.setComment("Virtual: vtable slot " + r.get("slot")
                        + (intro != null ? " of " + intro + " (named by virtual_names.py)" : " (named by vtable_names.py)"));
                named++;
                if (f.isThunk()) {
                    thunks++;
                } else if (applySignature(f, r)) {
                    typed++;
                }
            } catch (Exception e) {
                failures.add(a + " " + r.get("class") + "::" + r.get("method") + ": " + e.getMessage());
                failed++;
            }
        }
        println("virtual names: " + named + " named (" + typed + " typed, " + thunks + " thunks), "
                + attributed + " attributed to a class only, "
                + kept + " already named, " + noClass + " class missing, " + failed + " failed; "
                + "named virtual functions given this: " + thisFixed);
        for (int i = 0; i < Math.min(20, failures.size()); i++) {
            println("  " + failures.get(i));
        }
    }

    /** Copies the source override's types, or parses a seeded signature. */
    private boolean applySignature(Function f, Map<String, String> r) throws Exception {
        DataType ret;
        List<Parameter> params = new ArrayList<>();
        String src = r.get("source");
        if (!src.isEmpty()) {
            Function s = getFunctionAt(toAddr(Long.parseLong(src, 16)));
            if (s == null || s.getSignatureSource() == SourceType.DEFAULT) {
                f.setCallingConvention("__thiscall");
                return false;
            }
            ret = s.getReturnType();
            params = formalParams(s);
        } else {
            String sig = r.get("signature");
            int open = sig.indexOf('('), close = sig.lastIndexOf(')');
            ret = parse(sig.substring(0, open).trim());
            String list = sig.substring(open + 1, close).trim();
            boolean ok = ret != null;
            if (ok && !list.isEmpty()) {
                int i = 1;
                for (String p : list.split(",")) {
                    DataType t = parse(p.trim());
                    if (t == null) {
                        ok = false;
                        break;
                    }
                    params.add(new ParameterImpl("param_" + i++, t, currentProgram));
                }
            }
            if (!ok) {
                f.setCallingConvention("__thiscall");
                return false;
            }
        }
        f.updateFunction("__thiscall", new ReturnParameterImpl(ret, currentProgram), params,
                FunctionUpdateType.DYNAMIC_STORAGE_FORMAL_PARAMS, true, SourceType.IMPORTED);
        return true;
    }

    /** The parameters of a `named` row's signature (` (uint, float)`: no return type), or
     *  null when the row has none or a type does not parse. */
    private List<Parameter> signatureParams(String sig) {
        int open = sig.indexOf('('), close = sig.lastIndexOf(')');
        if (open < 0 || close < open) {
            return null;
        }
        List<Parameter> params = new ArrayList<>();
        String list = sig.substring(open + 1, close).trim();
        if (!list.isEmpty()) {
            int i = 1;
            for (String p : list.split(",")) {
                DataType t = parse(p.trim());
                if (t == null) {
                    return null;
                }
                try {
                    params.add(new ParameterImpl("param_" + i++, t, currentProgram));
                } catch (Exception e) {
                    return null;
                }
            }
        }
        return params;
    }

    /** The function's parameters without auto-parameters, as fresh copies. */
    private List<Parameter> formalParams(Function f) throws Exception {
        List<Parameter> out = new ArrayList<>();
        for (Parameter p : f.getParameters()) {
            if (!p.isAutoParameter()) {
                out.add(new ParameterImpl(p.getName(), p.getDataType(), currentProgram));
            }
        }
        return out;
    }

    private static boolean hasThis(Function f) {
        for (Parameter p : f.getParameters()) {
            if (p.isAutoParameter() || "this".equals(p.getName())) {
                return true;
            }
        }
        return false;
    }

    private static final Map<String, String> C_TYPES = Map.ofEntries(
            Map.entry("uint8_t", "uchar"), Map.entry("int8_t", "char"), Map.entry("uint16_t", "ushort"),
            Map.entry("int16_t", "short"), Map.entry("uint32_t", "uint"), Map.entry("int32_t", "int"),
            Map.entry("uint64_t", "ulonglong"), Map.entry("int64_t", "longlong"), Map.entry("size_t", "uint"),
            Map.entry("unsigned long", "uint"), Map.entry("long", "int"), Map.entry("unsigned int", "uint"),
            Map.entry("unsigned char", "uchar"), Map.entry("unsigned short", "ushort"),
            Map.entry("qBool", "bool"), Map.entry("qChar", "char"), Map.entry("qByte", "uchar"));

    /** A header type as a program data type: `const` dropped, references as pointers,
     *  stdint names mapped, other names looked up by name (any category). */
    private DataType parse(String text) {
        return parsed.computeIfAbsent(text, t -> {
            String s = t.replaceAll("\\bconst\\b", "").replace('&', '*').trim().replaceAll("\\s+", " ");
            int ptr = 0;
            while (s.endsWith("*")) {
                ptr++;
                s = s.substring(0, s.length() - 1).trim();
            }
            s = C_TYPES.getOrDefault(s, s);
            DataType base = null;
            try {
                base = parser.parse(s);
            } catch (Exception e) {
                String simple = s.contains("::") ? s.substring(s.lastIndexOf("::") + 2) : s;
                List<DataType> found = new ArrayList<>();
                dtm.findDataTypes(simple, found);
                found.removeIf(d -> !(d instanceof ghidra.program.model.data.Composite
                        || d instanceof ghidra.program.model.data.Enum || d instanceof ghidra.program.model.data.TypeDef));
                if (found.size() == 1 || (ptr > 0 && !found.isEmpty())) {
                    base = found.get(0);
                }
            }
            if (base == null) {
                if (ptr == 0) {
                    println("unparsed type: " + t);
                    return null;
                }
                base = ghidra.program.model.data.VoidDataType.dataType;
            }
            for (int i = 0; i < ptr; i++) {
                base = new ghidra.program.model.data.PointerDataType(base, dtm);
            }
            return base;
        });
    }

    /** The class namespace, created where missing (the last part as a class). */
    private Namespace classNamespace(String qname) {
        try {
            Namespace ns = currentProgram.getGlobalNamespace();
            List<String> parts = split(qname);
            for (int i = 0; i < parts.size(); i++) {
                Namespace next = st.getNamespace(parts.get(i), ns);
                boolean last = i == parts.size() - 1;
                if (next == null) {
                    next = last ? st.createClass(ns, parts.get(i), SourceType.IMPORTED)
                                : st.createNameSpace(ns, parts.get(i), SourceType.IMPORTED);
                } else if (last && !(next instanceof GhidraClass)) {
                    next = st.convertNamespaceToClass(next);
                }
                ns = next;
            }
            return ns;
        } catch (Exception e) {
            println("no class namespace for " + qname + ": " + e.getMessage());
            return null;
        }
    }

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
