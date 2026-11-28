> **Historical (v0.2).** The v0.2 engine was replaced in v0.3; see ADR-0001.

# ผลทดลอง v0.2 — 21 พฤศจิกายน 2026

Factory implementation อยู่ใน workspace นี้ และใช้ Codex CLI จริงใน Docker
ชุด v0.1 เดิมใน Downloads/Projects ไม่ถูกแก้ไข

> หมายเหตุ (28 พฤศจิกายน 2026): หลังจัดรูปเป็น plugin หลักฐานของการทดลองนี้ย้ายไปอยู่ที่
> `examples/payments-demo/.software-factory/outputs/` ทุก path `outputs/...` ด้านล่างให้อ่านจากโฟลเดอร์นั้น

## ผลตรวจ

| การทดลอง | ผล |
| --- | --- |
| Factory regression/integration suite | 19 tests ผ่าน รวม real Docker tests |
| Codex Run `RUN-1FE1982C66C3` | COMPLETED, unit tests 6 ข้อ + trusted acceptance tests 2 ข้อ |
| Codex Run `RUN-9BCAF1881D85` | COMPLETED, unit tests 5 ข้อ + trusted acceptance tests 2 ข้อ |
| นำผล Run ล่าสุดเข้า source | สำเร็จ; `applied: true` |
| Container เขียน source/gates/ระบบไฟล์ read-only | ถูกปฏิเสธ |
| Verification ออก network | ถูกปฏิเสธ |
| Agent internal network ออก Internet โดยตรง | ถูกปฏิเสธ |
| Model proxy เชื่อม `example.com:443` | ถูกปฏิเสธ HTTP 403 |
| สร้าง clean demo และเรียกจากนอก repository | ผ่าน |

Run ล่าสุดเริ่มเวลา 18:01:08 และเสร็จ 18:01:25 ตามเวลา Asia/Bangkok
แก้เฉพาะ `sample-app/app.py` และ `sample-app/tests/test_app.py`
ตรวจ required gates ครบ: scope, repository structure, configured secret patterns, unit tests และ sample acceptance contract

ตรวจ `verify --intent` ก่อน implement แล้วได้ FAILED ตามที่คาด เพราะฟังก์ชันยังเป็น TODO
มีหลักฐานใน `outputs/runs/RUN-9ACDACBCAB0A/`

## เปิดดูหลักฐาน

- `outputs/runs/RUN-9BCAF1881D85/manifest.json` — สถานะและประวัติ
- `outputs/runs/RUN-9BCAF1881D85/execution.json` — ผล Agent
- `outputs/runs/RUN-9BCAF1881D85/adapter.json` — image IDs และ isolation settings
- `outputs/runs/RUN-9BCAF1881D85/evidence.json` — ผล quality gates และ test output
- `outputs/runs/RUN-9BCAF1881D85/workspace/` — code ที่ตรวจแล้ว

รายละเอียดวิธีทดลองซ้ำและขอบเขต PoC อยู่ใน README.md
Acceptance tests รอบนี้ครอบคลุม Payment Reference demo โดยเฉพาะ
