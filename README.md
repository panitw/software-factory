# Software Factory v0.3: Development Loop ในรูปแบบ Agent Skills

Software Factory พาแต่ละ Story หรือ Jira Task (เรียกว่า **Source Issue**) ผ่าน Development Loop จนได้ code ที่ merge แล้ว
และบันทึกผลงานถาวรลง Jira และ Confluence ทุกขั้นตอนมี AI ช่วย และหยุดให้คนตัดสินใจเฉพาะจุดที่กำหนดไว้

```
Source Issue ─▶ intake ─▶ scope ─▶ design ─▶ build ─▶ accept ─▶ (คน merge PR) ─▶ publish
```

- ส่วน Pre-development (Brainstorming → BRS → Stories) อยู่ในเครื่องมือ pre-development แยกต่างหาก ([ADR-0002](docs/adr/0002-pre-development-lives-in-prologue.md))
- คำศัพท์อยู่ใน [GLOSSARY.md](GLOSSARY.md) การออกแบบทั้งหมดอยู่ใน [docs/spec/v0.3-development-loop.md](docs/spec/v0.3-development-loop.md)
- v0.3 แทนที่ engine ของ v0.2 (Codex ใน Docker) ทั้งหมด ([ADR-0001](docs/adr/0001-replace-v02-engine-with-skills.md))

## สถานะ

| ส่วน | สถานะ |
|---|---|
| `factoryctl` helper (workspace, lifecycle, Quality Gate, PR, Publish) | ✅ มี unit tests |
| entry skill `/factory` | ✅ |
| `factory-intake`, `factory-scope`, `factory-design`, `factory-build`, `factory-accept` | ✅ |
| Demo แบบ offline (ครบทั้ง loop) | ✅ |

## โครงสร้าง

```text
.claude-plugin/               plugin และ marketplace manifest
skills/
  factory/                    entry skill /factory (SKILL.md) + helper
    scripts/factoryctl        launcher (Python 3.11+ standard library เท่านั้น)
    factoryctl/               helper: deterministic ไม่เรียก AI
    templates/                factory.toml, intent.md, readiness.md, questions.md, breakdown.md, impact.md, solution.md, tech-review.md, app-overview.md, review.md, delivery.md
    references/               gate-rules.default.toml, definition-of-ready.md
  factory-intake/SKILL.md
  factory-scope/SKILL.md
  factory-design/SKILL.md
  factory-build/SKILL.md
  factory-accept/SKILL.md
examples/demo/                demo แบบ offline (setup.sh)
tests/                        unit tests ของ helper
docs/                         spec, ADRs, walkthrough
```

## ใช้งาน

พิมพ์ `/factory` ใน Factory Workspace:

```
/factory init                          ตั้งค่า workspace (ทำครั้งเดียว)
/factory add-app PAY                   เพิ่ม repo ของ App
/factory PAY-123 [PAY-124 …]           เริ่มหรือทำต่อ (ใช้ path ของ Story ได้ เช่น stories/PAY-1.md)
/factory epic PAY-100                  ทุก issue ใน epic ตามลำดับ rank ใน Jira
/factory PAY-123 <คำตอบ>               ตอบคำถาม อนุมัติ หรือขอแก้ เช่น "approved"
/factory PAY-123 accept | reject: <เหตุผล>
/factory PAY-123 publish
/factory status
```

พิมพ์เป็นภาษาธรรมดาก็ได้ ถ้าไม่แน่ใจว่าหมายถึงอะไร factory จะถามกลับก่อน
factory ทำงานต่อเนื่องจนถึงจุดที่ต้องรอคน แล้วบอกว่ารอใครและขั้นต่อไปคืออะไร
ทุกครั้งที่เรียก factory จะตรวจว่า PR ที่ accept แล้ว merge หรือยัง และเสนอให้ publish

## Factory Workspace

Factory รันจาก **Factory Workspace** ซึ่งเป็น git repo ของทีมที่ commit และแชร์กัน repo ของแต่ละ App จะถูก clone ไว้ข้าง ๆ ([ADR-0004](docs/adr/0004-factory-workspace-is-a-shared-repo.md))

```text
pay-workspace/
  repos.txt                       รายการ repo: "<repo> <branch> [url]"
  .software-factory/
    factory.toml                  config (commit): Apps, write mode, gate commands, KB, publish
    intents/<ID>/                 Intent Trail (gitignore)
pay-api/  pay-web/                repo ของ App (sibling)
```

```bash
factoryctl workspace init           # เพิ่ม factory.toml, repos.txt, .gitignore (ไม่เขียนทับของเดิม)
factoryctl workspace add-app PAY    # หา repo pay-* แล้ว clone ไว้ข้าง ๆ
factoryctl config check             # ตรวจ config และแสดง Gate Rules ที่มีผลจริง
factoryctl status
```

ในตัวอย่างข้างบน `factoryctl` หมายถึง `skills/factory/scripts/factoryctl`

## หลักสำคัญ

- **Quality Gate ตัดสินแบบ deterministic:** ใช้ tests และ lint ของแต่ละ repo (argv จาก `factory.toml` ไม่ผ่าน shell) รวมกับการตรวจ scope, secrets, dependencies และ Blocking Findings AI ไม่เป็นผู้ตัดสินผ่านหรือไม่ผ่าน
- **Gate Rules:** ใช้ค่าตั้งต้นขององค์กรจาก Tech Gov KB workspace ทำให้เข้มขึ้นได้แต่ผ่อนลงไม่ได้
- **ตรึงแผนที่อนุมัติแล้ว:** หลัง DEV อนุมัติ Technical Solution ถ้า `plan.json` ถูกแก้ repos, paths หรือ dependencies Quality Gate จะไม่ผ่าน
- **Output Review:** DEV ที่รัน factory เป็นผู้ accept หรือ reject หลังตกลงกับ PO, BA และ QA นอก factory
- **Publish หลัง merge แล้วเท่านั้น:** เขียน Delivery Record ลง Jira และอัปเดตเฉพาะส่วนที่ factory ดูแลในหน้า Confluence ของแต่ละ App ([ADR-0003](docs/adr/0003-jira-and-confluence-are-the-record.md))
- **ไม่เก็บ credential:** เข้าถึง Jira และ Confluence ผ่าน Atlassian MCP ของ agent เท่านั้น
- **ไม่ใช้ Docker sandbox แล้ว:** code ถูกเขียนและทดสอบบนเครื่อง developer แนะนำให้เปิด sandbox ของ agent

## ติดตั้ง

```
/plugin install software-factory --marketplace panitw/software-factory
```

ถ้าต้องการลองโดยไม่ติดตั้ง ให้ใช้ `claude --plugin-dir /path/to/software-factory` ส่วน agent อื่นที่รองรับ `SKILL.md` ใช้โฟลเดอร์ `skills/` ได้โดยตรง

## ทดลอง

```bash
examples/demo/setup.sh /tmp/factory-demo
cd /tmp/factory-demo/demo-workspace
claude --plugin-dir /path/to/software-factory
> /factory stories/PAY-1.md stories/PAY-2.md
```

ขั้นตอนอยู่ใน [docs/walkthrough.md](docs/walkthrough.md) walkthrough นี้ทำด้วยมือผ่าน skills จึงไม่ใช่การพิสูจน์อัตโนมัติว่า AI ทำงานถูกต้อง

## ทดสอบ

```bash
python3 -m unittest discover -s tests -v     # unit tests ของ helper ใช้ git repo ชั่วคราว ไม่เรียก AI ไม่ใช้ network
claude plugin validate .
```
