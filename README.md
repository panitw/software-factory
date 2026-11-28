# Software Factory v0.2 — Plugin / Skill สำหรับ Coding Agent

Software Factory แบบ Git-based ที่จัดรูปเป็น Claude Code plugin ซึ่งภายในมี Agent Skill หนึ่งตัว
รับ Intent → สร้างแผน → เรียก Codex CLI ใน Docker → ตรวจผล → เก็บ Evidence แยกตาม Run

Factory เป็นเจ้าของ workflow, policy, state และ quality gates ส่วน Agent รับผิดชอบเสนอการแก้ code และ tests
Coding agent ที่โหลด skill (เช่น Claude Code) ทำหน้าที่ผู้สั่งงาน Factory หรือเป็นผู้ implement ใน Manual Run
และไม่สามารถประกาศว่างานเสร็จได้เอง

## โครงสร้าง

```text
.claude-plugin/
  plugin.json                 # Claude Code plugin manifest
  marketplace.json            # ใช้ repo นี้เป็น local marketplace ได้
skills/software-factory/      # ทุกอย่างที่ ship ไปพร้อม plugin
  SKILL.md                    # คำสั่งสำหรับ agent
  references/project-setup.md # วิธีตั้งค่า project ใหม่
  scripts/factory             # launcher (สร้าง Python venv ให้เองครั้งแรก)
  engine/
    factory/                  # Factory Core: planner, policy, execution, sandbox, adapters
    schemas/                  # JSON Schemas ของ Intent, Policy, Plan และ File Proposal
    docker/                   # Runtime image, Codex image และ model egress proxy
    requirements.txt
examples/payments-demo/       # Project ตัวอย่างที่ใช้ Factory (เริ่มจาก TODO ของ v0.1)
  .software-factory/
    policies/                 # Enterprise policy และ Payments tribe overlay
    intents/JIRA-DEMO-1.json
    verification/run_tests.py # Trusted test launcher และ acceptance tests ของ demo
  sample-app/
tests/                        # Factory regression tests และ real Docker integration tests
docs/
```

Engine ไม่ผูกกับ project ใด Project ที่จะใช้ Factory ต้องมีโฟลเดอร์ `.software-factory/` ที่ root
ซึ่งเก็บ policies, intents และ verification gates (trusted config ของ project) ส่วน state ของ Run
อยู่ใน `.software-factory/outputs/` ซึ่ง Factory สร้าง `.gitignore` ไว้ให้เอง

## ติดตั้ง

ต้องมี Python 3.11+, Docker Engine/Desktop ที่กำลังทำงาน และบัญชี Codex ที่ login แล้ว
รองรับ macOS/Linux; ยังไม่รองรับ Windows แบบ native

ใน Claude Code:

```bash
claude plugin marketplace add /path/to/software-factory
claude plugin install software-factory@software-factory
```

หรือใช้ชั่วคราวโดยไม่ติดตั้ง: `claude --plugin-dir /path/to/software-factory`
Agent ตัวอื่นที่รองรับ Agent Skills (`SKILL.md`) ใช้โฟลเดอร์ `skills/software-factory/` ได้โดยตรง

หลังติดตั้ง สั่งงานด้วยภาษาปกติ เช่น "plan and run intents/JIRA-DEMO-1.json with the factory"
หรือเรียก skill ตรง ๆ ด้วย `/software-factory`

## ใช้งานจาก command line

Launcher อยู่ที่ `skills/software-factory/scripts/factory` ในตัวอย่างข้างล่างเรียกสั้น ๆ ว่า `factory`
(เช่น `alias factory=/path/to/software-factory/skills/software-factory/scripts/factory`)

```bash
factory build-images        # ทำครั้งแรก หรือเมื่อแก้ engine/docker/*
codex login

cd examples/payments-demo   # หรือ project ใดก็ได้ที่มี .software-factory/
factory plan --intent intents/JIRA-DEMO-1.json
factory run --plan outputs/plan.json
```

ถ้าใช้ RTK ให้เติม `rtk proxy` หน้าคำสั่ง

Launcher หา project โดยไล่ขึ้นจาก current directory จนเจอ `.software-factory/policies/enterprise.json`
เลือก project อื่นได้ด้วย `factory --project PATH ...` หรือ `FACTORY_PROJECT`
Path แบบ relative ของ `--intent`, `--plan`, `--proposal` อ้างจาก current directory ก่อน ถ้าไม่มีจึงอ้างจาก `.software-factory/`
Intent ต้องอยู่ภายใน `.software-factory/` ของ project

ครั้งแรก launcher จะสร้าง venv ที่ pin dependency ไว้ใน `~/.cache/software-factory/` (เปลี่ยนได้ด้วย `FACTORY_HOME`)
ถ้ามี Python 3.11+ ที่ติดตั้ง `jsonschema` แล้ว ใช้ `FACTORY_PYTHON=/path/to/python` แทนได้

`run` จะคืน `run_id`, `state` และตำแหน่งผลลัพธ์ ใช้ ID จริงแทน `<RUN-ID>`:

```bash
factory status --run <RUN-ID>
factory verify --run <RUN-ID>
factory apply --run <RUN-ID>
```

ผลของ Agent อยู่ใน `.software-factory/outputs/runs/<RUN-ID>/workspace/sample-app/` ก่อน
`apply` นำเฉพาะผลที่ผ่าน verification กลับเข้า `sample-app/` และปฏิเสธการเขียนทับเมื่อ source เปลี่ยนจากตอนเริ่ม Run
การแก้ verified workspace ต้องตรวจใหม่ก่อน apply

## ทดลองจากจุดเริ่มต้น

`examples/payments-demo/` เริ่มจาก TODO ของ v0.1 คัดลอกไปทดลองโดยไม่แตะต้นฉบับ:

```bash
rsync -a --exclude outputs examples/payments-demo/ /tmp/software-factory-trial/
cd /tmp/software-factory-trial
factory plan --intent intents/JIRA-DEMO-1.json
factory run --plan outputs/plan.json
```

ผลการทดลองครั้งก่อน (Run ที่ COMPLETED แล้ว พร้อม workspace ที่ implement เสร็จ) อยู่ใน
`examples/payments-demo/.software-factory/outputs/runs/` บนเครื่องนี้ ไม่ได้อยู่ใน Git

## Manual Adapter

```bash
factory run --plan outputs/plan.json --adapter manual
# แก้ app.py และ tests ภายใน .software-factory/outputs/runs/<RUN-ID>/workspace/sample-app/
factory verify --run <RUN-ID>
factory apply --run <RUN-ID>
```

Manual Run เริ่มที่ `BLOCKED` เพื่อรอผู้ใช้ส่งงานตรวจ ไม่มีการประมวลผลโค้ดบน host โดย Factory
การเขียนไฟล์ด้วย editor ภายนอกหรือ coding agent เป็นการกระทำของผู้ใช้เอง; Factory ตรวจ scope อีกครั้งก่อนรัน tests

ยังใช้คำสั่ง v0.1 ได้:

```bash
factory verify --intent intents/JIRA-DEMO-1.json
```

คำสั่งนี้สร้าง snapshot ของ source ปัจจุบันแล้วตรวจใน Docker พร้อมเก็บ evidence ใน Run ใหม่

## ใช้กับ project ใหม่

สร้าง `.software-factory/` ตาม [skills/software-factory/references/project-setup.md](skills/software-factory/references/project-setup.md)
อย่างน้อยต้องมี `policies/enterprise.json` (กำหนด `workspace`, `allowed_paths`, `required_paths`),
intent หนึ่งไฟล์ และ `verification/run_tests.py` ที่เป็น trusted gate ของ project นั้น

```text
.software-factory/outputs/
  plan.json                     # แผนล่าสุด เพื่อความเข้ากันได้กับ v0.1
  AGENT_TASK.md
  JIRA-DEMO-1/
    plan.json                   # แยกตาม Task ID
    AGENT_TASK.md
  runs/RUN-.../
    manifest.json               # สถานะ เวลา และประวัติ transition
    plan.json                   # Snapshot ของ contract
    policy.json                 # Effective policy
    baseline.json               # Source snapshot ตอนเริ่มงาน
    execution.json              # ผลการทำงานของ Agent แยกจากผล tests
    adapter.json                # Codex image IDs และการตั้งค่า isolation
    agent.log                   # Structured events ที่ไม่เก็บ raw CLI output
    evidence.json               # ผล verification ล่าสุด
    verifications/001.json      # เก็บผลแต่ละครั้งเมื่อสั่งตรวจใหม่
    workspace/sample-app/       # ผลงานของ Run นี้
```

## การทำงานและ Policy

1. **Plan:** ตรวจ Intent ด้วย JSON Schema และ resolve policy สร้าง `plan.json` ที่ deterministic พร้อม hashes ของ Intent/Policy แผนเดิมที่ถูกแก้หรือ stale จะรันไม่ได้ ต้อง plan ใหม่
2. **Run:** ตรวจ source ก่อน copy, สร้าง Run ID และ snapshot ใน workspace แยก
3. **Agent:** Codex CLI 0.171.0 ทำงานใน container ที่ mount source แบบ read-only และคืน JSON ของไฟล์ที่ต้องการแก้ Shell tool, user config, project instructions และ web search ถูกปิดสำหรับรอบนี้
4. **Apply proposal:** Factory ตรวจทุก path ในทั้ง batch ก่อนเขียนลง workspace แยก ปฏิเสธ traversal, symlink, hard link, dependency changes, secret patterns และไฟล์เกินขนาด
5. **Verify:** รัน unit tests และ trusted acceptance tests ใน container ใหม่ที่ปิด network, mount source/gates แบบ read-only, ไม่ส่ง credentials และจำกัดเวลา/CPU/memory/processes
6. **Complete:** ให้สถานะ `COMPLETED` เมื่อ required checks ผ่านทั้งหมดเท่านั้น เก็บภาพ source ที่ตรวจแล้วไว้ใน evidence hash

State หลักคือ `PLANNED → RUNNING → VERIFYING → COMPLETED` และอาจจบที่ `FAILED` หรือ `BLOCKED`
คำสั่ง `verify --run` เป็นการสั่งตรวจซ้ำโดยผู้ใช้ ไม่ใช่ auto retry/self-repair

Exit codes ของ `run`/`verify`/`apply`: `0` = COMPLETED, `1` = FAILED, `2` = BLOCKED
`status` คืน `0` เมื่ออ่านสถานะสำเร็จ แม้ตัว Run ยังไม่สำเร็จ

Policy ที่เพิ่มได้ใน Tribe: required checks/paths/secret patterns, ลด file size/timeout, จำกัด adapter ให้แคบลง และเพิ่มความเข้มงวดของ tests/dependencies
ฟิลด์ที่ไม่รองรับหรือ override ที่ลดความเข้มงวดจะถูกปฏิเสธ Intent ไม่สามารถระบุ shell commands, workspace หรือ policy exception ได้

## Network และ credentials

Verification ใช้ `--network none` เสมอ ส่วน Codex อยู่ใน Docker internal network และเชื่อมออกได้ผ่าน CONNECT proxy ที่อนุญาตเฉพาะ `chatgpt.com`, `api.openai.com`, `auth.openai.com` บน port 443
ไม่มี host port หรือ Docker socket ถูก mount เข้า container

Adapter ใช้เฉพาะ `CODEX_HOME/auth.json` (ค่าเริ่มต้น `~/.codex/auth.json`) โดย mount แบบ read-only และ copy ภายใน tmpfs ของ container ชั่วคราว ไม่มีการนำ credentials ไปไว้ใน outputs หรือ image
ไม่โหลด local Codex config/MCP/plugins หรือ custom model provider ของผู้ใช้ Container ใช้ default model ของ Codex รุ่นที่ pin ไว้
Keychain-only authentication ยังไม่รองรับ ถ้า auth/model access ใช้งานไม่ได้ Run จะเป็น BLOCKED

Docker images ต้อง build ไว้ก่อน (`factory build-images`) Run จะไม่ pull image โดยอัตโนมัติ ไม่มี fallback ที่รัน generated code บน host
เมื่อ timeout Factory จะลบ container และเมื่อ Agent จบจะลบ proxy/network ของ Run

## ทดสอบ Factory

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r skills/software-factory/engine/requirements.txt

# ทดสอบ core โดยไม่เรียก AI
.venv/bin/python -m unittest discover -s tests -v

# รวม real Docker tests; ไม่เสียค่าเรียกโมเดล
FACTORY_DOCKER_TESTS=1 .venv/bin/python -m unittest discover -s tests -v

# ตรวจ plugin manifest
claude plugin validate .
```

`--adapter fixture --proposal path.json` ใช้เฉพาะ replay/test: อ่านรูปแบบตาม `skills/software-factory/engine/schemas/proposal.schema.json`
เป็น test double และไม่มีการเรียก AI

## ขอบเขตของ PoC

- Acceptance gate ปัจจุบันตรวจงาน **Payment Reference ของ JIRA-DEMO-1** และ health behavior เดิม ต้องเพิ่ม trusted verification profile ก่อนใช้กับ domain อื่น ไม่ได้ตีความ acceptance criteria อัตโนมัติ
- Secret scanning เป็น regex ตาม policy ไม่ครอบคลุม credentials ทุกชนิด
- Local policy, Docker images, Factory code และผู้ใช้บน host เป็น trusted operators; evidence เป็นไฟล์ local ไม่ใช่ signed audit trail
- Container แยก execution ออกจากเครื่องจริง แต่ชุดนี้ยังไม่ใช่ production multi-tenant sandbox หรือระบบพิสูจน์ว่าโค้ดเป็นมิตร
- `apply` รองรับสร้าง/แก้ regular text files ใน workspace ของ policy; ไม่รองรับ deletion และไม่ commit/push อัตโนมัติ
- ยังไม่มี retry/repair loop, parallel/multi-agent, DAG, dashboard หรือ Jira integration

การเลือก `codex exec`, structured output และ read-only mode อ้างอิง [OpenAI non-interactive documentation](https://learn.chatgpt.com/docs/non-interactive-mode) และ [configuration reference](https://learn.chatgpt.com/docs/config-file/config-reference); ทดสอบกับ CLI 0.171.0 จริงแล้ว
