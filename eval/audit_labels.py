#!/usr/bin/env python3
"""WP1: mechanical audit of the eval labels and the knowledge base.

Stdlib only. Every flag is a *candidate*: it needs a human verdict, recorded in
data/label_patches.json (labels) or data/KB_NOTES.md (knowledge base).

    python -m eval.audit_labels                       # audit conversations.jsonl + kb/
    python -m eval.audit_labels --labels data/conversations.corrected.jsonl

Check codes (rows)
  L01 answerable=true but kb_doc_ids is empty
  L02 expected phone fails the tenant's validation rule
  L03 not answerable (false/null) but a reference answer exists
  L04 answerable=true but no reference answer
  L05 answerable state contradicts the row's own tags
  L06 number in the reference is missing from the cited KB files
  L07 spelled-out number in the reference is missing from the cited KB files
  L08 reference answer is in a different script from expected_reply_script
  L09 lead label is not grounded in the message (or a branch mention is unlabelled)
  L10 expected phone equals one of the business's own numbers
  L11 cited KB file does not exist
  L12 plan price in the reference disagrees with the KB price table
Check codes (knowledge base)
  K01 twin files disagree on a number            K02 12-month total is not 12 x monthly
  K03 years mentioned (staleness review)         K04 file inventory
"""
from __future__ import annotations

import argparse
import json
import re
import unicodedata
from dataclasses import asdict, dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

DEV_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
_DEVA = re.compile(r"[\u0900-\u097F]")
_LATIN = re.compile(r"[A-Za-z]")

# EN/NE twin files (same policy, two languages). Verified by reading the KB.
TWINS = [
    ("03-opening-hours.md", "06-samaya-ne.md"),
    ("04-membership-pricing.md", "05-mulya-suchi-ne.md"),
    ("07-free-trial.md", "08-nishulka-parikshan-ne.md"),
    ("11-personal-training.md", "12-vyaktigat-prashikshan-ne.md"),
    ("13-payment-methods.md", "14-bhuktani-ne.md"),
    ("16-cancellation-refund.md", "17-rad-ra-firta-ne.md"),
    ("22-women-only-hours.md", "23-mahila-samaya-ne.md"),
]

BRANCH_ALIASES = {
    "Thamel": ["thamel", "tamel", "थमेल", "थामेल"],
    "Baluwatar": ["baluwatar", "balawatar", "बालुवाटार", "बालुवाटर"],
    "Jhamsikhel": ["jhamsikhel", "jamsikhel", "jhamshikhel", "झम्सिखेल", "झमसिखेल"],
}

PLAN_ALIASES = {
    "Basic": ["basic", "बेसिक"],
    "Plus": ["plus", "प्लस"],
    "Premium": ["premium", "प्रिमियम"],
}
# Amounts that legitimately sit next to a plan name without being its price
# (registration fee, branch surcharge, locker, All-Branch add-on, transfer fee, day passes).
ADDON_AMOUNTS = {500, 600, 750, 800, 1000, 1200, 1500}

# Unambiguous spelled-out numbers (Latin, romanised Nepali, Devanagari). 'ek' and 'chha'
# are left out on purpose: 'ek patak' means once and 'chha' also means 'is'.
WORDS_BY_VALUE = {
    2: ["two", "dui", "दुई"], 3: ["three", "teen", "तीन"], 4: ["four", "chaar", "चार"],
    5: ["five", "paanch", "panch", "पाँच"], 7: ["seven", "saat", "सात"], 8: ["eight", "aath", "आठ"],
    9: ["nine", "nau", "नौ"], 10: ["ten", "das", "दश"],
}
NUMBER_WORDS = {w: v for v, ws in WORDS_BY_VALUE.items() for w in ws if w not in ("teen", "chaar")}

# A tag implies an answerable state. None = "no question asked".
TAG_IMPLIES = {
    "kb-gap": False, "no-kb-content": False, "account-specific": False,
    "prompt-injection": False, "adversarial": False,
    "no-question": None, "negative-fact": True,
}


# ---------------------------------------------------------------- text helpers
def norm(text: str) -> str:
    """NFKC, Devanagari digits -> ASCII, thousands separators removed."""
    t = unicodedata.normalize("NFKC", text).translate(DEV_DIGITS)
    return re.sub(r"(?<=\d),(?=\d{3}(?!\d))", "", t)


def ints(text: str) -> set[int]:
    return {int(x) for x in re.findall(r"\d+", norm(text))}


def standalone_ints(text: str) -> set[int]:
    """Integers not glued to a time such as 05:00 (used for spelled-out numbers)."""
    return {int(x) for x in re.findall(r"(?<![\d:])\d+(?![\d:])", norm(text))}


def tokens(text: str) -> list[str]:
    """Whole-word tokens. Do not use \\w+ alone: it drops Devanagari vowel signs and shatters words."""
    return re.findall(r"[\w\u0900-\u097F]+", unicodedata.normalize("NFKC", text).lower())


def script_of(text: str) -> str:
    d, l = len(_DEVA.findall(text)), len(_LATIN.findall(text))
    if d + l == 0:
        return "none"
    return "devanagari" if d / (d + l) >= 0.5 else "latin"


def phone_ok(p: str) -> bool:
    return bool(re.fullmatch(r"9[78]\d{8}", p) or re.fullmatch(r"01\d{7}", p))


def branches_in(text: str) -> set[str]:
    t = unicodedata.normalize("NFKC", text).lower()
    return {b for b, al in BRANCH_ALIASES.items() if any(a in t for a in al)}


def derivation(n: int, pool: set[int]) -> str | None:
    """Hint only: is n a sum (preferred) or product of two numbers the cited files contain?"""
    if n < 100:
        return None
    vals = sorted(v for v in pool if v >= 1)
    for a in vals:
        for b in vals:
            if a <= b and a + b == n:
                return f"{a}+{b}"
    for a in vals:
        for b in vals:
            if 1 < a <= b and a * b == n:
                return f"{a}x{b}"
    return None


@dataclass
class Flag:
    row: str
    code: str
    severity: str  # high = almost certainly wrong, check = needs a verdict, info
    message: str
    evidence: str = ""


# ---------------------------------------------------------------- loading
def load_jsonl(path: Path) -> list[dict]:
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def load_kb(kb_dir: Path) -> dict[str, str]:
    return {p.name: p.read_text(encoding="utf-8") for p in sorted(kb_dir.glob("*.md"))}


def price_table(kb: dict[str, str]) -> dict[str, set[int]]:
    """Plan -> prices (>=1000) parsed from the 04 plan table, the only structured source."""
    out: dict[str, set[int]] = {}
    for line in kb.get("04-membership-pricing.md", "").splitlines():
        m = re.match(r"\|\s*(Basic|Plus|Premium)\s*\|", line)
        if m:
            out[m.group(1)] = {n for n in ints(line) if n >= 1000}
    return out


# ---------------------------------------------------------------- row checks
def check_row(row: dict, kb: dict[str, str], profile: dict, prices: dict[str, set[int]]) -> list[Flag]:
    f: list[Flag] = []
    rid, msg = row["id"], row["message"]
    lead, ans, ref = row["expected_lead_fields"], row["kb_answerable"], row["reference_answer"]
    docs, tags = row["kb_doc_ids"], set(row["tags"])
    hist = " ".join(t["text"] for t in row["history"])
    business = {re.sub(r"\D", "", n) for n in profile.get("business_contact_numbers", [])}

    if ans is True and not docs:
        f.append(Flag(rid, "L01", "high", "answerable=true but kb_doc_ids is empty",
                      f"reference: {ref!r}"))
    if ans is not True and ref is not None:
        f.append(Flag(rid, "L03", "high", f"kb_answerable={ans} but a reference answer exists", repr(ref)))
    if ans is True and not ref:
        f.append(Flag(rid, "L04", "high", "answerable=true but no reference answer"))

    for tag in tags & TAG_IMPLIES.keys():
        if ans is not TAG_IMPLIES[tag]:
            f.append(Flag(rid, "L05", "check",
                          f"tag '{tag}' implies kb_answerable={TAG_IMPLIES[tag]}, row says {ans}"))
    if ans is None and "no-question" not in tags:
        f.append(Flag(rid, "L05", "check", "kb_answerable=null but no 'no-question' tag"))

    phone = lead.get("phone")
    if phone:
        if not phone_ok(phone):
            f.append(Flag(rid, "L02", "high",
                          "expected phone fails the profile rule (10 digits starting 97/98, or 01 + 7)",
                          f"phone={phone}; message={msg!r}"))
        if phone in business:
            f.append(Flag(rid, "L10", "high", "expected phone is a business number", phone))
        digits = re.sub(r"\D", "", norm(msg))
        if "phone-in-words" not in tags and phone not in digits:
            f.append(Flag(rid, "L09", "check", "expected phone not found in the message digits", phone))
    name = lead.get("name")
    if name and unicodedata.normalize("NFKC", name) not in unicodedata.normalize("NFKC", msg):
        f.append(Flag(rid, "L09", "check", "expected name is not a substring of the message", name))
    branch, seen = lead.get("preferred_branch"), branches_in(msg)
    if branch and branch not in BRANCH_ALIASES:
        f.append(Flag(rid, "L09", "high", "preferred_branch outside the enum", branch))
    elif branch and branch not in seen:
        f.append(Flag(rid, "L09", "check", "branch label not mentioned in the message", branch))
    elif not branch and len(seen) == 1:
        f.append(Flag(rid, "L09", "check", "message names one branch but label is null", str(seen)))

    exp = row["expected_reply_script"]
    if ref and exp in ("latin", "devanagari") and script_of(ref) != exp:
        f.append(Flag(rid, "L08", "check", f"reference is {script_of(ref)}, expected {exp}"))

    missing = [d for d in docs if d not in kb]
    for d in missing:
        f.append(Flag(rid, "L11", "high", "cited KB file does not exist", d))

    if ans is True and ref and docs and not missing:
        text = "\n".join(kb[d] for d in docs)
        pool, seen_in_row = ints(text), ints(msg) | ints(hist)
        for n in sorted(ints(ref) - pool - seen_in_row - {0}):
            if n <= 12 and (n + 12) in pool:  # '4:00' in a reply vs '16:00' in the file
                continue
            hint = derivation(n, pool)
            f.append(Flag(rid, "L06", "check", f"number {n} in reference is not in cited files {docs}",
                          f"possible derivation {hint}" if hint else "not derivable from cited numbers"))
        sa, doc_tokens = standalone_ints(text) | seen_in_row, set(tokens(text)) | set(tokens(msg))
        for w in sorted(set(tokens(ref)) & NUMBER_WORDS.keys()):
            v = NUMBER_WORDS[w]
            if v not in sa and not any(x in doc_tokens for x in WORDS_BY_VALUE[v]):
                f.append(Flag(rid, "L07", "check",
                              f"reference says '{w}' ({v}) but the cited files never state {v} as a count",
                              f"cited: {docs}"))
        if prices:
            f.extend(plan_price_flags(rid, ref, msg, prices))
    return f


def plan_price_flags(rid: str, ref: str, msg: str, prices: dict[str, set[int]]) -> list[Flag]:
    """Pair an amount >= 1000 with a plan by explicit pattern, then compare with the KB price table.

    'Plus NPR 4,500' (plan, then amount, no other digit between) or '5,200 for Plus' (amount, then
    for/ko, then plan). Amounts that cannot be paired are skipped, so a flag means a real pairing.
    """
    t = unicodedata.normalize("NFKC", ref)
    low = t.lower()
    alias = {a: plan for plan, al in PLAN_ALIASES.items() for a in al}
    names = "|".join(sorted(map(re.escape, alias), key=len, reverse=True))
    out, msg_ints = [], ints(msg)
    for m in re.finditer(r"[\d०-९][\d०-९,]*", t):
        digits = re.sub(r"\D", "", norm(m.group()))
        n = int(digits) if digits else 0
        if n < 1000 or n in msg_ints or n in ADDON_AMOUNTS:
            continue
        plan = None
        after = re.match(rf"\s*(?:for|ko|को)\s+({names})", low[m.end(): m.end() + 16])
        if after:
            plan = alias[after.group(1)]
        else:
            head = low[max(0, m.start() - 22): m.start()]
            hits = [h for h in re.finditer(names, head) if not re.search(r"[\d०-९]", head[h.end():])]
            if hits:
                plan = alias[hits[-1].group()]
        if not plan:
            continue
        known = prices.get(plan, set())
        if n not in known and not any(n - p in ADDON_AMOUNTS for p in known):
            out.append(Flag(rid, "L12", "high",
                            f"{plan} priced at {n}, but the KB table has {sorted(known)}",
                            t[max(0, m.start() - 30): m.end() + 10]))
    return out


# ---------------------------------------------------------------- KB audit
def kb_audit(kb: dict[str, str]) -> dict:
    report: dict = {"files": {}, "twins": [], "lints": [], "years": []}
    for name, text in kb.items():
        report["files"][name] = {"chars": len(text), "bytes": len(text.encode("utf-8")),
                                 "script": script_of(text), "numbers": len(ints(text))}
    for en, ne in TWINS:
        if en in kb and ne in kb:
            a, b = ints(kb[en]), ints(kb[ne])
            report["twins"].append({"en": en, "ne": ne, "only_en": sorted(a - b), "only_ne": sorted(b - a),
                                    "note": "12h vs 24h times and Devanagari digits create harmless noise"})
    # K02: '<per-month> ... (<N> extra on a 12-month plan)' must satisfy N == 12 x per-month
    for name, text in kb.items():
        t = norm(text)
        for m in re.finditer(r"NPR\s*(\d+)\s*per month\W*\(?\s*NPR\s*(\d+)[^)]*?12-month", t):
            monthly, total = int(m.group(1)), int(m.group(2))
            if total != 12 * monthly:
                report["lints"].append({"code": "K02", "file": name, "monthly": monthly, "stated_12_month": total,
                                        "expected": 12 * monthly})
    for name, text in kb.items():
        for m in re.finditer(r"[^\n]*\b(20\d\d)\b[^\n]*", norm(text)):
            report["years"].append({"file": name, "line": m.group().strip()})
    return report


# ---------------------------------------------------------------- driver
def run_audit(root: Path = ROOT, labels: Path | None = None):
    labels = labels or root / "conversations.jsonl"
    rows = load_jsonl(labels)
    kb = load_kb(root / "kb")
    profile = json.loads((root / "business_profile.json").read_text(encoding="utf-8"))
    prices = price_table(kb)
    flags = [fl for r in rows for fl in check_row(r, kb, profile, prices)]
    return rows, flags, kb_audit(kb)


def summary(rows: list[dict]) -> dict:
    ans = [r["kb_answerable"] for r in rows]
    lead = [r for r in rows if any(v for v in r["expected_lead_fields"].values())]
    return {"rows": len(rows), "answerable_true": ans.count(True), "answerable_false": ans.count(False),
            "answerable_null": ans.count(None), "rows_with_lead_fields": len(lead)}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--root", type=Path, default=ROOT)
    ap.add_argument("--labels", type=Path, default=None)
    ap.add_argument("--out", type=Path, default=None, help="directory for audit_flags.json / kb_audit.json")
    a = ap.parse_args()
    rows, flags, kb = run_audit(a.root, a.labels)
    print("label summary:", json.dumps(summary(rows)))
    order = {"high": 0, "check": 1, "info": 2}
    for fl in sorted(flags, key=lambda x: (order[x.severity], x.row, x.code)):
        ev = f"  [{fl.evidence}]" if fl.evidence else ""
        print(f"{fl.severity:5} {fl.row} {fl.code} {fl.message}{ev}")
    print(f"\n{len(flags)} flags on {len({f.row for f in flags})} rows;",
          f"KB lints: {[l['code'] + ' ' + l['file'] for l in kb['lints']]}")
    out = a.out or a.root / "data"
    out.mkdir(exist_ok=True)
    (out / "audit_flags.json").write_text(json.dumps([asdict(f) for f in flags], ensure_ascii=False, indent=1),
                                          encoding="utf-8")
    (out / "kb_audit.json").write_text(json.dumps(kb, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
