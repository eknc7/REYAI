"""Math Agent için AST beyaz listeli deterministik matematik hesaplayıcı."""

from __future__ import annotations

import ast
import math
import operator
import re
from fractions import Fraction
from typing import Any

_MAX_AST_DEPTH = 40
_MAX_COLLECTION_LEN = 50
_MAX_MATRIX_DIM = 6
_MAX_INT_BITS = 1024
_MAX_FACTORIAL = 100
_MAX_COMB_N = 500


def _ensure_real_number(val: Any) -> int | float | Fraction:
    if isinstance(val, bool) or isinstance(val, complex):
        raise ValueError("Yalnızca gerçek sayısal değerlere izin verilir.")
    if isinstance(val, float):
        if not math.isfinite(val):
            raise ValueError("Sonlu olmayan sayısal değerlere izin verilmez.")
        return val
    if isinstance(val, int):
        if val.bit_length() > _MAX_INT_BITS:
            raise ValueError("Tam sayı büyüklük sınırı aşıldı.")
        return val
    if isinstance(val, Fraction):
        if val.numerator.bit_length() > _MAX_INT_BITS or val.denominator.bit_length() > _MAX_INT_BITS:
            raise ValueError("Kesir büyüklük sınırı aşıldı.")
        return val
    raise ValueError("Desteklenmeyen değer türü.")


def _det(matrix: list[list[float | int]]) -> float:
    """Küçük kare matrislerin determinantını özyinelemeli olarak hesaplar."""
    if not isinstance(matrix, list):
        raise ValueError("Determinant için liste biçiminde matris gerekir.")
    n = len(matrix)
    if n == 0 or n > _MAX_MATRIX_DIM or any(not isinstance(row, list) or len(row) != n for row in matrix):
        raise ValueError(f"Determinant için 1..{_MAX_MATRIX_DIM} boyutlu boş olmayan kare matris gerekir.")
    for row in matrix:
        for cell in row:
            _ensure_real_number(cell)
    if n == 1:
        return float(matrix[0][0])
    if n == 2:
        return float(matrix[0][0] * matrix[1][1] - matrix[0][1] * matrix[1][0])
    total = 0.0
    for col in range(n):
        minor = [row[:col] + row[col + 1 :] for row in matrix[1:]]
        sign = 1.0 if col % 2 == 0 else -1.0
        total += sign * float(matrix[0][col]) * _det(minor)
    return int(total) if abs(total - round(total)) < 1e-12 else total


_BIN_OPS: dict[type[ast.operator], Any] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}

_UNARY_OPS: dict[type[ast.unaryop], Any] = {
    ast.UAdd: operator.pos,
    ast.USub: operator.neg,
}

def _safe_pow(base: Any, exp: Any, mod: Any = None) -> int | float | Fraction:
    _ensure_real_number(base)
    _ensure_real_number(exp)
    if abs(exp) > 1000 or (abs(base) > 10 and abs(exp) > 300):
        raise ValueError("Üs sınırı aşıldı.")
    if mod is not None:
        _ensure_real_number(mod)
        if not isinstance(base, int) or not isinstance(exp, int) or not isinstance(mod, int) or mod == 0:
            raise ValueError("Modüler üs için geçersiz parametre.")
        res = pow(base, exp, mod)
    else:
        res = pow(base, exp)
    return _ensure_real_number(res)


def _safe_factorial(n: Any) -> int:
    _ensure_real_number(n)
    if not isinstance(n, int) or n < 0 or n > _MAX_FACTORIAL:
        raise ValueError(f"Faktöriyel sınırı: 0..{_MAX_FACTORIAL} arası tam sayı gerekir.")
    return math.factorial(n)


def _safe_comb(n: Any, k: Any) -> int:
    _ensure_real_number(n)
    _ensure_real_number(k)
    if not isinstance(n, int) or not isinstance(k, int) or n < 0 or k < 0 or n > _MAX_COMB_N:
        raise ValueError(f"Kombinasyon sınırı: 0..{_MAX_COMB_N} arası tam sayı gerekir.")
    return _ensure_real_number(math.comb(n, k))  # type: ignore[return-value]


def _safe_perm(n: Any, k: Any = None) -> int:
    _ensure_real_number(n)
    if not isinstance(n, int) or n < 0:
        raise ValueError("Permütasyon için negatif olmayan tam sayı gerekir.")
    if k is None:
        if n > _MAX_FACTORIAL:
            raise ValueError(f"Permütasyon sınırı aşıldı (en fazla {_MAX_FACTORIAL}).")
        return math.perm(n)
    _ensure_real_number(k)
    if not isinstance(k, int) or k < 0 or n > _MAX_COMB_N or k > 100:
        raise ValueError("Permütasyon parametresi güvenlik sınırını aştı.")
    return _ensure_real_number(math.perm(n, k))  # type: ignore[return-value]


def _safe_fraction(num: Any, den: Any = 1) -> Fraction:
    _ensure_real_number(num)
    _ensure_real_number(den)
    if isinstance(num, float) and abs(num) > 1e15:
        raise ValueError("Kesir dönüştürme sınırı aşıldı.")
    return _ensure_real_number(Fraction(num, den))  # type: ignore[return-value]


_ALLOWED_FUNCS: dict[str, Any] = {
    "abs": lambda x: _ensure_real_number(abs(_ensure_real_number(x))),
    "round": lambda x, *rest: _ensure_real_number(round(_ensure_real_number(x), *rest)),
    "min": lambda *args: _ensure_real_number(min((_ensure_real_number(a) for a in args))) if args else (_ for _ in ()).throw(ValueError("Boş argüman.")),
    "max": lambda *args: _ensure_real_number(max((_ensure_real_number(a) for a in args))) if args else (_ for _ in ()).throw(ValueError("Boş argüman.")),
    "sum": lambda seq: _ensure_real_number(sum(_ensure_real_number(a) for a in seq)),
    "sqrt": lambda x: _ensure_real_number(math.sqrt(_ensure_real_number(x))),
    "sin": lambda x: _ensure_real_number(math.sin(_ensure_real_number(x))),
    "cos": lambda x: _ensure_real_number(math.cos(_ensure_real_number(x))),
    "tan": lambda x: _ensure_real_number(math.tan(_ensure_real_number(x))),
    "log": lambda *args: _ensure_real_number(math.log(*(_ensure_real_number(a) for a in args))),
    "log10": lambda x: _ensure_real_number(math.log10(_ensure_real_number(x))),
    "exp": lambda x: _ensure_real_number(math.exp(_ensure_real_number(x))),
    "gcd": lambda *args: _ensure_real_number(math.gcd(*(a for a in args if isinstance(a, int) and not isinstance(a, bool)))),
    "lcm": lambda *args: _ensure_real_number(math.lcm(*(a for a in args if isinstance(a, int) and not isinstance(a, bool)))),
    "comb": _safe_comb,
    "perm": _safe_perm,
    "factorial": _safe_factorial,
    "pow": _safe_pow,
    "det": _det,
    "Fraction": _safe_fraction,
}

_ALLOWED_CONSTS: dict[str, float] = {
    "pi": math.pi,
    "e": math.e,
}


def _eval_node(node: ast.AST, depth: int = 0) -> Any:
    if depth > _MAX_AST_DEPTH:
        raise ValueError("Matematik ifadesi derinlik sınırı aşıldı.")
    if isinstance(node, ast.Expression):
        return _eval_node(node.body, depth + 1)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return _ensure_real_number(node.value)
    if isinstance(node, ast.Name):
        if node.id in _ALLOWED_CONSTS:
            return _ALLOWED_CONSTS[node.id]
        raise ValueError(f"İzin verilmeyen sembol: {node.id}")
    if isinstance(node, ast.List):
        if len(node.elts) > _MAX_COLLECTION_LEN:
            raise ValueError("Liste boyutu sınırı aşıldı.")
        return [_eval_node(elt, depth + 1) for elt in node.elts]
    if isinstance(node, ast.Tuple):
        if len(node.elts) > _MAX_COLLECTION_LEN:
            raise ValueError("Demet boyutu sınırı aşıldı.")
        return tuple(_eval_node(elt, depth + 1) for elt in node.elts)
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
        left = _ensure_real_number(_eval_node(node.left, depth + 1))
        right = _ensure_real_number(_eval_node(node.right, depth + 1))
        if isinstance(node.op, ast.Pow):
            if abs(right) > 1000 or (abs(left) > 10 and abs(right) > 300):
                raise ValueError("Üs sınırı aşıldı.")
        res = _BIN_OPS[type(node.op)](left, right)
        return _ensure_real_number(res)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
        operand = _ensure_real_number(_eval_node(node.operand, depth + 1))
        return _ensure_real_number(_UNARY_OPS[type(node.op)](operand))
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
        fn_name = node.func.id
        if fn_name not in _ALLOWED_FUNCS or node.keywords:
            raise ValueError(f"İzin verilmeyen fonksiyon çağrısı: {fn_name}")
        if len(node.args) > _MAX_COLLECTION_LEN:
            raise ValueError("Fonksiyon argüman sınırı aşıldı.")
        args = [_eval_node(arg, depth + 1) for arg in node.args]
        res = _ALLOWED_FUNCS[fn_name](*args)
        return _ensure_real_number(res)
    raise ValueError(f"Güvenli olmayan matematik AST düğümü: {type(node).__name__}")


def _format_number(val: Any) -> str:
    val = _ensure_real_number(val)
    if isinstance(val, float) and abs(val - round(val)) < 1e-12:
        return str(int(round(val)))
    if isinstance(val, float):
        return f"{val:.6g}"
    return str(val)


def safe_math_eval(expr: str) -> str:
    """Matematiksel ifadeyi yalnızca AST beyaz listesiyle güvenli hesaplar."""
    cleaned = expr.strip().replace("^", "**").replace("×", "*").replace("÷", "/")
    if not cleaned or len(cleaned) > 500:
        raise ValueError("Geçersiz matematik ifadesi.")
    tree = ast.parse(cleaned, mode="eval")
    try:
        result = _eval_node(tree)
    except OverflowError as exc:
        raise ValueError("Sayısal taşma sınırı aşıldı.") from exc
    return _format_number(result)


def try_deterministic_math(user_request: str) -> tuple[str, str] | None:
    """İstek LLM olmadan çözülebiliyorsa (ifade, sonuç) döndürür; yoksa None."""
    text = user_request.strip()
    if not text:
        return None

    # 1. Doğrudan matris determinantı: det([[...]])
    det_m = re.search(r"det\s*\(\s*(\[\[.*\]\])\s*\)", text, re.IGNORECASE)
    if det_m:
        expr = f"det({det_m.group(1)})"
        try:
            return expr, safe_math_eval(expr)
        except Exception:
            pass

    # 2. Doğal dil EBOB / EKOK
    ebob_m = re.search(r"ebob\s*\(\s*(\d+)\s*,\s*(\d+)\s*\)", text, re.IGNORECASE)
    ekok_m = re.search(r"ekok\s*\(\s*(\d+)\s*,\s*(\d+)\s*\)", text, re.IGNORECASE)
    if ebob_m and ekok_m and ("+" in text or "toplam" in text.lower()):
        expr = f"gcd({ebob_m.group(1)}, {ebob_m.group(2)}) + lcm({ekok_m.group(1)}, {ekok_m.group(2)})"
        return expr, safe_math_eval(expr)
    if ebob_m and not ekok_m:
        expr = f"gcd({ebob_m.group(1)}, {ebob_m.group(2)})"
        return expr, safe_math_eval(expr)
    if ekok_m and not ebob_m:
        expr = f"lcm({ekok_m.group(1)}, {ekok_m.group(2)})"
        return expr, safe_math_eval(expr)

    # 3. Bileşik faiz kalıbı: P [TL] [yıllık] %R bileşik [faiz] T yıl (dosya yolundaki sayılarla karışmaz)
    faiz_m = re.search(
        r"(?<![\\/\w-])(\d+(?:[.,]\d+)?)\s*(?:tl|try|eur|usd)?\s+(?:yıllık\s+)?%\s*(\d+(?:[.,]\d+)?)\s*bileşik(?:\s+faiz)?\s*(\d+)\s*yıl",
        text,
        re.IGNORECASE,
    )
    if faiz_m:
        p = faiz_m.group(1).replace(",", ".")
        r = faiz_m.group(2).replace(",", ".")
        t = faiz_m.group(3)
        expr = f"{p} * (1 + {r} / 100) ** {t}"
        return expr, safe_math_eval(expr)

    # 4. Saf matematiksel ifade veya 'hesapla: <ifade>'
    candidate = re.sub(
        r"^(?:hesapla|matematik|çöz|kaçtır|nedir)\s*[:\-]?\s*",
        "",
        text,
        flags=re.IGNORECASE,
    ).rstrip("?=. ").strip()
    if re.fullmatch(r"[\d\s+\-*/().,^a-zA-Z\[\]]+", candidate) and any(ch.isdigit() for ch in candidate):
        # Sadece izinli fonksiyon isimleri ve sayılar içeriyorsa doğrudan eval dene
        try:
            return candidate, safe_math_eval(candidate)
        except Exception:
            pass

    # 5. Doğal cümle içi basit aritmetik/üs ifadesi (örn. '5^2 hesapla', '2 + 3 hesapla')
    cleaned_sentence = re.sub(r"[A-Za-z]:\\[^\s\"'<>|]+|[\w./\\-]+\.(?:py|m|txt|md|json|yaml|yml|csv)\b", " ", text)
    inline_m = re.search(
        r"(?<![\w.])(\d+(?:\.\d+)?(?:\s*(?:\*\*|\^|[+\-*/])\s*\d+(?:\.\d+)?)+)(?![\w.])",
        cleaned_sentence,
    )
    if inline_m:
        inline_expr = inline_m.group(1).strip()
        try:
            return inline_expr, safe_math_eval(inline_expr)
        except Exception:
            pass

    return None
