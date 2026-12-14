import json, sys
from .service import dispatch, selfcheck, status

def main(argv):
    cmd = argv[1] if len(argv) > 1 else "selfcheck"
    if cmd == "selfcheck":
        print(json.dumps(selfcheck(), ensure_ascii=False, indent=2)); return 0
    if cmd == "status":
        print(json.dumps(status(argv[2]), ensure_ascii=False, indent=2)); return 0
    if cmd == "dispatch":
        kw = {}
        rest = argv[2:]
        for a in rest:
            if "=" in a:
                k, v = a.split("=", 1)
                kw[k] = v
        r = dispatch(goal=kw.pop("goal", ""), **kw)
        print(json.dumps(r, ensure_ascii=False, indent=2)); return 0
    print("用法: python -m shihai_delegation [selfcheck|status <id>|dispatch goal=... deliver=image executor=manual]")
    return 1

if __name__ == "__main__":
    sys.exit(main(sys.argv))
