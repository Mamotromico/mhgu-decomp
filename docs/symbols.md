# Symbols

Names, signatures and class structure come from donor builds and are carried to MHGU.
This file records what each donor holds and how the symbol pipeline
(`tools/symbols/`, `tools/ghidra/`) extracts it. All extracted output is derived from
the game and lives under `baserom/work/` (see AGENTS.md, hard rule 1).

## Donors

| Donor | File | What it carries |
| --- | --- | --- |
| MHXX 1.0 (Switch, JP) | `baserom/main.jp.v0.nso` | Full dynamic symbol table and the MT Framework DTI reflection data |
| MHX (3DS) | `baserom/work/3ds-mhx-debug/` (`ExeFS/code.bin`, `RomFS/modules_MasterRelease/`) | Named exports and imports of the static module and 96 CRO modules |
| MHXX (3DS, JP, cartridge v2) | `baserom/mhxx.3ds`, extracted to `baserom/work/3ds-mhxx/` | Code only: modules link by address, so no game names (see below) |
| MHXX final, MHGU (Switch) | `main.jp.nso`, `main.v0.nso`, `main.nso` | Stripped: about 586 dynamic names, mostly SDK imports |

### MHXX 1.0 dynamic symbols

MHXX 1.0 is the only Switch build that exports the game's own symbols. Later builds,
MHGU included, strip them.

- 14,779 dynamic symbols: 14,131 defined, 648 imports.
- Defined: 3,507 functions (3,489 mangled) and 10,623 objects.
- The objects include 7,388 vtables (`_ZTV`), 1,691 `Class::DTI` objects and static
  members such as singleton `mpInstance` pointers.
- No RTTI: there are no `_ZTI`/`_ZTS` symbols. The game is built without RTTI;
  the DTI is its only runtime type information.
- Almost no virtual function is exported. Of about 24.8k distinct vtable slot targets,
  4 carry a name. The exported functions are mostly non-virtual: accessors, property
  getters and setters, and template instances.

### MT Framework DTI

Every reflected class has a static `MtDTI` object, built by its file's static
initializer:

- `MtDTI::MtDTI(this, name, parent, size, a4, a5, a6)`. The name is the unqualified
  class name; the parent is the base class's DTI; `size` is the instance size.
- The DTI object's dynamic type is the class's nested `MyDTI`, whose vtable has three
  slots: complete destructor, deleting destructor (a branch to `operator delete`),
  and `newInstance()`.
- `newInstance()` allocates `size` bytes through the class's allocator (a virtual call
  on the object returned for this DTI) and constructs the object; the constructor is
  usually inlined, so the class vtable is the last vtable stored at offset 0 of the new
  object.
- MHXX 1.0 has 3,205 DTI constructor calls in 1,523 static initializers, and exports
  exactly 3,205 `Class::MyDTI` vtables, so every reflected class has a fully qualified
  name. `MtObject` is the single root.
- One static initializer per source file, so DTIs created by the same initializer
  belong to the same translation unit.
- 143 classes have no class vtable from `newInstance()`: abstract bases and `s*`
  singletons whose `newInstance()` constructs nothing. See "Vtables of abstract
  classes" below.

`MtDTI` layout, from the 3DS constructor body: vtable, name, next sibling, first child,
parent, hash-chain link, a bitfield word (size in the low 23 bits, then flags), and an
id that defaults to `MtCRC::getCRC(name) & 0x7fffffff`. The constructor links the
object under its parent and into a hash table indexed by the id's low byte.

### MHX 3DS CRS/CRO

The 3DS build splits code into a static module (`code.bin`, described by
`static.crs`) and loadable CRO modules (`roEm*`, `roEms*`, `roPlayerQuest*`,
`roVillage`, `roTitle`, `roQuest`, `roResult`, `roSwkbd`). Only symbols that cross a
module boundary are named.

- 4,297 named exports (3,153 in `static.crs`, 1,144 in CROs) and 23,501 named
  imports; 4,202 unique names. Every import resolves to some module's export.
- 3,455 exported functions, 382 `Class::DTI` objects, 110 RTTI objects, 62 vtables.
- Static segments: text at `0x100000`, rodata at `0xc02000`, data at `0xdb1000`.
  `code.bin` is loaded at `0x100000`. 126 exported function addresses have the Thumb
  bit set.
- The 3DS compiler mangles the same way as the Switch build: 448 names match MHXX 1.0
  exports exactly, and no 3DS name differs from a Switch name only in mangling.
- 3,685 3DS names are not exported by MHXX 1.0. They are mostly functions the static
  module exports for CRO code (enemy and player-quest classes), which exist on Switch
  without names. Carrying them over needs function matching, not name lookup.

### MHXX 3DS retail cartridge

A decrypted cartridge image (`CTR-P-AGQJ`, title `0004000000197100`, version 2),
extracted with `ctr_extract.py`. `code.bin` is 0xc65000 bytes (text `0x100000`, rodata
`0xbe6000`, data `0xd24000`) and `modules_MasterRelease/` holds `static.crs` and 109
CROs.

It carries almost no names. Unlike the MHX donor, whose CROs import by name, the
retail MHXX modules use anonymous imports (by segment offset) and export only
`nnroControlObject_`. `static.crs` names 198 exports, all Rogue Wave C++ library
code. The build is still a possible armcc-to-armcc bridge, since MHX names could be
carried to it by bytes, but it adds no names of its own.

### MHX 3DS static module (armcc)

- armcc places read-only constants (strings, vtables) after the code, inside the text
  segment. The data segment's size in the CRS segment table includes `.bss`;
  `code.bin` holds only its initialized part (up to `0xe00000`).
- The C++ static-initializer table is at `0xdaf288`–`0xdb0f60`, the end of `.rodata`:
  1,846 self-relative words (`entry + word` is the function). Analysis does not
  follow it, so the initializers must be seeded.
- The `MtDTI` constructor is at `0x834e0c`. It returns `this`, and the initializer
  stores the `MyDTI` vtable through that return value. 2,764 DTIs, 2,143 with a
  class vtable.
- `newInstance()` calls the base constructor (which returns `this`) and stores the
  class vtable through its result.
- `MtMemoryAllocator::getAllocator(MtDTI const&)` (exported, `0x1131d8`) is the
  allocator lookup that MHXX 1.0 calls at `0x607a3bcc`.

### 3DS → MHXX 1.0 through DTI vtables

Pairing classes by DTI name (`join_dti.py`):

| | Classes |
| --- | --- |
| Both builds, same vtable slot count | 1,726 |
| Both builds, different slot count | 326 |
| Both builds, a vtable missing on one side | 552 |
| MHXX 1.0 only | 601 |
| 3DS only | 160 |

- Same-layout classes pair 11,602 3DS functions with Switch functions slot by slot;
  11,544 of them always pair with the same Switch function. These pairs are anchors
  for call-graph matching.
- Few names travel this way: of 16,114 distinct 3DS vtable targets only 147 are
  exported, giving 47 new Switch names. 3DS exports exist for CRO code to call, so
  they are almost all non-virtual.

### Vtables of abstract classes

`ExportDtiMap.java` finds the remaining class vtables in two more passes:

- **Symbol.** A labelled `Class::vtable`. MHXX 1.0 names 124 of its 143 missing
  vtables this way; the 3DS build names 5.
- **Derived constructors.** Every derived constructor installs its base vtables in
  order, root first, before its own: the vtables stored at offset 0 of the object,
  following the base-constructor call, form a chain. It is lined up with the DTI
  ancestors anchored at those whose vtable is already known. A known ancestor missing
  from the chain (its store optimized away, as `MtObject`'s usually is) takes no
  position; between two anchors, the unknown ancestors take the chain's vtables one
  by one only when the counts agree. A vtable is taken when every vote agrees and no
  other class owns it, and the pass repeats with the new anchors.
- Accuracy: run on MHXX 1.0 with the symbols switched off (`--no-symbol-vtables`), it
  recovers 117 of the 124 symbol-named vtables, none wrong. (Lining the chain up from
  the end instead, without anchors, was only about 70 % right against concrete
  parents.)
- Result: 3DS 2,619 of 2,764 classes with a vtable (was 2,475), among them the
  core bases `cUnit`, `uCoord`, `uModel`, `uFestaChar` and `uShell`, which are abstract
  on 3DS; MHXX 1.0 3,193 of 3,205 (was 3,062).

### Linked 3DS modules

Only symbols that cross a module boundary are named, and most of the 3DS names are
exports used by CRO code, so the CROs must be in the call graph. `cro_link.py` links
the static module and all 96 CROs into one address space (CROs from `0x2000000`):

- Every relocation in the module set is `R_ARM_ABS32` (type 2); there are no indexed
  or anonymous imports. 60,717 internal relocations, 31,289 CRO import patches and
  1,058 static import patches (the static module calls into CROs, too). Every named
  import resolves.
- armcc calls an import through a stub: `ldr pc, [pc, #-4]` and the address word.
  `BindImportStubs.java` turns the 11,747 stubs into thunks of their targets and
  marks branches into them as tail calls; without the override the decompiler
  follows the branch into the stub's indirect jump.
- Enemy classes (`uEm*`) keep their DTI and `newInstance()` in the static module;
  the constructor is in the enemy's CRO and is reached through an import stub. CRO
  constructors store the vtable through the base constructor's result (the armcc
  shape). With both handled, 2,475 of 2,764 3DS classes have a class vtable from
  `newInstance()` (303 of them in CROs).
- The combined program has 72,234 functions (44,380 in the static module alone).

### 3DS → MHXX 1.0 by call graph

`callgraph_match.py` grows known pairs through each build's call graph
(`ExportCallGraph.java`: ordered calls, tail calls, function pointers, strings and data
references per function, with pool and GOT words dereferenced and thunks resolved).

- Seeds: 10,867 mutually consistent vtable slot pairs; per-class functions from the
  DTI maps when both sides are unambiguous (2,603 `newInstance()`, 252 constructors,
  1,293 DTI initializers); 19 functions exported under the same name; data anchors
  from paired DTI objects and vtables (7,528) and 139 data objects exported under the
  same name. Of the 448 names both builds export, only 19 are functions; the rest are
  data.
- Rules: alignment of matched pairs' reference sequences (unknowns in equal-length
  gaps between anchors); `gap`, for unequal gaps: an unknown's candidates are the
  unknowns in the matching gap of each paired caller, intersected over all its
  callers, and the pair must be the only candidate both ways; for the vtables of paired
  classes whose slot counts differ (676 classes; MHXX enemy classes, for example,
  have 46 more slots), segments: each vtable is cut at its ancestors' slot counts
  (where both builds know them) into the slots each class of the chain adds, so an
  added virtual only disturbs its own class's segment. Same-length segments whose
  matched slots agree pair position by position (`vtseg`); the others are aligned on
  their matched slots (`vtalign`). Both vote only for functions found in a similar
  number of vtable slots in each build: Switch folds identical functions, so one
  trivial body can fill hundreds of slots, and a one-slot shift would otherwise pair a
  real method with it; references unique to one function per build; unique
  reference sets; and mutual-best Jaccard similarity. A pair needs a clear, mutual
  favourite and an instruction-count ratio within 4× (98–99 % of seed pairs fall
  within it).
- The final verification (see the MHGU hop below) runs with `--verify neighbours
  --min-agreement 0.2`: armcc and clang inline differently, so neighbours correspond
  less across this hop. At the default 0.5 it dropped as many correct withheld pairs
  as wrong ones, and the size rule cost 12 correct pairs for none wrong; at 0.2 it
  drops 68 pairs (13 named, all on one or two votes) and no correct withheld pair.
- Result on the linked modules: 25,365 3DS functions paired with MHXX 1.0, plus 9,855
  data objects; 1,336 3DS names carried to unnamed MHXX functions. Of the named 3DS
  functions (counted once per address, before the verification), 990 of 2,460 static and 379 of 1,027 CRO
  exports are paired.
- Precision, withholding 20 % of the vtable seeds: 464 of 473 recovered pairs correct
  (about 98 %; 11 wrong without the verification); `gap` 53/53, `vtalign` 18/18, `vtseg` 7/9 (both misses are
  one-instruction stubs, indistinguishable from each other). The one named pair whose names
  disagree is `operator new[]` against its `nothrow` overload.
- Of the unmatched named functions with a paired caller, almost all still have an
  unpaired callee in the paired MHXX caller: the counterpart exists but is ambiguous.
  Only 6 disappear from every paired caller, so inlining on Switch explains little of
  the gap.
- Virtual functions are rarely recovered from calls, since nothing calls them
  directly; they come from the vtable rules.

### MHXX 1.0 → MHGU

The target (`main.nso`) gets the same treatment as MHXX 1.0. The donor side is MHXX
1.0's symbol table with the 3DS names added (`merge_names.py`: 1,336 functions and 27
data objects), 4,842 named functions in all.

- `MtDTI::MtDTI` is at `0x607aedcc`, found by searching MHGU for MHXX's constructor
  with branch and pool offsets masked. It has the same 3,205 call sites in 1,523
  static initializers as in MHXX 1.0: MHGU adds no reflected class.
- Function starts must be seeded first. The default analysis finds only 59,051
  functions, merging many neighbours; seeded, MHGU has 72,054 (MHXX 1.0: 71,510).
  The seed script found 49,216 `.ARM.exidx` starts and 42,980 relocation targets.
- The DTI join pairs 3,160 classes slot for slot (3 differ, 42 have no vtable on one
  side) and names 418 functions on its own.
- The builds keep their link order: 98 % of the call-graph pairs lie on one chain
  increasing in both builds' addresses. `--address-order` adds the `order` rule: the
  functions between consecutive pairs of that chain pair position by position when
  both gaps hold the same number of unmatched functions of near-equal size.
- A final verification drops propagated pairs on fewer than three votes whose paired
  neighbours (callers and callees) mostly do not correspond, and single weak votes with a size difference
  over 2x that the neighbours do not confirm. It was added after a carried name
  turned out wrong: MHXX's 692-byte `LocalDecideNextHost` sat on a 280-byte MHGU
  function, `nn::nex::PacketOut`'s destructor, on one `unique` vote. It drops 122
  pairs (107 inconsistent, 15 weak), 16 of them named, almost all NEX and Pia job
  steps (state machines of many similar small functions), and costs no correct
  withheld pair. Size alone is not the test: of the named pairs over 1.25x apart,
  most are `align` pairs whose neighbours agree (`cResource::addRef` shrank from 30
  to 5 instructions; its 261 callers all correspond).
- Result: 68,905 MHXX functions paired with MHGU (96.4 %), plus 141,759 data objects;
  4,721 of the 4,842 named functions carry their name. 97.5 % of the withheld seeds
  are recovered (on the unseeded program, the `order` rule took this from 34 % to
  83 %).
- Precision, withholding 20 % of the vtable seeds: 4,879 of 4,880 recovered pairs
  correct (3 wrong before the verification); `order` 3,997/3,997, the miss from
  `unique`.
- 3,027 MHGU functions (3.1 % of its instructions) have no MHXX counterpart: code
  added for MHGU, or changed beyond recognition.

## Tools and outputs

| Tool | Output (under `baserom/work/`) |
| --- | --- |
| `tools/symbols/nso_dynsym.py <nso> -o <tsv>` | `symbols/mhxx_1.0_dynsym.tsv`: address, size, type, binding, defined, name, demangled |
| `tools/symbols/ctr_extract.py <image> -o <dir>` | `3ds-mhxx/`: `exheader.bin`, `ExeFS/` (decompressed `code.bin`), `RomFS/` from a decrypted `.3ds` image |
| `tools/symbols/cro_symbols.py <module dir> -o <tsv>` | `symbols/3ds_mhx.tsv`: module, export/import, name, demangled, segment, offset, address |
| `tools/ghidra/SeedFunctionStarts.java <starts.tsv>` | Creates a function at every start of `tools/nso/function_starts.py --nso <nso>`'s output, as a pre-script before auto-analysis |
| `tools/ghidra/ExportDtiMap.java <ctor\|auto> <dir>` | `dti/dti.tsv` (one row per DTI) and `dti/dti_vtables.tsv` (one row per class vtable slot); `dti_3ds/` for the 3DS build. `auto` finds the constructor from labelled `Class::DTI` objects. The `note` column says where a vtable came from when not from `newInstance()` (symbol, derived constructors) |
| `tools/ghidra/Setup3dsStatic.java` | Pre-script for a raw `code.bin` import: segments, `.bss`, export labels, Thumb-aware function starts |
| `tools/ghidra/SeedInitArray.java <start> <end>` | Creates the static initializers listed in a self-relative init table |
| `tools/symbols/join_dti.py` | `symbols/join_3ds_mhxx/`: `classes.tsv` (pairing status), `names.tsv` (carried names, votes) and `pairs.tsv` (slot function pairs) |
| `tools/symbols/cro_link.py <module dir> <code.bin> -o <dir>` | `3ds_linked/`: patched `code.bin`, `cro.bin` (all CROs from `0x2000000`), `layout.tsv` (CRO segments), `labels.tsv` (exports of all modules at linked addresses), `seeds.tsv` (function starts from relocations) |
| `tools/ghidra/LoadCroImage.java <dir> <base>` | Pre-script: adds the linked CRO segments as blocks, labels CRO exports, seeds CRO functions |
| `tools/ghidra/BindImportStubs.java` | Turns `ldr pc, [pc, #-4]` import stubs into thunks of their targets; branches into them become tail calls |
| `tools/ghidra/ExportCallGraph.java <dir>` | `callgraph/{mhxx,3ds_linked}/`: `funcs.tsv` (entry, size, instructions, Thumb, name, thunk target) and `refs.tsv` (ordered references per function) |
| `tools/symbols/callgraph_match.py` | `symbols/cg_3ds_linked_mhxx/`, `symbols/cg_mhxx_mhgu/`: `matches.tsv` (function pairs, rule, round, votes), `data.tsv` (paired data objects), `names.tsv` (carried names). `--holdout-frac` scores against withheld vtable pairs; `--address-order` enables the link-order rule |
| `tools/symbols/merge_names.py <table> <match dirs> -o <tsv>` | `symbols/mhxx_merged.tsv` (MHXX 1.0 plus the 3DS names, donor of the MHGU hop), `symbols/mhgu_merged.tsv` (MHGU's own plus the carried names) |
| `tools/ghidra/DisableParamId.java` | Headless pre-script: Decompiler Parameter ID off for the auto-analysis |
| `tools/symbols/class_table.py --donor-dti <dir> --target-dti <dir> -o <tsv>` | `symbols/classes_mhgu.tsv`: qualified class name, parent, size, DTI, vtables, `newInstance`, constructor, parents first |
| `tools/ghidra/ImportSymbols.java <symbols.tsv> <classes.tsv>` | Writes namespaces, class structures, names, signatures and DTI labels into the open program (no `-readOnly`) |
| `tools/ghidra/ExportProperties.java <dti dir> <dir>` | `props_mhgu/properties.tsv` (class, function, name, type, flags, offset or accessors, raw words) and `property_funcs.tsv` |
| `tools/symbols/property_fields.py --props <dir> --dti <dir> --classes <tsv> -o <tsv>` | `symbols/fields_mhgu.tsv`: checked fields per class (offset, name, type, size, count, status) |
| `tools/ghidra/ImportFields.java <fields.tsv>` | MT value types and the `ok` fields, written into the class structures (no `-readOnly`) |
| `tools/symbols/virtual_names.py --dti <dir> --symbols <tsv> --classes <tsv> -o <tsv>` | `symbols/virtual_names_mhgu.tsv`: unnamed vtable targets named from their slot (class, method, slot, introducing class, source override, status), plus the already named targets |
| `tools/ghidra/ImportVirtualNames.java <virtual_names.tsv \| vtable_names.tsv \| this_static.tsv>` | The `ok` names and signatures written into the open program, class-only rows as `Class::func_<addr>`; `named` rows (vtable targets, members found by `this_static.py`) given `this` (no `-readOnly`) |
| `tools/symbols/vtable_names.py --ztv <tsv> --dti <dir> --classes <tsv> --funcs <tsv> [--refs <tsv> --symbols <tsv>] -o <tsv>` | `symbols/vtable_names_mhgu.tsv`: unnamed targets of all exported vtables, named or attributed to a class through same-slot method groups; `--refs`/`--symbols` enable the destructor rule. `--ztv` is `ExportVtableSlots.java`'s output |
| `tools/ghidra/ExportVtableSlots.java <out.tsv>` | `symbols/ztv_mhgu.tsv`: the slots of every exported vtable (`_ZTV`) with the current function names (read-only) |
| `tools/symbols/header_virtuals.py --headers <dir> --ztv <tsv> --vtable-names <tsv> -o <tsv>` | `symbols/nex_virtuals_mhgu.tsv`: virtual methods named from a library's headers (NintendoSDK-NEX), in `vtable_names.py`'s format |
| `tools/ghidra/ExportMethodInputs.java <out.tsv> [controls]` | `symbols/method_inputs_mhgu.tsv`: class methods without `this`, with their parameters and the registers and stack words the decompiler sees read on entry; `controls` lists const methods and free functions instead (`method_controls_mhgu.tsv`) (read-only) |
| `tools/symbols/this_static.py --inputs <tsv> [--controls <tsv>] -o <tsv>` | `symbols/this_static_mhgu.tsv`: member, static or unknown per method with the reason; members as `named` rows for `ImportVirtualNames.java` |
| `tools/symbols/classify.py [--holdout <frac>]` | `symbols/origin_mhgu.tsv`: origin, library unit and evidence per function start and named data object; `symbols/origin_mhgu.boundaries.tsv`: every change of origin in address order (see [Origin](#origin)). Reads `starts.tsv`, the inventory, `mhgu_merged.tsv`, `classes_mhgu.tsv`, `callgraph/mhgu-decomp/` and Odyssey's file list through `lib_units.py` |

The Ghidra project for the donors is `baserom/ghidra/donors`, holding MHXX 1.0 seeded
and auto-analysed (Decompiler Parameter ID off), and `/mhx_3ds/code.bin`: raw import
as `ARM:LE:32:v6` at `0x100000` with `Setup3dsStatic.java` (arguments
`0xc01404 0xc02000 0xdb0f60 0xdb1000 0xe5cfac`), auto-analysed (about 12 minutes),
then `SeedInitArray.java 0xdaf288 0xdb0f60` and `ExportDtiMap.java 0x834e0c`.
`/mhx_3ds_linked/code.bin` is the same import of `cro_link.py`'s `code.bin` with
`LoadCroImage.java <3ds_linked> 0x2000000` as a second pre-script (analysis about
23 minutes), then `SeedInitArray.java`, `BindImportStubs.java`, `ExportDtiMap.java
0x834e0c` (output `dti_3ds_linked/`) and `ExportCallGraph.java`. In MHXX 1.0 the seed script found
48,608 `.ARM.exidx` starts and 42,907 relocation targets, 17,172 of them only from
relocations.

`/mhgu/main.nso` is MHGU, imported headless with `SeedFunctionStarts.java` and
`DisableParamId.java` as pre-scripts, then `ExportDtiMap.java 0x607aedcc` (output
`dti_mhgu/`) and `ExportCallGraph.java` (output `callgraph/mhgu/`).

Both NSO imports predate `function_starts.py`: the seed script then collected
`.ARM.exidx` starts and relocation targets itself. It now reads the collector's
`starts.tsv`, which adds calls, tail branches and computed addresses; a new import
passes `function_starts.py --nso <nso> -o <tsv>`'s output as its argument. The
annotated MHGU program gets the further starts through `inventory.py seed` (see
[ledger.md](ledger.md#ghidra-inventory)). After seeding, `ExportCallGraph.java` was rerun read-only on
`mhgu-decomp:/main.nso` (output `callgraph/mhgu-decomp/`), so references belong to the
seeded functions.

The target's own Ghidra project is `baserom/ghidra/mhgu-decomp`, holding
`/main.nso`: a copy of `donors:/mhgu/main.nso` (packed with `DomainFile.packFile`
and imported as a `.gzf`). This is the project names and types are imported into.

The imports into `mhgu-decomp:/main.nso` run in this order, from the program as
imported (names only depend on earlier steps, so a corrected table means restoring
the project from before step 2 and replaying):

1. `merge_names.py symbols/mhgu_dynsym.tsv symbols/cg_mhxx_mhgu -o symbols/mhgu_merged.tsv`;
   `virtual_names.py` (needs the merged table).
2. `ImportSymbols.java symbols/mhgu_merged.tsv symbols/classes_mhgu.tsv`, then
   `ImportFields.java symbols/fields_mhgu.tsv`, then `ImportVirtualNames.java
   symbols/virtual_names_mhgu.tsv`, then `ExportVtableSlots.java symbols/ztv_mhgu.tsv`.
3. `vtable_names.py` and `header_virtuals.py` on that dump, then
   `ImportVirtualNames.java` with `symbols/vtable_names_mhgu.tsv`, then with
   `symbols/nex_virtuals_mhgu.tsv`.
4. `ExportMethodInputs.java symbols/method_inputs_mhgu.tsv`, `this_static.py`, then
   `ImportVirtualNames.java symbols/this_static_mhgu.tsv`.

### Reflected fields (MtProperty)

Every DTI class overrides `createProperty(MtPropertyList&)`, class vtable slot 4, to
describe its reflected fields to the engine (the editor, XML and save serialisation).
Each field is an `MtProperty` allocated and filled in inline, then linked onto the
list:

| Word | Contents |
| --- | --- |
| 0 | Name (C string) |
| 1 | Type code (low byte) and flags |
| 2 | Owner (`this`) |
| 3 | Field address (`this + offset`); the getter for accessor properties |
| 5 | Element count, for arrays |
| 7 | Setter, for accessor properties |

Flags: `0x200000` marks an array, `0x800000` an accessor property (a getter and
setter, no field), and `0x20000` most often an alias: a second name registered for a
field already declared. A derived class's function calls its parent's first.

Type codes follow MT Framework's property type enum. The sizes below are confirmed
by the offset gaps between neighbouring fields:

| Code | Type | Size | Code | Type | Size |
| --- | --- | --- | --- | --- | --- |
| 1 | class (embedded) | unknown | 14 | string (`MtString*`) | 4 |
| 2 | classref (pointer) | 4 | 15 | color | 4 |
| 3 | bool | 1 | 16, 17 | point, size | 8 |
| 4, 8 | u8, s8 | 1 | 18 | rect | 16 |
| 5, 9 | u16, s16 | 2 | 19 | matrix | 64 |
| 6, 10 | u32, s32 | 4 | 20, 21, 22 | vector3, vector4, quaternion | 16 |
| 7, 11 | u64, s64 | 8 | 32 | cstring (`char*`) | 4 |
| 12, 13 | f32, f64 | 4, 8 | 34, 35, 36 | float2, float3, float4 | 8, 12, 16 |
| 40 | easecurve | 8 | 64 | vector2 | 8 |

Rarer codes (geometry types such as sphere, AABB and OBB, and 57) are left unsized.

In MHGU, `ExportProperties.java` decompiles 2,104 own `createProperty()` functions
(1,055 classes inherit theirs unchanged; 4 fail to decompile) and reads 17,165
properties: 14,485 fields and 2,680 accessors. 490 functions declare nothing, and a
few build names at run time from member strings (skipped). `property_fields.py`
assigns each field to the class whose own part of the object holds it:
re-declarations of ancestor fields are dropped (522), and ancestor fields that only a
subclass exposes move to the ancestor (51 placed). Result: 6,921 fields in 1,006
classes. The rest are of unknown size (229, mostly embedded classes), overlap a field
already placed (125, mostly aliases) or lie outside the class (3).

Coverage is uneven. Data and parameter classes are often fully described (215
classes have at least 90 % of their own bytes covered; the median among classes with
fields is 50 %), while large runtime classes (`uShell`, `sRender`) reflect few of
their members.

### Import into the MHGU project

`class_table.py` turns MHGU's DTI map into a class table: MHXX 1.0's `MyDTI` vtable
symbols give each class its fully qualified name (901 of the 3,205 are nested), and
rows are ordered parents first. `ImportSymbols.java` then writes into
`mhgu-decomp:/main.nso`:

- A class namespace and a structure for every DTI class, sized from the DTI, with the
  parent's structure embedded at offset 0 (`super_<Parent>`) and the root's vtable
  pointer (`MtObject::vftable`). Everything else is undefined padding.
- `mhgu_merged.tsv`: 4,738 functions and 8,777 data objects, each labelled with its
  mangled name and given the demangled name, namespace and signature on top (13,476
  demangled; 4 vtables fail to demangle and keep only the mangled label).
- Labels where nothing else names the address: `Class::DTI`, `Class::vftable`,
  `Class::MyDTI::vftable`, `Class::MyDTI::newInstance` and the constructor (11,354).

Methods' `this` is the class structure, so the decompiler shows member accesses
(`this->field_0x40`) rather than pointer arithmetic. The demangler leaves some const
methods (`_ZNK`) without `this`; `ImportSymbols.java` gives them `__thiscall` (207).

`ImportFields.java` then defines the MT value types under `/MtFramework`
(`MtVector3` as x, y, z and padding to 16 bytes, `MtMatrix` as four `MtVector4`, and
so on), replaces the demangler placeholders of the same name (10), and places the
6,921 fields in the class structures (as arrays where the property has a count). Parameter types that are not DTI
classes (`MtVector3`, for example) stay as the demangler's empty placeholders under
`/Demangler`. The structure from `VariableUtilities.findOrCreateClassStruct` must be
resolved into the program's data types before the demangler runs, or the demangler
creates placeholders for the classes as well.

### Virtual functions

The game exports almost no virtual function: of the 25,199 distinct functions in DTI
class vtables, 418 had a name after the MHGU hop. An override sits in the slot of the
method it replaces, so a slot named anywhere in a class family names it throughout:
every function in slot s of a class below the class that introduces s (its topmost
ancestor with slot s) is that method. `virtual_names.py` collects the names per
introduced slot, counting a name only when its class is in the vtable's own chain, and
names each unnamed target in the class that owns its body (the topmost class of the
chain whose slot holds the same function).

- 303 introduced slots carry a name (1 conflicts). Predicting each of the 8,157 named
  slot entries from the other names agrees every time.
- `MtObject`'s slots 0, 1, 3 and 5 have no exported name and are seeded by hand from
  the code. Slot 0 has an empty body and slot 1 frees the object through the class
  allocator (the destructors), slot 3 returns 1 (`isEnableInstance() const`), and
  slot 5 (`getDTI() const`) returns the class's own DTI in all 3,162 classes (checked
  through the relocated GOT entries in Ghidra).
- `cResource` slots 6 to 15, `MtStream` slots 6 to 22 and `MtFileStream` slot 23 are
  seeded from forge's MT headers (see below); their slot counts match MHGU's, and the
  bodies fit the names.
- Result: 14,406 functions named, 9,611 of them from the seeds; the most common
  methods are `getDTI` (3,162), destructors, `createProperty` (2,052), `createUI`
  (1,093), `move` (390), `setup` (212), `moveAfter` (169), `init` (160) and `draw` (157).
  22 bodies folded across unrelated classes stay unnamed.

`ImportVirtualNames.java` moves each function into its class with `__thiscall` and
the return and parameter types of a named override of the same slot (3,060 are
thunks, which keep their target's signature). Itanium mangling does not mark static
methods, so the demangler leaves many named methods without `this`; for the 110 named
vtable targets among them it adds `this` back, since a virtual method is never static.

The largest unnamed introduced slots left are `cUIObject` 10 and 17 to 19 (260 to 340
targets each) and `cRemoteProcedure` 9 (117); naming one of them by hand names its
whole family.

### Vtables of classes without a DTI

The executable exports 5,789 vtables (`_ZTV`); 2,633 belong to classes with no DTI
(about a third `nn::`, then MT networking, sound, collision and game helper classes).
Their slots hold about 6,300 unnamed functions outside the DTI vtables. These classes
have no known parents, and `vtable_names.py` does without them: when two vtables hold
the same function in slot m, both inherited slots 0 to m from a common base, so
those positions are the same method in both. Linking every such pair groups all
(vtable, slot) positions, DTI vtables included, into 22,574 methods. Bodies of 8 bytes
or less and `__cxa_pure_virtual` are not links, since identical tiny bodies are folded
across unrelated classes.

- Predicting each named position from the rest of its group agrees every time
  (10,872 positions).
- A function's class is the vtable holding it, or the shortest of several (the base
  the others inherit from); equal lengths leave it unknown.
- Destructors: no class without a DTI has an exported destructor name. Slots 0 and 1
  are taken as the complete and deleting destructors when slot 1 calls `operator
  delete` directly (a deleting destructor's tail; `delete this` elsewhere goes
  through the vtable; MT classes free through their allocator instead) or slot 0 or
  1 stores the class's own vtable pointer (26 of 116,276 other slots reference their
  own vtable). This fires for about 2,250 of the 2,629 vtables. SwSh's symbols
  (below) agree for the 118 of these classes it names a destructor for and
  contradict none.
- Result: 2,957 functions named (most of them destructors from the rule) and 2,793
  attributed to a class only, as `Class::func_<addr>`, mostly in `nn::` classes,
  then `MtNet`, `sSound`, `nNX` and `nNetwork`. The hold-out (10,872 named
  positions) agrees every time; its one disagreement before the hop's verification
  was the wrong `LocalDecideNextHost` name above.

### NEX headers and the Sword/Shield decomp

- **open-ead/NintendoSDK-NEX** (`baserom/work/ref/NintendoSDK-NEX`) decompiles NEX
  4.1.2 from Super Mario Odyssey 1.0.0, which ships with symbols (the same NEX as
  MHXX 1.0; MHGU has 4.4.0). It has no address table. `header_virtuals.py` builds
  each header class's vtable (primary base first, overrides in place, two slots for
  a virtual destructor) and applies it where the slot count equals MHGU's and every
  name already known agrees: 28 vtables, 50 functions with header signatures. 19
  vtables differ by a slot (every `PseudoGlobalVariable<T>` has one more virtual in
  4.4.0; the `Socket` header declares no destructor) and are skipped.
- **gccody/pokemon-sw-sh-decomp** (`baserom/work/ext/swsh`, MIT) carries NEX 4.6.8
  and Pia 5.18.0 for AArch64. Of its 2,252 NEX/Pia symbols, 466 are real names MHGU
  lacks, 422 of them constructors and destructors; its class names come from RTTI.
  It corroborates the destructor rule above and is a reference for NEX/Pia types.

### Member or static

Itanium mangling marks const methods (`_ZNK`) but not static ones, so the demangler
leaves every other method without `this`. After the imports above, 4,095 class
methods had none. `this_static.py` decides, from `ExportMethodInputs.java`'s list of
the registers each function reads before writing them:

- By name: `MyDTI::newInstance` (an `MtDTI` virtual, 3,205), constructors (292) and
  `Class::func_<addr>` vtable slots (12) are members; class `operator new` and
  `operator delete` (6) are static.
- By registers: the demangled parameters give two layouts (AAPCS, hard float). A
  member has `this` in r0 and each integer parameter one register later; float and
  double parameters go to VFP registers and do not move. A read that only the member
  layout explains makes a member (139). Only reads used directly, or passed to a call
  whose prototype is set, count: a register handed to a callee with a guessed
  prototype proves nothing.
- Controls with known answers: of 977 const methods, 777 are called members and none
  static. Of 86 free functions (which pass arguments as a static method does), none
  is called a member.
- An sret return puts the result pointer in r0 and `this` in r1 (the const getters
  returning `MtVector3` show it). A member with an sret return reads a register
  outside both layouts and is left alone. A static method with one would look like
  a member; the controls found no case, and the 139 names read as members (setters,
  flag tests, `sCollision` callbacks that use r2 as their info object).
- Left without `this`, with the reason in the table (447): `no evidence` 243 (every
  read fits both layouts, as when a member never touches `this`), `fits static` 117
  (every static register read, nothing more; 23 const methods look like this too, so
  it does not prove static), `outside both` 56, `by-value type` 24 (a class or enum
  parameter), `operator new/delete` 6, `variadic` 1.

`ImportVirtualNames.java` gives the members `__thiscall` and, where the name is
mangled, the demangled parameters (many still had parameters guessed by an earlier
analysis, e.g. three for `uShadow::setVSMBlurType(unsigned int)`). Without a mangled
name it drops a guessed first parameter in r0, which was `this`. Afterwards the
decompiler shows no unexplained register input in the samples checked.

### forge and MHGURecomp

Both are MIT and target the same build (1.4.0). Neither carries mangled names; what
they add is checked against the binary before use.

- **forge** (Fexty12573/forge) hooks four game functions, by offset from the start
  of the main module (MHGU address = `0x60000000` + offset); three are already named
  here (`cSystem::cSystem`, `cSystem::~cSystem`, `MtRandom::nrand`), the fourth is
  `sFestaMain`'s vtable slot 7. Its MT headers (`include/Mt/`) are the useful part:
  - `MtObject`'s virtuals (`~MtObject`, `createUi`, `isEnableInstance`,
    `createProperty`, `getDti`), the same as the seeds found from the code.
  - `MtResource` and `MtStream` virtual lists that fit MHGU's `cResource` (16 slots)
    and `MtStream` (23) exactly, and the bodies agree: every `cResource` slot 7
    returns the class's file extension (`rTexture`: `tex`), `MtMemoryStream`'s
    readable and writable slots test mode bits, `seek` compares the origin with 1
    and 2. Its `MtAllocator` (16 slots) and `MtFile` (21) do not fit MHGU's (7 and
    23) and are not used.
  - The `MtType` enum, which names every property type code; it agrees with the
    codes named here from the data, and names the rest (`hermitecurve` 57, `aabb`
    47, `obb` 48, ...).
  - `MtProperty`: name, a 16-bit type and a 16-bit `attr`, owner, then the field or
    getter; the flags above are `attr` bits (array `0x20`, accessor `0x80`).
- **MHGURecomp** (morerokk/MHGURecomp) loads the module at `0x200000`: its address A
  is MHGU's `0x60000000 + (A - 0x200000)` (all 39 instruction words its generator
  patches match). Its runtime and notes (`runtime/hle/`, `docs/`) describe in prose
  about 650 code addresses (283 function entries, 221 of them unnamed here, written
  `f_<addr>`), 35 data addresses and many field offsets (`sGameControl +0x4c`: the
  area type). There are no symbol names to carry; it is a reference when decompiling
  the gameplay code it touches.

## Origin

`classify.py` decides each function's `origin` for the ledger (`game`, `mt`, a
library id or `unknown`; see [architecture.md](architecture.md#origin)) and writes
`symbols/origin_mhgu.tsv` (`addr origin unit evidence`). The steps are in the tool's
docstring. In short: library names and Odyssey's file list (`lib_units.py`), then
library marker strings, then link order, then calls. `mt` and `game` are told apart
by link order alone, with names as seeds. Each row records its evidence.

- **Link order.** `.text` holds game code, then the engine from `0x607aa1a8`
  (`MtMemoryAllocator`), then game code again from `0x60cefe98` (`nEnemy`). After
  the game come zlib (from about `0x6121b7d0`), NEX, Pia, the SDK allocator, a second
  engine block from `0x613b3718` (`MtGeomAABB`, `nNX`), curl (from `0x613c3044`), then
  NEX and Pia again.
- **Header code goes with the object that emits it.** This follows Odyssey's file
  list. Engine inline methods emitted in game objects are `game`. The 43 NEX and Pia
  methods emitted in MtNet are `mt`. Template instantiations follow their address.
- **Seeds** (`MT_SEEDS`, `GAME_SEEDS`) are curated name roots. A run of fewer than
  100 seeds takes the layer around it. This absorbs header code and game classes
  named like engine ones (`uMhFilter`, the Festa `cGUI*` classes).
- **Calls** only move an origin change inward from each side; they never cross. Callers
  count before callees, because code calls into lower layers: the game calls the
  engine, and everything calls the libraries. So engine code that only the game calls
  (the `MtMemoryAllocator::Initializer` table the game builds) can't take `game`.
- **Results:**

  | Origin | Functions |
  | --- | --- |
  | `game` | 46,772 |
  | `mt` | 17,320 |
  | `pia` | 3,860 |
  | `nex` | 3,681 |
  | `curl` | 363 |
  | `zlib` | 29 |
  | `nnsdk` | 7 |
  | `rt` | 2 |
  | `unknown` | 14 |

  Of the named data objects and vtables, 308 are unknown, 155 of them nvn
  procedure pointers.
- **Review.** `symbols/origin_mhgu.boundaries.tsv` lists every change of origin in
  address order, with the unknown functions between. Review it after changing a seed.
- **Holdout.** `--holdout 0.2` hides a fifth of the name, string and region labels
  and refills them from neighbours and calls: 100 % agree. That only shows the
  regions are contiguous. It doesn't test the boundaries, which the listing is for.
- **Lead, not taken.** A second MT Framework game on the Switch would show which
  code is engine code by matching it: Mega Man 11 or Dragon's Dogma: Dark Arisen,
  the closest in date. A 32-bit build with the same toolchain could be matched byte
  for byte; a 64-bit one only by names, strings and call graph.
