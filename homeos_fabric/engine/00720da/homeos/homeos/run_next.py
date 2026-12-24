"""F〜J・N・M・O の台帳を、決めた順に回す（計画の8章「台帳をさらに広げる」「台帳をもう一度広げる」）。できているものは飛ばす。

  python -m homeos.run_next J | H | F | G | N | M | O
"""
import subprocess
import sys

from .compare_easy import CALS, OUT
from .outcomes import DEV
from .outcomes_wide import QUIET, YEARS
from .outcomes_more import EIGHT
from .variants import A, F, G, H, J, M, O


# -m で起動すると、並列の子の中では outcomes が別名の写しになり、variants の「行動の差し替え」が届かない。import して呼ぶ
RUN = "from homeos.outcomes import main; main()"


def main():
    g = sys.argv[1]
    jobs = sys.argv[2] if len(sys.argv) > 2 else "12"
    years = [f"{c}-{s}" for c in CALS for s in DEV] if g in "JN" else [f"{c}-{s}" for c, s in YEARS]
    for n in {"F": F, "G": G, "H": H, "J": J, "N": A, "M": M, "O": O}[g]:
        d = OUT / f"outcomes_{g}" / n
        if (d / "info.json").exists():
            continue
        ev = ["--events", *EIGHT] if g == "N" else [] if g != "J" else ["--events", "fever"] if "fever" in n else ["--events", "late", "late_mama"]
        print(n, flush=True)
        subprocess.run([sys.executable, "-B", "-c", RUN, "run", "--variant", n, "--quiet", str(QUIET), "--jobs", jobs, "--out", str(d), "--years", *years, *ev], check=True)
        if g in "FJ":
            subprocess.run([sys.executable, "-B", "-m", "homeos.outcomes_table", "--dir", str(d)], check=True)


if __name__ == "__main__":
    main()
