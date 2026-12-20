"""Teste que se contradiz sozinho (a mesma constante com dois valores diferentes) é barrado antes de o construtor gastar 15 min nele.
Medido em 7 dias: 119 'bloqueios declarados pelo executor'; na amostra quase todos eram teste impossível de satisfazer, não código ruim."""
import os as _os, tempfile as _tf
_os.environ.setdefault("AUTODEV_HOME", _tf.mkdtemp(prefix="autodev-test-home-"))

import unittest

from autodev.core import testcheck

JS_RUIM = """import { BOOT_TIMEOUT_MS } from '../src/boot.js';
test('a', () => {
  assert.strictEqual(BOOT_TIMEOUT_MS, 6000);
});
test('b', () => {
  assert.strictEqual(BOOT_TIMEOUT_MS, 12000);
});
"""
PY_RUIM = """class T(TestCase):
    def test_a(self): self.assertEqual(LIMITE_MAX, 10)
    def test_b(self): self.assertEqual(LIMITE_MAX, 20)
"""


class ContradicaoTest(unittest.TestCase):
    def test_constante_com_dois_valores_no_js(self):
        why = testcheck.contradiction(JS_RUIM)
        self.assertIn("BOOT_TIMEOUT_MS", why)
        self.assertIn("6000", why); self.assertIn("12000", why)
        self.assertIn("linha 3", why); self.assertIn("linha 6", why)

    def test_constante_com_dois_valores_no_python(self):
        self.assertIn("LIMITE_MAX", testcheck.contradiction(PY_RUIM))

    def test_mesmo_valor_duas_vezes_nao_e_contradicao(self):
        self.assertIsNone(testcheck.contradiction(JS_RUIM.replace("12000", "6000")))

    def test_funcao_ou_estado_que_muda_nao_e_acusado(self):
        ok = "test('a', () => {\n  assert.strictEqual(contador.valor, 1);\n  contador.inc();\n  assert.strictEqual(contador.valor, 2);\n  assert.strictEqual(soma(1, 1), 2);\n  assert.strictEqual(soma(1, 2), 3);\n});\n"
        self.assertIsNone(testcheck.contradiction(ok))

    def test_linha_comentada_nao_conta(self):
        self.assertIsNone(testcheck.contradiction("// assert.strictEqual(MAX_A, 1);\nassert.strictEqual(MAX_A, 2);\n"))

    def test_linha_antiga_nao_conta_como_erro_do_testador(self):
        antigo = "test('a', () => {\n  assert.strictEqual(BOOT_TIMEOUT_MS, 6000);\n});\n"
        novo = antigo + "test('b', () => {\n  assert.strictEqual(BOOT_TIMEOUT_MS, 12000);\n});\n"
        self.assertIsNone(testcheck.contradiction(novo, old=antigo))                    # o conflito com o antigo tem caminho próprio
        self.assertIn("BOOT_TIMEOUT_MS", testcheck.clash_with_old(novo, antigo))        # e é achado já, sem esperar o construtor
        self.assertIsNone(testcheck.clash_with_old(antigo, antigo))
        self.assertIsNone(testcheck.clash_with_old(JS_RUIM, ""))                        # sem teste antigo não há o que ajustar

    def test_o_construtor_ve_o_problema_no_teste_do_testador(self):                  # ligado ao fluxo real, não só a função solta
        from autodev.workflow import builder
        src = open(builder.__file__).read()
        self.assertIn("testcheck.contradiction", src); self.assertIn("testcheck.clash_with_old", src)


if __name__ == "__main__":
    unittest.main()
