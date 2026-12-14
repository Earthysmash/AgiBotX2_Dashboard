# AgiBot Console (X2 Ultra + D1 EDU) — โฟลเดอร์รวมทดลอง

โฟลเดอร์นี้รวม **X2 Console** กับโปรเจกต์ **D1 EDU** (`d1\`) ไว้ใน dashboard เดียว เลือกหุ่นได้ที่ปุ่ม **X2 Ultra / D1 EDU** บนแถบซ้าย
หรือเมนูหุ่นมุมขวาบน เมนูซ้าย แถบสถานะ และการแจ้งเตือนเปลี่ยนตามหุ่นที่เลือก (จำค่าไว้ใน `data/config.json`)
ต้นฉบับ `C:\X2\X2Console` และโฟลเดอร์ D1 เดิมไม่ได้ถูกแก้ — ส่วน D1 ดูหัวข้อ [D1 EDU](#d1-edu-โฟลเดอร์-d1--โค้ด-d1-เดิม-ไม่ได้แก้) ด้านล่าง

## X2 Ultra

โปรแกรมคุมหุ่น AgiBot X2 Ultra สำหรับงานต้อนรับ (reception): ทำแผนที่ (SLAM), ตั้ง waypoint พร้อมทิศหัน, วางเส้นทางเอง, พาแขกไปห้อง และทัวร์หลายจุด
หน้าเว็บเป็น **React + Tailwind สไตล์ TailAdmin** (มีโหมดมืด) ฝั่งหลังเป็น Python (FastAPI)
ดับเบิลคลิกแล้วใช้ได้เลย **ไม่ต้องติดตั้งหรือรันอะไรบนหุ่น** เครื่องที่ใช้งานไม่ต้องมี Node.js เพราะหน้าเว็บ build ไว้แล้วใน `web/dist`

> repo นี้เคยเป็น dashboard HTML เดิม (rosbridge, โมเดล 3D, receptionist/TTS) ซึ่งถูกแทนด้วย console นี้แล้ว ของเดิมยังดูหรือกู้ได้จากประวัติ git (commit ก่อน 2026-11-28)

## เริ่มใช้งาน

1. ต้องมี Python 3.10+ บน PC (ติ๊ก "Add python.exe to PATH" ตอนติดตั้ง)
2. ต่อสาย LAN กับหุ่น และตั้ง IP ของพอร์ต Ethernet บน PC เป็น `10.0.1.100/24` (ทำครั้งเดียว)
3. ดับเบิลคลิก **`Start-AgiBot-Console.bat`**
   - ครั้งแรกจะสร้าง `.venv` ในโฟลเดอร์นี้และติดตั้งแพ็กเกจ Python เอง (ต้องมีอินเทอร์เน็ต 1 ครั้ง)
   - browser จะเปิด http://127.0.0.1:8780 ให้อัตโนมัติ (port เดียวกับ X2 Console ต้นฉบับ — อย่าเปิดสองตัวพร้อมกัน)
4. ปิดหน้าต่างดำ (console) เมื่อเลิกใช้ ถ้า D1 server ที่ console เปิดไว้ยังรันอยู่ จะถูกปิดด้วย

ตัวเลือก: `Start-AgiBot-Console.bat --read-only` บล็อกทุกคำสั่งที่เปลี่ยนสถานะหุ่น X2 (ดูอย่างเดียว)

## หน้าต่าง ๆ (เมนูซ้าย)

| หน้า | ทำอะไร |
|---|---|
| **Dashboard** | การ์ดสถานะ (แบต, โหมด, localize, การนำทาง), กราฟแบตย้อนหลัง, เกจ "พร้อมพาแขก" + เช็กลิสต์, แผนที่ (ใช้งาน/สด), สถานะหุ่น, คำสั่งล่าสุด |
| **Mapping** | Stepper 6 ขั้น: เตรียม → เดินทำแผนที่ (แผนที่สด + ตำแหน่งหุ่น + เส้นทาง + สิ่งกีดขวาง) → บันทึก → ตั้งเป็นแผนที่ใช้งาน → relocalize (แถบเวลา) → เสร็จ · Map library: ดู / ตั้งเป็นแผนที่ใช้งาน / relocalize |
| **Navigation** | Waypoint พร้อมทิศหัน (กดบนแผนที่แล้ว**ลากไปทางที่จะให้หุ่นหัน** หรือพิมพ์องศา), ตำแหน่งหุ่น (ชี้บนแผนที่ + relocalize), ดูเส้นทางที่วางไว้ล่วงหน้า, **ทัวร์** (หลายจุดตามลำดับ + เวลารอแต่ละจุด) |
| **Reception** | เช็กลิสต์ความพร้อม, เพิ่มห้องโดยกดแล้วลากบนแผนที่ (ตำแหน่ง + ทิศที่หันเมื่อถึง), ตารางห้องพร้อมปุ่ม **Go**, การ์ด trip พร้อม Pause / Resume / Cancel |
| **Sensors** | กล้อง 5 ตัว + LiDAR เมื่อมี Foxglove bridge บนหุ่น ถ้าไม่มีจะบอกวิธีเปิด (ปุ่ม copy คำสั่ง) |
| **Activity log** | ทุกคำสั่งที่ส่งไปหุ่น กรองได้ (ทั้งหมด / คำสั่ง / ปัญหา) |
| **Settings** | โหมดอ่านอย่างเดียว, การวางเส้นทาง (console / หุ่น), ที่อยู่หุ่น |

แถบบน: สถานะ API / Live / Localized, ปุ่ม **STOP NAVIGATION** สีแดง (ขึ้นเฉพาะตอนหุ่นกำลังนำทาง), สลับโหมดมืด, กระดิ่งคำสั่งล่าสุด

**การแจ้งเตือน (มุมซ้ายล่าง):** ทุกข้อผิดพลาดบอก **Why** (สาเหตุ) และ **Try** (ต้องทำอะไร) เช่น "Couldn't start mapping — Why: The robot's API at 10.0.1.41:50000 does not offer MappingService/StartMapping right now" ล่างกล่องมีเส้นนับถอยหลัง หมดแล้วกล่องเลื่อนหายเอง (เอาเมาส์ชี้ = หยุดนับ, คลิก = เก็บค้างไว้จนกด ×) ข้อผิดพลาดซ้ำรวมเป็นกล่องเดียว (×2) มี "Technical detail" ให้ดูข้อความดิบจากหุ่น และแจ้งเองเมื่อ: ต่อหุ่นไม่ได้ / หลุด / กลับมา, MQTT หลุด, console server ปิด, trip/tour จบหรือล้มเหลว, relocalize สำเร็จหรือหมดเวลา (สาเหตุจัดกลุ่มใน `x2console/errors.py`)

## D1 EDU (โฟลเดอร์ `d1\` — โค้ด D1 เดิม ไม่ได้แก้)

เลือก **D1 EDU** แล้วเมนูซ้ายเปลี่ยนเป็น:

| หน้า | ทำอะไร |
|---|---|
| **Dashboard** | กล้องสด + กรอบ detection (สีเดียวกับหน้า D1), สถานะกล้อง / detector / robot bridge / target, สถานะ motion ที่ bridge รายงาน, จำนวน event |
| **Control** | **หน้าควบคุมเดิมของ D1** (`d1\dashboard.html`) ฝังไว้ทั้งหน้า: Follow/Teleop, Enable, Stand up, ท่าพิเศษ และปุ่มคีย์บอร์ด ใช้เหมือนเดิม (มีลิงก์เปิดแยกแท็บ) |
| **Events** | รายการ event แดง/ส้ม/ฟ้า พร้อมภาพหลักฐาน ปุ่ม ยืนยันเหตุการณ์ / แจ้งเตือนผิด |
| **Survey** | ถ่ายภาพสำรวจพร้อมชื่อจุด ภาพเก็บใน `d1\survey_data` |
| **Setup** | เปิด/ปิด D1 server บน PC จาก console (= `python live_demo.py`, `live_demo.py --follow` หรือ `detect_web.py --preview-only` ใน `d1\`), log ของ server, คำสั่ง SSH tunnel และคำสั่ง `run_follow.sh` บน D1 ให้ copy (จาก `d1\RUN_FOLLOW_TH.md`) |

- console ส่งต่อให้ D1 server แค่ **อ่านสถานะ, review event, ถ่ายภาพ survey และ STOP** (ปุ่ม **STOP D1** แถบบน = ปุ่ม STOP ของหน้า D1: ปิดสิทธิ์ motion) — การ arm / follow / teleop / stand up / ท่าพิเศษ ส่งจากหน้า Control ของ D1 เท่านั้น server ของ console ปฏิเสธถ้ามาทางอื่น (`x2console/d1.py`)
- D1 server รันด้วย Python ของเครื่อง (ที่ติดตั้ง flask, opencv, ultralytics ไว้แล้ว) ไม่ใช่ `.venv` ของ console — กำหนด path เองได้ที่ `d1_python` ใน `data/config.json`
- ต้องให้ port 8080 ว่าง ถ้ามี `live_demo.py` รันจาก terminal อยู่แล้ว console จะใช้ตัวนั้นเลย (ปิด/เปิดจาก console ไม่ได้)
- log ของ D1 server อยู่ที่ `data/d1-server.log` (ไม่เก็บบรรทัด HTTP ที่สำเร็จ ซึ่งมีหลายบรรทัดต่อวินาที)
- แจ้งเตือนมุมซ้ายล่าง: D1 server ปิดเอง, กล้องค้าง, robot bridge หลุด / FAULT / หยุด, event ใหม่ (แดง/ส้ม/ฟ้า)
- สลับหุ่นไม่ได้ระหว่างที่ X2 กำลังนำทาง หรือ D1 เปิด motion อยู่ (กด STOP ก่อน)

## ความปลอดภัย (X2)

- คำสั่งที่เปลี่ยนสถานะหุ่น (ทำแผนที่, บันทึก, เปลี่ยนแผนที่, relocalize, เดินไปห้อง, ทัวร์) **ถามยืนยันทุกครั้ง** และบันทึกใน `data/activity.log`
- ฝั่ง server ตรวจซ้ำเองด้วย (`x2console/server.py`): รับเฉพาะจากเครื่องนี้ (127.0.0.1), ทุกคำสั่งต้องมี header ยืนยันที่หน้าเว็บส่งหลังกดยืนยันเท่านั้น, ปุ่ม Go ถูกปฏิเสธที่ server ถ้าเช็กลิสต์ไม่ผ่าน
- **ไม่มีคำสั่งข้อต่อ/kinematics** — โปรแกรมปฏิเสธคำสั่งที่ไม่อยู่ใน allow-list (`x2console/aimdk.py`)
- ปุ่ม Go ใช้ได้เมื่อพร้อมเท่านั้น: API ออนไลน์, มีแผนที่ใช้งาน, หุ่น localize บนแผนที่นั้นแล้ว, โหมด `STAND_DEFAULT`/`LOCOMOTION_DEFAULT`, ไม่มีงานนำทางค้างอยู่
- **โปรแกรมนี้ตั้งความเร็วไม่ได้** — คำสั่ง HTTP ไม่มีช่องความเร็ว (ยืนยันจากคู่มือ AimDK) หุ่นใช้ค่าของตัวเอง: ตัวคุมการเดินตามเส้น (MPPI) จำกัดเดินหน้า 0.5 m/s, เพดานรวม 0.8 m/s (จาก config บนหุ่น) ระยะถึงเป้าประมาณ 0.4 ม.
- ปุ่มหยุดบนหน้าเว็บ **ไม่แทน** ปุ่มหยุดฉุกเฉินของหุ่น

## การวางเส้นทางของ console เอง (Navigation)

- **วางเส้นทางบน PC:** A\* บนแผนที่ที่บันทึกไว้ (ตาราง 10 ซม.) กันระยะห่างผนังตามรัศมีหุ่น (ค่าเริ่มต้น 0.45 ม.) และชอบเดินกลางทางเดิน แล้วย่อเส้นทางเป็นจุดย่อย (via-point) ไม่กี่จุด (`x2console/planner.py`)
- **เดินตามเส้นทาง:** ส่งจุดย่อยทีละจุดด้วย `PlanningNaviToPose2D` รอหุ่นรายงาน SUCCESS แล้วค่อยส่งจุดถัดไป (`x2console/navigator.py`) หุ่นยังหลบคนและสิ่งกีดขวางเองระหว่างทาง จุดย่อยหันไปทางจุดถัดไป จุดสุดท้ายหันตามทิศของ waypoint
- **จุดเริ่มต้นของเส้นทาง:** ตำแหน่งสดจากหุ่น (ถ้ามี) → ตำแหน่งที่ผู้ใช้ชี้บนแผนที่ → จุดที่หุ่นเพิ่งไปถึง ถ้าไม่รู้ตำแหน่งเลย จะส่งเป้าตรงให้ planner ของหุ่นแทน (บอกในหน้ายืนยัน)
- **STOP / Pause / Resume:** หยุดทั้งงานของ console และงานบนหุ่น ถ้ากด STOP ตอนกำลังส่งจุดถัดไป console จะยกเลิกจุดนั้นทันที
- เปลี่ยนเป็นให้หุ่นวางเส้นทางเองได้ที่ Settings → Route planning
- **Relocalize ที่ตำแหน่งที่ชี้:** ตอนนี้ส่ง relocalize แบบ global (รูปแบบที่ยืนยันแล้ว) และใช้ตำแหน่งที่ชี้เป็นจุดเริ่มเส้นทาง รูปแบบคำสั่ง relocalize พร้อมตำแหน่ง (`StartNormalRelocalization`) ของ X2 ยังไม่มีในคู่มือ → ตรวจแบบอ่านอย่างเดียวด้วย `tools/robot-inspect/inspect8.sh` (อ่านนิยาม protobuf จากซอฟต์แวร์บนหุ่น)

## ระบบนำทางบนหุ่น (อ่านจาก config บนหุ่น, firmware v1.0.0.31)

หุ่นใช้ stack ชื่อ "vectorflux" (`/agibot/software/nav` บน soc1) โหลด `vectorflux_common/a2/app2.yaml` และ behaviour tree ชุด `a2w`

| ส่วน | ที่ใช้ |
|---|---|
| วางเส้นทางทั้งแผนที่ | `SmacHybrid` (Hybrid-A\*) และ `GridBased` (NavFn แบบ Dijkstra) บน costmap |
| ความเร็วตามเส้น | `Speed` planner |
| เดินตามเส้น + หลบสิ่งกีดขวาง | `MPPIController` (สุ่ม 500 ทาง, มองล่วงหน้า 2 วินาที, เดินหน้าสูงสุด 0.5 m/s) |
| เข้าเป้า | `SpinToGoal` / `ToPose` หมุนให้ตรงทิศ |
| วางเส้นทางใหม่ | ทุกช่วงเวลา และเมื่อเส้นทางถูกขวาง |
| Costmap | แผนที่ที่บันทึก + กำแพงเสมือน + สิ่งกีดขวางเคลื่อนที่ (perception) + elevation + inflation |

## ข้อมูลที่ใช้ (ค้นพบจากการตรวจแบบอ่านอย่างเดียว, firmware v1.0.0.31)

| สิ่งที่ใช้ | ที่อยู่ |
|---|---|
| แผนที่ / localization / relocalization (AimDK HTTP JSON-RPC) | `10.0.1.41:50000` |
| การนำทาง `PncService` | `10.0.1.41:53176` |
| สถานะ localization | `10.0.1.40:51057` |
| สถานะสด (MQTT, subscribe อย่างเดียว) | `10.0.1.40:1883` |
| กล้อง/LiDAR (ไม่บังคับ, Foxglove bridge) | `ws://10.0.1.41:8765` |

ข้อมูลบน PC (ไม่อยู่ใน git): waypoint `data/rooms.json`, ทัวร์ `data/routes.json`, virtual wall `data/walls.json`, ตั้งค่า `data/config.json`, log คำสั่ง `data/activity.log` — ไม่ได้เขียนอะไรลงหุ่น

โมเดลหุ่นสำหรับหน้า Joints (URDF + mesh) อยู่ใน `robot_model/X2_URDF-v1.3.0` คือแพ็กเกจ `x2_description` v1.3.0 ที่คัดลอกจากหุ่น (license MIT ตาม `package.xml`) — ถ้ามีสำเนาจากหุ่นใน `data/robot_model` จะใช้ตัวนั้นก่อน

## สิ่งที่ยังไม่ได้ยืนยันกับหุ่นจริง

ทดสอบแล้วแบบอ่านอย่างเดียว (สถานะ, แผนที่, เช็กลิสต์, ระบบยืนยัน, ข้อความ error ตอนต่อหุ่นไม่ได้) และด้วย demo แต่คำสั่งต่อไปนี้ยังไม่เคยส่งจากโปรแกรมนี้:

- `StartGlobalRelocalization` / `StopGlobalRelocalization` (รูปแบบจากคู่มือ AimDK A3)
- `PlanningNaviToPose2D` และ Pause/Resume/Cancel (รูปแบบจากคู่มือ A3; port 53176 ยืนยันด้วย `ActionGetState`) — รวมการเดินตามจุดย่อยและทัวร์
- relocalize พร้อมตำแหน่ง (รอผล `inspect8`)
- ตำแหน่งหุ่นบนแผนที่ระหว่าง localize/นำทาง ขึ้นเฉพาะเมื่อหุ่นส่ง channel ตำแหน่ง/แผนที่สดมา (ยืนยันแล้วว่าส่งตอนทำแผนที่)

ใช้งานครั้งแรก: ให้มีคนคุมหุ่นและปุ่มหยุดฉุกเฉินพร้อม ทดลองไปห้องที่ใกล้และทางโล่งก่อน

## ทดสอบ

```powershell
.venv\Scripts\python.exe tests\test_core.py      # decoder, MQTT, แผนที่, ความปลอดภัยของ API client
.venv\Scripts\python.exe tests\test_server.py    # กฎความปลอดภัยของ JSON API, ทริป, ทัวร์
.venv\Scripts\python.exe tests\test_planner.py   # A*, via-point, ตัวสั่งเดิน, STOP
.venv\Scripts\python.exe tests\test_errors.py    # คำอธิบายสาเหตุ error
.venv\Scripts\python.exe tests\test_d1.py        # ส่วน D1: รัน d1\detect_web.py ของจริง (ไม่ต่อหุ่น/กล้อง) port 8080 ต้องว่าง
```

ดูหน้าเว็บโดยไม่ต่อหุ่น (คำสั่งไปที่ API ปลอมเท่านั้น): `.venv\Scripts\python.exe tests\demo_server.py` แล้วเปิด http://127.0.0.1:8790
- ถ้าเครื่องมีแผนที่จริงใน `..\maps` และข้อมูล MQTT ใน `..\inspect` จะใช้ของจริง ไม่มีก็ใช้แผนที่ออฟฟิศจำลอง (`--generated-map` บังคับใช้แผนที่จำลอง)
- `--mapping` จำลองตอนทำแผนที่ · `--fail-mapping` ให้ "Start mapping" ล้มเหลวด้วย HTTP 404 ที่หุ่นตอบจริง (ไว้ดูการแจ้งเตือน)

## โครงสร้าง

```
Start-AgiBot-Console.bat  ตัวเปิดโปรแกรม (สร้าง .venv + ติดตั้งแพ็กเกจครั้งแรก)
run.py                 เริ่ม server ที่ 127.0.0.1:8780
x2console/             Python: aimdk (HTTP API หุ่น), live (MQTT), robot, server (JSON API), planner, navigator, errors, d1 (เปิด/ปิด + ส่งต่อไป D1 server), ...
d1/                    โปรเจกต์ D1 EDU เดิม (live_demo.py, detect_web.py, dashboard.html, robot_follow.py, ...)
web/                   React + Tailwind (src) และ dist ที่ build แล้ว
tests/                 เทสต์ + demo_server
tools/robot-inspect/   script ตรวจหุ่นแบบอ่านอย่างเดียว (ผลลัพธ์ไม่ขึ้น git)
robot_model/           URDF + mesh ของ X2 (x2_description v1.3.0, MIT) สำหรับหน้า Joints
```

## แก้หน้าเว็บ (ต้องมี Node.js เฉพาะเครื่องที่แก้)

```powershell
cd web
npm install
npm run dev      # http://localhost:5173 (ส่ง /api ต่อไปที่ console ที่รันอยู่ :8780)
npm run build    # สร้าง web/dist ที่ console ใช้
```

โค้ดหน้าเว็บอยู่ที่ `web/src` (pages: Dashboard, Mapping, Navigation, Reception, Sensors, Activity, Settings และ `pages/d1/` ของ D1; หุ่นที่เลือกได้อยู่ใน `robots.ts`) สีและฟอนต์ตาม TailAdmin อยู่ใน `web/src/index.css`
