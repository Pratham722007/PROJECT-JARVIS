"""Safe, zero-LLM local utilities: arithmetic, unit conversion, time/date, and live RAM.

Security guarantees:
- NEVER uses eval(), exec(), ast.eval, shell, dynamic imports, or generated code.
- Uses a bounded recursive-descent parser over Decimal arithmetic.
- Works offline, even when Ollama is stopped or below the 4.00 GiB LLM guard.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal, DivisionByZero, InvalidOperation

from jarvis.core.types import MemorySnapshot
from jarvis.memory.session import UtilityState

_MAX_INPUT_LEN = 200
_MAX_DEPTH = 8
_MAX_OPS = 24
_MAX_MAGNITUDE = Decimal("1e24")

_ONES: dict[str, int] = {
    "zero": 0,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
    "eleven": 11,
    "twelve": 12,
    "thirteen": 13,
    "fourteen": 14,
    "fifteen": 15,
    "sixteen": 16,
    "seventeen": 17,
    "eighteen": 18,
    "nineteen": 19,
}
_TENS: dict[str, int] = {
    "twenty": 20,
    "thirty": 30,
    "forty": 40,
    "fifty": 50,
    "sixty": 60,
    "seventy": 70,
    "eighty": 80,
    "ninety": 90,
}

# Dimensional unit factors to SI base unit (metre for length, kilogram for mass).
_LENGTH_FACTORS: dict[str, tuple[str, Decimal]] = {
    "mm": ("mm", Decimal("0.001")),
    "millimeter": ("mm", Decimal("0.001")),
    "millimeters": ("mm", Decimal("0.001")),
    "millimetre": ("mm", Decimal("0.001")),
    "millimetres": ("mm", Decimal("0.001")),
    "cm": ("cm", Decimal("0.01")),
    "centimeter": ("cm", Decimal("0.01")),
    "centimeters": ("cm", Decimal("0.01")),
    "centimetre": ("cm", Decimal("0.01")),
    "centimetres": ("cm", Decimal("0.01")),
    "m": ("m", Decimal("1")),
    "meter": ("m", Decimal("1")),
    "meters": ("m", Decimal("1")),
    "metre": ("m", Decimal("1")),
    "metres": ("m", Decimal("1")),
    "km": ("km", Decimal("1000")),
    "kilometer": ("km", Decimal("1000")),
    "kilometers": ("km", Decimal("1000")),
    "kilometre": ("km", Decimal("1000")),
    "kilometres": ("km", Decimal("1000")),
    "in": ("in", Decimal("0.0254")),
    "inch": ("in", Decimal("0.0254")),
    "inches": ("in", Decimal("0.0254")),
    "ft": ("ft", Decimal("0.3048")),
    "foot": ("ft", Decimal("0.3048")),
    "feet": ("ft", Decimal("0.3048")),
    "mi": ("mi", Decimal("1609.344")),
    "mile": ("mi", Decimal("1609.344")),
    "miles": ("mi", Decimal("1609.344")),
}

_MASS_FACTORS: dict[str, tuple[str, Decimal]] = {
    "mg": ("mg", Decimal("0.000001")),
    "milligram": ("mg", Decimal("0.000001")),
    "milligrams": ("mg", Decimal("0.000001")),
    "g": ("g", Decimal("0.001")),
    "gram": ("g", Decimal("0.001")),
    "grams": ("g", Decimal("0.001")),
    "kg": ("kg", Decimal("1")),
    "kilogram": ("kg", Decimal("1")),
    "kilograms": ("kg", Decimal("1")),
    "oz": ("oz", Decimal("0.028349523125")),
    "ounce": ("oz", Decimal("0.028349523125")),
    "ounces": ("oz", Decimal("0.028349523125")),
    "lb": ("lb", Decimal("0.45359237")),
    "lbs": ("lb", Decimal("0.45359237")),
    "pound": ("lb", Decimal("0.45359237")),
    "pounds": ("lb", Decimal("0.45359237")),
}

_TEMP_UNITS: dict[str, str] = {
    "c": "°C",
    "celsius": "°C",
    "centigrade": "°C",
    "f": "°F",
    "fahrenheit": "°F",
    "k": "K",
    "kelvin": "K",
}

_TIME_RE = re.compile(
    r"^(?:what(?:'s| is) the (?:current )?time|what time is it(?: right now| now)?|current time)$"
)
_DATE_RE = re.compile(
    r"^(?:what(?:'s| is) (?:today'?s date|the date(?: today)?)|current date|today'?s date)$"
)
_RAM_RE = re.compile(
    r"^(?:how much (?:free |available )?(?:ram|memory) (?:is (?:available|free|left)|do i have"
    r"(?: left| free| available)?)|(?:ram|memory) (?:status|usage)|"
    r"(?:available|free) (?:ram|memory)|"
    r"show (?:available|free) (?:ram|memory))$"
)
_CONVERT_RE = re.compile(
    r"^(?:convert\s+)?(?P<val>[-+]?\d+(?:\.\d+)?)\s*(?P<src>[a-zA-Z]+)\s+(?:to|in|into)\s+"
    r"(?P<dst>[a-zA-Z]+)$"
)
_CONVERT_FOLLOWUP_RE = re.compile(
    r"^(?:and\s+)?(?:in|to|into|convert (?:it|that) to)\s+(?P<dst>[a-zA-Z]+)$"
)
_FOLLOWUP_MATH_RE = re.compile(
    r"^(?P<op>divide|multiply|add|subtract|plus|minus|times)\s+"
    r"(?:that|it|the result)\s+(?:by|with|to|from)\s+(?P<rhs>.+)$"
)
# Narrow missing-left-operand follow-ups from voice/typed input (e.g. "divided by 17").
_BARE_FOLLOWUP_MATH_RE = re.compile(
    r"^(?:(?P<op>divided by|multiplied by|times|plus|minus)\s+(?P<rhs>.+))$"
)
_MATH_PREFIX_RE = re.compile(
    r"^(?:what(?:'s| is)|calculate|compute|evaluate|solve)\s+"
)
# Conceptual questions about math must NOT be parsed as arithmetic.
_CONCEPTUAL_MATH_RE = re.compile(r"^(?:explain|why|how does|what does|describe|tell me about)\b")


@dataclass(frozen=True)
class UtilityResult:
    """Outcome from a deterministic local utility (zero LLM calls)."""

    handled: bool
    kind: str = ""
    text: str = ""
    error: bool = False
    new_number: Decimal | None = None
    unit_category: str | None = None
    unit_symbol: str | None = None
    unit_quantity: Decimal | None = None
    invalidate_utility: bool = False


def _format_decimal(value: Decimal, *, max_decimals: int = 6) -> str:
    if value == value.to_integral_value():
        return f"{int(value):,}"
    quant = Decimal("1." + "0" * max_decimals)
    rounded = value.quantize(quant, rounding=ROUND_HALF_UP).normalize()
    s = format(rounded, "f")
    if "." in s:
        whole, frac = s.split(".", 1)
        frac = frac.rstrip("0")
        return f"{int(whole):,}.{frac}" if frac else f"{int(whole):,}"
    return f"{int(s):,}"


def _resolve_unit(raw: str) -> tuple[str, str, Decimal | None] | None:
    key = raw.strip().lower()
    if key in _LENGTH_FACTORS:
        sym, factor = _LENGTH_FACTORS[key]
        return "length", sym, factor
    if key in _MASS_FACTORS:
        sym, factor = _MASS_FACTORS[key]
        return "mass", sym, factor
    if key in _TEMP_UNITS:
        return "temperature", _TEMP_UNITS[key], None
    return None


def _convert_value(value: Decimal, src_raw: str, dst_raw: str) -> tuple[Decimal | None, str, str]:
    src = _resolve_unit(src_raw)
    dst = _resolve_unit(dst_raw)
    if src is None or dst is None:
        return None, "", f"Unsupported unit conversion: {src_raw!r} to {dst_raw!r}."
    src_cat, src_sym, src_factor = src
    dst_cat, dst_sym, dst_factor = dst
    if src_cat != dst_cat:
        return None, "", f"Cannot convert {src_cat} ({src_sym}) to {dst_cat} ({dst_sym})."

    if src_cat in {"length", "mass"}:
        assert src_factor is not None and dst_factor is not None
        base_val = value * src_factor
        result = base_val / dst_factor
        return result, dst_sym, ""

    # Temperature conversion
    if src_sym == "°C":
        celsius = value
    elif src_sym == "°F":
        celsius = (value - Decimal("32")) * Decimal("5") / Decimal("9")
    else:
        celsius = value - Decimal("273.15")

    if dst_sym == "°C":
        result = celsius
    elif dst_sym == "°F":
        result = (celsius * Decimal("9") / Decimal("5")) + Decimal("32")
    else:
        result = celsius + Decimal("273.15")
    return result, dst_sym, ""


def _replace_spoken_numbers(text: str) -> str:
    """Convert basic spoken English number words (0..9999) into digits."""
    tokens = text.split()
    out: list[str] = []
    i = 0
    while i < len(tokens):
        w = tokens[i]
        if w in _ONES or w in _TENS:
            total = 0
            current = 0
            matched = False
            while i < len(tokens):
                t = tokens[i]
                if t in _ONES:
                    current += _ONES[t]
                    matched = True
                    i += 1
                elif t in _TENS:
                    current += _TENS[t]
                    matched = True
                    i += 1
                elif t == "hundred" and matched:
                    current = (current or 1) * 100
                    i += 1
                elif t == "thousand" and matched:
                    total += (current or 1) * 1000
                    current = 0
                    i += 1
                else:
                    break
            out.append(str(total + current))
        else:
            out.append(w)
            i += 1
    return " ".join(out)


def _normalize_math_expr(raw: str) -> str:
    s = raw.strip().lower().rstrip("?.!")
    s = s.replace("×", "*").replace("÷", "/").replace("−", "-")
    s = re.sub(r"\bmultiplied by\b", " * ", s)
    s = re.sub(r"\bdivided by\b", " / ", s)
    s = re.sub(r"\btimes\b", " * ", s)
    s = re.sub(r"\bplus\b", " + ", s)
    s = re.sub(r"\bminus\b", " - ", s)
    s = re.sub(r"\bover\b", " / ", s)
    s = _replace_spoken_numbers(s)
    return s.strip()


class _SafeMathParser:
    """Strict bounded recursive-descent parser for arithmetic expressions."""

    _TOKEN_RE = re.compile(r"\d+(?:\.\d+)?|[+\-*/()]")

    def __init__(self, expr: str) -> None:
        cleaned = expr.strip()
        if not cleaned or len(cleaned) > _MAX_INPUT_LEN:
            raise ValueError("Expression is empty or too long.")
        # Reject any unexpected characters (names, quotes, semicolons, calls, etc.).
        if re.search(r"[^\d.\s+\-*/()]", cleaned):
            raise ValueError("Unsupported characters in arithmetic expression.")
        self.tokens = self._TOKEN_RE.findall(cleaned)
        if not self.tokens:
            raise ValueError("No arithmetic tokens found.")
        self.pos = 0
        self.ops = 0

    def _peek(self) -> str | None:
        return self.tokens[self.pos] if self.pos < len(self.tokens) else None

    def _consume(self) -> str:
        tok = self.tokens[self.pos]
        self.pos += 1
        return tok

    def _bump_op(self) -> None:
        self.ops += 1
        if self.ops > _MAX_OPS:
            raise ValueError("Expression exceeds maximum operation limit.")

    def parse(self) -> Decimal:
        value = self._parse_expr(0)
        if self._peek() is not None:
            raise ValueError("Unexpected trailing tokens in arithmetic expression.")
        if abs(value) > _MAX_MAGNITUDE:
            raise ValueError("Result exceeds safe magnitude limit.")
        return value

    def _parse_expr(self, depth: int) -> Decimal:
        if depth > _MAX_DEPTH:
            raise ValueError("Expression nesting is too deep.")
        left = self._parse_term(depth + 1)
        while self._peek() in {"+", "-"}:
            op = self._consume()
            self._bump_op()
            right = self._parse_term(depth + 1)
            left = left + right if op == "+" else left - right
            if abs(left) > _MAX_MAGNITUDE:
                raise ValueError("Intermediate value exceeds safe magnitude limit.")
        return left

    def _parse_term(self, depth: int) -> Decimal:
        if depth > _MAX_DEPTH:
            raise ValueError("Expression nesting is too deep.")
        left = self._parse_unary(depth + 1)
        while self._peek() in {"*", "/"}:
            op = self._consume()
            self._bump_op()
            right = self._parse_unary(depth + 1)
            if op == "*":
                left = left * right
            else:
                if right == 0:
                    raise ZeroDivisionError("Cannot divide by zero.")
                left = left / right
            if abs(left) > _MAX_MAGNITUDE:
                raise ValueError("Intermediate value exceeds safe magnitude limit.")
        return left

    def _parse_unary(self, depth: int) -> Decimal:
        if depth > _MAX_DEPTH:
            raise ValueError("Expression nesting is too deep.")
        tok = self._peek()
        if tok == "+":
            self._consume()
            return self._parse_unary(depth + 1)
        if tok == "-":
            self._consume()
            return -self._parse_unary(depth + 1)
        return self._parse_primary(depth + 1)

    def _parse_primary(self, depth: int) -> Decimal:
        tok = self._peek()
        if tok is None:
            raise ValueError("Unexpected end of expression.")
        if tok == "(":
            self._consume()
            val = self._parse_expr(depth + 1)
            if self._peek() != ")":
                raise ValueError("Unmatched '(' in expression.")
            self._consume()
            return val
        if re.fullmatch(r"\d+(?:\.\d+)?", tok):
            self._consume()
            try:
                num = Decimal(tok)
            except InvalidOperation as exc:
                raise ValueError("Invalid numeric operand.") from exc
            if abs(num) > _MAX_MAGNITUDE:
                raise ValueError("Operand exceeds safe magnitude limit.")
            return num
        raise ValueError(f"Unexpected token {tok!r}.")


def try_handle_utility(
    text: str,
    utility_state: UtilityState,
    *,
    clock: Callable[[], datetime] | None = None,
    memory_reader: Callable[[], MemorySnapshot] | None = None,
) -> UtilityResult:
    """Attempt to answer deterministic local utility requests without calling Ollama."""
    if not isinstance(text, str) or not text.strip():
        return UtilityResult(handled=False)

    raw = text.strip()
    if len(raw) > _MAX_INPUT_LEN:
        return UtilityResult(handled=False)

    lowered = raw.lower().rstrip("?.!")
    lowered = re.sub(r"\s+", " ", lowered).strip()

    # 1. Local clock & date
    if _TIME_RE.match(lowered):
        now = (clock or (lambda: datetime.now().astimezone()))()
        tz_name = now.tzname() or "local time"
        return UtilityResult(
            handled=True,
            kind="time",
            text=f"It is {now.strftime('%I:%M %p').lstrip('0')} ({tz_name}).",
        )
    if _DATE_RE.match(lowered):
        now = (clock or (lambda: datetime.now().astimezone()))()
        return UtilityResult(
            handled=True,
            kind="date",
            text=f"Today is {now.strftime('%A, %d %B %Y')}.",
        )

    # 2. Live available physical RAM
    if _RAM_RE.match(lowered):
        if memory_reader is None:
            return UtilityResult(handled=False)
        snap = memory_reader()
        if snap.total_bytes <= 0:
            return UtilityResult(
                handled=True,
                kind="ram",
                text="Available RAM could not be measured (psutil unavailable).",
                error=True,
            )
        return UtilityResult(
            handled=True,
            kind="ram",
            text=(
                f"{snap.available_gib:.2f} GiB ({snap.available_gb:.2f} GB) RAM is currently "
                f"available out of {snap.total_gib:.2f} GiB total ({snap.status.value})."
            ),
        )

    # 3. Conceptual questions about math/units belong to the LLM, never the parser.
    if _CONCEPTUAL_MATH_RE.match(lowered):
        return UtilityResult(handled=False)

    # 4. Unit conversion & follow-up conversion
    conv_match = _CONVERT_RE.match(lowered)
    if conv_match:
        val = Decimal(conv_match.group("val"))
        src = conv_match.group("src")
        dst = conv_match.group("dst")
        # Guard against "convert 5 foo to bar" stealing ordinary sentences unless units match.
        if _resolve_unit(src) is not None or _resolve_unit(dst) is not None:
            result, sym, err = _convert_value(val, src, dst)
            if err:
                return UtilityResult(
                    handled=True,
                    kind="unit_conversion",
                    text=err,
                    error=True,
                    invalidate_utility=True,
                )
            assert result is not None
            return UtilityResult(
                handled=True,
                kind="unit_conversion",
                text=f"{_format_decimal(result)} {sym}",
                new_number=result,
                unit_category=_resolve_unit(dst)[0],  # type: ignore[index]
                unit_symbol=dst,
                unit_quantity=result,
            )

    conv_fu = _CONVERT_FOLLOWUP_RE.match(lowered)
    if conv_fu and utility_state.last_unit_category is not None:
        dst = conv_fu.group("dst")
        if _resolve_unit(dst) is not None and utility_state.last_quantity is not None:
            assert utility_state.last_unit is not None
            result, sym, err = _convert_value(
                utility_state.last_quantity, utility_state.last_unit, dst
            )
            if err:
                return UtilityResult(
                    handled=True,
                    kind="unit_conversion",
                    text=err,
                    error=True,
                    invalidate_utility=True,
                )
            assert result is not None
            return UtilityResult(
                handled=True,
                kind="unit_conversion",
                text=f"{_format_decimal(result)} {sym}",
                new_number=result,
                unit_category=_resolve_unit(dst)[0],  # type: ignore[index]
                unit_symbol=dst,
                unit_quantity=result,
            )

    # 5. Follow-up arithmetic ("Divide that by 17")
    fu_match = _FOLLOWUP_MATH_RE.match(lowered)
    if fu_match and utility_state.last_number is not None:
        op_word = fu_match.group("op")
        rhs_norm = _normalize_math_expr(fu_match.group("rhs"))
        op_map = {
            "divide": "/",
            "multiply": "*",
            "times": "*",
            "add": "+",
            "plus": "+",
            "subtract": "-",
            "minus": "-",
        }
        symbol = op_map[op_word]
        prev = format(utility_state.last_number, "f")
        expr = (
            f"({rhs_norm}) - ({prev})"
            if op_word == "subtract"
            else f"({prev}) {symbol} ({rhs_norm})"
        )
        try:
            result = _SafeMathParser(expr).parse()
            return UtilityResult(
                handled=True,
                kind="arithmetic",
                text=_format_decimal(result),
                new_number=result,
            )
        except (ZeroDivisionError, DivisionByZero):
            return UtilityResult(
                handled=True,
                kind="arithmetic",
                text="Cannot divide by zero.",
                error=True,
                invalidate_utility=True,
            )
        except ValueError:
            return UtilityResult(handled=False)

    # 5b. Narrow missing-left-operand follow-up (e.g., "divided by 17").
    bare_fu = _BARE_FOLLOWUP_MATH_RE.match(lowered)
    if bare_fu:
        op_phrase = bare_fu.group("op")
        rhs_norm = _normalize_math_expr(bare_fu.group("rhs"))
        # Only treat as math follow-up when RHS is a clean numeric expression.
        if re.search(r"\d", rhs_norm) and not re.search(r"[^\d.\s+\-*/()]", rhs_norm):
            verb_map = {
                "divided by": ("divide", "/"),
                "multiplied by": ("multiply", "*"),
                "times": ("multiply", "*"),
                "plus": ("add", "+"),
                "minus": ("subtract", "-"),
            }
            verb, symbol = verb_map[op_phrase]
            if utility_state.last_number is None:
                return UtilityResult(
                    handled=True,
                    kind="arithmetic",
                    text=(
                        f"Which number should I {verb} by {bare_fu.group('rhs').strip()}? "
                        "Start with a calculation first."
                    ),
                    error=True,
                )
            prev = format(utility_state.last_number, "f")
            expr = f"({prev}) {symbol} ({rhs_norm})"
            try:
                result = _SafeMathParser(expr).parse()
                return UtilityResult(
                    handled=True,
                    kind="arithmetic",
                    text=_format_decimal(result),
                    new_number=result,
                )
            except (ZeroDivisionError, DivisionByZero):
                return UtilityResult(
                    handled=True,
                    kind="arithmetic",
                    text="Cannot divide by zero.",
                    error=True,
                    invalidate_utility=True,
                )
            except ValueError:
                return UtilityResult(
                    handled=True,
                    kind="arithmetic",
                    text="Could not parse that arithmetic follow-up. Please repeat the numbers.",
                    error=True,
                    invalidate_utility=True,
                )

    # 6. Direct arithmetic ("What is 17 multiplied by 23?", "12 plus 3 times 4")
    has_math_prefix = bool(_MATH_PREFIX_RE.match(lowered))
    expr_candidate = _MATH_PREFIX_RE.sub("", lowered).strip()
    percent = re.fullmatch(
        r"(\d+(?:\.\d+)?)\s*(?:%|percent) of (\d+(?:\.\d+)?)", expr_candidate
    )
    if percent:
        expr_candidate = f"{percent.group(1)} * {percent.group(2)} / 100"
    expr_norm = _normalize_math_expr(expr_candidate)
    # Require at least one operator and at least one digit so plain words don't trigger math.
    if (
        (has_math_prefix or re.fullmatch(r"[\d.\s+\-*/()]+", expr_norm))
        and re.search(r"\d", expr_norm)
        and re.search(r"[+\-*/]", expr_norm)
        and not re.search(r"[^\d.\s+\-*/()]", expr_norm)
    ):
        try:
            result = _SafeMathParser(expr_norm).parse()
            return UtilityResult(
                handled=True,
                kind="arithmetic",
                text=_format_decimal(result),
                new_number=result,
            )
        except (ZeroDivisionError, DivisionByZero):
            return UtilityResult(
                handled=True,
                kind="arithmetic",
                text="Cannot divide by zero.",
                error=True,
                invalidate_utility=True,
            )
        except ValueError as exc:
            return UtilityResult(
                handled=True,
                kind="arithmetic",
                text=f"Could not evaluate expression safely: {exc}",
                error=True,
                invalidate_utility=True,
            )

    return UtilityResult(handled=False)
