"""WP1 tests: the audit must keep finding what we know is wrong, and the corrected labels must be clean."""
import json
import re

from eval.apply_label_patches import apply_patch
from eval.audit_labels import ROOT, load_jsonl, norm, phone_ok, run_audit, summary, tokens

CORRECTED = ROOT / "data/conversations.corrected.jsonl"
HOLDOUT = ROOT / "data/holdout_synthetic.jsonl"


def flagset(flags):
    return {(f.row, f.code) for f in flags}


def test_original_label_counts_match_the_readme():
    rows, _, _ = run_audit()
    s = summary(rows)
    assert (s["answerable_true"], s["answerable_false"], s["answerable_null"]) == (41, 13, 6)
    assert s["rows_with_lead_fields"] == 21


def test_audit_rediscovers_the_known_label_errors():
    _, flags, _ = run_audit()
    found = flagset(flags)
    assert ("c030", "L01") in found   # answerable with no doc ids
    assert ("c030", "L05") in found   # account-specific tag vs answerable=true
    assert ("c009", "L02") in found   # order id is not a Nepali mobile number
    assert ("c041", "L12") in found   # Plus priced 4,500, table says 5,200
    assert ("c059", "L07") in found   # 'paanch' (five) is not in file 03
    assert ("c016", "L06") in found   # registration fee quoted but file 04 not cited


def test_price_pairing_does_not_flag_correct_references():
    _, flags, _ = run_audit()
    wrong = [f for f in flags if f.code == "L12" and f.row != "c041"]
    assert wrong == [], wrong   # c001 and c021 list prices in different word orders


def test_kb_lint_finds_the_surcharge_arithmetic_error():
    _, _, kb = run_audit()
    lint = [l for l in kb["lints"] if l["code"] == "K02"]
    assert lint and lint[0]["stated_12_month"] == 5500 and lint[0]["expected"] == 6000


def test_corrected_labels_counts_and_no_unresolved_flags():
    rows, flags, _ = run_audit(ROOT, CORRECTED)
    s = summary(rows)
    assert (s["answerable_true"], s["answerable_false"], s["answerable_null"]) == (40, 14, 6)
    assert s["rows_with_lead_fields"] == 20
    cfg = json.loads((ROOT / "data/label_patches.json").read_text(encoding="utf-8"))
    accepted = {(a["row"], a["code"]) for a in cfg["accepted_flags"]}
    assert flagset(flags) <= accepted


def test_original_file_is_untouched_by_patching():
    original = load_jsonl(ROOT / "conversations.jsonl")
    assert not any("audit" in r for r in original)


def test_a_stale_patch_fails_loudly():
    row = {"id": "x", "kb_answerable": True}
    try:
        apply_patch(row, {"id": "x", "path": "kb_answerable", "op": "set", "old": False, "new": True})
    except AssertionError:
        return
    raise AssertionError("patch applied against a value it did not expect")


def test_holdout_is_internally_consistent_and_marked_synthetic():
    rows, flags, _ = run_audit(ROOT, HOLDOUT)
    assert len(rows) == 20 and all(r["synthetic"] for r in rows)
    assert flags == []


def test_corrected_differs_from_original_only_on_patched_rows():
    original = {r["id"]: r for r in load_jsonl(ROOT / "conversations.jsonl")}
    cfg = json.loads((ROOT / "data/label_patches.json").read_text(encoding="utf-8"))
    patched = {p["id"] for p in cfg["patches"]}
    for r in load_jsonl(CORRECTED):
        if r["id"] in patched:
            assert r.get("audit"), r["id"]            # every change records why
            assert r != original[r["id"]], r["id"]
        else:
            assert r == original[r["id"]], r["id"]    # untouched rows are byte-for-byte equal


def test_phone_rule_matches_the_tenant_profile():
    assert phone_ok("9841234567") and phone_ok("9701234567") and phone_ok("014512300")
    assert not phone_ok("7781920334") and not phone_ok("1234567890") and not phone_ok("9641234567")


def test_devanagari_tokenisation_keeps_whole_words():
    s = "सौना कुन शाखामा छ"
    assert tokens(s) == ["सौना", "कुन", "शाखामा", "छ"]
    # The baseline's \w+ drops vowel signs and returns single consonants. This pins that finding.
    assert re.findall(r"\w+", s) == ["स", "न", "क", "न", "श", "ख", "म", "छ"]


def test_number_normalisation_handles_devanagari_digits_and_separators():
    assert norm("रु. ३,५००") == "रु. 3500"
    assert norm("NPR 75,000") == "NPR 75000"
