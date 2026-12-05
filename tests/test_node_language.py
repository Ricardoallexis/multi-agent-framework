"""Keep the GUI language deterministic in Node subprocesses."""

import os
import shutil
import subprocess

import pytest

from multiagent.gui import STATIC_DIR

NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node is not installed")


@needs_node
@pytest.mark.parametrize("prior_english_preload", [False, True])
def test_node_uses_spanish_for_gui_text(tmp_path, prior_english_preload):
    env = os.environ.copy()
    if prior_english_preload:
        force_en = tmp_path / "force_en.mjs"
        force_en.write_text(
            'if (!("navigator" in globalThis)) '
            'Object.defineProperty(globalThis, "navigator", { value: {}, configurable: true });\n'
            'Object.defineProperty(globalThis.navigator, "language", '
            '{ get: () => "en-US", configurable: true });\n'
            'Object.defineProperty(globalThis.navigator, "languages", '
            '{ get: () => ["en-US"], configurable: true });\n',
            encoding="utf-8",
        )
        env["NODE_OPTIONS"] = f"--import={force_en.as_uri()} {env.get('NODE_OPTIONS', '')}".strip()

    i18n = (STATIC_DIR / "js" / "i18n.js").as_uri()
    result = subprocess.run(
        [NODE, "--input-type=module", "-e", f'import {{ currentLanguage }} from "{i18n}"; console.log(currentLanguage());'],
        capture_output=True, text=True, encoding="utf-8", env=env, timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "es"
