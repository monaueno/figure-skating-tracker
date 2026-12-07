"""Level rules: turn detected features into a level with an explanation.

Settings come from the rule_parameters table for a rule version, so changing a
rule means a new rule version, not a code change. The counting follows the ISU
2026-27 handbook: the level is the number of valid features (max 4), Level 4
needs a qualifying feature, and at most 2 difficult variations count per spin.
Only features with level_features.detection set are checked; the rest are
listed as "not checked" in every explanation.

Assisted mode adds features the coach confirmed: anything the system can't
check, difficult variations of a type it doesn't recognize, and borderline
calls the coach settled. Detectable features are never taken from the coach
outright: the system has to measure them.
"""


def load_rules(conn, rule_version):
    params = dict(conn.execute(
        "select name, value from rule_parameters where rule_version = %s", (rule_version,)).fetchall())
    if not params:
        raise ValueError(f"No rule parameters for {rule_version}")
    features = conn.execute(
        "select code, name, detection, qualifies_for_level_4 from level_features order by display_order"
    ).fetchall()
    return {
        "version": rule_version,
        "params": params,
        "names": {code: name for code, name, _, _ in features},
        "not_checked": [name for code, name, detection, _ in features if detection is None],
        "uncheckable": {code for code, _, detection, _ in features if detection is None},
        "qualifiers": {code for code, _, _, q in features if q},
    }


def status(revs, threshold, margin):
    """'counted', 'borderline' or 'short' for a hold of `revs` revolutions."""
    if revs is None:
        return "short"
    if revs >= threshold + margin:
        return "counted"
    if revs >= threshold - margin:
        return "borderline"
    return "short"


def level_from(features, rules):
    p = rules["params"]
    # Only so many difficult variations count in one spin.
    dv = sum(f == "difficult_variation" for f in features)
    n = len(features) - dv + min(dv, int(p["max_difficult_variations"]))
    level = min(n, int(p["max_level"]))
    if level == int(p["max_level"]) and not any(f in rules["qualifiers"] for f in features):
        level = int(p["max_level_without_qualifier"])
    return level


def judge(segments, raised_holds, rules, confirmed=None):
    """segments: [(position, start, end, revolutions)] from position_segments.
    raised_holds: [(start, end, revolutions)] from positions.raised_leg_holds.
    confirmed: {feature_code: count} the coach marked, for an assisted
    prediction; None for a fully automatic one.
    Returns (predicted_level, explanation dict)."""
    p = rules["params"]
    margin = p["borderline_margin"]
    need = p["min_revs_in_position"]
    names = rules["names"]
    counted, borderline, short = [], [], []

    def frames(a, b):
        return f"frames {a}-{b}"

    # Validity: a spin needs a basic position held long enough.
    best_position = max((r or 0 for _, _, _, r in segments), default=0)
    valid = status(best_position, need, margin)

    # Difficult variation: raised leg. One category, so it counts once per spin.
    if raised_holds:
        a, b, revs = max(raised_holds, key=lambda h: h[2] or 0)
        evidence = f"raised free leg above the head, {frames(a, b)}, held {revs:.1f} revolutions"
        st = status(revs, need, margin)
        if st == "counted":
            counted.append(("difficult_variation", evidence))
        elif st == "borderline":
            borderline.append(("difficult_variation", evidence + f" (needs {need:g})"))
        elif revs and revs >= 1:
            short.append(("difficult_variation", evidence + f": not held {need:g} revolutions"))

    # At least 8 revolutions in one camel segment or one raised-leg hold.
    candidates = [(f"camel, {frames(a, b)}", r) for pos, a, b, r in segments if pos == "camel" and r]
    candidates += [(f"raised-leg variation, {frames(a, b)}", r) for a, b, r in raised_holds if r]
    if candidates:
        where, revs = max(candidates, key=lambda c: c[1])
        st = status(revs, p["eight_revs"], margin)
        evidence = f"{where}, {revs:.1f} revolutions"
        if st == "counted":
            counted.append(("eight_revolutions", evidence))
        elif st == "borderline":
            borderline.append(("eight_revolutions", evidence + f" (needs {p['eight_revs']:g})"))

    if confirmed is not None:
        coach = "confirmed by the coach"
        # Borderline calls the coach settled count.
        for code, evidence in list(borderline):
            if confirmed.get(code, 0) > 0:
                borderline.remove((code, evidence))
                counted.append((code, f"{evidence}: {coach}"))
        # Difficult variations of types the system doesn't recognize.
        detected_dv = sum(c == "difficult_variation" for c, _ in counted)
        for _ in range(max(0, confirmed.get("difficult_variation", 0) - detected_dv)):
            counted.append(("difficult_variation", f"a variation the system doesn't recognize, {coach}"))
        # Features the system can't check at all.
        for code, count in confirmed.items():
            if code in rules["uncheckable"]:
                counted.extend((code, coach) for _ in range(count))

    if valid == "short":
        level, level_if = 0, 0
        summary = f"No level: no basic position was held {need:g} revolutions."
    else:
        codes = [c for c, _ in counted]
        level = level_from(codes, rules)
        level_if = level_from(codes + [c for c, _ in borderline], rules)
        found = "; ".join(f"{names[c].lower()}: {e}" for c, e in counted) or "no checkable features found"
        if confirmed is not None:
            found = "Assisted. " + found
        summary = f"{'Base' if level == 0 else f'Level {level}'}: {found}."
        if borderline:
            summary += f" Borderline: {'; '.join(f'{names[c].lower()}: {e}' for c, e in borderline)}" \
                       f" (Level {level_if} if it counts)." if level_if != level else ""
        if valid == "borderline":
            summary += f" The longest basic position was only {best_position:.1f} revolutions (borderline)."

    explanation = {
        "summary": summary,
        "rule_version": rules["version"],
        "assisted": confirmed is not None,
        "valid": valid != "short",
        "counted": [{"feature": c, "name": names[c], "evidence": e} for c, e in counted],
        "borderline": [{"feature": c, "name": names[c], "evidence": e} for c, e in borderline],
        "not_counted": [{"feature": c, "name": names[c], "evidence": e} for c, e in short],
        "positions": [{"position": pos, "frames": f"{a}-{b}", "revolutions": r} for pos, a, b, r in segments],
        "not_checked": rules["not_checked"],
        "level_if_borderline_counts": level_if,
    }
    if level_if >= int(p["max_level_without_qualifier"]) and not rules["qualifiers"] & {c for c, _ in counted + borderline}:
        explanation["cap"] = "Level 4 needs a qualifying feature (exit, edge, both directions, speed, flying entry or windmills); none of these is checked yet."
    return level, explanation
