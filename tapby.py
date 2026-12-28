#!/usr/bin/env python3
"""Tap the first UI node whose resource-id or text contains SUBSTR.
Usage: tapby.py ui.xml SUBSTR   -> prints TAP x y / NOTFOUND"""
import sys, re, xml.etree.ElementTree as ET

def main(path, needle):
    try:
        root = ET.parse(path).getroot()
    except Exception as e:
        print('PARSE_ERROR', e); return 2
    for n in root.iter('node'):
        rid = n.get('resource-id') or ''
        txt = n.get('text') or ''
        desc = n.get('content-desc') or ''
        if needle in rid or needle in txt or needle in desc:
            b = n.get('bounds') or ''
            m = re.match(r'\[(\d+),(\d+)\]\[(\d+),(\d+)\]', b)
            if not m:
                continue
            x1, y1, x2, y2 = map(int, m.groups())
            print('%d %d' % ((x1 + x2) // 2, (y1 + y2) // 2))
            return 0
    print('NOTFOUND', needle)
    return 1

if __name__ == '__main__':
    sys.exit(main(sys.argv[1], sys.argv[2]))
