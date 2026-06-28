# LDPlayer Automation Studio

เครื่องมือนี้ทำไว้สำหรับทดลอง automation กับเกมหรือ simulation ที่คุณสร้างเองบน LDPlayer/Android emulator

## ติดตั้ง

```powershell
python -m pip install -r requirements.txt
```

ต้องมี ADB ใช้งานได้ด้วย ถ้า LDPlayer ไม่ได้เพิ่ม `adb` ไว้ใน PATH ให้ใส่ path เต็มของ `adb.exe` ในช่อง ADB Path เช่น:

```text
C:\LDPlayer\LDPlayer9\adb.exe
```

## เปิดโปรแกรม

```powershell
python automation_studio.py
```

หรือดับเบิลคลิก:

```text
run_automation_studio.bat
```

## วิธีใช้เร็ว ๆ

1. เปิด LDPlayer และเปิดเกม/simulation ของคุณ
2. กด `Refresh Devices` แล้วเลือก device ถ้ามีหลายตัว
3. กด `Calibrate`
4. คลิกมุมซ้ายบนของพื้นที่ Android ที่เล่นจริง แล้วคลิกมุมขวาล่าง
5. กด `Record Click`
6. คลิกใน LDPlayer ตามลำดับที่ต้องการ โปรแกรมจะบันทึกเป็น action
7. แก้ค่า delay/note ได้ในตาราง หรือกด `Save Actions` เพื่อแก้ใน JSON
8. กด `Run Loop`

ถ้าต้องการปิด popup อัตโนมัติ ให้เตรียมภาพ `popup_x.png` เป็นรูปปุ่มกากะบาทเล็ก ๆ จาก screenshot แล้วเปิด `Popup Detection`

## ไฟล์สำคัญ

- `automation_studio.py` โปรแกรมหลัก
- `actions.json` ลำดับคลิกที่บันทึกไว้
- `automation_config.json` config โปรแกรม
- `popup_x.png` template ภาพปุ่มปิด popup

## หยุดฉุกเฉิน

ในระหว่าง run ให้กดปุ่ม `Stop` ในโปรแกรม โปรแกรมจะหยุดหลัง action ปัจจุบันจบ

## Fault Injection

- `Delay Spike` randomly adds a long delay after an action for detector testing.
- `Chance` is a value from `0` to `1`, for example `0.05` means about 5%.
- `Min/Max` controls the extra delay range in seconds.

## Simple Workflow

1. เลือก ADB แล้วกด `Refresh Device`
2. กด `Calibrate` แล้วคลิกมุมซ้ายบน/ขวาล่างของพื้นที่เกม
3. ตั้ง `Random Radius` สำหรับจุดที่ record ไป
4. กด `Start Record` แล้วคลิกใน LDPlayer ตามลำดับที่ต้องการ
5. กด `Stop Record`
6. ดับเบิลคลิก action ในตารางเพื่อแก้ X/Y/Radius/Delay
7. ตั้ง `Loops` แล้วกด `Run Loop`
8. ถ้ามี popup ให้เปิด `Enable`, เลือกรูป popup ด้วย `Browse`, แล้วกด `Record X Button` เพื่อคลิกกากะบาท

## Per-Action Faults

- `Go #` ใช้เลือก action ตามเลขลำดับ เช่นใส่ `78` แล้วกด `Select`
- `Miss %` คือโอกาสที่ action นั้นจะถูกข้าม เช่น `50` = ประมาณครึ่งหนึ่ง
- `Lag %` คือโอกาสที่ action นั้นจะถูกหน่วง
- `Lag Min/Max` คือช่วงเวลาหน่วงเป็นวินาที
- ถ้า action หนึ่งเกิด lag/miss ระบบจะพยายามกลับเข้า timeline เดิมของ loop ไม่เลื่อนทุก action หลังจากนั้น
- ปุ่มฝั่งขวาที่ record ใหม่จะถูกตั้งเป็น `slide` อัตโนมัติ และเก็บ `Hold` จากเวลาที่กดค้างจริง
- ถ้ามี action เก่าอยู่แล้ว ให้กด `Fix Right Slides` เพื่อแปลงปุ่มครึ่งขวาเป็น slide และล็อก `Radius = 0`

## Ready Sync

- ใช้แก้กรณีหน้าโหลดเข้าเกมช้ากว่าปกติ
- แคปภาพจุดที่เห็นเฉพาะตอนเกมพร้อมแล้ว เช่น HUD หรือปุ่มควบคุม แล้วเลือกใน `Ready Image`
- เปิด `Enable` ในส่วน `Ready Sync`
- กด `Test Ready` เพื่อเช็กว่าหาภาพเจอ
- ตอนเริ่ม loop โปรแกรมจะรอจนเจอภาพนี้ แล้วรีเซ็ต timeline ใหม่จากตอนนั้น
- ถ้าเปิด `Each Loop` โปรแกรมจะรอภาพพร้อมก่อนเริ่มทุกรอบ
- `Match` คือคะแนนขั้นต่ำของภาพ ถ้าภาพเพี้ยนเล็กน้อยให้ลองลดจาก `0.84` เป็น `0.75-0.80`
- `Start Delay` คือเวลารอเพิ่มหลังเจอ ready image ก่อนเริ่ม timeline ใช้ชดเชยแอนิเมชัน/นับถอยหลังหลังเข้าเกม
- ถ้ากดเร็วไปให้เพิ่ม `Start Delay`; ถ้ากดช้าไปให้ลด `Start Delay`
- `Poll` คือความถี่ตรวจภาพ ready ยิ่งต่ำยิ่งตรวจถี่ เช่น `0.05-0.10`
- `Start Offset` ใช้ชดเชยกรณีตรวจเจอ ready ช้า เช่นใส่ `0.15-0.30` เพื่อให้ timeline catch up หลังตรวจเจอ
- ถ้าหลัง `Select Target` แล้วเริ่มเล่นช้า ให้ตั้ง `Start Delay = 0`, `Poll = 0.05`, แล้วค่อยเพิ่ม `Start Offset` ทีละ `0.05`

## Lobby / Open Shop Flow

- ใช้กรณีเริ่มจากหน้า lobby แล้วต้องกดสุ่มของ/กดเข้าเล่นก่อนเริ่ม loop
- แคปภาพที่บอกว่าอยู่หน้า lobby แล้วเลือกใน `Lobby Image`
- เปิด `Enable` ในส่วน `Lobby / Open Shop`
- กด `Record Open Shop` แล้วคลิก/กดค้างใน lobby ตามลำดับที่ต้องการ
- กด `Stop Open Shop Rec` เพื่อบันทึกเป็น `lobby_actions.json`
- กด `Test Open Shop` เพื่อทดสอบชุด open shop actions
- ตอนกด `Run Loop` ถ้าเห็นภาพ lobby โปรแกรมจะรัน lobby actions ก่อน แล้วค่อยไป `Ready Sync` และเริ่ม loop หลัก

## Shop Item Gate

- ใช้รอจนกว่าจะสุ่มได้ของที่ต้องการก่อนกดเข้าเล่น
- แคปภาพไอเท็มที่ต้องการ แล้วเลือกใน `Target Item`
- เปิด `Enable` ในส่วน `Shop Item Gate`
- กด `Record Search/Reroll` แล้วกดชุดปุ่มสำหรับสุ่มใหม่ จากนั้นกด `Stop Item Rec`
- กด `Record Select Target` แล้วคลิกช่องไอเท็มที่ต้องเลือกหลังเจอ target
- กด `Record After Found` แล้วกดปุ่มหลังเลือกไอเท็ม เช่น `Multi`, `Buy`, `Play` จากนั้นกด `Stop Item Rec`
- กด `Test Item Flow` เพื่อทดสอบ
- ตอน `Run Loop` โปรแกรมจะตรวจ `Target Image`; ถ้ายังไม่เจอจะกด reroll ซ้ำจนเจอ แล้วค่อยกด start และไป `Ready Sync`
- `Max Attempts = 0` คือพยายามไปเรื่อย ๆ จนกว่าจะเจอหรือกด Stop

## Gemini Card Detect

ใช้แก้ popup การ์ดอัตโนมัติด้วย Gemini โดยให้ AI อ่านคำสั่งด้านบน เช่น `sliding` หรือ `jumping` แล้วเลือกการ์ดที่ตรงท่าทางนั้นในภาพปัจจุบัน

1. ติดตั้ง dependency:

```powershell
python -m pip install -r requirements.txt
```

2. ใส่ API key ในไฟล์ `.env`:

```text
GEMINI_API_KEY=YOUR_API_KEY
```

3. ปิดแล้วเปิดโปรแกรมใหม่ เพื่อให้โปรแกรมโหลดค่า `.env`
4. เปิดหน้าจอ popup แล้วกด `Detect Now` เพื่อทดสอบ
5. ถ้าต้องการให้ Gemini แก้จนกว่าหน้า popup จะหายไป ให้กด `Solve Until Gone`
6. ถ้าทดสอบผ่าน ให้เปิด `Enable` เพื่อให้ Run Loop รอจนตรวจเจอหน้า card แล้วค่อยเริ่มทำงาน โดย Gemini จะไม่คลิกการ์ดเอง
7. เปิด `Wait Each Loop` ถ้าต้องการให้รอหน้า card ใหม่ก่อนเริ่มทุก loop

ค่า `Cooldown` ใช้กันไม่ให้ยิง API ถี่เกินไป ส่วน `Min Confidence` คือคะแนนขั้นต่ำก่อนถือว่าตรวจเจอจริง ถ้า Gemini ไม่เห็น popup จะไม่ทำอะไร
