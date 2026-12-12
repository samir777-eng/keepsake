"""Check what the installed desktop app printed for `keepsake --self-test` (installer CI, every system).

  keepsake --self-test > out.txt; python3 -I installer/check_self_test.py VERSION < out.txt

The last line must be one JSON object from the app: contract 1, the keepsake version VERSION (the installed plugin
answered, not some other keepsake) and the counts. Exit 0 when it is, 1 with the reason otherwise. Stdlib only."""
import json
import sys


def problems(text, version):
    lines = [l for l in text.splitlines() if l.strip()]
    if not lines:
        return ["the app printed nothing"]
    try:
        v = json.loads(lines[-1])
    except ValueError:
        return [f"not JSON: {lines[-1][:200]}"]
    if not isinstance(v, dict):
        return [f"not a JSON object: {lines[-1][:200]}"]
    if "error" in v:
        return [f"the app could not ask keepsake: {json.dumps(v['error'])[:300]}"]
    out = []
    if v.get("contract") != 1 or isinstance(v.get("contract"), bool):
        out.append(f"contract {v.get('contract')!r}, want 1")
    if v.get("keepsake") != version:
        out.append(f"keepsake {v.get('keepsake')!r}, want {version!r}")
    counts = v.get("counts")
    if not isinstance(counts, dict) or not all(isinstance(counts.get(k), int) for k in ("rules", "inbox", "notes")):
        out.append(f"counts {counts!r}")
    return out


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        print("usage: check_self_test.py VERSION < self-test output", file=sys.stderr)
        return 2
    text = sys.stdin.buffer.read().decode("utf-8", errors="replace")
    bad = problems(text, argv[0])
    if bad:
        print("self-test FAILED: " + "; ".join(bad))
        print(text)
        return 1
    print("self-test ok: " + text.strip().splitlines()[-1])
    return 0


if __name__ == "__main__":
    sys.exit(main())
