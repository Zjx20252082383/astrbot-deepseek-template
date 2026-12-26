"""打印 uiautomator dump 里所有带文字/描述的节点，便于定位。
"""
import sys
import xml.etree.ElementTree as ET


def main(path):
    tree = ET.parse(path)
    for n in tree.iter("node"):
        t = (n.get("text") or "").strip()
        d = (n.get("content-desc") or "").strip()
        rid = (n.get("resource-id") or "").replace("com.ss.android.ugc.aweme:id/", "")
        if not (t or d):
            continue
        b = n.get("bounds") or ""
        print(f"{n.get('class', '').split('.')[-1]:<14} text={t!r:<28} desc={d!r:<24} id={rid:<12} {b}"
              f" click={n.get('clickable')}")


if __name__ == "__main__":
    main(sys.argv[1])
