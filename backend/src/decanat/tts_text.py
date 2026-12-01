"""Read numbers in Russian before handing the answer to Silero."""

from __future__ import annotations

import re
from datetime import date

SMALL = (
    "ноль", "один", "два", "три", "четыре", "пять", "шесть", "семь", "восемь", "девять",
    "десять", "одиннадцать", "двенадцать", "тринадцать", "четырнадцать", "пятнадцать",
    "шестнадцать", "семнадцать", "восемнадцать", "девятнадцать",
)
TENS = ("", "", "двадцать", "тридцать", "сорок", "пятьдесят", "шестьдесят",
        "семьдесят", "восемьдесят", "девяносто")
HUNDREDS = ("", "сто", "двести", "триста", "четыреста", "пятьсот", "шестьсот",
            "семьсот", "восемьсот", "девятьсот")
SMALL_GENITIVE = (
    "нуля", "одного", "двух", "трёх", "четырёх", "пяти", "шести", "семи", "восьми", "девяти",
    "десяти", "одиннадцати", "двенадцати", "тринадцати", "четырнадцати", "пятнадцати",
    "шестнадцати", "семнадцати", "восемнадцати", "девятнадцати",
)
TENS_GENITIVE = ("", "", "двадцати", "тридцати", "сорока", "пятидесяти",
                 "шестидесяти", "семидесяти", "восьмидесяти", "девяноста")
HUNDREDS_GENITIVE = ("", "ста", "двухсот", "трёхсот", "четырёхсот", "пятисот",
                     "шестисот", "семисот", "восьмисот", "девятисот")
ORDINAL_GENITIVE = dict(enumerate((
    "нулевого", "первого", "второго", "третьего", "четвёртого", "пятого", "шестого",
    "седьмого", "восьмого", "девятого", "десятого", "одиннадцатого", "двенадцатого",
    "тринадцатого", "четырнадцатого", "пятнадцатого", "шестнадцатого", "семнадцатого",
    "восемнадцатого", "девятнадцатого",
))) | {
    20: "двадцатого", 30: "тридцатого", 40: "сорокового", 50: "пятидесятого",
    60: "шестидесятого", 70: "семидесятого", 80: "восьмидесятого", 90: "девяностого",
    100: "сотого", 200: "двухсотого", 300: "трёхсотого", 400: "четырёхсотого",
    500: "пятисотого", 600: "шестисотого", 700: "семисотого", 800: "восьмисотого", 900: "девятисотого",
}
MONTHS = ("января", "февраля", "марта", "апреля", "мая", "июня", "июля", "августа",
          "сентября", "октября", "ноября", "декабря")
MONTH_NAMES = "|".join(MONTHS)
SCALES = (
    ("", "", ""), ("тысяча", "тысячи", "тысяч"), ("миллион", "миллиона", "миллионов"),
    ("миллиард", "миллиарда", "миллиардов"), ("триллион", "триллиона", "триллионов"),
)
TIME = r"(?:[01]?\d|2[0-3]):[0-5]\d"
TOKENS = re.compile(
    rf"(?P<date>(?<!\d)(?:\d{{4}}-\d{{2}}-\d{{2}}|\d{{1,2}}[./]\d{{1,2}}[./]\d{{2,4}})(?!\d))"
    rf"|(?P<named_date>(?<!\d)(?:0?[1-9]|[12]\d|3[01])\s+(?:{MONTH_NAMES})\b)"
    rf"|(?P<time_range>(?<!\d){TIME}\s*[-–—]\s*{TIME}(?!\d))"
    rf"|(?P<time>(?<!\d){TIME}(?!\d))"
    r"|(?P<phone>(?<!\d)(?:\+7|8)[ -]?\(?\d{3}\)?[ -]?\d{3}[ -]\d{2}[ -]\d{2}(?!\d))"
    r"|(?P<range>(?<![\w/])\d{1,3}\s*[-–—]\s*\d{1,3}(?![\w\d/]))"
    r"|(?P<number>(?:(?<!\w)[+−-])?(?:\d{1,3}(?:[ \u00a0\u202f]\d{3})+|\d+)(?:[.,]\d+)?(?:\s*[%₽])?)",
    re.I,
)


def _plural(n: int, forms: tuple[str, str, str]) -> str:
    if 11 <= n % 100 <= 14:
        return forms[2]
    return forms[0] if n % 10 == 1 else forms[1] if 2 <= n % 10 <= 4 else forms[2]


def _triplet(n: int, *, feminine: bool = False, genitive: bool = False) -> str:
    hundreds, rest = divmod(n, 100)
    units = SMALL_GENITIVE if genitive else SMALL
    tens = TENS_GENITIVE if genitive else TENS
    words = [(HUNDREDS_GENITIVE if genitive else HUNDREDS)[hundreds]]
    if rest >= 20:
        words.append(tens[rest // 10])
        rest %= 10
    if rest:
        female_units = ("одной", "двух") if genitive else ("одна", "две")
        words.append(female_units[rest - 1] if feminine and rest in (1, 2) else units[rest])
    return " ".join(filter(None, words))


def _cardinal(n: int, *, feminine: bool = False, genitive: bool = False) -> str:
    if not n:
        return SMALL_GENITIVE[0] if genitive else SMALL[0]
    groups = []
    for scale, forms in enumerate(SCALES):
        n, rest = divmod(n, 1000)
        if rest:
            group = _triplet(rest, feminine=scale == 1 or scale == 0 and feminine, genitive=genitive)
            if scale:
                form = (("тысячи" if scale == 1 else forms[1]) if rest == 1 else forms[2]
                        ) if genitive else _plural(rest, forms)
                group += f" {form}"
            groups.append(group)
        if not n:
            break
    return " ".join(reversed(groups))


def _ordinal_genitive(n: int) -> str:
    if n in ORDINAL_GENITIVE:
        return ORDINAL_GENITIVE[n]
    if n % 1000 == 0:
        prefixes = ("", "", "двух", "трёх", "четырёх", "пяти", "шести", "семи", "восьми", "девяти")
        return prefixes[n // 1000] + "тысячного"
    rest = n % 1000
    tail = rest if rest in ORDINAL_GENITIVE else rest % 100
    if tail not in ORDINAL_GENITIVE:
        tail %= 10
    return _cardinal(n - tail) + " " + ORDINAL_GENITIVE[tail]


def _date(value: str) -> str | None:
    items = list(map(int, re.split(r"[-./]", value)))
    year, month, day = items if "-" in value else items[::-1]
    if year < 100:
        year += 2000
    try:
        date(year, month, day)
    except ValueError:
        return None
    return f"{_ordinal_genitive(day)} {MONTHS[month - 1]} {_ordinal_genitive(year)} года"


def _time(value: str, *, genitive: bool = False) -> str:
    hour, minute = map(int, value.split(":"))
    hours = "часа" if genitive and hour == 1 else "часов" if genitive else _plural(hour, ("час", "часа", "часов"))
    text = f"{_cardinal(hour, genitive=genitive)} {hours}"
    if minute:
        minutes = "минуты" if genitive and minute == 1 else "минут" if genitive else _plural(
            minute, ("минута", "минуты", "минут"),
        )
        text += f" {_cardinal(minute, feminine=True, genitive=genitive)} {minutes}"
    return text


def _digits(raw: str) -> str:
    return " ".join(SMALL[int(digit)] for digit in raw if digit.isdecimal())


def _number(raw: str, *, genitive: bool = False) -> str:
    unit = raw[-1] if raw[-1] in "%₽" else ""
    raw = re.sub(r"\s", "", raw.removesuffix(unit))
    sign = "минус " if raw[0] in "-−" else "плюс " if raw[0] == "+" else ""
    whole, _, fraction = raw.lstrip("+-−").replace(",", ".").partition(".")
    if len(whole) > 15 or len(whole) > 1 and whole.startswith("0"):
        n = int(whole[-2:])
        text = _digits(whole) + (f" запятая {_digits(fraction)}" if fraction else "")
    elif fraction and len(fraction) <= 3:
        n = int(whole)
        text = f"{_cardinal(n, feminine=True)} {_plural(n, ('целая', 'целых', 'целых'))}"
        singular, plural = (("десятая", "десятых"), ("сотая", "сотых"), ("тысячная", "тысячных"))[
            len(fraction) - 1
        ]
        m = int(fraction)
        text += f" {_cardinal(m, feminine=True)} {_plural(m, (singular, plural, plural))}"
    else:
        n = int(whole)
        text = _cardinal(n, genitive=genitive and not fraction)
        if fraction:
            text += f" запятая {_digits(fraction)}"
    if unit:
        forms = ("процент", "процента", "процентов") if unit == "%" else ("рубль", "рубля", "рублей")
        text += " " + (forms[1] if fraction or genitive and _plural(n, forms) == forms[0]
                       else forms[2] if genitive else _plural(n, forms))
    return sign + text


def normalize_for_tts(text: str) -> str:
    text = re.sub(r"[*_~`]+", "", text).replace("№", " номер ")

    def replace(token: re.Match[str]) -> str:
        value = token[0]
        left = text[:token.start()].rstrip()
        after = re.search(r"\b(?:в течение|не более|не менее|от|до|после|около)\s*$", left, re.I)
        if token.lastgroup == "date":
            return _date(value) or " ".join(_number(part) for part in re.findall(r"\d+", value))
        if token.lastgroup == "named_date":
            day, month = value.split()
            return f"{_ordinal_genitive(int(day))} {month.lower()}"
        if token.lastgroup == "time_range":
            first, last = re.split(r"\s*[-–—]\s*", value)
            prefix = "" if re.search(r"\b(?:с|от)$", left, re.I) else "с "
            return f"{prefix}{_time(first, genitive=True)} до {_time(last, genitive=True)}"
        if token.lastgroup == "time":
            return _time(value, genitive=bool(after) or bool(re.search(r"\bс$", left, re.I)))
        if token.lastgroup == "phone":
            return ("плюс " if value.startswith("+") else "") + _digits(value)
        if token.lastgroup == "range":
            first, last = map(int, re.split(r"\s*[-–—]\s*", value))
            prefix = "" if re.search(r"\b(?:с|от)$", left, re.I) else "от "
            return f"{prefix}{_cardinal(first, genitive=True)} до {_cardinal(last, genitive=True)}"
        if re.fullmatch(r"[1-9]\d{3}", value):
            year_word = re.match(r"\s+(года|году)\b", text[token.end():], re.I)
            if year_word:
                year = _ordinal_genitive(int(value))
                if year_word[1].casefold() == "году":
                    return year.removesuffix("его") + "ем" if year.endswith("его") else year.removesuffix("ого") + "ом"
                return year
        return _number(value, genitive=bool(after))

    return " ".join(TOKENS.sub(replace, text).split())
