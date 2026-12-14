# D1 EDU: ตรวจจับคนและส่งคำสั่งเดินจริง

รุ่นนี้เพิ่ม `robot_follow.py` ซึ่งเรียก SDK ทางการ `HighLevel.move(vx, vy, yaw_rate)` จริง
PC ทำ YOLO; โปรแกรมบนหุ่นทำ motion control ผ่าน SDK Linux Python 3.10
รันแค่ `live_demo.py` อย่างเดียวยังไม่ส่งคำสั่งเดิน ต้องเปิดโปรแกรมบนหุ่นด้วย

สถานะการตรวจสอบ: ทดสอบ logic/API ด้วย SDK จำลองแล้ว แต่ยังไม่ได้ทดสอบกับ D1 จริง
เครื่องพัฒนาเชื่อมต่อ SSH ไป 192.168.234.1 ไม่สำเร็จ จึงยังไม่ได้ติดตั้งหรือแก้ config บนหุ่น
การตอบรับ SDK ไม่ใช่หลักฐานว่าหุ่นเคลื่อนที่จริง ต้องตรวจการทำงานบนหุ่น

## 1. เตรียมครั้งแรก บน PC

เปิด PowerShell ในโฟลเดอร์โปรเจกต์:

```powershell
cd "C:\Users\IS\Desktop\D1_Edu_Test_Cam"
python -m pip install -r requirements.txt
# ทำตอน PC มีอินเทอร์เน็ต: ดาวน์โหลด SDK archive เวอร์ชันที่ pin ไว้ (ไม่ต้องใช้ Git)
.\prepare_robot.ps1 -DownloadOnly
# เปลี่ยนไปเชื่อม Wi-Fi ของ D1 แล้วอัปโหลด (จะขอรหัสผ่าน SSH)
.\prepare_robot.ps1
```

สคริปต์อัปโหลดไป `/home/firefly/d1-follow` และตรวจ Python / SDK / config โดยไม่สั่งเดิน
ถ้า PowerShell บล็อกสคริปต์ตามนโยบายเครื่อง ให้ทำตามนโยบายของเครื่องนั้น หรืออัปโหลด
`robot_follow.py`, `robot_check.py`, `run_follow.sh` ด้วย `scp` และวาง SDK
`lib/zsl-1` ไว้ใน `/home/firefly/d1-follow/sdk/lib/zsl-1` ด้วยตนเอง

SDK ที่ pin: `AgibotTech/agibot_D1_Edu-Ultra` commit
`b5fe0a86094507238944ad118721376a98615ac0` (ZSL-1 / D1 EDU)
หาก firmware บนหุ่นไม่เข้ากัน ต้องใช้ SDK รุ่นที่ผู้ผลิตระบุให้ตรง firmware

## 2. ตรวจ config บนหุ่น (ครั้งแรก)

ถ้า precheck แจ้งค่าไม่ตรง ให้ SSH เข้าไปตรวจ:

```bash
cat /opt/export/config/sdk_config.yaml
```

ตามคู่มือ SDK แบบรันบนตัวหุ่น Wi-Fi IP เดิม ค่าที่ต้องใช้คือ:

```yaml
target_ip: "192.168.234.1"
target_port: 43988
```

ถ้าต้องแก้ สำรองก่อน แล้วแก้เฉพาะสองฟิลด์นี้ เก็บฟิลด์อื่นไว้:

```bash
sudo cp -an /opt/export/config/sdk_config.yaml /opt/export/config/sdk_config.yaml.before-follow
sudo nano /opt/export/config/sdk_config.yaml
```

หลังแก้ต้องรีสตาร์ตหุ่นตามคู่มือผู้ผลิต ขณะหุ่นหยุดและวางในท่าที่เหมาะสม
สคริปต์เราไม่แก้ config หรือรีบูตให้เอง และไม่แก้ startup/network ของ motion service
หาก Python ไม่ใช่ 3.10 หรือ import `.so` ไม่ผ่าน ต้องแก้ runtime ให้ตรง SDK ก่อน

## 3. เปิด 3 terminal

**Terminal 1 บน PC: dashboard tunnel กลับไปที่หุ่น**

หยุด tunnel เก่าด้วย Ctrl+C ก่อน เพื่อไม่ให้ชนพอร์ต แล้วรัน:

```powershell
ssh -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=2 -o ServerAliveCountMax=3 -L 18554:127.0.0.1:8554 -R 18081:127.0.0.1:8080 firefly@192.168.234.1
```

`-L` ส่งกล้องมาที่ PC; `-R` ให้โปรแกรมบนหุ่นอ่าน dashboard ของ PC ผ่าน loopback
ไม่ได้เปิด motion server สู่เครือข่ายภายนอก กล้องบนหุ่นต้องเปิดอยู่แล้ว

ถ้า PC ต่อ AP เดียวกับหุ่น ให้เช็กก่อนว่าอ่านกล้องตรงได้หรือไม่:

```powershell
Test-NetConnection 192.168.234.1 -Port 8554
```

ถ้า `TcpTestSucceeded` เป็น `True` จะใช้ RTSP ตรงจาก PC ได้และตัด `-L` ออกจาก SSH tunnel
(คง `-R 18081:127.0.0.1:8080` ไว้สำหรับ robot bridge) ภาพ dashboard แยกจากรอบ YOLO แล้ว:
กล้องส่งเฟรมล่าสุดต่อเนื่อง ส่วนกรอบและข้อมูลเป้าหมายอัปเดตตามรอบตรวจจับ

**Terminal 2 บน PC: ตรวจจับเฉพาะคนให้เร็วขึ้น**

```powershell
cd "C:\Users\UsEr\Documents\Codex\2026-10-22\fo\outputs\D1_Edu_Test_Cam"
python live_demo.py --follow --imgsz 320
```

เมื่อใช้ RTSP ตรง ให้สั่งแทนด้วย:

```powershell
python live_demo.py --follow --imgsz 320 --source rtsp://192.168.234.1:8554/test
```

เปิด http://127.0.0.1:8080 ต้องเห็นคนและกรอบถูกต้องก่อนเริ่ม motion
`--follow` ปิดโมเดล event ตัวที่สอง ลด latency; ถ้าตรวจไม่แม่นพอเพิ่ม imgsz เป็น 640
แต่ข้อมูลที่เก่าเกิน 1 วินาทีจะถูกหยุด ไม่เพิ่ม timeout เพื่อกลบปัญหาภาพช้า

**Terminal 3: SSH ไปเปิดส่วนควบคุมจริง**

```powershell
ssh firefly@192.168.234.1
```

บนหุ่น ตรวจโดยยังไม่เคลื่อนไหว:

```bash
bash /home/firefly/d1-follow/run_follow.sh --check
```

ใช้รีโมตทำให้หุ่นยืน จากนั้นเลือกสิทธิ์ควบคุม SDK ตามคู่มือรุ่น/firmware
คู่มือผู้ผลิตระบุการสลับด้วยการกดค้าง `LT+RT+A` (จอย Logitech) หรือ
`L2+R2+A` (รีโมตมีจอ) ไม่ใช้ SDK และรีโมตควบคุมการเดินพร้อมกัน
โค้ดไม่เดาหรือเรียกฟังก์ชันแย่งสิทธิ์ควบคุมที่ไม่มีใน Python API

**คำสั่งต่อไปนี้เปิดการเดินจริง และเริ่มเลือกคน/เดินตามอัตโนมัติทันทีเมื่อข้อมูลพร้อม:**

```bash
bash /home/firefly/d1-follow/run_follow.sh --enable-motion
```

เริ่มด้วยทางโล่ง ผู้ควบคุมถือรีโมตหยุด: ยังไม่มีระบบหลบโต๊ะ เก้าอี้ บันได หรือสิ่งกีดขวาง
คนที่เลือกสามารถเปลี่ยนได้ทุกเฟรมตามคนที่อยู่ใกล้กลางภาพที่สุด

## 4. Logic และหยุด

- คนใกล้กลางภาพที่สุดถูกเลือกอัตโนมัติ ไม่ต้อง Lock
- คนกลางภาพ: `move(0.15, 0, 0)` เมตร/วินาที
- คนเยื้องซ้าย/ขวาเกิน 12% ของความกว้างภาพ: เลี้ยวอยู่กับที่ `move(0, 0, ±0.2)` เรเดียน/วินาที
- กรอบคนสูง ≥ 65% ของภาพ: HOLD ส่ง `move(0, 0, 0)`; ไม่ใช่ระยะวัดจริง
- ไม่พบคน / ข้อมูลที่รับบน PC เก่าเกิน 1 วินาที: ส่งความเร็วศูนย์
- Network/API/SDK error: พยายามส่งศูนย์ 3 ครั้ง แล้วออก ต้องรัน bridge ใหม่
- Dashboard **หยุดเดิน / STOP**: ปิด permission; bridge ส่งศูนย์เมื่อรับผล poll ถัดไป
- Dashboard **เริ่มเดินตาม / Resume**: เปิด permission อีกครั้งเมื่อ bridge READY
- Ctrl+C ใน terminal 3: ส่งศูนย์ก่อนออก
- Bridge heartbeat ขาดเกิน 1 วินาที: dashboard แสดง OFFLINE และยกเลิก permission

ไม่มีการรับประกันการหยุดด้วยซอฟต์แวร์หาก process ถูก kill แบบทันที, native SDK ค้าง,
SDK ไม่รับคำสั่ง หรือช่องสื่อสารกับ motor controller ขาด ใช้ physical remote stop ในกรณีนั้น
ข้อมูลอายุภาพเริ่มนับเมื่อ OpenCV รับภาพ ไม่สามารถวัด buffering ภายในกล้อง RTSP ได้

## 5. ถ้าไม่เดิน

- OFFLINE: ยังไม่รัน bridge / ไม่มี reverse tunnel / bridge หยุดจาก error
- READY + FOLLOW DISABLED: กด Resume หรือดูว่ากด Stop ไว้หรือไม่
- TARGET: STOP: ไม่มีคน หรือ inference/ภาพช้าเกิน 1 วินาที
- HOLD: กรอบคนใหญ่เกินเกณฑ์ จึงตั้งใจหยุด
- SDK rejection หรือ mode ไม่ใช่ 1/3: ดู terminal 3 ตรวจ firmware, SDK config, ท่ายืน และสิทธิ์ควบคุม
- ACTIVE หมายถึง SDK ตอบรับคำสั่งเท่านั้น ถ้าตัวหุ่นไม่เดินให้ตรวจสิทธิ์/firmware ไม่เพิ่มความเร็วแก้ปัญหา

## โหมด Teleop จาก PC (ส่ง cmd velocity โดยตรง)

โหมดนี้ใช้ dashboard และ SDK bridge ชุดเดิม แต่ไม่ใช้ผลตรวจจับคน ระบบ auto-follow กับ teleop ต้องเลือกเปิด bridge เพียงโหมดเดียว
ก่อนทดสอบให้อัปโหลดโค้ด bridge รุ่นล่าสุดจาก PC ด้วย `.\prepare_robot.ps1` ขณะเชื่อม Wi-Fi ของ D1 (ตามขั้นตอนติดตั้งข้อ 1)

1. เตรียม SDK และ `sdk_config.yaml`; เคลียร์พื้นที่รอบหุ่นและเลือก SDK control (ไฟเขียว) ตามข้อ 1–2 ข้างต้น โหมด `0` คือ damping, `1` คือยืน, `18` คือเคลื่อนที่ตาม SDK ZSL-1
2. Terminal 1 บน PC เปิด tunnel ภาพและ dashboard กลับไปหุ่น:

   ```powershell
   ssh -N -o ExitOnForwardFailure=yes -o ServerAliveInterval=2 -o ServerAliveCountMax=3 -L 18554:127.0.0.1:8554 -R 18081:127.0.0.1:8080 firefly@192.168.234.1
   ```

3. Terminal 2 บน PC เปิด dashboard แบบ preview ไม่โหลด YOLO:

   ```powershell
   python detect_web.py --source rtsp://127.0.0.1:18554/test --preview-only
   ```

4. Terminal 3 SSH เข้า D1 แล้วเริ่ม bridge ในโหมด teleop:

   ```bash
   bash /home/firefly/d1-follow/run_follow.sh --enable-motion --teleop --dashboard http://127.0.0.1:18081
   ```

## โหมดสลับ Follow / Teleop จาก Dashboard

หลังอัปโหลด `robot_follow.py` รุ่นที่รองรับ `--selectable` ด้วย `.\prepare_robot.ps1` แล้ว ให้เริ่ม bridge เพียงตัวเดียวบน D1:

```bash
bash /home/firefly/d1-follow/run_follow.sh --enable-motion --selectable --dashboard http://127.0.0.1:18081
```

เลือกโหมด Follow หรือ Teleop จาก Dashboard ได้ เมื่อจะสลับต้องกด Stop และรอ bridge เป็น READY ก่อน การเลือกโหมดจะ disarm การเคลื่อนที่เสมอ ต้องกด Enable ใหม่หลังเลือกโหมด; อย่ารัน `robot_follow.py` สองชุดพร้อมกัน

## ปิด bridge

ถ้าเปิดจาก SSH terminal ให้กด `Ctrl+C` ที่ terminal นั้น สคริปต์จะพยายามส่ง velocity ศูนย์ก่อนออก จากนั้นตรวจว่า process จบแล้วด้วย:

```bash
pgrep -af robot_follow.py
```

ถ้าเครื่อง D1 ถูก reboot แล้ว bridge นี้เปิดด้วยคำสั่ง SSH ด้วยมือ จะไม่เริ่มเองหลังบูต; เริ่มใหม่ด้วยคำสั่งข้างบนเมื่อพร้อมใช้งาน การปิด `robot_follow.py` ไม่ได้ปิด service ROS ของผู้ผลิต หากต้องการหยุด ROS service ให้ตรวจชื่อ service จริงก่อนด้วย `systemctl list-units --type=service --all | grep -i ros` แล้วใช้ `sudo systemctl stop <ชื่อ-service>` เฉพาะ service ที่ยืนยันแล้ว

5. เปิด `http://127.0.0.1:8080`; เมื่อ badge แสดง bridge READY / TELEOP DISABLED:
   - ถ้า robot control mode เป็น `0` ให้กดปุ่ม **ยืนด้วย SDK** ค้าง 1 วินาที หรือกด `U` ค้าง 1 วินาที แล้วรอ dashboard/terminal ยืนยัน mode `1` และรอช่วงทรงตัว 3 วินาทีก่อน
   - เมื่อ mode `1` แล้ว กด **เปิด Teleop / Enable** จึงเริ่มกดค้างเพื่อเคลื่อน
   - คำสั่งยืนจะถูกส่งครั้งเดียว และ teleop ยังคง disarmed หลังหุ่นยืนสำเร็จ; ถ้าไม่ถึง mode `1` ภายใน 12 วินาที จะแสดงข้อผิดพลาด กลับไปรอ และไม่ arm การเดิน
   - ถ้า dashboard/tunnel หรือ SDK ขาดการตอบชั่วคราว badge จะแสดง `WAITING`; bridge จะ disarm, ไม่ส่ง cmd_vel ค้าง และรอเชื่อมต่อใหม่จนกด `Ctrl+C`

ปุ่มคีย์บอร์ด: U (กดค้าง 1 วินาที ขณะ disarmed และ mode 0) = ยืน, W/S = เดินหน้า/ถอย, A/D = ขยับข้าง, Q/E = หมุน, Space = หยุดและ disarm
ปล่อยปุ่มหรือเอา focus ออกจากหน้าเว็บจะส่งศูนย์ โปรไฟล์ Teleop ปัจจุบันจำกัดที่ `vx ±1.0 m/s`, `vy ±1.0 m/s`, `yaw ±1.0 rad/s`; คำสั่งบน PC หมดอายุใน 0.35 วินาทีเมื่อ heartbeat ขาด
กด STOP หรือ Ctrl+C บน bridge เพื่อหยุด; เก็บรีโมตหยุดฉุกเฉินไว้กับผู้ควบคุมตลอด การรับคำสั่งจาก SDK ไม่รับรองว่าหุ่นหยุดได้ในกรณี firmware/process/เครือข่ายค้าง

### ท่าพิเศษจาก SDK ผ่าน Teleop

ใช้ได้เมื่อเลือก Teleop, bridge เป็น READY, หุ่นรายงาน mode `1`, และหุ่นหยุดนิ่ง/ปล่อยปุ่มเคลื่อนที่แล้ว; หาก Teleop เปิดอยู่ การกดท่าพิเศษจะ disarm ให้อัตโนมัติ:

- `T` หรือปุ่ม **ยืนสองขา** เรียก `twoLegStand(0, 0)`; กด `C` หรือ **ยกเลิก** เพื่อเรียก `cancelTwoLegStand()` เพราะ SDK ระบุว่าไม่รับคำสั่ง interface อื่นระหว่างยืนสองขา
- `J` หรือปุ่ม **กระโดด** เรียก `jump()`; `B` หรือปุ่ม **ตีลังกา** เรียก `backflip()` โดยทั้งสองปุ่มต้องยืนยันก่อนส่งคำสั่ง
- หลังท่าพิเศษจบ ให้ผู้ควบคุมดูหุ่นจริงก่อน แล้วกด `U` ค้าง 1 วินาทีหรือ **ยืน/กู้ท่าหลังท่าพิเศษ** เพื่อสั่ง `standUp()` เมื่อ SDK รายงาน mode `0` หรือ `21`; รอ mode `1` คงที่ 3 วินาที จากนั้นจึง Enable Teleop ใหม่
- ถ้ากำลังเดินอยู่ให้ปล่อยปุ่มและรอให้คำสั่งเป็นศูนย์ก่อน; ระหว่างท่าพิเศษและการกู้ท่า ระบบล็อกการเดิน, follow และการสลับ mode; `WASD/QE` จะไม่ส่ง velocity

ใช้ท่าพิเศษเฉพาะบนพื้นที่โล่ง เรียบ และห่างจากคน/สิ่งของ เตรียมรีโมตจริงไว้หยุดฉุกเฉิน SDK return `0` หมายถึงรับ/เปลี่ยน state สำเร็จ ไม่ได้ยืนยันว่าท่าจบหรือหุ่นทรงตัวแล้ว; ต้องดูสถานะจริงก่อน recovery และก่อน Enable ใหม่ คู่มือผู้ผลิตระบุ backflip/ท่ายืนสองขาเป็นท่าสาธิตและการใช้ถี่เพิ่มการสึกของมอเตอร์กับข้อต่อ

ก่อนส่งไฟล์อัปเดต ให้รัน `.\prepare_robot.ps1` จาก PowerShell ในโฟลเดอร์โปรเจ็กต์ (ไม่มีช่องว่างหลัง prompt) เพื่อคัดลอก `robot_follow.py` และไฟล์ bridge ขึ้น D1 จากนั้นปิดและเปิด dashboard บน PC ใหม่ให้โหลดหน้าเว็บรุ่นล่าสุด แล้ว restart bridge บน D1 ด้วยคำสั่ง `--selectable` ด้านบน; ไม่ต้องรัน `prepare_robot.ps1` ซ้ำทุกครั้งที่เปิด dashboard หากไฟล์บน D1 ยังเป็นรุ่นเดียวกัน

เริ่มทดสอบในพื้นที่โล่งด้วยความเร็วต่ำ ตรวจทิศทางของ A/D และ Q/E กับหุ่นจริงก่อนใช้งาน เพราะไม่มี LiDAR หรือ obstacle avoidance

## อ้างอิงทางการ

- https://github.com/AgibotTech/agibot_D1_Edu-Ultra
- https://github.com/AgibotTech/agibot_D1_Edu-Ultra/blob/main/include/zsl-1/highlevel.h
- https://github.com/AgibotTech/agibot_D1_Edu-Ultra/blob/main/demo/zsl-1/python/examples/highlevel_demo_Interactive.py
- https://github.com/AgibotTech/agibot_D1_Edu-Ultra/blob/main/docs/source/5.7在机器人本体运行SDK.md
- https://github.com/AgibotTech/agibot_D1_Edu-Ultra/blob/main/docs/source/5.4控制权切换功能.md
