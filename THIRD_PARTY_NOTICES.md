# Third-party notices

## Desktop control

agentd/computer/desktop.py follows the design of Operator-Use
(https://github.com/CursorTouch/Operator-Use, MIT License) and Microsoft UFO
(https://github.com/microsoft/UFO, MIT License): the active window shown as a
list of interactive controls with refs, and the control types worth showing.
No code was copied from them. The work is done by the uiautomation package
(https://github.com/yinkaisheng/Python-UIAutomation-for-Windows, Apache License
2.0), installed as a dependency.

## OpenMausBot and Hermes Agent

agentd/safety/reviewer.py (the "Approve routine actions" level) follows the
"Approve for me" approval level of OpenMausBot
(https://github.com/milind-soni/OpenMausBot, Apache License 2.0) and the smart
approvals of Hermes Agent (https://github.com/NousResearch/hermes-agent, MIT
License). agentd/runtime/recall.py follows OpenMausBot's recall of notes and
earlier conversations before each turn, and save_skill in
agentd/runtime/skills.py follows Hermes Agent's /learn. No code was copied
from either project.

## Documents

agentd/computer/documents.py reads PDF files with
pypdfium2 (https://github.com/pypdfium2-team/pypdfium2, Apache License 2.0 or BSD
3-Clause License), which contains PDFium (https://pdfium.googlesource.com/pdfium,
BSD 3-Clause License and Apache License 2.0), joins PDF files and reads and makes
Word and Excel files with
pypdf (https://github.com/py-pdf/pypdf, BSD 3-Clause License),
openpyxl (https://foss.heptapod.net/openpyxl/openpyxl, MIT License) and
python-docx (https://github.com/python-openxml/python-docx, MIT License), which uses
lxml (https://github.com/lxml/lxml, BSD 3-Clause License).

## The user's own browser

agentd/computer/own_browser.py finds a running Edge or Chrome the way Chrome DevTools
MCP does (https://github.com/ChromeDevTools/chrome-devtools-mcp, Apache License 2.0).
No code was copied.

## Connected apps

agentd/tools/ uses the MCP Python SDK (https://github.com/modelcontextprotocol/python-sdk,
MIT License) and langchain-mcp-adapters (MIT License). Offering an app in the chat and a
choice for each of its tools follow OpenClaw (MIT License), Goose
(https://github.com/aaif-goose/goose, Apache License 2.0) and Hermes Agent (MIT License);
making automations in the chat follows dusk bot (https://github.com/DuskBotAI/duskbot).
No code was copied from these projects.

## Vision control, task journal and control frame

The position grid and position actions in agentd/computer/desktop.py follow the
grounding approach of UI-TARS (https://github.com/bytedance/UI-TARS-desktop,
Apache License 2.0) and Agent-S (https://github.com/simular-ai/Agent-S, Apache
License 2.0). The control frame in agentd/computer/overlay.py follows the
control overlay of Windows-MCP (https://github.com/CursorTouch/Windows-MCP, MIT
License). agentd/runtime/journal.py and agentd/safety/lookalike.py apply
findings of "Following the Agent" (Agentrail Research, 2026). No code was
copied.

## Taking the computer back, instant commands and voice

The low-level input hook in agentd/computer/takeover.py follows the one in
Freefall (https://github.com/walidboulanouar/freefall, MIT License). Instant
commands, on-device Whisper, the floating bar and doing several steps per call
are ideas also found in Freefall and in Opensky
(https://github.com/saadkamal/opensky, MIT License); that code is our own. The
READMEs of DeskDive (https://github.com/lymvista/DeskDive, MIT or Apache License
2.0), Benson (https://github.com/kenveroworks/benson, MIT License) and Jiwa
(https://github.com/AryaBandhu/jiwa, MIT License) were read for comparison.

Correcting a running task (agentd/runtime/steering.py) and talking over a spoken
answer (agentd/server/ui/voice.js) are ideas also found in AnyDive
(https://github.com/jd-opensource/AnyDive, Apache License 2.0), localdive
(https://github.com/EschatiaLabs/localdive, Apache License 2.0), MiniSkydive
(https://github.com/MiG-NJU/MiniSkydive, Apache License 2.0) and Doppio
(https://github.com/bigai-nlco/Doppio, MIT License). No code was copied.
The wake words are heard by sherpa-onnx (https://github.com/k2-fsa/sherpa-onnx,
Apache License 2.0) with its keyword model
sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01 (Apache License 2.0), shipped
unchanged in agentd/wake_model/. The microphone is read with sounddevice (MIT
License), which includes PortAudio (MIT License).
The wake words and closing tabs by voice are ideas also found in Jiwa
(https://github.com/AryaBandhu/jiwa, MIT License); starting speech to text during
the pause is from Opensky. No code was copied from them.

Freefall:

MIT License

Copyright (c) 2026 Freefall contributors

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

Speech to text uses Whisper by OpenAI (MIT License), in ONNX files published by
onnx-community on Hugging Face (Apache License 2.0). They are downloaded to the
user's computer when voice is switched on and are not part of agentd. They run
with onnx-asr (MIT License) and ONNX Runtime (MIT License), which the installer
includes.

## OpenClaw

Parts of agentd's design follow OpenClaw (https://github.com/openclaw/openclaw),
adapted to Python: the accessibility-snapshot browser view with element refs
and "[new]" marking (agentd/computer/browser.py), the tool repeat guard
(agentd/runtime/agent.py), SKILL.md instruction packs (agentd/runtime/skills.py)
and user-configured MCP servers (agentd/tools/connections.py).

MIT License

Copyright (c) 2026 OpenClaw Foundation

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
