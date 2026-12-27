// Runs inside Ghidra, in the locked container (decompile.py). It only reads the program it is given.
// Arguments: <output folder> [all]
//   all          writes info.json, functions.jsonl, strings.jsonl and imports.jsonl
//   request.txt  (in the output folder) one function name or address a line: each is decompiled into code.jsonl
import java.io.File;
import java.io.IOException;
import java.io.PrintWriter;
import java.nio.charset.StandardCharsets;
import java.nio.file.Files;
import java.util.*;

import ghidra.app.decompiler.DecompInterface;
import ghidra.app.decompiler.DecompileResults;
import ghidra.app.util.headless.HeadlessScript;
import ghidra.program.model.address.Address;
import ghidra.program.model.data.StringDataInstance;
import ghidra.program.model.listing.*;
import ghidra.program.model.mem.MemoryBlock;
import ghidra.program.model.symbol.*;
import ghidra.program.util.DefinedStringIterator;

public class YssLook extends HeadlessScript {
    static final int MAX_FUNCTIONS = 200000, MAX_STRINGS = 60000, MAX_TEXT = 600, MAX_USES = 12, MAX_SAME_NAME = 5;

    static String q(Object o) {
        if (o == null) {
            return "null";
        }
        StringBuilder b = new StringBuilder("\"");
        for (char c : o.toString().toCharArray()) {
            if (c == '"' || c == '\\') {
                b.append('\\').append(c);
            }
            else if (c < 32 || c > 126) {
                b.append(String.format("\\u%04x", (int) c));
            }
            else {
                b.append(c);
            }
        }
        return b.append('"').toString();
    }

    static String list(Collection<String> items) {
        StringJoiner j = new StringJoiner(",", "[", "]");
        for (String s : items) {
            j.add(q(s));
        }
        return j.toString();
    }

    PrintWriter to(File dir, String name) throws IOException {
        return new PrintWriter(new File(dir, name), StandardCharsets.UTF_8);
    }

    String at(Address a) {
        return "0x" + a.toString(false);
    }

    /** The functions that use this address, by name. */
    List<String> users(Address a) {
        LinkedHashSet<String> out = new LinkedHashSet<>();
        ReferenceIterator it = currentProgram.getReferenceManager().getReferencesTo(a);
        while (it.hasNext() && out.size() < MAX_USES) {
            Function f = getFunctionContaining(it.next().getFromAddress());
            if (f != null) {
                out.add(f.getName(true));
            }
        }
        return new ArrayList<>(out);
    }

    List<String> names(Set<Function> fs) {
        TreeSet<String> out = new TreeSet<>();
        for (Function f : fs) {
            out.add(f.getName(true));
        }
        List<String> all = new ArrayList<>(out);
        return all.size() > 60 ? all.subList(0, 60) : all;
    }

    void writeAll(File dir) throws Exception {
        int count = 0, strings = 0, imports = 0;
        try (PrintWriter w = to(dir, "functions.jsonl")) {
            for (Function f : currentProgram.getFunctionManager().getFunctions(true)) {
                if (count >= MAX_FUNCTIONS || monitor.isCancelled()) {
                    break;
                }
                count++;
                int calls = currentProgram.getReferenceManager().getReferenceCountTo(f.getEntryPoint());
                w.println("{\"name\":" + q(f.getName(true)) + ",\"at\":" + q(at(f.getEntryPoint())) + ",\"size\":" + f.getBody().getNumAddresses()
                    + ",\"uses\":" + calls + ",\"thunk\":" + f.isThunk() + "}");
            }
        }
        try (PrintWriter w = to(dir, "strings.jsonl")) {
            for (Data d : DefinedStringIterator.forProgram(currentProgram)) {
                if (strings >= MAX_STRINGS || monitor.isCancelled()) {
                    break;
                }
                String text = StringDataInstance.getStringDataInstance(d).getStringValue();
                if (text == null || text.isBlank()) {
                    continue;
                }
                strings++;
                w.println("{\"at\":" + q(at(d.getAddress())) + ",\"text\":" + q(text.length() > MAX_TEXT ? text.substring(0, MAX_TEXT) + "..." : text)
                    + ",\"used_by\":" + list(users(d.getAddress())) + "}");
            }
        }
        ExternalManager em = currentProgram.getExternalManager();
        try (PrintWriter w = to(dir, "imports.jsonl")) {
            for (String lib : em.getExternalLibraryNames()) {
                ExternalLocationIterator it = em.getExternalLocations(lib);
                while (it.hasNext()) {
                    ExternalLocation x = it.next();
                    // used directly, or through the small function that jumps to it
                    LinkedHashSet<String> by = new LinkedHashSet<>();
                    Function f = x.getFunction();
                    if (f != null) {
                        for (Function c : f.getCallingFunctions(monitor)) {
                            if (c.isThunk()) {
                                by.addAll(names(c.getCallingFunctions(monitor)));
                            }
                            else {
                                by.add(c.getName(true));
                            }
                        }
                    }
                    List<String> some = new ArrayList<>(by);
                    imports++;
                    w.println("{\"library\":" + q(lib) + ",\"name\":" + q(x.getLabel())
                        + ",\"used_by\":" + list(some.size() > MAX_USES ? some.subList(0, MAX_USES) : some) + "}");
                }
            }
        }
        TreeSet<String> exports = new TreeSet<>();
        {
            var it = currentProgram.getSymbolTable().getExternalEntryPointIterator();
            while (it.hasNext() && exports.size() < 400) {
                Symbol s = currentProgram.getSymbolTable().getPrimarySymbol(it.next());
                if (s != null) {
                    exports.add(s.getName(true));
                }
            }
        }
        StringJoiner blocks = new StringJoiner(",", "[", "]");
        for (MemoryBlock b : currentProgram.getMemory().getBlocks()) {
            blocks.add("{\"name\":" + q(b.getName()) + ",\"at\":" + q(at(b.getStart())) + ",\"size\":" + b.getSize()
                + ",\"mode\":" + q((b.isRead() ? "r" : "-") + (b.isWrite() ? "w" : "-") + (b.isExecute() ? "x" : "-")) + "}");
        }
        // last: decompile.py takes this file as the sign that the others are complete
        File part = new File(dir, "info.part");
        try (PrintWriter w = to(dir, "info.part")) {
            w.println("{\"format\":" + q(currentProgram.getExecutableFormat()) + ",\"language\":" + q(currentProgram.getLanguageID())
                + ",\"compiler\":" + q(currentProgram.getCompiler()) + ",\"base\":" + q(at(currentProgram.getImageBase()))
                + ",\"functions\":" + count + ",\"strings\":" + strings + ",\"imports\":" + imports
                + ",\"libraries\":" + list(Arrays.asList(em.getExternalLibraryNames())) + ",\"exports\":" + list(exports)
                + ",\"blocks\":" + blocks + ",\"timed_out\":" + analysisTimeoutOccurred() + "}");
        }
        if (!part.renameTo(new File(dir, "info.json"))) {
            throw new IOException("info.json couldn't be written");
        }
    }

    /** By address (anywhere inside the function), else by its full or short name. */
    List<Function> lookUp(String want) {
        List<Function> out = new ArrayList<>();
        if (want.matches("(0x)?[0-9a-fA-F]{4,16}")) {
            try {
                Address a = currentProgram.getAddressFactory().getAddress(want.replaceFirst("^0x", ""));
                Function f = a == null ? null : getFunctionContaining(a);
                if (f != null) {
                    out.add(f);
                    return out;
                }
            }
            catch (Exception e) {
                // not an address: a name, then
            }
        }
        List<Function> loose = new ArrayList<>();
        for (Function f : currentProgram.getFunctionManager().getFunctions(true)) {
            if (f.getName(true).equals(want) || f.getName().equals(want)) {
                out.add(f);
            }
            else if (f.getName().equalsIgnoreCase(want)) {
                loose.add(f);
            }
        }
        List<Function> found = out.isEmpty() ? loose : out;
        found.sort(Comparator.comparing(Function::isThunk)); // the real one before one that only jumps to it
        return found.size() > MAX_SAME_NAME ? found.subList(0, MAX_SAME_NAME) : found;
    }

    void decompile(File dir, List<String> wants) throws Exception {
        DecompInterface d = new DecompInterface();
        try (PrintWriter w = to(dir, "code.jsonl")) {
            d.openProgram(currentProgram);
            for (String want : wants) {
                List<Function> fs = lookUp(want);
                if (fs.isEmpty()) {
                    w.println("{\"want\":" + q(want) + ",\"missing\":true}");
                }
                for (Function f : fs) {
                    DecompileResults r = d.decompileFunction(f, 90, monitor);
                    String code = r != null && r.decompileCompleted() && r.getDecompiledFunction() != null ? r.getDecompiledFunction().getC() : null;
                    w.println("{\"want\":" + q(want) + ",\"name\":" + q(f.getName(true)) + ",\"at\":" + q(at(f.getEntryPoint()))
                        + ",\"size\":" + f.getBody().getNumAddresses() + ",\"calls\":" + list(names(f.getCalledFunctions(monitor)))
                        + ",\"called_by\":" + list(names(f.getCallingFunctions(monitor))) + ",\"code\":" + q(code)
                        + ",\"error\":" + q(code != null ? null : r == null ? "no answer" : r.isTimedOut() ? "it took too long" : r.getErrorMessage()) + "}");
                    w.flush();
                }
            }
        }
        finally {
            d.dispose();
        }
    }

    @Override
    public void run() throws Exception {
        String[] a = getScriptArgs();
        File dir = new File(a[0]);
        if (a.length > 1 && a[1].equals("all")) {
            writeAll(dir);
        }
        File ask = new File(dir, "request.txt");
        if (ask.isFile()) {
            List<String> wants = new ArrayList<>();
            for (String s : Files.readAllLines(ask.toPath(), StandardCharsets.UTF_8)) {
                if (!s.isBlank()) {
                    wants.add(s.strip());
                }
            }
            decompile(dir, wants);
        }
        println("YSS-LOOK done");
    }
}
