"""Score the user's 20 blind labels against the model AND against the
assistant's gold labels (inter-annotator agreement)."""

import json
import sys
from pathlib import Path

sys.path.insert(0, ".")
from src.evaluate import DROP_EVENTS, KEEP_EVENTS, kappa, prf  # noqa: E402

model_rows = {r["id"]: r for r in map(json.loads, open("data/labeled/extracted.jsonl", encoding="utf-8"))}
user = json.loads(Path("eval/hand_labels_user.json").read_text(encoding="utf-8"))["labels"]
mine = json.loads(Path("eval/hand_labels.json").read_text(encoding="utf-8"))["labels"]
ids = [i for i in user if i in model_rows]


def binary(ev):
    return "drop" if ev in DROP_EVENTS else "keep" if ev in KEEP_EVENTS else "na"


def compare(name, gold: dict, pred: dict, out_name: str) -> None:
    et, ep, bt, bp, ft, fp_ = [], [], [], [], [], []
    tp = fp = fn = 0
    tp_na = fp_na = fn_na = 0
    for i in ids:
        g, m = gold[i], pred[i]
        et.append(g["event"])
        ep.append(m["event"])
        if binary(g["event"]) != "na" and binary(m["event"]) != "na":
            bt.append(binary(g["event"]))
            bp.append(binary(m["event"]))
        gt, mt = set(g.get("barrier_tags", [])), set(m.get("barrier_tags", []))
        tp += len(gt & mt); fp += len(mt - gt); fn += len(gt - mt)
        if g["event"] != "not_applicable" and m["event"] != "not_applicable":
            tp_na += len(gt & mt); fp_na += len(mt - gt); fn_na += len(gt - mt)
        ft.append(bool(g.get("product_friction")))
        fp_.append(bool(m.get("product_friction")))

    tb = sum(1 for t, p in zip(bt, bp) if t == p == "drop")
    fb = sum(1 for t, p in zip(bt, bp) if t != "drop" and p == "drop")
    nb = sum(1 for t, p in zip(bt, bp) if t == "drop" and p != "drop")
    metrics = {
        "reference": name, "n": len(ids),
        "event_accuracy": round(sum(1 for a, b in zip(et, ep) if a == b) / len(ids), 3),
        "event_kappa": round(kappa(et, ep), 3),
        "drop_vs_keep": {"n": len(bt), **prf(tb, fb, nb)},
        "tags_micro_all_rows": prf(tp, fp, fn),
        "tags_micro_non_na_only": prf(tp_na, fp_na, fn_na),
        "friction_accuracy": round(sum(1 for a, b in zip(ft, fp_) if a == b) / len(ids), 3),
        "friction_kappa": round(kappa([str(x) for x in ft], [str(x) for x in fp_]), 3),
    }
    Path(f"eval/{out_name}").write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    print(f"== {name} ==")
    print(json.dumps(metrics, indent=2), "\n")


# gold = user labels in both comparisons
compare("user vs model", user, model_rows, "metrics_user_vs_model.json")
compare("user vs assistant gold", user, mine, "metrics_user_vs_assistant.json")

print("per-row event: user | model | assistant")
for i in ids:
    flag = "" if user[i]["event"] == model_rows[i]["event"] == mine[i]["event"] else "  <-- differs"
    print(f"  {i[:8]}  {user[i]['event']:14} {model_rows[i]['event']:14} {mine[i]['event']:14}{flag}")
