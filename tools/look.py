#!/usr/bin/env python3
"""Builds scripts/crm_look.css, the one style file behind the live page and every saved view,
and app/look.css, its copy for the live page. Edit look.src.css, then: python3 tools/look.py <folder with the .woff2 files>"""
import base64, os, sys, urllib.parse

HERE = os.path.dirname(os.path.abspath(__file__))


def rider():
    """The mark in the band: an edge of light on a shoulder, and an open collar. Nobody is drawn."""
    s = ("<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 1000 720'><defs>"
         "<linearGradient id='l' x1='0' y1='1' x2='.75' y2='0'><stop stop-color='#d6cdf0' stop-opacity='0'/><stop offset='.55' stop-color='#d6cdf0' stop-opacity='.85'/><stop offset='1' stop-color='#d6cdf0' stop-opacity='.5'/></linearGradient>"
         "<linearGradient id='r' x1='1' y1='1' x2='.25' y2='0'><stop stop-color='#d6cdf0' stop-opacity='0'/><stop offset='.6' stop-color='#d6cdf0' stop-opacity='.24'/><stop offset='1' stop-color='#d6cdf0' stop-opacity='.2'/></linearGradient></defs>"
         "<g fill='none' stroke-width='9' stroke-linecap='round' stroke-linejoin='round'>"
         "<path stroke='url(#l)' d='M308 150C340 206 366 262 374 318C302 352 192 366 122 420C54 474 34 580 14 720'/>"
         "<path stroke='url(#r)' d='M692 150C660 206 634 262 626 318C698 352 808 366 878 420C946 474 966 580 986 720'/></g>"
         "<ellipse cx='500' cy='148' rx='192' ry='46' fill='#ff7f45'/></svg>")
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
        with open(os.path.join(HERE, "..", "plugin", p), "w", encoding="utf-8") as f:
            f.write(css)
    print("%d KB" % (len(css) // 1024))


if __name__ == "__main__":
    main()
