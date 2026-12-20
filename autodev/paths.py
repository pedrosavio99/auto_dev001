"""Onde as coisas ficam no disco. Único lugar que conhece a posição do pacote: ninguém mais usa `Path(__file__).parents[n]`.

Mover um módulo de pasta nunca deve exigir mexer em caminho de arquivo; se exigir, o caminho deveria vir daqui.
"""
import os
from pathlib import Path

PKG_DIR = Path(__file__).resolve().parent        # .../autodev (o pacote)
REPO_ROOT = PKG_DIR.parent                        # pasta que contém o pacote `autodev`, `bin/`, `projetos/`
TEMPLATES = PKG_DIR / "templates"                 # arquivos que o CÓDIGO instala nos produtos (feedback, erros, design) e o modelo do repositório


def resources_log() -> Path:
    """Registro de recursos (CPU por projeto e tipo de processo, esperas por vaga pesada): uma linha JSON por olhada."""
    return home() / "resources.jsonl"


def home() -> Path:
    """Pasta do AutoDev do usuário (`~/.autodev`, ou AUTODEV_HOME): projetos registrados, chaves, fila, vagas pesadas."""
    return Path(os.environ.get("AUTODEV_HOME") or Path.home() / ".autodev")
