"""Login-free pricing: contract formulas applied to publicly published market indices."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date
from typing import Any

import requests

INDICES_URL = "https://my.luminusbusiness.be/market-info/en/indices-overview"

INDEX_BELPEX_QUARTER = "belpex_quarter"
INDEX_BELPEX_MONTH = "belpex_month"
INDEX_TTF_QUARTER = "ttf_quarter"
INDEX_TTF_MONTH = "ttf_month"
INDEX_TYPES = [INDEX_BELPEX_QUARTER, INDEX_BELPEX_MONTH, INDEX_TTF_QUARTER, INDEX_TTF_MONTH]
QUARTERLY_INDEX_TYPES = {INDEX_BELPEX_QUARTER, INDEX_TTF_QUARTER}
GAS_INDEX_TYPES = {INDEX_TTF_QUARTER, INDEX_TTF_MONTH}

UNIT_CENT_PER_KWH = "cent_per_kwh"
UNIT_EUR_PER_KWH = "eur_per_kwh"
FORMULA_UNITS = [UNIT_CENT_PER_KWH, UNIT_EUR_PER_KWH]

RATE_KEYS = {
    "single": "single",
    "dual_day": "dualDay",
    "dual_night": "dualNight",
    "exclusive_night": "exclusiveNight",
    "injection_single": "injectionSingle",
    "injection_dual_day": "injectionDualDay",
    "injection_dual_night": "injectionDualNight",
}

_SERIES_LABEL = {
    INDEX_BELPEX_QUARTER: "Belpex",
    INDEX_BELPEX_MONTH: "Belpex",
    INDEX_TTF_QUARTER: "TTF_DAH",
    INDEX_TTF_MONTH: "TTF_DAH",
}

_INDEX_SYMBOL = {
    INDEX_BELPEX_QUARTER: "B",
    INDEX_BELPEX_MONTH: "B",
    INDEX_TTF_QUARTER: "T",
    INDEX_TTF_MONTH: "T",
}

_INDEX_NAME_PATTERN = re.compile(
    r"(?P<forward>(?:endex|ttf)(?:\s*be)?\s*[0-9][0-9\-]*)"
    r"|(?P<belpex>belpex(?:\s*rlp)?(?:\s*m)?(?:\s*inj)?)"
    r"|(?P<ttf>ttf(?:\s*dahw?)?(?:\s*rlp)?(?:\s*m)?)"
)
_TERM_PATTERN = re.compile(r"\s*([+-]?)\s*(\d+(?:\.\d+)?)\s*(?:[x*]\s*([BTE]))?\s*")


class FormulaError(ValueError):
    """The formula text could not be understood."""


class UnsupportedIndexError(FormulaError):
    """The formula depends on an index this integration cannot fetch."""


class IndexUnavailableError(Exception):
    """The public index data could not be fetched or is incomplete."""


@dataclass(frozen=True)
class Formula:
    factor: float
    constant: float


@dataclass(frozen=True)
class IndexValue:
    value: float
    period: str


def parse_formula(text: str, index_type: str) -> Formula:
    """Parse a contract formula such as '0,1090 x Belpex + 0,0000 x Endex 1-0-3 + 4,1952'."""
    normalized = text.lower().replace(",", ".").replace("×", "x")
    normalized = re.sub(r"\[[^\]]*\]", "", normalized)
    normalized = _INDEX_NAME_PATTERN.sub(
        lambda m: "B" if m.group("belpex") else "T" if m.group("ttf") else "E",
        normalized,
    )
    normalized = normalized.strip()
    if not normalized:
        raise FormulaError("Empty formula")

    allowed_symbol = _INDEX_SYMBOL[index_type]
    factor = 0.0
    constant = 0.0
    position = 0
    while position < len(normalized):
        match = _TERM_PATTERN.match(normalized, position)
        if not match or match.end() == position:
            raise FormulaError(f"Cannot read formula near '{normalized[position:]}'")
        if position > 0 and not match.group(1):
            raise FormulaError(f"Missing + or - near '{normalized[position:]}'")
        number = float(match.group(2)) * (-1 if match.group(1) == "-" else 1)
        symbol = match.group(3)
        if symbol is None:
            constant += number
        elif symbol == allowed_symbol:
            factor += number
        elif number != 0:
            raise UnsupportedIndexError(f"Formula uses an unsupported index ({symbol})")
        position = match.end()

    return Formula(factor=factor, constant=constant)


def calculate_price(formula: Formula, index_value: float, unit: str, vat_percent: float, injection: bool) -> float:
    """Return the price in EUR/kWh. Injection is paid without VAT."""
    price = formula.factor * index_value + formula.constant
    if unit == UNIT_CENT_PER_KWH:
        price /= 100
    if not injection:
        price *= 1 + vat_percent / 100
    return round(price, 6)


def fetch_index_series(session: requests.Session | None = None, timeout: int = 60) -> dict[str, dict[str, float]]:
    """Return {series label: {'YYYY-MM': value in EUR/MWh}} from the public Luminus Business indices page."""
    http = session or requests.Session()
    response = http.get(
        INDICES_URL,
        timeout=timeout,
        headers={"User-Agent": "Mozilla/5.0 (Home Assistant my_luminus_pricing)", "Accept": "text/html"},
    )
    response.raise_for_status()
    match = re.search(r'id="__NEXT_DATA__"[^>]*>(.*?)</script>', response.text, re.S)
    if not match:
        raise IndexUnavailableError("Index data not found on the Luminus Business page")
    page_props = json.loads(match.group(1)).get("props", {}).get("pageProps", {})

    series: dict[str, dict[str, float]] = {}
    for row in _walk_rows(page_props):
        try:
            series.setdefault(row["label"], {})[row["date"][:7]] = float(row["value"])
        except (KeyError, TypeError, ValueError):
            continue
    if not series:
        raise IndexUnavailableError("No index values found on the Luminus Business page")
    return series


def select_index_value(series: dict[str, dict[str, float]], index_type: str, today: date) -> IndexValue:
    """Pick the last known index value the way Luminus applies it: the previous quarter or the previous month."""
    values = series.get(_SERIES_LABEL[index_type], {})
    current_month = f"{today.year:04d}-{today.month:02d}"

    if index_type in QUARTERLY_INDEX_TYPES:
        year, quarter = today.year, (today.month - 1) // 3 + 1
        for _ in range(8):
            year, quarter = (year - 1, 4) if quarter == 1 else (year, quarter - 1)
            months = [f"{year:04d}-{(quarter - 1) * 3 + offset:02d}" for offset in (1, 2, 3)]
            if all(m in values for m in months):
                return IndexValue(round(sum(values[m] for m in months) / 3, 3), f"{year}-Q{quarter}")
        raise IndexUnavailableError(f"No complete quarter of {_SERIES_LABEL[index_type]} values available")

    known = sorted(m for m in values if m < current_month)
    if not known:
        raise IndexUnavailableError(f"No {_SERIES_LABEL[index_type]} values available")
    return IndexValue(values[known[-1]], known[-1])


def _walk_rows(node: Any):
    if isinstance(node, dict):
        if "label" in node and "date" in node and "value" in node:
            yield node
        else:
            for child in node.values():
                yield from _walk_rows(child)
    elif isinstance(node, list):
        for child in node:
            yield from _walk_rows(child)
