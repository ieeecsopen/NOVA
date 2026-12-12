"""Native C code generation backend for NOVA (supported subset).

Lowers a type-checked program to C99 and invokes `clang` to produce a
native executable.

Scope (v0.2): this backend deliberately supports only the first-order,
monomorphic core:

  * top-level `fn` declarations
  * `Int`, `Bool`, `String`, `Unit`
  * `struct` types with fields of supported type
  * the `Runtime` and `Clock` prelude capabilities
  * arithmetic, comparison, boolean, `if`/`else`, `let`, `while`,
    `let mut` + assignment, function calls, `rt.print` / `rt.clock` /
    `clock.now`

Anything outside that (enums, `match`, closures, generics, traits,
`List`, `for`, tuples, imports beyond the prelude) raises
`CodegenUnsupported`. The driver catches it and falls back to the
reference interpreter — the program still runs, just not as a standalone
machine binary. This keeps the backend honest: it never emits C it
cannot compile.
"""
from __future__ import annotations

import os
import subprocess
import tempfile

from verifier.refspec import ast as a
from verifier.refspec.check import CheckResult


class CodegenUnsupported(Exception):
    """Raised when the program uses a construct the C backend cannot lower."""


RUNTIME_HEADER = r"""
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <stdbool.h>
#include <string.h>
#include <time.h>

typedef int64_t     nova_int;
typedef bool        nova_bool;
typedef const char* nova_string;

typedef struct { void* handle; } nova_runtime_t;
typedef struct { void* handle; } nova_clock_t;

static inline void nova_print(nova_runtime_t rt, nova_string msg) {
    (void)rt;
    printf("%s\n", msg ? msg : "");
}

static inline nova_clock_t nova_runtime_clock(nova_runtime_t rt) {
    (void)rt;
    nova_clock_t c = { .handle = NULL };
    return c;
}

static inline nova_int nova_clock_now(nova_clock_t c) {
    (void)c;
    struct timespec ts;
    clock_gettime(CLOCK_REALTIME, &ts);
    return (nova_int)(ts.tv_sec * 1000LL + ts.tv_nsec / 1000000LL);
}

static inline nova_string nova_str_concat(nova_string s1, nova_string s2) {
    if (!s1) s1 = "";
    if (!s2) s2 = "";
    size_t l1 = strlen(s1), l2 = strlen(s2);
    char* r = (char*)malloc(l1 + l2 + 1);
    memcpy(r, s1, l1);
    memcpy(r + l1, s2, l2);
    r[l1 + l2] = '\0';
    return r;
}
"""

_SUPPORTED_TYPES = {"Int", "Bool", "String", "Unit"}
_SUPPORTED_CAPS = {"Runtime", "Clock"}
# Prelude string intrinsics have placeholder bodies in std/prelude.nova and
# real implementations only in the reference interpreter (verifier/refspec/eval.py).
_INTERPRETER_INTRINSICS = {"trim", "starts_with", "ends_with", "split"}
_INT64_MIN = -(1 << 63)
_INT64_MAX = (1 << 63) - 1


class CCodeGen:
    def __init__(self, check_result: CheckResult) -> None:
        self.r = check_result
        self.lines: list[str] = []
        self.level = 0
        self._tmp = 0

    # -------------------------------------------------------- feasibility
    def _reachable(self) -> tuple[list[str], list[str]]:
        """Collect functions and structs reachable from `main` (ignoring
        unused prelude/std.list declarations such as `List` or `prepend`)."""
        if "main" in self.r.fns:
            work = ["main"]
        else:
            prelude_helpers = {
                "trim", "starts_with", "ends_with", "split",
                "empty", "prepend", "len", "append", "sum",
            }
            work = [n for n in self.r.fns if n not in prelude_helpers]

        seen_fns: set[str] = set()
        fn_order: list[str] = []
        while work:
            name = work.pop(0)
            if name in seen_fns or name not in self.r.fns:
                continue
            seen_fns.add(name)
            fn_order.append(name)
            decl = self.r.fns[name].decl
            for callee in _called_names(decl.body):
                if callee in self.r.fns and callee not in seen_fns:
                    work.append(callee)

        # Keep original declaration order for deterministic C output.
        ordered_fns = [n for n in self.r.fns if n in seen_fns]

        seen_structs: set[str] = set()
        struct_work: list[str] = []
        for fn_name in ordered_fns:
            fn = self.r.fns[fn_name]
            for ty_name in _fn_referenced_types(fn.decl):
                if ty_name in self.r.structs and ty_name not in seen_structs:
                    struct_work.append(ty_name)
            for sname in _expr_struct_names(fn.decl.body):
                if sname in self.r.structs and sname not in seen_structs:
                    struct_work.append(sname)

        while struct_work:
            sname = struct_work.pop(0)
            if sname in seen_structs or sname not in self.r.structs:
                continue
            seen_structs.add(sname)
            for fty in self.r.structs[sname].fields.values():
                base = str(fty).split("[")[0]
                if base in self.r.structs and base not in seen_structs:
                    struct_work.append(base)

        ordered_structs = [n for n in self.r.structs if n in seen_structs]
        return ordered_fns, ordered_structs

    def ensure_supported(self) -> tuple[list[str], list[str]]:
        user_enums = [e for e in self.r.enums if e != "List"]
        if user_enums:
            raise CodegenUnsupported("enum types")
        if self.r.traits or self.r.impls:
            raise CodegenUnsupported("traits / impls")

        fn_names, struct_names = self._reachable()
        allowed_types = _SUPPORTED_TYPES | _SUPPORTED_CAPS | set(struct_names)

        for sname in struct_names:
            s = self.r.structs[sname]
            if s.type_params:
                raise CodegenUnsupported(f"generic struct `{s.name}`")
            for fty in s.fields.values():
                base = str(fty).split("[")[0]
                if base in self.r.enums:
                    raise CodegenUnsupported("enum types")
                if base not in allowed_types:
                    raise CodegenUnsupported(f"unsupported field type `{fty}`")

        for fn_name in fn_names:
            if fn_name in _INTERPRETER_INTRINSICS:
                raise CodegenUnsupported(f"string intrinsic `{fn_name}`")
            fn = self.r.fns[fn_name]
            if fn.type_params or fn.row_params:
                raise CodegenUnsupported(f"generic function `{fn.name}`")
            for ty_name in _fn_referenced_types(fn.decl):
                if ty_name in self.r.enums:
                    raise CodegenUnsupported("enum types")
                if ty_name not in allowed_types:
                    raise CodegenUnsupported(f"unsupported type `{ty_name}`")
            self._check_expr_supported(fn.decl.body)

        return fn_names, struct_names

    def _check_expr_supported(self, e) -> None:
        if e is None:
            return
        if isinstance(e, (a.Lambda,)):
            raise CodegenUnsupported("closures")
        if isinstance(e, a.Match):
            raise CodegenUnsupported("`match` expressions")
        if isinstance(e, a.For):
            raise CodegenUnsupported("`for` loops")
        if isinstance(e, a.EnumCtor):
            raise CodegenUnsupported("enum types")
        if isinstance(e, a.TupleLit):
            raise CodegenUnsupported("tuple values")
        if isinstance(e, a.IntLit):
            if e.value < _INT64_MIN or e.value > _INT64_MAX:
                raise CodegenUnsupported("integer literal outside 64-bit signed range")
        for child in _children(e):
            self._check_expr_supported(child)

    # --------------------------------------------------------- emit utils
    def emit(self, line: str = "") -> None:
        self.lines.append(("    " * self.level + line) if line else "")

    def fresh(self, hint: str = "t") -> str:
        self._tmp += 1
        return f"__nova_{hint}{self._tmp}"

    # ------------------------------------------------------------ codegen
    def generate(self) -> str:
        fn_names, struct_names = self.ensure_supported()
        self.emit("// Generated by the NOVA native C backend (supported subset)")
        self.emit(RUNTIME_HEADER)

        for sname in struct_names:
            s = self.r.structs[sname]
            self.emit(f"typedef struct nova_struct_{s.name} nova_struct_{s.name};")
        if struct_names:
            self.emit()
        for sname in struct_names:
            s = self.r.structs[sname]
            self.emit(f"struct nova_struct_{s.name} {{")
            self.level += 1
            for fname, fty in s.fields.items():
                self.emit(f"{self._c_type(str(fty))} {fname};")
            self.level -= 1
            self.emit("};")
            self.emit()

        # Forward declarations first — fixes calls to functions defined later.
        for fn_name in fn_names:
            self.emit(self._signature(self.r.fns[fn_name].decl) + ";")
        self.emit()

        for fn_name in fn_names:
            self._gen_function(self.r.fns[fn_name].decl)

        self.emit("int main(int argc, char** argv) {")
        self.level += 1
        self.emit("(void)argc; (void)argv;")
        self.emit("nova_runtime_t rt = { .handle = NULL };")
        if "main" in self.r.fns:
            self.emit("nova_int __code = nova_fn_main(rt);")
            self.emit("return (int)__code;")
        else:
            self.emit("return 0;")
        self.level -= 1
        self.emit("}")
        return "\n".join(self.lines)

    def _c_type(self, name: str) -> str:
        base = name.split("[")[0]
        return {
            "Int": "nova_int", "Bool": "nova_bool",
            "String": "nova_string", "Unit": "nova_int",
            "Runtime": "nova_runtime_t", "Clock": "nova_clock_t",
        }.get(base, f"nova_struct_{base}"
              if base in self.r.structs else "nova_int")

    def _signature(self, decl: a.FnDecl) -> str:
        ret = self._c_type(_type_name(decl.ret))
        if not decl.params:
            params = "void"
        else:
            params = ", ".join(
                f"{self._c_type(_type_name(p.ty))} {p.name}"
                for p in decl.params)
        return f"static {ret} nova_fn_{decl.name}({params})"

    def _gen_function(self, decl: a.FnDecl) -> None:
        self.emit(self._signature(decl) + " {")
        self.level += 1
        ret_c = self._c_type(_type_name(decl.ret))
        result = self._gen_block_value(decl.body)
        self.emit(f"return ({ret_c})({result});")
        self.level -= 1
        self.emit("}")
        self.emit()

    def _gen_block_value(self, block) -> str:
        """Emit a block's statements and return a C expression for its value."""
        if not isinstance(block, a.Block):
            return self._gen_expr(block)
        for st in block.stmts:
            if isinstance(st, a.Let):
                init = self._gen_expr(st.value)
                self.emit(f"__auto_type {st.name} = ({init});")
            elif isinstance(st, a.Assign):
                self.emit(f"{st.name} = ({self._gen_expr(st.value)});")
            elif isinstance(st, a.While):
                self.emit(f"while ({self._gen_expr(st.cond)}) {{")
                self.level += 1
                self._gen_block_value(st.body)
                self.level -= 1
                self.emit("}")
            else:
                self.emit(f"(void)({self._gen_expr(st)});")
        if block.tail is None:
            return "((nova_int)0)"
        return self._gen_expr(block.tail)

    def _gen_expr(self, e) -> str:
        if isinstance(e, a.IntLit):
            if e.value == _INT64_MIN:
                return "((nova_int)INT64_MIN)"
            return f"((nova_int)INT64_C({e.value}))"
        if isinstance(e, a.BoolLit):
            return "true" if e.value else "false"
        if isinstance(e, a.StrLit):
            escaped = e.value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
            return f'"{escaped}"'
        if isinstance(e, a.UnitLit):
            return "((nova_int)0)"
        if isinstance(e, a.Var):
            return e.name
        if isinstance(e, a.Unary):
            inner = self._gen_expr(e.operand)
            return f"(-({inner}))" if e.op == "-" else f"(!({inner}))"
        if isinstance(e, a.Binary):
            l, r = self._gen_expr(e.left), self._gen_expr(e.right)
            return f"(({l}) {e.op} ({r}))"
        if isinstance(e, a.If):
            c = self._gen_expr(e.cond)
            t = self._gen_expr(e.then)
            f = self._gen_expr(e.els) if e.els is not None else "0"
            return f"(({c}) ? ({t}) : ({f}))"
        if isinstance(e, a.Block):
            # Statement-expression: GCC/Clang extension, fine under clang.
            saved, self.lines = self.lines, []
            saved_level, self.level = self.level, 1
            value = self._gen_block_value(e)
            body = "\n".join(self.lines + [f"    {value};"])
            self.lines, self.level = saved, saved_level
            return "({\n" + body + "\n})"
        if isinstance(e, a.Call):
            if isinstance(e.callee, a.Var):
                args = ", ".join(self._gen_expr(x) for x in e.args)
                return f"nova_fn_{e.callee.name}({args})"
            raise CodegenUnsupported("indirect call")
        if isinstance(e, a.MethodCall):
            return self._gen_method(e)
        if isinstance(e, a.FieldAccess):
            return f"(({self._gen_expr(e.recv)}).{e.field})"
        if isinstance(e, a.StructLit):
            inits = ", ".join(
                f".{n} = ({self._gen_expr(v)})" for n, v in e.fields)
            return f"((nova_struct_{e.name}){{ {inits} }})"
        raise CodegenUnsupported(type(e).__name__)

    def _gen_method(self, e: a.MethodCall) -> str:
        recv = self._gen_expr(e.recv)
        if e.op == "print":
            arg = self._gen_expr(e.args[0]) if e.args else '""'
            return f"(nova_print({recv}, {arg}), 0)"
        if e.op == "clock":
            return f"nova_runtime_clock({recv})"
        if e.op == "now":
            return f"nova_clock_now({recv})"
        raise CodegenUnsupported(f"method/operation `.{e.op}`")


def _type_name(te) -> str:
    return getattr(te, "name", "Int") if te is not None else "Int"


def _iter_type_names(te):
    if te is None:
        return
    if isinstance(te, a.TName):
        yield te.name
        for arg in te.args:
            yield from _iter_type_names(arg)
    elif isinstance(te, a.TFunExpr):
        yield "<function>"
    elif isinstance(te, a.TTupleExpr):
        yield "<tuple>"


def _fn_referenced_types(decl: a.FnDecl):
    for p in decl.params:
        yield from _iter_type_names(p.ty)
    yield from _iter_type_names(decl.ret)


def _called_names(e):
    if e is None:
        return
    if isinstance(e, a.Call) and isinstance(e.callee, a.Var):
        yield e.callee.name
    for child in _children(e):
        yield from _called_names(child)


def _expr_struct_names(e):
    if e is None:
        return
    if isinstance(e, a.StructLit):
        yield e.name
    for child in _children(e):
        yield from _expr_struct_names(child)


def _children(e):
    """Yield sub-expressions of an AST node for the feasibility walk."""
    for attr in ("operand", "left", "right", "cond", "then", "els",
                 "body", "value", "recv", "callee", "scrutinee", "iter"):
        child = getattr(e, attr, None)
        if isinstance(child, a.Node):
            yield child
    for attr in ("args", "elems", "stmts"):
        for child in getattr(e, attr, []) or []:
            if isinstance(child, a.Node):
                yield child
    if isinstance(e, a.Block) and e.tail is not None:
        yield e.tail
    if isinstance(e, a.StructLit):
        for _, v in e.fields:
            yield v
    if isinstance(e, a.Match):
        for arm in e.arms:
            yield arm.body


def compile_to_native(check_result: CheckResult, output_binary_path: str,
                      opt_level: str = "-O2", target: str = "native") -> bool:
    """Compile `check_result` to a native binary.

    Raises `CodegenUnsupported` if the program uses constructs outside the
    supported subset (or if `target` is wasm/wasi, which is not yet
    implemented), or `FileNotFoundError` if `clang` is unavailable.
    Returns True on success; raises `RuntimeError` if clang rejects the
    generated C (which would be a backend bug).
    """
    # Never use this native backend as a substitute for a WASI guest. The
    # driver rejects these targets rather than falling back to its
    # host-authority interpreter; a real Preview 2 backend must construct
    # preopens solely from explicit manifest capability tokens.
    if target in ("wasm", "wasi"):
        # The generated C uses libc (stdio, string, time). A real WASM
        # target needs a freestanding NOVA runtime and a component-model
        # shim, neither of which exists yet. Rather than emit something
        # that only links against a WASI sysroot that may not be
        # installed, decline cleanly and let the driver fall back.
        raise CodegenUnsupported(
            "WASM target (needs a freestanding runtime — Milestone 3)")

    c_source = CCodeGen(check_result).generate()

    with tempfile.NamedTemporaryFile(suffix=".c", delete=False, mode="w",
                                     encoding="utf-8") as tf:
        tf.write(c_source)
        c_path = tf.name

    try:
        cmd = ["clang", opt_level, "-Wno-everything",
               c_path, "-o", output_binary_path]
        res = subprocess.run(cmd, capture_output=True, text=True)
        if res.returncode != 0:
            raise RuntimeError(
                "NOVA native backend produced C that clang rejected "
                "(this is a compiler bug):\n" + res.stderr)
        return True
    finally:
        if os.path.exists(c_path):
            os.remove(c_path)
