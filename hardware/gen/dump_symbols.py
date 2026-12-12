"""Dev helper: print pins of library symbols. Usage: dump_symbols.py Lib:Name ..."""
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from kicadlib import SYS_SYM, load_symbol  # noqa: E402

if sys.argv[1] == "--find":
    pat = re.compile(sys.argv[3], re.I)
    path = os.path.join(SYS_SYM, sys.argv[2] + ".kicad_sym")
    with open(path, encoding="utf-8") as f:
        names = re.findall(r'^\t\(symbol "([^"]+)"', f.read(), re.M)
    print([n for n in names if pat.search(n)])
    sys.exit()

for lib_id in sys.argv[1:]:
    try:
        s = load_symbol(lib_id)
    except Exception as e:  # noqa: BLE001
        print(lib_id, "ERROR", e)
        continue
    fp = None
    for p in s.node:
        if isinstance(p, list) and p[0] == "property" and p[1] == "Footprint":
            fp = p[2]
    print(f"== {lib_id} units={s.units} power={s.is_power} fp={fp}")
    print("   " + "; ".join(f"{p.number}:{p.name}({p.etype},u{p.unit})" for p in s.pins))
