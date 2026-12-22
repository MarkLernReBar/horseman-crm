#!/usr/bin/env python3
"""Builds scripts/crm_look.css, the one style file behind the live page and every saved view,
and app/look.css, its copy for the live page. Edit look.src.css, then: python3 tools/look.py <folder with the .woff2 files>"""
import base64, os, sys, urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))
HORSE = [(500, 1060), (462, 900), (470, 740), (520, 610), (588, 512), (650, 466), (664, 396), (702, 450), (764, 486), (806, 552), (862, 642), (910, 706), (916, 752), (888, 788), (842, 786), (810, 758), (758, 732), (708, 724), (686, 776), (700, 880), (752, 1060)]
RIDER = [(600, 1100), (610, 760), (660, 560), (622, 478), (520, 418), (404, 392), (284, 418), (178, 466), (122, 560), (98, 700), (66, 860), (-40, 1100)]


def path(P, sharp):
    n, out = len(P), "M%d %d" % P[0]
    for i in range(n):
        a, b, c, d = P[i - 1], P[i], P[(i + 1) % n], P[(i + 2) % n]
        p = b if i in sharp else (b[0] + (c[0] - a[0]) / 6, b[1] + (c[1] - a[1]) / 6)
        q = c if (i + 1) % n in sharp else (c[0] - (d[0] - b[0]) / 6, c[1] - (d[1] - b[1]) / 6)
        out += "C%d %d %d %d %d %d" % (*p, *q, *c)
    return out + "Z"


def rider():
    h, r = path(HORSE, (6, 0, 20)), path(RIDER, (0, 11))
    s = ("<svg xmlns='http://www.w3.org/2000/svg' viewBox='-60 20 1040 900'><defs>"
         "<radialGradient id='g' cx='404' cy='292' r='265' gradientUnits='userSpaceOnUse'><stop stop-color='#ff6a2b' stop-opacity='.62'/><stop offset='.45' stop-color='#d9431a' stop-opacity='.2'/><stop offset='1' stop-color='#d9431a' stop-opacity='0'/></radialGradient>"
         "<radialGradient id='c' cx='404' cy='300' r='620' gradientUnits='userSpaceOnUse'><stop stop-color='#b04c78'/><stop offset='.4' stop-color='#5b3266'/><stop offset='1' stop-color='#2a1f42'/></radialGradient>"
         "<linearGradient id='h' x1='.2' y1='0' x2='.5' y2='1'><stop stop-color='#fff4ea'/><stop offset='1' stop-color='#cdc8e2'/></linearGradient>"
         "<radialGradient id='e'><stop stop-color='#fff0d8'/><stop offset='.9' stop-color='#ff7d3c'/></radialGradient></defs>"
         "<ellipse cx='404' cy='292' rx='270' ry='270' fill='url(#g)'/><path fill='url(#c)' d='%s'/><path fill='url(#c)' d='M276 292C284 362 288 396 254 430V482H554V430C520 396 524 362 532 292Z'/>"
         "<ellipse cx='404' cy='292' rx='128' ry='36' fill='url(#e)'/><path fill='url(#h)' stroke='#0f0b18' stroke-width='26' paint-order='stroke' d='%s'/></svg>") % (r, h)
    return "url(\"data:image/svg+xml,%s\")" % urllib.parse.quote(s, safe=" '=:/,;().-")


def main():
    fonts = sys.argv[1]
    css = open(os.path.join(HERE, "look.src.css"), encoding="utf-8").read()
    face = ""
    for fam, f, w in (("Horseman Display", "libre-caslon-condensed-latin-ext-500-normal", "500"), ("Horseman Display", "libre-caslon-condensed-latin-500-normal", "500"),
                      ("Horseman Text", "instrument-sans-latin-ext-wght-normal", "400 700"), ("Horseman Text", "instrument-sans-latin-wght-normal", "400 700")):
        ext = "-ext-" in f
        rng = "U+100-2BA,U+1E00-1EFF,U+20A0-20AB,U+20AD-20C0" if ext else "U+0-FF,U+131,U+152-153,U+2BB-2BC,U+2C6,U+2DA,U+2DC,U+2000-206F,U+20AC,U+2122,U+2191,U+2193,U+2212,U+2215"
        b = base64.b64encode(open(os.path.join(fonts, f + ".woff2"), "rb").read()).decode()
        face += "@font-face{font-family:\"%s\";font-weight:%s;font-display:swap;unicode-range:%s;src:url(data:font/woff2;base64,%s) format(\"woff2\")}\n" % (fam, w, rng, b)
    css = css.replace("__RIDER__", rider()) + face
    for p in ("scripts/crm_look.css", "app/look.css"):
        with open(os.path.join(HERE, "..", p), "w", encoding="utf-8") as f:
            f.write(css)
    print("%d KB" % (len(css) // 1024))


if __name__ == "__main__":
    main()
