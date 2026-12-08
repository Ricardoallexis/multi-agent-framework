# Licensing

Multi-Agent Framework is open source under the [Apache License, Version 2.0](../LICENSE).

```text
Multi-Agent Framework
Copyright 2026 Ricardoallexis and contributors
```

## What the license allows

Apache-2.0 lets anyone — individuals, developers, and companies — use, modify, and distribute the framework, including in commercial products and services, free of charge. The project adds **no extra restrictions**: commercial use needs no permission, payment, or branding.

The license asks, among other things, that redistributions:

- include a copy of the license;
- keep the copyright, patent, trademark, and attribution notices, including the contents of [`NOTICE`](../NOTICE);
- state significant changes made to modified files.

Using the framework commercially is **allowed**. Redistributing it without the license or the `NOTICE`, or presenting someone else's work as the original project, may be a **license violation**. The two are different, and only the second is a compliance concern.

## Optional dependencies

The framework itself installs only the packages listed under `dependencies` in [`pyproject.toml`](../pyproject.toml). Optional extras install more, only when you ask for them, and none of those packages is bundled with or redistributed by this project: each keeps its own license.

The `desktop` extra (`pip install "multi-agent-framework[desktop]"`) shows the GUI in a window of its own. It pins pywebview 6.2.1; on Windows, pywebview brings the rest of this table. Versions were checked on PyPI on 2026-12-07; pip may resolve newer versions of the packages pywebview does not pin.

| Package | License | Installed by |
| --- | --- | --- |
| pywebview 6.2.1 | BSD-3-Clause | the `desktop` extra |
| pythonnet 3.2.1 | MIT | pywebview (Windows) |
| clr_loader 0.3.1 | MIT | pythonnet |
| cffi (1.17 or newer) | MIT-0 | clr_loader |
| pycparser | BSD-3-Clause | cffi |
| proxy_tools 0.1.0 | MIT | pywebview (Windows) |
| bottle 0.13.5 | MIT | pywebview (Windows) |
| typing_extensions | PSF-2.0 | pywebview (Windows) |

The window runs on the Microsoft Edge WebView2 Runtime, Microsoft software preinstalled on Windows 11 or installed from Microsoft. This project does not distribute it. Without pywebview or WebView2 the GUI opens in the browser, as before.

## Contributions

Contributions are accepted under the same Apache-2.0 license ("inbound = outbound"), as described in [`CONTRIBUTING.md`](../CONTRIBUTING.md). There is no Contributor License Agreement.

## Source headers

New source files start with:

```python
# Copyright 2026 Ricardoallexis and contributors
# SPDX-License-Identifier: Apache-2.0
```

Existing files receive the header progressively when they are next modified.

## No telemetry

The framework contains no hidden telemetry, call-home, tracking, or installation identifiers. It contacts only the model providers and services that you configure. Public reuse of the project is observed only through transparent means, such as forks, dependents, GitHub code search, releases, and tags.

## Future review

The license and the contribution model will be reviewed before version 1.0, or earlier if a concrete reason appears. Any change to them would be discussed openly first and would not apply retroactively to versions already published under Apache-2.0.

## Trademarks

The project name and any logo are covered separately in [`TRADEMARKS.md`](../TRADEMARKS.md). The Apache-2.0 license does not grant rights to use them as trademarks.
