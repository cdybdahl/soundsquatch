"""Plan a kept side again (keep_side's, in the data's turntable/sides) with the cutting as it is now, to try a change
to side_plan on a real side: prints each song's position, title, start and length. Nothing is cut or filed.

    ssh sasquatch 'docker exec -i soundsquatch python3 -' < tests/replan_side.py                          # the newest
    ssh sasquatch 'docker exec -i soundsquatch python3 - "2026-12-23 20.14.03"' < tests/replan_side.py   # that one
"""
import json, os, sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))) if "__file__" in globals() else "/soundsquatch")  # piped into the container: its code
import soundsquatch as ss  # noqa: E402

d = os.path.join(ss.DATA, "turntable", "sides")
names = sorted(n[:-5] for n in os.listdir(d) if n.endswith(".json") and not n.endswith(".wave.json")) if os.path.isdir(d) else []
if not names:
    sys.exit("no kept sides yet")
name = sys.argv[1] if len(sys.argv) > 1 else names[-1]
side = json.load(open(os.path.join(d, name + ".json")))
print(f"{name}: {side['s1'] - side['s0']:.0f} s, {len(side['marks'])} namings, {len(side['gaps'])} quiet moments")
for start, end, m, known in ss.side_plan(side["s0"], side["s1"], side["gaps"], side["marks"]):
    print(f"  {(m or {}).get('pos') or '?':4} {((m or {}).get('title') or 'Unnamed')[:40]:40} at {start - side['s0']:7.1f}  {end - start:6.1f} s" + (f"  (Discogs {known} s)" if known else ""))
