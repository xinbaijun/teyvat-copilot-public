"""读 Genshin Optimizer（GO，https://github.com/frzyc/genshin-optimizer ，MIT License，Copyright (c) 2020-present frzyc）
的角色表（libs/gi/sheets/src/Characters/<Key>/index.tsx），抽出它对增益和伤害段的描述，给 calc/go_effects.py 转成效果表。

GO 的角色表是 TypeScript，用一套组合子（libs/gi/wr）描述公式：
- `const dm = {...}`：给 skillParam.json（数据挖掘出的技能参数）里的每一项起名字，`skillParam_gen.skill[s++]` 是一行按天赋等级的
  倍率，`skillParam_gen.passive1[0][0]` 是一个数。GO 的 skillParam 下标和胡桃元数据 Proud.Parameters 的 param 编号一致
  （都按游戏的 paramList 排），所以能直接对上我们参数表的行；
- `const x = greaterEq(input.constellation, 2, equal(condX, 'on', percent(dm.constellation2.atk_)))` 这类节点：
  命座 / 突破门槛、开关条件（cond）、层数（lookup + objKeyMap）、只对场上角色（input.activeCharKey）、转模（prod(…, input.total.hp)）；
- `dataObjForCharacterSheet(key, dmgFormulas, {premod, total, teamBuff: {premod, total}, infusion})`：哪些节点加到哪个属性，
  给自己还是给全队；
- `dmgFormulas`：每个伤害段的缩放属性、倍率和攻击类型（dmgNode / splitScaleDmgNode / 月反应和星烁的节点）。

这里不执行 TypeScript，只做一个够用的表达式解析器（字面量、标识符、成员、调用、数组、对象、箭头函数、展开），
再对节点做符号化的模式匹配。认不出的写法原样保留成文本，由转换器标成未转换，不猜。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

# ---------- 词法 ----------

_TOKEN = re.compile(r"""
    (?P<ws>\s+|//[^\n]*|/\*.*?\*/)
  | (?P<num>\d[\d_]*(?:\.\d+)?(?:[eE][+-]?\d+)?|\.\d+)
  | (?P<str>'(?:\\.|[^'\\])*'|"(?:\\.|[^"\\])*"|`(?:\\.|[^`\\])*`)
  | (?P<id>[A-Za-z_$][\w$]*)
  | (?P<op>\.\.\.|=>|===|!==|==|!=|<=|>=|&&|\|\||\?\?|\?\.|\+\+|--|\+=|-=|[-+*/%<>!?:.,;=(){}\[\]&|^~@\#])
""", re.S | re.X)


@dataclass
class Tok:
    kind: str  # num / str / id / op / eof
    text: str
    pos: int


def tokenize(src: str) -> list[Tok]:
    out, i = [], 0
    while i < len(src):
        m = _TOKEN.match(src, i)
        if not m:
            i += 1  # 认不出的字符（正则字面量、非 ASCII 等）跳过
            continue
        if m.lastgroup != "ws":
            out.append(Tok(m.lastgroup, m.group(), i))
        i = m.end()
    out.append(Tok("eof", "", len(src)))
    return out


# ---------- 语法树 ----------

@dataclass
class Num:
    v: float


@dataclass
class Str:
    v: str


@dataclass
class Id:
    name: str


@dataclass
class Member:
    obj: Any
    prop: Any  # str（.x）或表达式（[x]）
    computed: bool = False


@dataclass
class Call:
    fn: Any
    args: list


@dataclass
class Arr:
    items: list


@dataclass
class Obj:
    items: list  # [(key 或 None 表示展开, 值)]


@dataclass
class Spread:
    v: Any


@dataclass
class Arrow:
    params: list[str]
    body: Any


@dataclass
class Unary:
    op: str
    v: Any


@dataclass
class Bin:
    op: str
    a: Any
    b: Any


@dataclass
class Post:  # a++ / a--
    op: str
    v: Any


@dataclass
class Cond3:
    test: Any
    a: Any
    b: Any


@dataclass
class Opaque:
    text: str


class ParseError(ValueError):
    pass


class Parser:
    def __init__(self, src: str):
        self.src = src
        self.toks = tokenize(src)
        self.i = 0

    # 基本操作
    def peek(self, k: int = 0) -> Tok:
        return self.toks[min(self.i + k, len(self.toks) - 1)]

    def take(self) -> Tok:
        t = self.peek()
        self.i += 1
        return t

    def at(self, text: str) -> bool:
        return self.peek().text == text and self.peek().kind in ("op", "id")

    def eat(self, text: str) -> bool:
        if self.at(text):
            self.i += 1
            return True
        return False

    def expect(self, text: str) -> None:
        if not self.eat(text):
            t = self.peek()
            raise ParseError(f"期望「{text}」，遇到「{t.text}」（位置 {t.pos}）")

    # 表达式
    def expr(self):
        if self._arrow_ahead():
            return self.arrow()
        e = self.binary(0)
        if self.at("+=") or self.at("-="):  # skillParam_gen.auto[(a += 2)]
            op = self.take().text
            return Bin(op, e, self.expr())
        if self.eat("?"):
            a = self.expr()
            self.expect(":")
            e = Cond3(e, a, self.expr())
        while self.at("as") or self.at("satisfies"):  # 类型标注：跳过类型
            self.take()
            self._skip_type()
        return e

    def _skip_type(self) -> None:
        depth = 0
        while self.peek().kind != "eof":
            t = self.peek()
            if t.text in ("(", "[", "{", "<"):
                depth += 1
            elif t.text in (")", "]", "}", ">"):
                if depth == 0:
                    return
                depth -= 1
            elif t.text in (",", ";") and depth == 0:
                return
            self.take()
            if depth == 0 and self.peek().text not in (".", "|", "&", "[", "<") and t.text not in (".", "|", "&"):
                return

    def _arrow_ahead(self) -> bool:
        t = self.peek()
        if t.kind == "id" and self.peek(1).text == "=>":
            return True
        if t.text != "(":
            return False
        depth, k = 0, 0
        while True:
            x = self.peek(k)
            if x.kind == "eof":
                return False
            if x.text in ("(", "[", "{"):
                depth += 1
            elif x.text in (")", "]", "}"):
                depth -= 1
                if depth == 0:
                    return self.peek(k + 1).text == "=>" or (self.peek(k + 1).text == ":" and self._arrow_after_type(k + 2))
            k += 1

    def _arrow_after_type(self, k: int) -> bool:
        while self.peek(k).kind != "eof" and self.peek(k).text not in ("=>", ";", ",", ")"):
            k += 1
        return self.peek(k).text == "=>"

    def arrow(self):
        params: list[str] = []
        if self.peek().kind == "id":
            params.append(self.take().text)
        else:
            self.expect("(")
            depth = 0
            while not (self.at(")") and depth == 0):
                t = self.take()
                if t.kind == "eof":
                    raise ParseError("箭头函数参数没闭合")
                if t.text in ("(", "[", "{"):
                    depth += 1
                elif t.text in (")", "]", "}"):
                    depth -= 1
                elif t.kind == "id" and depth == 0 and self.toks[self.i - 2].text in ("(", ","):
                    params.append(t.text)
            self.expect(")")
            if self.eat(":"):
                while not self.at("=>"):
                    self.take()
        self.expect("=>")
        if self.at("{"):  # 语句体：只认 `{ return x }`
            start = self.i
            self.take()
            if self.eat("return"):
                body = self.expr()
                self.eat(";")
                if self.eat("}"):
                    return Arrow(params, body)
            self.i = start
            return Arrow(params, Opaque(self._skip_balanced()))
        return Arrow(params, self.expr())

    def _skip_balanced(self) -> str:
        start = self.peek().pos
        depth = 0
        while True:
            t = self.take()
            if t.kind == "eof":
                break
            if t.text in ("(", "[", "{"):
                depth += 1
            elif t.text in (")", "]", "}"):
                depth -= 1
                if depth == 0:
                    break
        return self.src[start:self.toks[self.i - 1].pos + 1]

    PREC = [("??", "||"), ("&&",), ("|",), ("^",), ("&",), ("===", "!==", "==", "!="), ("<", ">", "<=", ">="),
            ("+", "-"), ("*", "/", "%")]

    def binary(self, level: int):
        if level >= len(self.PREC):
            return self.unary()
        e = self.binary(level + 1)
        while self.peek().kind == "op" and self.peek().text in self.PREC[level]:
            op = self.take().text
            e = Bin(op, e, self.binary(level + 1))
        return e

    def unary(self):
        if self.at("++") or self.at("--"):  # ++a：前置自增
            op = self.take().text
            return Unary(op, self.unary())
        if self.peek().kind == "op" and self.peek().text in ("-", "+", "!", "~"):
            op = self.take().text
            v = self.unary()
            if op == "-" and isinstance(v, Num):
                return Num(-v.v)
            return Unary(op, v)
        if self.at("typeof") or self.at("void"):
            self.take()
            return Unary("typeof", self.unary())
        return self.postfix(self.primary())

    def postfix(self, e):
        while True:
            if self.at(".") or self.at("?."):
                self.take()
                if self.at("("):  # f?.(x)
                    continue
                e = Member(e, self.take().text)
            elif self.at("["):
                self.take()
                idx = self.expr()
                self.expect("]")
                e = Member(e, idx, True)
            elif self.at("("):
                e = Call(e, self.args())
            elif self.at("++") or self.at("--"):
                e = Post(self.take().text, e)
            elif self.at("!") and self.peek(1).text in (".", "[", ")", ",", "]", "}"):  # 非空断言 x!
                self.take()
            elif self.at("<") and self._generic_call_ahead():
                self._skip_type_args()
            else:
                return e

    def _generic_call_ahead(self) -> bool:
        depth, k = 0, 0
        while True:
            x = self.peek(k)
            if x.kind == "eof" or x.text in (";", "{", "}"):
                return False
            if x.text == "<":
                depth += 1
            elif x.text == ">":
                depth -= 1
                if depth == 0:
                    return self.peek(k + 1).text == "("
            k += 1

    def _skip_type_args(self) -> None:
        depth = 0
        while True:
            t = self.take()
            if t.text == "<":
                depth += 1
            elif t.text == ">":
                depth -= 1
                if depth == 0:
                    return

    def args(self) -> list:
        self.expect("(")
        out = []
        while not self.at(")"):
            out.append(Spread(self.expr()) if self.eat("...") else self.expr())
            if not self.eat(","):
                break
        self.expect(")")
        return out

    def primary(self):
        t = self.peek()
        if t.kind == "num":
            self.take()
            return Num(float(t.text.replace("_", "")))
        if t.kind == "str":
            self.take()
            return Str(t.text[1:-1])
        if t.kind == "id":
            self.take()
            if t.text == "new":
                return self.postfix(self.primary())
            if t.text in ("true", "false"):
                return Num(1.0 if t.text == "true" else 0.0)
            return Id(t.text)
        if self.eat("("):
            e = self.expr()
            self.expect(")")
            return e
        if self.eat("["):
            items = []
            while not self.at("]"):
                items.append(Spread(self.expr()) if self.eat("...") else self.expr())
                if not self.eat(","):
                    break
            self.expect("]")
            return Arr(items)
        if self.eat("{"):
            items = []
            while not self.at("}"):
                if self.eat("..."):
                    items.append((None, self.expr()))
                else:
                    k = self.take()
                    if k.text == "[":
                        key: Any = self.expr()
                        self.expect("]")
                    elif k.kind == "str":
                        key = k.text[1:-1]
                    else:
                        key = k.text
                    if self.eat(":"):
                        items.append((key, self.expr()))
                    elif self.at("("):  # 方法简写 f() {...}
                        self._skip_balanced()
                        self._skip_balanced()
                        items.append((key, Opaque("method")))
                    else:  # 简写 { x }
                        items.append((key, Id(key)))
                if not self.eat(","):
                    break
            self.expect("}")
            return Obj(items)
        raise ParseError(f"认不出的表达式「{t.text}」（位置 {t.pos}）")


# ---------- 顶层语句 ----------

@dataclass
class Sheet:
    key: str
    consts: dict[str, Any] = field(default_factory=dict)  # 常量名 → 语法树
    conds: dict[str, str] = field(default_factory=dict)  # cond 变量名 → 开关名
    order: list[str] = field(default_factory=list)  # 常量出现顺序（dm 要按顺序求值）
    lets: dict[str, float] = field(default_factory=dict)  # let a = 0 的初值
    data_args: list = field(default_factory=list)  # dataObjForCharacterSheet 的参数（第 3 个起）
    skipped: list[str] = field(default_factory=list)  # 解析失败的语句开头


def _statement_starts(toks: list[Tok]) -> list[int]:
    out, depth = [], 0
    for i, t in enumerate(toks):
        if t.text in ("(", "[", "{"):
            depth += 1
        elif t.text in (")", "]", "}"):
            depth -= 1
        elif depth == 0 and t.kind == "id" and t.text in ("const", "let", "export", "function", "import", "type",
                                                            "interface"):
            if t.text == "export" or i == 0 or toks[i - 1].text != "export":
                out.append(i)
    return out


def parse_sheet(src: str, key: str = "") -> Sheet:
    p = Parser(src)
    sheet = Sheet(key=key)
    starts = _statement_starts(p.toks)
    for n, s in enumerate(starts):
        end = starts[n + 1] if n + 1 < len(starts) else len(p.toks) - 1
        p.i = s
        p.eat("export")
        if p.at("function") or p.at("import") or p.at("type") or p.at("interface"):
            continue
        kw = p.take().text
        if kw not in ("const", "let"):
            continue
        try:
            while p.i < end:
                if p.at("["):  # const [condXPath, condX] = cond(key, 'X')
                    p.take()
                    names = []
                    while not p.at("]"):
                        names.append(p.take().text)
                        p.eat(",")
                    p.take()
                    p.expect("=")
                    v = p.expr()
                    if isinstance(v, Call) and isinstance(v.fn, Id) and v.fn.name == "cond" and len(names) == 2:
                        sheet.conds[names[1]] = v.args[1].v if isinstance(v.args[1], Str) else names[1]
                elif p.at("{"):  # 解构对象，跳过
                    p._skip_balanced()
                    p.expect("=")
                    p.expr()
                else:
                    name = p.take().text
                    if p.eat(":"):
                        p._skip_type()
                    if not p.eat("="):
                        break
                    v = p.expr()
                    if kw == "let" and isinstance(v, Num):
                        sheet.lets[name] = v.v
                    else:
                        sheet.consts[name] = v
                        sheet.order.append(name)
                    if name == "data" and isinstance(v, Call) and isinstance(v.fn, Id) \
                            and v.fn.name == "dataObjForCharacterSheet":
                        sheet.data_args = v.args[2:]
                if not p.eat(","):
                    break
        except ParseError as e:
            sheet.skipped.append(f"{src[p.toks[s].pos:p.toks[s].pos + 60].splitlines()[0]}…：{e}")
    return sheet


def source_text(src: str, node) -> str:
    """调试 / 报告用：节点的简短文本形式。"""
    return render(node)


def render(n, depth: int = 0) -> str:
    if depth > 6:
        return "…"
    if isinstance(n, Num):
        return f"{n.v:g}"
    if isinstance(n, Str):
        return repr(n.v)
    if isinstance(n, Id):
        return n.name
    if isinstance(n, Member):
        return f"{render(n.obj, depth + 1)}[{render(n.prop, depth + 1)}]" if n.computed \
            else f"{render(n.obj, depth + 1)}.{n.prop}"
    if isinstance(n, Call):
        return f"{render(n.fn, depth + 1)}({', '.join(render(a, depth + 1) for a in n.args)})"
    if isinstance(n, Arr):
        return f"[{', '.join(render(a, depth + 1) for a in n.items)}]"
    if isinstance(n, Obj):
        return "{" + ", ".join(f"{k if isinstance(k, str) else '…'}: {render(v, depth + 1)}" if k is not None
                               else f"...{render(v, depth + 1)}" for k, v in n.items) + "}"
    if isinstance(n, Spread):
        return f"...{render(n.v, depth + 1)}"
    if isinstance(n, Arrow):
        return f"({', '.join(n.params)}) => {render(n.body, depth + 1)}"
    if isinstance(n, Unary):
        return f"{n.op}{render(n.v, depth + 1)}"
    if isinstance(n, Bin):
        return f"{render(n.a, depth + 1)} {n.op} {render(n.b, depth + 1)}"
    if isinstance(n, Post):
        return f"{render(n.v, depth + 1)}{n.op}"
    if isinstance(n, Cond3):
        return f"{render(n.test, depth + 1)} ? {render(n.a, depth + 1)} : {render(n.b, depth + 1)}"
    if isinstance(n, Opaque):
        return n.text[:60]
    return str(n)[:60]
