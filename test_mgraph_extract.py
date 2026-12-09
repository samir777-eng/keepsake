"""Code graph extraction (B25 steps 1-3): Python through `ast`, TS/TSX/JS
through a hand-written scanner, import-binding resolution across files. Fixture repos live in tests/graph_fixtures/,
each with a hand-written expected.json (nodes, edges, unresolved refs, Next.js file attributes)."""
import json, subprocess, sys, time, unicodedata, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import mgraph_extract as mx  # noqa: E402

HERE = Path(__file__).resolve().parent
FIX = HERE / "tests" / "graph_fixtures"


def load(name):
    """{repo-relative POSIX path: text} for every file of one fixture repo except its expected.json."""
    root = FIX / name
    return {p.relative_to(root).as_posix(): p.read_bytes().decode("utf-8") for p in sorted(root.rglob("*"))
            if p.is_file() and p.name != "expected.json"}


def graph(files):
    """(results, {(src, rel, dst): edge}, [unresolved refs]) for a dict of files."""
    results, linked, refs = mx.extract_all(files)
    edges = {}
    for r in results.values():
        for e in r.edges:
            edges.setdefault((e["src"], e["rel"], e["dst"]), e)
    for e in linked:
        edges.setdefault((e["src"], e["rel"], e["dst"]), e)
    return results, edges, refs


def one(path, text, files=None):
    """The FileResult for one file, in a repo of `files` (default: just that file)."""
    return mx.extract(path, text, mx.Ctx(files or [path]))


def labels(r):
    return [n["label"] for n in r.nodes]


def unsafe(s):
    """Characters that must never reach a stored name: controls, format (bidi) and separators other than space."""
    return [c for c in str(s) if unicodedata.category(c) in ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp")]


class TestFixtures(unittest.TestCase):
    """Golden extraction per language: exact nodes and edges, a subset of the unresolved references."""
    def check(self, name):
        files = load(name)
        want = json.loads((FIX / name / "expected.json").read_text(encoding="utf-8"))
        results, edges, refs = graph(files)
        nodes = sorted([n["id"], n["kind"], n["line"], n["end_line"], n["parent"]] for r in results.values() for n in r.nodes)
        self.assertEqual(nodes, sorted(want["nodes"]))
        got, exp = set(edges), {tuple(e) for e in want["edges"]}
        self.assertEqual((sorted(exp - got), sorted(got - exp)), ([], []), "(missing edges, extra edges)")
        self.assertEqual({k for k, e in edges.items() if e.get("type_only")}, {tuple(e) for e in want.get("type_only", [])})
        have = {(r["src"], r["rel"], r["name"]) for r in refs}
        self.assertEqual(sorted(tuple(r) for r in want.get("refs", []) if tuple(r) not in have), [], "missing refs")
        for word in want.get("absent", []):
            self.assertNotIn(word, json.dumps([r.to_dict() for r in results.values()]))
            self.assertNotIn(word, json.dumps(refs))
        for path, r in results.items():
            self.assertEqual(r.status, "ok", path)
            self.assertEqual(r.attrs, want.get("files", {}).get(path, {}), path)
        return results, edges

    def test_python(self):
        self.check("py")

    def test_typescript_with_tsconfig_aliases_and_barrels(self):
        self.check("ts")

    def test_tsx_components_and_jsx_renders(self):
        self.check("tsx")

    def test_javascript_esm_commonjs_jsx(self):
        self.check("js")

    def test_nextjs_app_routes(self):
        self.check("nextjs")

    def test_mixed_languages_never_cross_link(self):
        results, _ = self.check("mixed")
        self.assertEqual(sorted(results), ["server/api.py", "server/store.py", "web/client.ts"])  # README, JSON skipped

    def test_invariants_on_every_fixture(self):
        for name in ("py", "ts", "tsx", "js", "nextjs", "mixed"):
            results, edges, refs = graph(load(name))
            ids = {n["id"]: n for r in results.values() for n in r.nodes}
            for (s, rel, d), e in edges.items():
                self.assertIn(s, ids, (name, s, rel, d)); self.assertIn(d, ids, (name, s, rel, d))
                self.assertEqual(e["conf"], "EXTRACTED")
                self.assertGreaterEqual(e["line"], 1)
            for path, r in results.items():
                last = r.nodes[0]["end_line"]
                self.assertEqual((r.nodes[0]["id"], r.nodes[0]["kind"], r.nodes[0]["line"]), (path, "file", 1))
                for n in r.nodes:
                    self.assertTrue(1 <= n["line"] <= n["end_line"] <= last, (name, n))
                    self.assertTrue(n["id"] == path or n["id"].startswith(path + "::"), n["id"])
                    self.assertEqual(n["file"], path)
                    self.assertIn(n["parent"], [None] + list(ids))
                for e in r.edges:
                    self.assertTrue(e["src"] == path or e["src"].startswith(path + "::"), e)

    def test_deterministic_across_runs_and_file_order(self):
        for name in ("py", "ts", "tsx", "js", "nextjs"):
            files = load(name)
            a = graph(files); b = graph(dict(reversed(list(files.items()))))
            dump = lambda g: json.dumps(([g[0][k].to_dict() for k in sorted(g[0])],  # noqa: E731
                                         sorted(map(list, g[1])), sorted(json.dumps(r, sort_keys=True) for r in g[2])),
                                        sort_keys=True)
            self.assertEqual(dump(a), dump(b), name)


class TestPython(unittest.TestCase):
    def test_syntax_error_is_a_status_not_an_exception(self):
        r = one("bad.py", "def f(:\n    pass\n")
        self.assertEqual((r.status, r.error), ("error", "SyntaxError"))
        self.assertEqual([(n["id"], n["kind"]) for n in r.nodes], [("bad.py", "file")])

    def test_null_byte(self):  # ValueError up to 3.11, SyntaxError from 3.12
        r = one("nul.py", "x = 1\0\n")
        self.assertEqual(r.status, "error"); self.assertIn(r.error, ("ValueError", "SyntaxError"))

    def test_deep_nesting_never_raises(self):
        texts = ("x = " + "(\n" * 100000 + ")\n" * 100000,  # the parser's nesting limit: SyntaxError or MemoryError
                 "x = (\n" + " +\n".join(["f(1)"] * 30000) + "\n)\n",  # a 30,000-deep BinOp tree: the walk is iterative
                 "x = " + "[" * 3000 + "]" * 3000 + "\n")  # one 6 kB line: over the line budget
        for text in texts:
            t = time.monotonic()
            r = one("deep.py", text)
            self.assertIn(r.status, ("ok", "error", "skipped:size", "skipped:refs"))
            self.assertLess(time.monotonic() - t, 20)

    def test_many_nested_functions(self):
        depth = 40
        text = "".join("    " * i + f"def f{i}():\n" for i in range(depth)) + "    " * depth + "return f0()\n"
        r = one("nest.py", text)
        self.assertEqual(r.status, "ok")
        self.assertEqual(len([n for n in r.nodes if n["kind"] == "function"]), depth)
        self.assertEqual(r.nodes[-1]["id"], "nest.py::" + ".".join(f"f{i}" for i in range(depth)))

    def test_no_comment_docstring_or_string_literal_is_stored(self):
        text = ('"""MODULE_DOC_SECRET"""\nimport os  # COMMENT_SECRET\n\n\nclass A:\n    """CLASS_DOC_SECRET"""\n'
                '    x = "STRING_SECRET"\n\n    def m(self, k=b"BYTES_SECRET"):\n        return f"FSTRING_SECRET {k}"\n')
        dump = json.dumps(one("s.py", text).to_dict())
        for s in ("MODULE_DOC", "COMMENT_SECRET", "CLASS_DOC", "STRING_SECRET", "BYTES_SECRET", "FSTRING_SECRET"):
            self.assertNotIn(s, dump)

    def test_bidi_and_control_characters_never_reach_a_name(self):
        text = 'x = "\u202eevil\u0007"  # \u2066hidden\u2069\n\n\ndef caf\u00e9():\n    return x\n'
        r = one("b.py", text)
        self.assertEqual(r.status, "ok"); self.assertIn("caf\u00e9", labels(r))
        self.assertEqual(unsafe(json.dumps(r.to_dict(), ensure_ascii=False)), [])

    def test_lazy_star_and_relative_imports(self):
        files = {"pkg/mod.py": "from .b import *\n\n\ndef g():\n    import json\n    from . import x\n    return f()\n",
                 "pkg/b.py": "def f():\n    return 1\n", "pkg/x.py": ""}
        _, edges, _ = graph(files)
        self.assertIn(("pkg/mod.py", "imports_from", "pkg/x.py"), edges)
        self.assertIn(("pkg/mod.py", "imports_from", "pkg/b.py"), edges)
        self.assertIn(("pkg/mod.py::g", "calls", "pkg/b.py::f"), edges)

    def test_absolute_imports_inside_a_package_never_find_a_sibling(self):
        files = {"src/core/__init__.py": "", "src/core/redis.py": "import redis\nimport json\n",
                 "src/core/json.py": "", "src/core/config.py": "", "src/app.py": "from core.config import x\n",
                 "scripts/run.py": "import helper\n", "scripts/helper.py": "", "solo/redis.py": "import redis\n"}
        _, edges, _ = graph(files)
        self.assertEqual(sorted(k for k in edges if k[1] != "contains"),
                         [("scripts/run.py", "imports", "scripts/helper.py"),  # a script folder is on sys.path
                          ("src/app.py", "imports_from", "src/core/config.py")])  # src/ is a source root

    def test_relative_import_beyond_the_root_resolves_to_nothing(self):
        files = {"a/b.py": "from .... import secret\nfrom ..up import z\nimport os.path\n"}
        r, edges, _ = graph(files)
        self.assertEqual(r["a/b.py"].status, "ok")
        self.assertEqual([k for k in edges if k[1] != "contains"], [])

    def test_unknown_extension_is_skipped(self):
        r = mx.extract("a.rb", "def x; end\n", mx.Ctx(["a.rb"]))
        self.assertEqual((r.status, r.nodes), ("skipped:lang", []))

    def test_size_budgets(self):
        r = one("big.py", "x = 1\n" * 200000)  # 1.2 MB
        self.assertEqual(r.status, "skipped:size")
        r = one("line.py", "x = [" + "1, " * 3000 + "]\n")  # one 9 kB line: minified or generated
        self.assertEqual(r.status, "skipped:size")


class TestScript(unittest.TestCase):
    def test_template_regex_division_and_comments_keep_the_scanner_in_step(self):
        text = "\n".join([
            "const a = `x ${ `y ${ { k: '}' }.k } }` } z // not a comment`;",   # 1
            "const b = c / d / e; // a } brace in a comment",                   # 2
            "const r = /[/}]{2,}\\/'\"`/gi;",                                    # 3
            "const t = (x) => x / 2 / /re}/.source.length;",                     # 4
            "/* a { block ` comment */ const s = '\\'{' + \"\\\"}\";",           # 5
            "const q = a ? /x/ : b / 2;",                                        # 6
            "export function last() {",                                          # 7
            "  return `${a}`;",                                                  # 8
            "}",                                                                 # 9
            "export class After {}",                                             # 10
        ]) + "\n"
        r = one("t.ts", text)
        got = {n["label"]: (n["line"], n["end_line"]) for n in r.nodes if n["kind"] != "file"}
        self.assertEqual(got, {"t": (4, 4), "last": (7, 9), "After": (10, 10)})

    def test_unterminated_constructs_at_eof(self):
        for tail in ("'abc", "`abc ${ x", "/re", "/* abc", "<div>{x", "<A b={"):
            for ext in (".ts", ".tsx", ".js"):
                r = one("u" + ext, "export function first() { return 1; }\nconst z = " + tail)
                self.assertEqual(r.status, "ok", (ext, tail)); self.assertIn("first", labels(r))

    def test_deep_nesting_never_raises(self):
        for chunk in ("(", "{", "[", "`${", "<A>", "<A x={", "/*"):
            text = (chunk * (1000 // len(chunk)) + "\n") * 150
            for ext in (".ts", ".tsx"):
                t = time.monotonic()
                r = one("d" + ext, text)
                self.assertIn(r.status, ("ok", "error", "skipped:refs"))
                self.assertLess(time.monotonic() - t, 20, (chunk, ext))

    def test_long_file_is_linear(self):
        body = "".join(f"export function f{i}(a) {{ return g{i}(a) / 2 + `${{a}}`; }}\n" for i in range(14000))
        self.assertLess(len(body.encode()), mx.MAX_BYTES)
        t = time.monotonic()
        r = one("many.ts", body)
        self.assertEqual((r.status, len(r.nodes), len(r.refs)), ("ok", 14001, 14000))
        self.assertLess(time.monotonic() - t, 20)

    def test_angle_brackets_cost_linear_time(self):  # each "<" once paired, never re-scanned per call site
        for line in ("a<" * 2400, "a<b," * 1200, "f<T>(" * 950, "x < y > (z)" * 400):
            t = time.monotonic()
            r = one("lt.ts", (line + "\n") * 190)
            self.assertIn(r.status, ("ok", "skipped:refs"))  # f<T>( 180,000 times is over the per-file cap
            self.assertLess(time.monotonic() - t, 3, line[:8])

    def test_symbol_and_reference_caps(self):  # review round 1 I4: 900 kB of f(f(f( used 140 MB per file
        for name, text in (("calls.ts", ("f(" * 2400 + "\n") * 190), ("defs.ts", "".join(f"export function f{i}() {{}}\n"
                                                                                       for i in range(25000))),
                           ("defs.py", "".join(f"def f{i}():\n    g{i}()\n" for i in range(25000)))):
            t = time.monotonic()
            r = one(name, text)
            self.assertEqual((r.status, r.nodes, r.refs), ("skipped:refs", [], []), name)
            self.assertLess(time.monotonic() - t, 10, name)
        self.assertEqual(one("ok.ts", "".join(f"export function f{i}() {{ g(); }}\n" for i in range(1000))).status, "ok")

    def test_size_budgets(self):
        t = time.monotonic()
        r = one("min.js", "var a=function(){return 1};" * 8000)  # a 216 kB single line: minified
        self.assertEqual((r.status, r.nodes), ("skipped:size", []))
        self.assertLess(time.monotonic() - t, 2)

    def test_no_comment_or_string_literal_is_stored(self):
        text = ("// COMMENT_SECRET\nimport x from './dep';\n/* BLOCK_SECRET */\nexport const k = 'STRING_SECRET';\n"
                "export function f() { return `TEMPLATE_SECRET ${k}` + <b title=\"ATTR_SECRET\">JSX_TEXT_SECRET</b>; }\n")
        dump = json.dumps(one("s.tsx", text, ["s.tsx", "dep.ts"]).to_dict())
        for s in ("COMMENT_SECRET", "BLOCK_SECRET", "STRING_SECRET", "TEMPLATE_SECRET", "ATTR_SECRET", "JSX_TEXT"):
            self.assertNotIn(s, dump)
        self.assertIn("./dep", dump)  # import specifiers are kept

    def test_bidi_and_control_characters_never_reach_a_name(self):
        text = ('import x from "./a\u202eb\u0007";\nexport function ok\u202e() {}\nexport const caf\u00e9 = 1;\n'
                'export function \\u0061bc() {}\n')
        r = one("b.ts", text)
        self.assertEqual(r.status, "ok")
        self.assertEqual(unsafe(json.dumps(r.to_dict(), ensure_ascii=False)), [])
        self.assertIn("<U+202E>", json.dumps(r.imports))
        self.assertIn("ok", labels(r)); self.assertIn("caf\u00e9", labels(r))

    def test_url_specifiers_keep_no_credentials_or_query(self):  # review round 1 minor 10
        text = ('import a from "https://user:s3cr3t@cdn.example.com/lib.js?token=abc123#frag";\n'
                'import b from "//me:pw@host.example/x.mjs?k=v";\nconst c = require("./local.js?raw");\n')
        r = one("u.ts", text)
        self.assertEqual([i["spec"] for i in r.imports], ["https://cdn.example.com/lib.js", "//host.example/x.mjs",
                                                          "./local.js?raw"])
        dump = json.dumps(r.to_dict())
        for secret in ("s3cr3t", "abc123", "user", "frag", "pw@", "k=v"):
            self.assertNotIn(secret, dump)

    def test_import_forms(self):
        text = "\n".join([
            'import def1, { a, b as c, type d } from "./m";',
            'import type { T } from "./m";',
            'import * as ns from "./m";',
            'import "./side";',
            'import e = require("./m");',
            'export * from "./m";',
            'export * as all from "./m";',
            'export { a as z } from "./m";',
            'const { f, g: h } = require("./m");',
            'const lazy = () => import("./m");',
        ]) + "\n"
        r = one("i.ts", text, ["i.ts", "m.ts", "side.ts"])
        got = [(i["kind"], i["spec"], i["target"], [tuple(n) for n in i["names"]], i["type_only"], i["line"])
               for i in r.imports]
        self.assertEqual(got, [
            ("import", "./m", "m.ts", [("default", "def1"), ("a", "a"), ("b", "c"), ("d", "d")], False, 1),
            ("import", "./m", "m.ts", [("T", "T")], True, 2),
            ("import", "./m", "m.ts", [("*", "ns")], False, 3),
            ("side_effect", "./side", "side.ts", [], False, 4),
            ("require", "./m", "m.ts", [("*", "e")], False, 5),
            ("reexport", "./m", "m.ts", [("*", "*")], False, 6),
            ("reexport", "./m", "m.ts", [("*", "all")], False, 7),
            ("reexport", "./m", "m.ts", [("a", "z")], False, 8),
            ("require", "./m", "m.ts", [("f", "f"), ("g", "h")], False, 9),
            ("dynamic", "./m", "m.ts", [], False, 10),
        ])
        self.assertEqual([tuple(n) for n in r.imports[0]["type_names"]], [("d", "d")])

    def test_resolution_probes_and_never_leaves_the_repo(self):
        files = ["a/b.ts", "a/c.tsx", "a/d/index.ts", "a/e.js", "a/f.ts"]
        text = ('import "./c";\nimport "./d";\nimport "./e.js";\nimport "./f.js";\nimport "../../../../etc/passwd";\n'
                'import "/abs/x";\nimport "react";\n')
        r = one("a/b.ts", text, files)
        self.assertEqual([i["target"] for i in r.imports], ["a/c.tsx", "a/d/index.ts", "a/e.js", "a/f.ts", None, None, None])

    def test_class_members(self):
        text = "\n".join([
            "export class K<T extends { a: string }> extends Base<{ x: 1 }> {",   # 1
            "  @Input() name: string;",                                          # 2
            "  static #secret = 1;",                                             # 3
            "  private readonly onClick = async (e: Event): Promise<void> => {",  # 4
            "    this.save(e);",                                                 # 5
            "  };",                                                              # 6
            "  handler: () => void;",                                            # 7
            "  constructor(private x: number) { super(); }",                     # 8
            "  async *gen(): AsyncGenerator<number> { yield 1; }",               # 9
            "  set value(v: number) { this.x = v; }",                            # 10
            "  overload(a: string): void;",                                      # 11
            "  overload(a: any) { return a; }",                                  # 12
            "  save(e?: Event) {}",                                              # 13
            "}",                                                                 # 14
        ]) + "\n"
        r = one("k.ts", text)
        got = sorted((n["label"], n["kind"], n["line"]) for n in r.nodes if n["kind"] != "file")
        self.assertEqual(got, [("K", "class", 1), ("constructor", "method", 8), ("gen", "method", 9),
                               ("onClick", "method", 4), ("overload", "method", 11), ("save", "method", 13),
                               ("value", "method", 10)])
        self.assertIn(("k.ts::K.onClick", "calls", "k.ts::K.save"), {(e["src"], e["rel"], e["dst"]) for e in r.edges})
        self.assertIn(("k.ts::K", "inherits", "Base"), {(x["src"], x["rel"], x["name"]) for x in r.refs})

    def test_statements_without_semicolons_end_at_the_next_declaration(self):
        text = ("let count = 0\n\nfunction genId() {\n  return count\n}\nconst x = () => 1\nexport const y = x\n"
                "export const z = (() => { function inner() {} return inner })()\n")
        r = one("asi.ts", text)
        got = sorted((n["id"], n["parent"]) for n in r.nodes if n["kind"] != "file")
        self.assertEqual(got, [("asi.ts::genId", "asi.ts"), ("asi.ts::x", "asi.ts"), ("asi.ts::y", "asi.ts"),
                               ("asi.ts::z", "asi.ts"), ("asi.ts::z.inner", "asi.ts::z")])
        ids = {n["id"] for n in r.nodes}
        self.assertEqual([e for e in r.edges if e["src"] not in ids or e["dst"] not in ids], [])
        r = one("drop.ts", "const hidden = (() => { function inner() {} return inner })()\n")
        ids = {n["id"] for n in r.nodes}
        self.assertEqual(sorted(ids), ["drop.ts", "drop.ts::hidden.inner"])  # kept, under the file
        self.assertEqual([n["parent"] for n in r.nodes], [None, "drop.ts"])
        self.assertEqual([e for e in r.edges if e["src"] not in ids or e["dst"] not in ids], [])

    def test_arrow_bodies_end_where_semicolon_insertion_ends_them(self):
        text = "\n".join([
            "function useToast() {",                               # 1
            "  const dismiss = () => dispatch(1)",                 # 2
            "",                                                    # 3
            "  dispatch(2)",                                       # 4
            "  const pick = (x) =>",                               # 5
            "    x.items",                                         # 6
            "      .map(f)",                                       # 7
            "  const tern = (a) => a",                             # 8
            "    ? one()",                                         # 9
            "    : two()",                                         # 10
            "  return dismiss",                                    # 11
            "}",                                                   # 12
        ]) + "\n"
        r = one("asi.ts", text)
        got = {n["label"]: (n["line"], n["end_line"]) for n in r.nodes if n["kind"] != "file"}
        self.assertEqual(got, {"useToast": (1, 12), "dismiss": (2, 2), "pick": (5, 7), "tern": (8, 10)})
        calls = sorted((x["src"].split("::")[1], x["name"], x["line"]) for x in r.refs)
        self.assertEqual(calls, [("useToast", "dispatch", 4), ("useToast.dismiss", "dispatch", 2),
                                 ("useToast.pick", "x.items.map", 7), ("useToast.tern", "one", 9),
                                 ("useToast.tern", "two", 10)])

    def test_top_level_variables_holding_a_structure_are_nodes(self):
        text = "\n".join([
            'const LIMITS = { free: 1 };',                         # 1 object: a node
            'const ROLES = ["a", "b"];',                           # 2 array: a node
            'const schema = z.object({ a: z.string() });',        # 3 a call result: a node
            'const client = new Client();',                        # 4 an instance: a node
            'const NAME = "x";',                                   # 5 a string: no node
            'const MAX = 10;',                                     # 6 a number: no node
            'const Root = Primitive.Root;',                        # 7 an alias: no node
            'const fs = require("fs");',                           # 8 an import: no node
            'export const TITLE = "t";',                           # 9 exported: always a node
            'export { Root };',                                    # 10
        ]) + "\n"
        r = one("v.ts", text)
        self.assertEqual(sorted((n["label"], n["kind"]) for n in r.nodes if n["kind"] != "file"),
                         [("LIMITS", "variable"), ("ROLES", "variable"), ("Root", "variable"), ("TITLE", "variable"),
                          ("client", "variable"), ("schema", "variable")])

    def test_typed_declarations_and_interface_heritage(self):
        text = "\n".join([
            "const PLAN_FEATURES: Record<string, string[]> = { free: [] };",   # 1
            "export const pick: <T, K extends keyof T>(o: T, k: K) => T[K] = (o, k) => o[k];",  # 2
            "export interface Base { id: string }",                             # 3
            "export interface Mixin<T> { t: T }",                               # 4
            "export interface Child extends Base, Mixin<number> { name: string }",  # 5
        ]) + "\n"
        r = one("d.ts", text)
        got = sorted((n["label"], n["kind"]) for n in r.nodes if n["kind"] != "file")
        self.assertEqual(got, [("Base", "interface"), ("Child", "interface"), ("Mixin", "interface"),
                               ("PLAN_FEATURES", "variable"), ("pick", "function")])
        edges = {(e["src"], e["rel"], e["dst"]) for e in r.edges}
        self.assertIn(("d.ts::Child", "inherits", "d.ts::Base"), edges)
        self.assertIn(("d.ts::Child", "inherits", "d.ts::Mixin"), edges)

    def test_generic_arguments_and_type_aliases_do_not_swallow_declarations(self):
        text = "\n".join([
            "const Cell = React.forwardRef<",                      # 1
            "  HTMLTableCellElement,",                             # 2
            "  React.TdHTMLAttributes<HTMLTableCellElement>",      # 3
            ">(({ className, ...props }, ref) => (",               # 4
            "  <td ref={ref} className={cn(className)} {...props} />",  # 5
            "))",                                                  # 6
            "type Props = React.ComponentPropsWithoutRef<typeof Cell>",  # 7
            "",                                                    # 8
            "const Toaster = () => {",                             # 9
            "  return <Cell />",                                   # 10
            "}",                                                   # 11
            "export { Cell, Toaster }",                            # 12
        ]) + "\n"
        r = one("g.tsx", text)
        got = {n["label"]: (n["kind"], n["line"], n["end_line"]) for n in r.nodes if n["kind"] != "file"}
        self.assertEqual(got, {"Cell": ("variable", 1, 6), "Props": ("type", 7, 7), "Toaster": ("function", 9, 11)})
        self.assertIn(("g.tsx::Cell", "calls", "cn"), {(x["src"], x["rel"], x["name"]) for x in r.refs})
        self.assertIn(("g.tsx::Toaster", "renders", "g.tsx::Cell"), {(e["src"], e["rel"], e["dst"]) for e in r.edges})

    def test_a_reference_in_a_jsx_or_template_expression_is_not_a_call(self):
        text = ("export function Bell({ items }) {\n  return <Row onDismiss={handleDismiss} onClick={() => go(1)}"
                " title={`${label}${(n)}`}>{items}{(x) => x}</Row>;\n}\n")
        r = one("bell.tsx", text)
        self.assertEqual(sorted(x["name"] for x in r.refs if x["rel"] == "calls"), ["go"])

    def test_calls_are_named_as_written(self):
        text = ("export function f(o) {\n  a.b.c(1);\n  o?.d();\n  new e.F();\n  g<string>(x);\n  h?.(1);\n"
                "  get(1)(2);\n  if (x) {}\n  tag`t`;\n}\n")
        r = one("c.ts", text)
        self.assertEqual([(x["name"], x["line"]) for x in r.refs if x["rel"] == "calls"],
                         [("a.b.c", 2), ("o.d", 3), ("e.F", 4), ("g", 5), ("h", 6), ("get", 7)])


class TestCase(unittest.TestCase):
    def test_case_insensitive_matching_where_the_file_system_is(self):
        files = ["src/components/Button.tsx", "src/App.tsx", "pkg/__init__.py", "pkg/Models.py", "main.py"]
        for nocase, want in ((True, ("src/components/Button.tsx", "pkg/Models.py")), (False, (None, None))):
            ctx = mx.Ctx(files, nocase=nocase)
            self.assertEqual(ctx.js_resolve("./components/button", "src/App.tsx"), want[0])
            self.assertEqual(ctx.py_module(["pkg", "models"], "main.py"), want[1])
        self.assertEqual(mx.Ctx(files).nocase, sys.platform in ("darwin", "win32"))

    def test_oversized_config_text_is_never_read(self):
        big = '{"compilerOptions": {"paths": {"@/*": ["./s/*"]}}, "pad": "' + "x" * mx.MAX_BYTES + '"}'
        files = {"tsconfig.json": big, "s/b.ts": "export const b = 1;\n", "a.ts": 'import { b } from "@/b";\n'}
        self.assertIsNone(graph(files)[0]["a.ts"].imports[0]["target"])


class TestLazy(unittest.TestCase):
    def test_imports_inside_functions_and_conditionals_are_lazy(self):
        files = {"m.py": "import a\ntry:\n    import e\nexcept ImportError:\n    e = None\nif FLAG:\n    import c\n"
                         "if TYPE_CHECKING:\n    import d\n\n\ndef f():\n    import b\n    from . import g\n",
                 "a.py": "", "b.py": "", "c.py": "", "d.py": "", "e.py": "", "g.py": "",
                 "x.js": 'const m = require("./n");\nfunction f() { return require("./o"); }\nif (y) { require("./p"); }\n',
                 "n.js": "", "o.js": "", "p.js": ""}
        _, edges, _ = graph(files)
        lazy = {(s, d): bool(e.get("lazy")) for (s, rel, d), e in edges.items() if rel != "contains"}
        self.assertEqual(lazy, {("m.py", "a.py"): False, ("m.py", "e.py"): False, ("m.py", "c.py"): True,
                                ("m.py", "d.py"): False, ("m.py", "b.py"): True, ("m.py", "g.py"): True,
                                ("x.js", "n.js"): False, ("x.js", "o.js"): True, ("x.js", "p.js"): True})
        self.assertTrue(edges[("m.py", "imports", "d.py")]["type_only"])


class TestConfig(unittest.TestCase):
    def test_jsonc(self):
        text = '{\n // c "x"\n "a": "http://x/*y*/", /* b */ "b": [1, 2,], "c": {"d": "\\"//",},\n}\n'
        self.assertEqual(mx.read_jsonc(text), {"a": "http://x/*y*/", "b": [1, 2], "c": {"d": '"//'}})
        self.assertIsNone(mx.read_jsonc("{ not json"))
        self.assertIsNone(mx.read_jsonc("[1, 2]"))  # a tsconfig is an object

    def test_jsonc_is_linear(self):  # review round 1 I3: runs of /**/ comments were exponential
        # in a child process with a timeout (review round 2 minor 1): a regression fails the test, never hangs the suite
        code = ("import sys, time; sys.path.insert(0, sys.argv[1]); import mgraph_extract as mx\n"
                "texts = ['{\"a\": 1,' + '/**/' * 40 + 'x}', '{\"a\": [1,' + ' /* c */ ' * 5000 + ']}',\n"
                "         '{\"a\": \"' + '/*' * 50000 + '\"}', '{' + '\"k\": 1,' * 20000 + '\"z\": 2,}']\n"
                "for t in texts:\n    a = time.monotonic(); mx.read_jsonc(t); print(round(time.monotonic() - a, 3))\n")
        try:
            r = subprocess.run([sys.executable, "-I", "-c", code, str(HERE)], capture_output=True, text=True, timeout=20,
                               encoding="utf-8")
        except subprocess.TimeoutExpired:
            self.fail("reading JSONC took over 20 s (catastrophic backtracking?)")
        self.assertEqual(r.returncode, 0, r.stderr)
        for took in r.stdout.split():
            self.assertLess(float(took), 1)
        self.assertEqual(mx.read_jsonc('{"a": [1, /**/ 2, /* x */], // c\n "b": "/**/,}",}'), {"a": [1, 2], "b": "/**/,}"})

    def test_extends_outside_the_repo_or_cyclic_is_ignored(self):
        files = {"tsconfig.json": '{"extends": "../../outside/tsconfig.json", "compilerOptions": {"paths": {"~/*": ["./s/*"]}}}',
                 "sub/tsconfig.json": '{"extends": "./tsconfig.json"}',
                 "s/x.ts": "export const x = 1;\n", "a.ts": 'import { x } from "~/x";\n',
                 "sub/b.ts": 'import { x } from "~/x";\n'}
        results, edges, _ = graph(files)
        self.assertIn(("a.ts", "imports_from", "s/x.ts"), edges)
        self.assertEqual(results["sub/b.ts"].status, "ok")  # the self-extending config is read once, never looped

    def test_paths_longest_prefix_and_base_url(self):
        files = {"tsconfig.json": '{"compilerOptions": {"baseUrl": "src", "paths": {"@/*": ["./*"], '
                                  '"@/ui/*": ["./components/ui/*"]}}}',
                 "src/ui/x.ts": "", "src/components/ui/x.ts": "", "src/lib/y.ts": "",
                 "src/a.ts": 'import "@/ui/x";\nimport "lib/y";\n'}
        r = graph(files)[0]["src/a.ts"]
        self.assertEqual([i["target"] for i in r.imports], ["src/components/ui/x.ts", "src/lib/y.ts"])


if __name__ == "__main__":
    unittest.main()
