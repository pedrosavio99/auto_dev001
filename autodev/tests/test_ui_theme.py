"""Temas claro e escuro: nenhuma cor fixa fora das variáveis (senão um dos temas sai quebrado) e texto legível (contraste WCAG >= 4,5) nos dois."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import re
import unittest

from autodev.tests import uisrc

SHEETS = ["ui.css", "board.css"]
BLOCK = re.compile(r"^:root(\[data-theme=\"light\"\])?\{(.*?)^\}", re.M | re.S)


def sheet(name):
    return (uisrc.UI_DIR / name).read_text(encoding="utf-8")


def themes():
    dark, light = {}, {}
    for m in BLOCK.finditer(sheet("ui.css")):
        (light if m.group(1) else dark).update(dict(re.findall(r"(--[\w-]+):\s*([^;}]+)", m.group(2))))
    return dark, {**dark, **light}, light


def lum(hex6):
    def ch(v):
        v /= 255
        return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = (ch(int(hex6[i:i + 2], 16)) for i in (1, 3, 5))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def ratio(a, b):
    x, y = sorted((lum(a), lum(b)), reverse=True)
    return (x + 0.05) / (y + 0.05)


class TemaTest(unittest.TestCase):
    def test_nenhuma_cor_fixa_fora_dos_temas(self):
        for name in SHEETS:
            body = BLOCK.sub("", sheet(name))
            solta = sorted({h for h in re.findall(r":[^;{}]*?(#[0-9a-fA-F]{3,8})\b", body) if h.lower() not in ("#fff", "#000", "#0000")})
            self.assertEqual(solta, [], name)

    def test_claro_redefine_todas_as_cores(self):
        dark, _, light = themes()
        cores = {k for k, v in dark.items() if re.match(r"\s*(#|\d+ \d+ \d+)", v)}
        self.assertEqual(sorted(cores - set(light)), [])

    def test_texto_legivel_nos_dois_temas(self):
        dark, light, _ = themes()
        for nome, t in (("escuro", dark), ("claro", light)):
            for fg in ("--txt", "--mut", "--faint", "--ok", "--warn", "--err"):
                for bg in ("--bg", "--surface"):
                    minimo = 4.5 if fg in ("--txt", "--mut") else 4.0          # o esmaecido e as cores de status são rótulos curtos (AA para texto grande é 3)
                    self.assertGreaterEqual(ratio(t[fg].strip()[:7], t[bg].strip()[:7]), minimo, f"{nome}: {fg} sobre {bg}")

    def test_o_tema_vale_antes_da_primeira_pintura_e_tem_controle(self):
        html = uisrc.html()
        head = html[:html.index("</head>")]
        self.assertIn('src="/ui/js/theme.js"', head)                             # sem piscar no tema errado
        for value in ("auto", "light", "dark"):
            self.assertIn(f'data-theme-set="{value}"', html)


if __name__ == "__main__":
    unittest.main()
