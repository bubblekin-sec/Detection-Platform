# Third-party notices

## Huntable CTI Studio: source catalog

- File: `api/app/sources/seed_data/huntable_sources.yaml` (verbatim copy of `config/sources.yaml`). The license travels with it in `LICENSE.huntable` in the same folder, so built images include it.
- Upstream: https://github.com/dfirtnt/Huntable-CTI-Studio
- Pinned commit: `904a6c49b398b180a28b5961070790252e73fe53` (2026-10-28)
- License: MIT

```
MIT License

Copyright (c) 2025 CTI Scraper Contributors

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## Huntable CTI Studio: keyword registry (priority scoring)

- File: `api/app/profiles/seed_data/vendor/huntable_keyword_registry.yaml` (verbatim copy of `config/keyword_registry.yaml`). The license travels with it in `LICENSE.huntable` in the same folder. Corrections (dropped noisy terms, cross-tier dedupe, prefix terms) are applied in `api/app/profiles/huntable_keywords.py`, never in the YAML.
- The scoring algorithm in `api/app/pipeline/priority.py` is modelled on Huntable's `ThreatHuntingScorer`.
- Upstream: https://github.com/dfirtnt/Huntable-CTI-Studio
- Pinned commit: `904a6c49b398b180a28b5961070790252e73fe53` (2026-10-28)
- License: MIT (same text as above)

## MITRE ATT&CK: Enterprise technique list (workflow engine)

- File: `api/workflow_engine/attack/enterprise-techniques.json`, trimmed by `api/workflow_engine/attack/build.py` from `enterprise-attack/enterprise-attack.json` to technique ids, names, tactics, status (active, deprecated, revoked) and the successor of each revoked technique. The notice and source URL are inside the file, so they travel with it.
- Upstream: https://github.com/mitre/cti
- Pinned commit: `e79c7c53d13c08cc21ba3ad77d4f8f49bf64ff07` (2026-12-02)
- Terms: https://attack.mitre.org/resources/legal-and-branding/terms-of-use/

```
MITRE ATT&CK(R) technique data. (c) The MITRE Corporation. This work is reproduced and distributed with the
permission of The MITRE Corporation.
```
