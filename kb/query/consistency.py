"""Whole-document figure checks for questions that ask whether one document is internally consistent.

The writer restates passages; it does not compare the same figure across sections or redo a table's arithmetic, and
verification only ever sees part of a long report. These checks read every page of the routed document locally (no
model calls) and use rules that hold for any document: a figure repeated in several places, the same current figure
paired with different prior values, a difference column that does not subtract, and a subtotal that does not equal
its items. Every finding keeps the exact source lines, so the answer stays cited and needs no model check.
"""
import re
from collections import Counter, defaultdict
from .types import AnswerDraft, Claim, Evidence
from .utils import get

# Document-internal phrasing only: "is the policy consistent with Basel" asks something else and keeps the writer.
ASKS = re.compile(r"\b(inconsisten\w*|internally consistent|consistent (?:across|throughout)|reconcil\w*|"
                  r"discrepan\w*|contradict\w*|mismatch\w*|add(?:s)? up|tally|tallies)\b", re.I)
# Decimal figures only (years, note numbers and page numbers are whole numbers); not part of a date like 31.03.2025.
FIGURE = re.compile(r"(?<![\d.,])\(?(?:\d{1,3}(?:,\d{2,3})+|\d+)\.\d+\)?(?!\.?\d)")
TOTAL = re.compile(r"\b(?:total|sub-?total)\b|^\s*net\b", re.I)
MAX_AGREES = 8
MAX_CONFLICTS = 6
MAX_DIFFERENCES = 6
MAX_SUBTOTALS = 4


def asks_for_consistency(query, plan):
    """A consistency question about exactly one document (comparing documents is a different task)."""
    return bool(ASKS.search(query)) and len(plan.doc_ids) == 1


def _figure(line, m):
    """(value, as written): negative in parentheses, or after a minus that starts a cell, not a range's hyphen."""
    raw = m.group()
    minus = m.start() > 0 and line[m.start() - 1] == "-" and (m.start() == 1 or line[m.start() - 2] in " |(:\t")
    number = float(raw.strip("()").replace(",", ""))
    negative = raw.startswith("(") or minus
    return (-number if negative else number), ("-" + raw if minus else raw)


def _digits(raw):
    return len(re.sub(r"\D", "", raw))


def _show(v):
    return f"{v:,.2f}"


def _rows(elements):
    """One row per text line or table row that holds decimal figures: its label words, values and source line."""
    rows = []
    for el in elements:
        text = re.sub(r"(?<=\d)<br>(?=\d)", "", get(el, "text", ""))  # OCR splits a figure across a line break
        for line in text.replace("<br>", " ").split("\n"):
            found = list(FIGURE.finditer(line))
            if not found:
                continue
            head = re.sub(r"\b[IVX]+\.|\([a-z]\)|[^A-Za-z ]", " ", line[:found[0].start()])
            figures = [_figure(line, m) for m in found]
            rows.append({"element": el, "page": get(el, "page_no"), "line": line.strip(),
                         "label": " ".join(w for w in head.split() if len(w) > 2)[-60:],
                         "raw": [raw for _, raw in figures], "values": [v for v, _ in figures]})
    return rows


def _short(label, words=4):
    return " ".join(label.lower().split()[-words:])


def _pages(pages):
    pages = sorted(pages)
    return ", ".join(map(str, pages[:-1])) + " and " + str(pages[-1]) if len(pages) > 1 else str(pages[0])


def _agrees(rows):
    """Large figures (5+ digits) stated on three or more pages: the same value in several sections."""
    seen = defaultdict(list)
    for row in rows:
        for raw, v in zip(row["raw"], row["values"]):
            if _digits(raw) >= 5:
                seen[round(abs(v), 2)].append((row, raw))
    out = []
    for v, hits in seen.items():
        pages = {row["page"] for row, _ in hits}
        if len(pages) >= 3:
            figure = max((raw.strip("()-") for _, raw in hits), key=lambda r: ("," in r, len(r)))
            # Prefer the short names a table row gives the figure ("revenue from operations") over prose before it.
            named = [row["label"].lower() for row, _ in hits if row["label"] and len(row["label"].split()) <= 6]
            labels = ([n for n, _ in Counter(named).most_common(2)]
                      or list(dict.fromkeys(_short(row["label"]) for row, _ in hits if row["label"]))[:2])
            out.append({"kind": "agrees", "figure": figure, "pages": sorted(pages), "labels": labels,
                        "rows": [row for row, _ in hits]})
    return sorted(out, key=lambda f: (-len(f["pages"]), -float(f["figure"].replace(",", ""))))[:MAX_AGREES]


def _conflicts(rows):
    """Rows of exactly two figures (a current and a prior value) that share the current figure but give prior values
    within 15% of each other: the same item restated differently. Priors far apart mean the shared figure is a
    coincidence between unrelated rows (large reports repeat many values), so they are not reported."""
    pairs = defaultdict(list)
    for row in rows:
        v = row["values"]
        if len(v) == 2 and _digits(row["raw"][0]) >= 5 and round(v[0], 2) != round(v[1], 2):
            pairs[round(v[0], 2)].append(row)
    out = []
    for group in pairs.values():
        by_prior = {}
        for row in group:
            by_prior.setdefault(round(row["values"][1], 2), row)
        priors = [abs(v) for v in by_prior]
        spread = (max(priors) - min(priors)) / max(priors) if priors and max(priors) else 0
        if len(by_prior) > 1 and len({row["page"] for row in by_prior.values()}) > 1 and spread <= 0.15:
            kept = list(by_prior.values())
            out.append({"kind": "conflict", "figure": kept[0]["raw"][0], "values": [r["raw"][1] for r in kept],
                        "pages": [r["page"] for r in kept], "labels": [_short(r["label"]) for r in kept],
                        "rows": kept, "spread": spread})
    return sorted(out, key=lambda f: -f["spread"])[:MAX_CONFLICTS]


def _differences(rows):
    """A row whose last figure should be the gap between the two figures before it but is off by a little (within
    1%). The two figures must be of similar size and the stated gap must not repeat one of them, or a current and
    prior-year column would read as a difference."""
    out = []
    for row in rows:
        if len(row["values"]) < 3 or min(_digits(r) for r in row["raw"][-3:]) < 4:
            continue  # section numbers and small ratios are not amounts with a difference column
        a, b, c = row["values"][-3:]
        gap = round(abs(b - a), 2)
        similar = min(abs(a), abs(b)) >= 0.5 * max(abs(a), abs(b))
        if gap and similar and round(c, 2) not in (gap, round(a, 2), round(b, 2)) and abs(c - gap) <= 0.01 * abs(c):
            out.append({"kind": "difference", "stated": row["raw"][-1], "computed": _show(gap),
                        "operands": row["raw"][-3:-1], "pages": [row["page"]], "labels": [_short(row["label"])],
                        "rows": [row]})
    return out[:MAX_DIFFERENCES]


def _subtotals(rows):
    """Within one element, a total/net line whose column nearly (within 10%) but not exactly equals the sum of the
    item lines above it. A larger gap usually means the lines above are not its items (statement layout), not an
    arithmetic slip, so it is not reported."""
    out = []
    by_element = defaultdict(list)
    for row in rows:
        by_element[get(row["element"], "element_id")].append(row)
    for group in by_element.values():
        items = []
        for row in group:
            if not TOTAL.search(row["label"]):
                items.append(row)
                continue
            same = [r for r in items if len(r["values"]) == len(row["values"])]
            if len(same) >= 2:
                for col, stated in enumerate(row["values"]):
                    computed = round(sum(r["values"][col] for r in same), 2)
                    off = abs(computed - stated)
                    if max(0.01, 0.001 * abs(stated)) < off <= 0.1 * abs(stated):
                        out.append({"kind": "subtotal", "stated": row["raw"][col], "computed": _show(computed),
                                    "pages": [row["page"]], "labels": [_short(row["label"], 6)],
                                    "rows": same + [row], "off": off / abs(stated)})
            items = []
    return sorted(out, key=lambda f: f["off"])[:MAX_SUBTOTALS]


def check_document(store, doc_id):
    """All findings, or none when nothing disagrees: matching figures alone do not answer a consistency question,
    so the normal pipeline answers it instead. Running headers and footers are left out (they repeat on every page)."""
    pages = store.nonblank_pages(doc_id)
    rows = _rows(store.elements_for_pages(doc_id, pages))
    problems = _conflicts(rows) + _differences(rows) + _subtotals(rows)
    return _agrees(rows) + problems if problems else []


def _sentence(f):
    if f["kind"] == "agrees":
        named = f" (as {', '.join(f['labels'])})" if f["labels"] else ""
        return f"{f['figure']} is stated the same on pages {_pages(f['pages'])}{named}."
    if f["kind"] == "conflict":
        pairs = "; ".join(f"{v} on page {p}" for v, p in zip(f["values"], f["pages"]))
        return f"{f['figure']} is paired with different prior-period figures: {pairs}."
    label = f["labels"][0] if f["labels"] and f["labels"][0] else "a row"
    if f["kind"] == "difference":
        a, b = f["operands"]
        return (f"On page {f['pages'][0]}, {label} shows a difference of {f['stated']}, "
                f"but {b} and {a} differ by {f['computed']}.")
    return f"On page {f['pages'][0]}, {label} is stated as {f['stated']}, but its items add up to {f['computed']}."


SECTIONS = {"agrees": "Figures that agree across the document", "conflict": "Figures that do not agree",
            "difference": "Arithmetic that does not add up", "subtotal": "Arithmetic that does not add up"}


def consistency_answer(store, plan, findings):
    """Evidence and a draft whose every claim is a code-checked finding quoting its exact source lines."""
    aspect_ids = [a.aspect_id for a in plan.aspects]
    evidence, index, claims = [], {}, []
    for f in findings:
        eids = []
        for row in f["rows"]:
            key = get(row["element"], "element_id")
            if key not in index:
                evidence.append(Evidence(row["element"], aspect_ids, "whole-document figure check", "code"))
                index[key] = f"E{len(evidence)}"
            eids.append(index[key])
        eids = list(dict.fromkeys(eids))
        quotes = [{"evidence_id": index[get(r["element"], "element_id")], "quote": r["line"]} for r in f["rows"]]
        claims.append(Claim(f"c{len(claims) + 1}", _sentence(f), eids, aspect_ids, quotes, verification="computed",
                            section=SECTIONS[f["kind"]]))
    numbered = {f"E{i + 1}": ev for i, ev in enumerate(evidence)}
    return numbered, AnswerDraft(claims, "answered" if claims else "no_answer", list(plan.limitations))
