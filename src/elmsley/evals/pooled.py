"""`elms eval pooled`: read many saved result files together.

One results file answers "how did this model do on this run". Pooled, the
files answer questions no single file can:

- **How big is the sample really?** A model that decodes greedily gives the
  same trace on every repeat, so three runs of 26 cases are 26 observations,
  not 78. Each case is counted once here (its mean over that file's runs),
  and the interval is a Wilson interval on the case count.
- **Do repeats agree?** The share of cases whose runs all passed or all
  failed, per file.
- **Which cases carry information?** A case every configuration passes, or
  every one fails, cannot separate models. Discrimination is the correlation
  between a configuration passing the case and its score on the other cases.
- **Is a gap between two configurations real?** On the cases both ran, an
  exact two-sided McNemar test on the cases where only one of them passed.
- **Does wording matter?** With reworded variants (`elms eval --variants`),
  the pass rate for each kind of rewording, and the share of cases that pass
  in every wording, not only the original one.
- **How do runs fail?** Failed checks by name, across every run.

Files are grouped by their folder under evals/results and their model, so the
same model run on different code shows up as separate rows. Different folders
may also mean different case versions: compare rows within a folder first.
`--merge` joins every file of one model into one row, for a run that was saved
one file per case.

The reworded variants of one case are not independent observations: a model
that misreads a case tends to misread every wording of it. Wherever variants
ran, intervals therefore resample original cases together with all their
wordings (a cluster bootstrap), not single case ids.
"""

from __future__ import annotations

import math
import os
import random
import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from elmsley.evals.cases import VARIANT_SEP


@dataclass
class Config:
    """One results file: a model on one version of the code and cases."""

    label: str
    model: str
    group: str
    git_sha: str
    repeat: int
    # case id -> pass/fail of each run
    runs: dict[str, list[bool]] = field(default_factory=dict)
    latencies: list[float] = field(default_factory=list)
    failed_checks: Counter[str] = field(default_factory=Counter)

    @property
    def case_rates(self) -> dict[str, float]:
        return {c: sum(v) / len(v) for c, v in self.runs.items()}

    @property
    def score(self) -> float:
        rates = self.case_rates
        return sum(rates.values()) / len(rates) if rates else 0.0

    @property
    def agreement(self) -> float | None:
        """Share of cases whose runs all agree; None with one run per case."""
        multi = [v for v in self.runs.values() if len(v) > 1]
        if not multi:
            return None
        return sum(all(v) or not any(v) for v in multi) / len(multi)


def _short_model(model: str) -> str:
    return model.split("/")[-1]


def load_configs(reports: list[tuple[Path, dict[str, Any]]], root: Path | None = None,
                 ) -> list[Config]:
    configs = []
    for path, rep in reports:
        if rep.get("kind") == "judge" or "results" not in rep:
            continue
        try:
            group = str(path.parent.relative_to(root)) if root else path.parent.name
        except ValueError:
            group = path.parent.name
        model = _short_model(rep["model"])
        cfg = Config(label=f"{model} · {group}", model=model, group=group,
                     git_sha=(rep.get("git_sha") or "")[:7], repeat=rep.get("repeat", 1))
        for r in rep["results"]:
            cfg.runs.setdefault(r["case_id"], []).append(bool(r["passed"]))
            if r.get("latency_s") is not None:
                cfg.latencies.append(r["latency_s"])
            for c in r.get("checks", []):
                if not c["passed"]:
                    cfg.failed_checks[c["name"].split(":", 1)[0]] += 1
            if r.get("error"):
                cfg.failed_checks["error"] += 1
        configs.append(cfg)
    return configs


def wilson(k: float, n: int, z: float = 1.96) -> tuple[float, float]:
    if n == 0:
        return (0.0, 1.0)
    p = k / n
    den = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / den
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / den
    return (max(0.0, centre - half), min(1.0, centre + half))


def merge_configs(configs: list[Config]) -> list[Config]:
    """Join every row of one model into one row, for runs saved one file per case.

    Rows are keyed on the short model name (the part after the last "/"), so
    two models with the same short name from different publishers would be
    joined: merge only the files of one run.

    Raises ValueError if two of the files share a case id, since merging would
    then count that case twice.
    """
    merged: dict[str, Config] = {}
    for cfg in configs:
        if cfg.model not in merged:
            merged[cfg.model] = Config(label=cfg.model, model=cfg.model, group=cfg.group,
                                       git_sha=cfg.git_sha, repeat=cfg.repeat)
        m = merged[cfg.model]
        if dup := sorted(set(m.runs) & set(cfg.runs)):
            raise ValueError(f"{cfg.model}: case ids in more than one file: {', '.join(dup)}")
        m.runs.update(cfg.runs)
        m.latencies.extend(cfg.latencies)
        m.failed_checks.update(cfg.failed_checks)
        m.repeat = max(m.repeat, cfg.repeat)
        if m.git_sha != cfg.git_sha:
            m.git_sha = "several"
        m.group = os.path.commonpath([m.group, cfg.group]) or "several"
    for m in merged.values():
        m.label = f"{m.model} · {m.group}"
    return list(merged.values())


def cluster_interval(clusters: list[list[float]], reps: int = 10_000, seed: int = 0,
                     ) -> tuple[float, float]:
    """95% percentile bootstrap interval for a mean over clustered observations.

    Each cluster is one original case with the values of all its wordings; the
    bootstrap resamples whole clusters and recomputes the mean over every value
    drawn, so the wordings of one case move together. Fixed seed, so the output
    is reproducible for a given cluster order; callers pass clusters sorted by
    case id. When every value is the same the bootstrap has no spread; for
    all-0 or all-1 values that is reported as a Wilson interval on the number
    of clusters. With few clusters the percentile bootstrap is optimistic near
    0% and 100%: one failed wording among 32 otherwise perfect cases gives a
    narrower interval than 32 perfect cases. Read it with that in mind.
    """
    clusters = [c for c in clusters if c]
    n = len(clusters)
    if n == 0:
        return (0.0, 1.0)
    flat = {v for c in clusters for v in c}
    if len(flat) == 1:
        v = flat.pop()
        return wilson(v * n, n) if v in (0.0, 1.0) else (v, v)
    sums = [sum(c) for c in clusters]
    sizes = [len(c) for c in clusters]
    rng = random.Random(seed)
    means = []
    for _ in range(reps):
        idx = [rng.randrange(n) for _ in range(n)]
        means.append(sum(sums[i] for i in idx) / sum(sizes[i] for i in idx))
    means.sort()
    return (means[int(0.025 * reps)], means[int(0.975 * reps) - 1])


def _family_rates(cfg: Config) -> dict[str, dict[str, float]]:
    """original case id -> style -> pass rate."""
    out: dict[str, dict[str, float]] = defaultdict(dict)
    for case, rate in sorted(cfg.case_rates.items()):
        fam, style = _family(case)
        out[fam][style] = rate
    return dict(sorted(out.items()))


def _has_variants(cfg: Config) -> bool:
    return any(VARIANT_SEP in k for k in cfg.runs)


def mcnemar(a: Config, b: Config) -> tuple[int, int, int, float]:
    """Shared cases, cases only a passed, cases only b passed, exact two-sided p.

    A case counts as passed when it passed in the majority of that file's runs.
    """
    shared = sorted(set(a.runs) & set(b.runs))
    pa = {c: a.case_rates[c] > 0.5 for c in shared}
    pb = {c: b.case_rates[c] > 0.5 for c in shared}
    only_a = sum(pa[c] and not pb[c] for c in shared)
    only_b = sum(pb[c] and not pa[c] for c in shared)
    n = only_a + only_b
    if n == 0:
        return len(shared), 0, 0, 1.0
    k = min(only_a, only_b)
    tail = sum(math.comb(n, i) for i in range(k + 1)) / 2**n
    return len(shared), only_a, only_b, min(1.0, 2 * tail)


@dataclass
class CaseStats:
    case_id: str
    configs: int
    pass_rate: float
    discrimination: float | None


def case_stats(configs: list[Config]) -> list[CaseStats]:
    """Pass rate and discrimination of each case over the configurations that ran it."""
    cases = sorted({c for cfg in configs for c in cfg.runs})
    out = []
    for case in cases:
        xs, ys = [], []
        for cfg in configs:
            if case not in cfg.runs or len(cfg.runs) < 2:
                continue
            rates = cfg.case_rates
            xs.append(rates[case])
            ys.append((sum(rates.values()) - rates[case]) / (len(rates) - 1))
        disc = None
        if len(xs) >= 3 and statistics.pstdev(xs) > 0 and statistics.pstdev(ys) > 0:
            disc = statistics.correlation(xs, ys)
        out.append(CaseStats(case, len(xs), sum(xs) / len(xs) if xs else 0.0, disc))
    return out


def _family(case_id: str) -> tuple[str, str]:
    """(original case id, style); style is "original" for the case itself."""
    base, sep, style = case_id.partition(VARIANT_SEP)
    return base, style if sep else "original"


def wording_table(configs: list[Config]) -> str:
    """Per configuration: pass rate by wording style, and robust pass rate.

    Robust: the share of original cases that pass in every wording they were run in.
    """
    with_variants = [c for c in configs if _has_variants(c)]
    styles = sorted({_family(k)[1] for c in with_variants for k in c.runs} - {"original"})
    head = ["Configuration", "Cases", "original", *styles, "All wordings pass"]
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for cfg in with_variants:
        rates = cfg.case_rates
        by_style: dict[str, list[float]] = defaultdict(list)
        by_family: dict[str, list[float]] = defaultdict(list)
        for case, rate in rates.items():
            fam, style = _family(case)
            by_style[style].append(rate)
            by_family[fam].append(rate)
        cells = [_pct(sum(v) / len(v)) if (v := by_style.get(st)) else "–"
                 for st in ["original", *styles]]
        robust = sum(all(r == 1.0 for r in v) for v in by_family.values()) / len(by_family)
        lines.append(f"| {cfg.label} | {len(by_family)} | " + " | ".join(cells)
                     + f" | {_pct(robust)} |")
    return "\n".join(lines)


def wording_effect_table(configs: list[Config]) -> str:
    """Per configuration: original against reworded, with case-clustered intervals.

    For each original case that ran in its own words and at least one other,
    d = (pass rate in its original wording) - (mean pass rate over its
    rewordings); the row reports the mean of d over cases and a cluster
    bootstrap interval, so the wordings of one case count as one observation.
    When every case has the same d the bootstrap has no spread, and no
    interval is shown.
    """
    lines = ["| Configuration | Cases | Original | Reworded | Original minus reworded "
             "| 95% interval (clustered) |", "|---|---|---|---|---|---|"]
    for cfg in configs:
        if not _has_variants(cfg):
            continue
        orig, rew, diffs = [], [], []
        for styles in _family_rates(cfg).values():
            others = [r for st, r in styles.items() if st != "original"]
            if "original" not in styles or not others:
                continue
            orig.append(styles["original"])
            rew.append(sum(others) / len(others))
            diffs.append(orig[-1] - rew[-1])
        if not diffs:
            continue
        mean = sum(diffs) / len(diffs)
        if len(set(diffs)) == 1:
            interval = "–"
        else:
            lo, hi = cluster_interval([[d] for d in diffs])
            interval = f"{lo * 100:+.1f} to {hi * 100:+.1f}"
        lines.append(f"| {cfg.label} | {len(diffs)} | {_pct(sum(orig) / len(orig))} "
                     f"| {_pct(sum(rew) / len(rew))} | {mean * 100:+.1f} points "
                     f"| {interval} |")
    return "\n".join(lines)


def _pct(x: float) -> str:
    return f"{x * 100:.0f}%"


def _p50(xs: list[float]) -> str:
    return f"{statistics.median(xs):.0f}s" if xs else "–"


def configs_table(configs: list[Config]) -> str:
    lines = ["| Configuration | Code | Cases | Runs per case | Score | 95% interval (cases) "
             "| Repeats agree | p50 |",
             "|---|---|---|---|---|---|---|---|"]
    for cfg in sorted(configs, key=lambda c: (c.group, -c.score)):
        n = len(cfg.runs)
        cases = str(n)
        if _has_variants(cfg):
            fams = _family_rates(cfg)
            lo, hi = cluster_interval([list(v.values()) for v in fams.values()])
            cases = f"{n} ({len(fams)} case{'' if len(fams) == 1 else 's'})"
        else:
            lo, hi = wilson(cfg.score * n, n)
        agree = cfg.agreement
        lines.append(
            f"| {cfg.label} | {cfg.git_sha or '–'} | {cases} | {cfg.repeat} | {_pct(cfg.score)} "
            f"| {_pct(lo)}–{_pct(hi)} | {'–' if agree is None else _pct(agree)} "
            f"| {_p50(cfg.latencies)} |")
    return "\n".join(lines)


def cases_table(stats: list[CaseStats]) -> str:
    lines = ["| Case | Configurations | Pass rate | Discrimination | Note |",
             "|---|---|---|---|---|"]
    for s in sorted(stats, key=lambda s: s.pass_rate):
        note = ""
        if s.pass_rate == 1.0:
            note = "every configuration passes"
        elif s.pass_rate == 0.0:
            note = "every configuration fails"
        elif s.discrimination is not None and s.discrimination < 0.1:
            note = "doesn't track overall skill"
        disc = "–" if s.discrimination is None else f"{s.discrimination:+.2f}"
        lines.append(f"| {s.case_id} | {s.configs} | {_pct(s.pass_rate)} | {disc} | {note} |")
    return "\n".join(lines)


def pairs_table(base: Config, others: list[Config]) -> str:
    lines = [f"| Against {base.label} | Shared cases | Only it passed | Only baseline passed "
             "| McNemar p |", "|---|---|---|---|---|"]
    for o in others:
        if o is base:
            continue
        shared, only_o, only_b, p = mcnemar(o, base)
        if shared == 0:
            continue
        lines.append(f"| {o.label} | {shared} | {only_o} | {only_b} | {p:.2f} |")
    return "\n".join(lines)


def failures_table(configs: list[Config]) -> str:
    total: Counter[str] = Counter()
    for cfg in configs:
        total.update(cfg.failed_checks)
    n = sum(total.values())
    lines = ["| Failed check | Count | Share |", "|---|---|---|"]
    for name, k in sorted(total.items(), key=lambda kv: (-kv[1], kv[0])):
        lines.append(f"| {name} | {k} | {_pct(k / n)} |")
    return "\n".join(lines)


def cases_needed(gap: float, discordant_share: float, alpha_z: float = 1.96,
                 power_z: float = 0.84) -> int:
    """Rough paired-design case count to detect a pass-rate gap with 80% power.

    discordant_share is the share of cases on which two configurations disagree.
    Uses the normal approximation to McNemar's test.
    """
    if gap <= 0 or discordant_share <= gap:
        raise ValueError("discordant share must exceed the gap")
    num = (alpha_z * math.sqrt(discordant_share)
           + power_z * math.sqrt(discordant_share - gap * gap)) ** 2
    return math.ceil(num / (gap * gap))


def render(configs: list[Config], baseline: str | None = None) -> str:
    parts = ["## Configurations\n",
             "Each case counts once: its mean over that file's runs. The interval is a "
             "Wilson 95% interval on the number of cases, which is the real sample "
             "size when repeats agree. Where reworded variants ran, it is instead a "
             "cluster bootstrap over original cases (10,000 resamples), because the "
             "wordings of one case are not independent.\n",
             configs_table(configs)]
    dev = [c for c in configs if len(c.runs) >= 20]
    case_rows = [s for s in case_stats(dev) if s.configs >= 3]
    if case_rows:
        parts += ["\n## Cases\n",
                  "Cases that at least three configurations with 20 or more cases ran. "
                  "Discrimination is the correlation between passing this case and the "
                  "score on the other cases; "
                  "near zero or below, the case doesn't separate stronger "
                  "configurations from weaker ones.\n",
                  cases_table(case_rows)]
    if baseline:
        base = next((c for c in configs if baseline in c.label), None)
        if base is not None:
            parts += ["\n## Paired comparisons\n",
                      "Cases both configurations ran, each passed if it passed in most "
                      "runs. p is an exact two-sided McNemar test on the cases where "
                      "they disagree.\n",
                      pairs_table(base, configs)]
    if any(_has_variants(c) for c in configs):
        parts += ["\n## Wording\n",
                  "Pass rate by how the request was worded. Each variant asks for the "
                  "same thing as the original case and is graded by the same checks. "
                  "The last column counts an original case as passed only if every "
                  "wording of it passed.\n",
                  wording_table(configs),
                  "\nOriginal against reworded, case by case: for each original case, "
                  "its pass rate in its own words minus its mean over the rewordings. "
                  "The interval resamples original cases (cluster bootstrap, 10,000 "
                  "resamples, fixed seed).\n",
                  wording_effect_table(configs)]
    parts += ["\n## How runs fail\n", failures_table(configs)]
    return "\n".join(parts) + "\n"
