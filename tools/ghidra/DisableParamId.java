// Pre-script for headless imports: turn off the Decompiler Parameter ID analyzer for
// the auto-analysis that follows (it is slow on these binaries and the symbol
// pipeline does not need it).
//
// Headless: -import <file> -preScript DisableParamId.java
// @category mhgu-decomp

import ghidra.app.script.GhidraScript;

public class DisableParamId extends GhidraScript {
    @Override
    public void run() throws Exception {
        setAnalysisOption(currentProgram, "Decompiler Parameter ID", "false");
        println("Decompiler Parameter ID: "
                + getCurrentAnalysisOptionsAndValues(currentProgram).get("Decompiler Parameter ID"));
    }
}
