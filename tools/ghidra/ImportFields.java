// Import reflected fields (property_fields.py output) into the class structures.
//
// Usage (headless, writes to the project, so not -readOnly):
//   -postScript ImportFields.java <fields.tsv>
//
// Run after ImportSymbols.java, which creates the class namespaces and structures.
// Defines the MT Framework value types the properties use (MtVector3, MtMatrix, ...)
// under /MtFramework, replaces the demangler's empty placeholders of the same name,
// then places every `ok` field of the table at its offset in its class structure,
// as an array when the property has a count. Fields that collide with a component
// already defined are skipped and counted. Rerunning is safe.
// @category mhgu-decomp

import java.io.BufferedReader;
import java.io.File;
import java.io.FileReader;
import java.util.ArrayList;
import java.util.HashMap;
import java.util.List;
import java.util.Map;

import ghidra.app.script.GhidraScript;
import ghidra.program.model.data.*;
import ghidra.program.model.listing.GhidraClass;
import ghidra.program.model.listing.VariableUtilities;
import ghidra.program.model.symbol.Namespace;
import ghidra.program.model.symbol.SymbolTable;

public class ImportFields extends GhidraScript {

    private static final CategoryPath MT = new CategoryPath("/MtFramework");
    private DataTypeManager dtm;
    private final Map<String, DataType> types = new HashMap<>();

    @Override
    public void run() throws Exception {
        String[] args = getScriptArgs();
        File fields = args.length > 0 ? new File(args[0]) : askFile("Field table (property_fields.py)", "Open");
        dtm = currentProgram.getDataTypeManager();
        defineTypes();
        int replaced = replacePlaceholders();

        Map<String, Structure> cache = new HashMap<>();
        int placed = 0, present = 0, conflict = 0, noStruct = 0;
        for (Map<String, String> r : readTsv(fields)) {
            monitor.checkCancelled();
            if (!"ok".equals(r.get("status"))) {
                continue;
            }
            String cls = r.get("class");
            Structure s = cache.computeIfAbsent(cls, this::classStruct);
            DataType t = types.get(r.get("type"));
            if (s == null || t == null) {
                noStruct++;
                continue;
            }
            int off = Integer.decode(r.get("offset"));
            int count = Integer.parseInt(r.get("count"));
            int esize = Integer.parseInt(r.get("size"));
            DataType dt = count > 1 || (Long.decode(r.get("flags")) & 0x200000) != 0
                    ? new ArrayDataType(t, count, esize, dtm) : t;
            String name = fieldName(r.get("name"));
            DataTypeComponent cur = s.getComponentAt(off);
            if (cur != null && name.equals(cur.getFieldName())) {
                present++;
                continue;
            }
            if (!undefinedRange(s, off, dt.getLength())) {
                conflict++;
                continue;
            }
            s.replaceAtOffset(off, dt, dt.getLength(), name, "property " + r.get("type")
                    + (count > 1 ? "[" + count + "]" : ""));
            placed++;
        }
        println("MT value types: " + types.size() + ", demangler placeholders replaced: " + replaced);
        println("fields placed " + placed + ", already present " + present + ", conflicts " + conflict
                + ", class or type missing " + noStruct);
    }

    // ---- MT value types ----

    private void defineTypes() {
        DataType f32 = FloatDataType.dataType, s32 = IntegerDataType.dataType, u8 = ByteDataType.dataType;
        Structure v4 = struct("MtVector4", f32, "x", "y", "z", "w");
        Structure v3 = struct("MtVector3", f32, "x", "y", "z");
        v3 = pad(v3, 16);
        Structure m = new StructureDataType(MT, "MtMatrix", 0, dtm);
        m.add(new ArrayDataType(v4, 4, 16, dtm), "m", null);
        types.put("vector4", v4);
        types.put("vector3", v3);
        types.put("matrix", resolve(m));
        types.put("quaternion", struct("MtQuaternion", f32, "x", "y", "z", "w"));
        types.put("float2", struct("MtFloat2", f32, "x", "y"));
        types.put("float3", struct("MtFloat3", f32, "x", "y", "z"));
        types.put("float4", struct("MtFloat4", f32, "x", "y", "z", "w"));
        types.put("vector2", struct("MtVector2", f32, "x", "y"));
        types.put("color", struct("MtColor", u8, "r", "g", "b", "a"));
        types.put("point", struct("MtPoint", s32, "x", "y"));
        types.put("size", struct("MtSize", s32, "w", "h"));
        types.put("rect", struct("MtRect", s32, "l", "t", "r", "b"));
        types.put("easecurve", struct("MtEaseCurve", f32, "p1", "p2"));
        Structure time = new StructureDataType(MT, "MtTime", 8, dtm);
        types.put("time", resolve(time));
        Structure str = new StructureDataType(MT, "MtString", 0, dtm);
        types.put("string", new PointerDataType(resolve(str), dtm));
        types.put("cstring", new PointerDataType(CharDataType.dataType, dtm));
        types.put("classref", new PointerDataType(classStructOrVoid("MtObject"), dtm));
        types.put("bool", BooleanDataType.dataType);
        types.put("u8", ByteDataType.dataType);
        types.put("s8", SignedByteDataType.dataType);
        types.put("u16", UnsignedShortDataType.dataType);
        types.put("s16", ShortDataType.dataType);
        types.put("u32", UnsignedIntegerDataType.dataType);
        types.put("s32", IntegerDataType.dataType);
        types.put("u64", UnsignedLongLongDataType.dataType);
        types.put("s64", LongLongDataType.dataType);
        types.put("f32", FloatDataType.dataType);
        types.put("f64", DoubleDataType.dataType);
    }

    private Structure struct(String name, DataType t, String... fields) {
        Structure s = new StructureDataType(MT, name, 0, dtm);
        for (String f : fields) {
            s.add(t, f, null);
        }
        return resolve(s);
    }

    private Structure pad(Structure s, int size) {
        if (s.getLength() < size) {
            s.growStructure(size - s.getLength());
        }
        return s;
    }

    private Structure resolve(Structure s) {
        DataType existing = dtm.getDataType(s.getCategoryPath(), s.getName());
        if (existing instanceof Structure e) {
            return e;
        }
        return (Structure) dtm.resolve(s, DataTypeConflictHandler.KEEP_HANDLER);
    }

    private DataType classStructOrVoid(String name) {
        Structure s = classStruct(name);
        return s != null ? s : VoidDataType.dataType;
    }

    /** Replaces /Demangler placeholders (empty structures) named like an MT value type. */
    private int replacePlaceholders() throws Exception {
        Category root = dtm.getCategory(new CategoryPath("/Demangler"));
        if (root == null) {
            return 0;
        }
        Map<String, DataType> byName = new HashMap<>();
        for (DataType t : types.values()) {
            if (t instanceof Structure s && s.getCategoryPath().equals(MT)) {
                byName.put(s.getName(), s);
            }
        }
        int n = 0;
        for (DataType d : root.getDataTypes()) {
            DataType t = byName.get(d.getName());
            if (t != null && d instanceof Structure s && s.isNotYetDefined()) {
                dtm.replaceDataType(d, t, true);
                n++;
            }
        }
        return n;
    }

    // ---- structures ----

    private Structure classStruct(String qname) {
        SymbolTable st = currentProgram.getSymbolTable();
        Namespace ns = currentProgram.getGlobalNamespace();
        for (String part : split(qname)) {
            ns = st.getNamespace(part, ns);
            if (ns == null) {
                return null;
            }
        }
        return ns instanceof GhidraClass c ? VariableUtilities.findExistingClassStruct(c, dtm) : null;
    }

    private static boolean undefinedRange(Structure s, int off, int len) {
        if (off + len > s.getLength()) {
            return false;
        }
        for (int i = off; i < off + len; ) {
            DataTypeComponent c = s.getComponentAt(i);
            if (c == null) {
                i++;
                continue;
            }
            if (c.getDataType() != DataType.DEFAULT && !(c.getDataType() instanceof Undefined)) {
                return false;
            }
            i = c.getOffset() + Math.max(1, c.getLength());
        }
        return true;
    }

    static String fieldName(String n) {
        String s = n.trim().replaceAll("[^A-Za-z0-9_]", "_").replaceAll("_+$", "");
        return s.isEmpty() || Character.isDigit(s.charAt(0)) ? "_" + s : s;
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
