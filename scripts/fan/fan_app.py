import asyncio, threading, os, tkinter as tk
from tkinter import ttk
from bleak import BleakClient

ADDR = "0A:63:99:93:E9:D9"
AE3B = "0000ae3b-0000-1000-8000-00805f9b34fb"
AE3C = "0000ae3c-0000-1000-8000-00805f9b34fb"
AE3D = "0000ae3d-0000-1000-8000-00805f9b34fb"
BASE = os.path.dirname(os.path.abspath(__file__))
CRC_TABLE = eval(open(os.path.join(BASE, "crc_table.txt")).read())
MODES = [(0x01, "智能"), (0x02, "宝宝"), (0x03, "正常"), (0x06, "暴风")]
BG = "#14171c"
CARD = "#1d2229"
FG = "#e8eaed"
DIM = "#8b939e"
ACCENT = "#38bdf8"

def crc16(data):
    n = 0
    for b in data:
        n = ((n << 8) ^ CRC_TABLE[(n >> 8 ^ b) & 0xFF]) & 0xFFFF
    return n

def crypt(b):
    a = bytearray(b)
    s = a[-1]
    for i in range(len(a) - 1):
        a[i] ^= (172 ^ s) >> 1 if i % 2 == 0 else (172 ^ s) >> 2
    return bytes(a)

def frame(func_type, func_id, payload=b""):
    f = [0xA5, 0x5A, 0x01, 0x01, 0x06, 0x01, (func_type << 4) | 0x01, func_id,
         len(payload) >> 8, len(payload) & 0xFF] + list(payload)
    c = crc16(f)
    return crypt(f + [c >> 8, c & 0xFF])

class FanLink:
    def __init__(self, on_state, on_log, on_conn):
        self.on_state = on_state
        self.on_log = on_log
        self.on_conn = on_conn
        self.loop = asyncio.new_event_loop()
        self.client = None
        self.connected = False
        threading.Thread(target=self.loop.run_forever, daemon=True).start()

    def submit(self, coro):
        return asyncio.run_coroutine_threadsafe(coro, self.loop)

    def refresh_cache(self):
        try:
            from winrt.windows.devices.bluetooth import BluetoothLEDevice, BluetoothCacheMode
            from winrt.windows.storage.streams import DataReader
            addr = int(ADDR.replace(":", ""), 16)
            async def run():
                dev = await BluetoothLEDevice.from_bluetooth_address_async(addr)
                svcs = await dev.get_gatt_services_async(BluetoothCacheMode.CACHED)
                for s in svcs:
                    await s.get_characteristics_async(BluetoothCacheMode.CACHED)
            self.loop.run_until_complete(run())
        except Exception as e:
            self.on_log("缓存刷新跳过: %s" % e)

    def _notify(self, sender, data):
        dec = crypt(bytes(data))
        if len(dec) > 5 and dec[0] == 0xA5 and dec[1] == 0x5A and dec[2] == 0x03:
            self.on_state(list(dec[3:-2]))

    async def _connect(self):
        if self.connected:
            return
        self.client = BleakClient(ADDR, timeout=25)
        await self.client.connect()
        await self.client.start_notify(AE3C, self._notify)
        await self.client.start_notify(AE3D, self._notify)
        self.connected = True
        self.on_log("已连接 %s" % ADDR)
        self.on_conn(True)
        await self._query()

    async def _disconnect(self):
        if self.client:
            try:
                await self.client.disconnect()
            except Exception:
                pass
        self.connected = False
        self.client = None
        self.on_log("已断开")
        self.on_conn(False)

    async def _query(self):
        if not self.connected:
            return
        try:
            await self.client.write_gatt_char(AE3B, frame(0x3, 0x00, b"\x00"), response=True)
        except Exception as e:
            self.on_log("查询失败: %s" % e)
            self.connected = False

    async def _set(self, func_id, payload):
        if not self.connected:
            self.on_log("未连接，先点连接")
            return
        try:
            await self.client.write_gatt_char(AE3B, frame(0x1, func_id, bytes(payload)), response=True)
            await asyncio.sleep(0.6)
            await self._query()
        except Exception as e:
            self.on_log("下发失败: %s" % e)

    def connect(self):
        return self.submit(self._connect())

    def disconnect(self):
        return self.submit(self._disconnect())

    def query(self):
        return self.submit(self._query())

    def set(self, func_id, payload):
        return self.submit(self._set(func_id, payload))

class App:
    def __init__(self, root):
        self.root = root
        self.state = []
        self.link = FanLink(self.on_state, self.log, self.on_conn)
        self.build()
        self.link.refresh_cache()
        self.link.connect()
        self.tick()

    def log(self, msg):
        self.root.after(0, lambda: self.status.config(text=msg))

    def on_conn(self, ok):
        def apply():
            self.btn_conn.config(text="断开" if ok else "连接")
            self.dot.config(bg="#22c55e" if ok else "#ef4444")
        self.root.after(0, apply)

    def on_state(self, st):
        def apply():
            self.state = st
            if len(st) < 4:
                return
            power = st[0] == 0x02
            speed = st[1]
            mode = st[3]
            self.btn_power.config(text="运行中" if power else "已关机", bg="#0ea5e9" if power else CARD,
                                  fg="#ffffff" if power else DIM)
            self.lbl_speed.config(text=str(speed))
            self.scale.set(speed if 1 <= speed <= 32 else 1)
            for fid, btn in self.mode_btns:
                on = fid == mode
                btn.config(bg=ACCENT if on else CARD, fg="#0b1220" if on else FG)
            self.dot.config(bg="#22c55e" if self.link.connected else "#ef4444")
        self.root.after(0, apply)

    def mkbtn(self, parent, text, cmd, width=10, height=2):
        b = tk.Button(parent, text=text, command=cmd, width=width, height=height, bg=CARD, fg=FG,
                      activebackground=ACCENT, activeforeground="#0b1220", relief="flat",
                      bd=0, cursor="hand2", font=("Microsoft YaHei UI", 11))
        return b

    def build(self):
        self.root.title("美菱循环扇 · 蓝牙控制")
        self.root.configure(bg=BG)
        self.root.geometry("420x668")
        self.root.minsize(400, 650)
        top = tk.Frame(self.root, bg=BG)
        top.pack(fill="x", padx=20, pady=(18, 8))
        self.dot = tk.Label(top, text="●", bg=BG, fg="#ef4444", font=("Microsoft YaHei UI", 12))
        self.dot.pack(side="left")
        tk.Label(top, text=" 美菱 MPF-DZ2624", bg=BG, fg=FG,
                 font=("Microsoft YaHei UI", 13, "bold")).pack(side="left")
        self.btn_conn = self.mkbtn(top, "连接", self.toggle_conn, width=6, height=1)
        self.btn_conn.pack(side="right")
        self.status = tk.Label(self.root, text="正在连接…", bg=BG, fg=DIM, anchor="w",
                               font=("Microsoft YaHei UI", 9))
        self.status.pack(fill="x", padx=22)
        card1 = tk.Frame(self.root, bg=CARD)
        card1.pack(fill="x", padx=18, pady=(14, 10))
        self.btn_power = tk.Button(card1, text="已关机", command=self.toggle_power, bg=CARD, fg=FG,
                                   relief="flat", bd=0, height=3, cursor="hand2",
                                   font=("Microsoft YaHei UI", 20, "bold"))
        self.btn_power.pack(fill="x", padx=12, pady=12)
        card2 = tk.Frame(self.root, bg=CARD)
        card2.pack(fill="x", padx=18, pady=10)
        head = tk.Frame(card2, bg=CARD)
        head.pack(fill="x", padx=14, pady=(12, 0))
        tk.Label(head, text="风速", bg=CARD, fg=DIM, font=("Microsoft YaHei UI", 10)).pack(side="left")
        self.lbl_speed = tk.Label(head, text="--", bg=CARD, fg=ACCENT,
                                  font=("Microsoft YaHei UI", 18, "bold"))
        self.lbl_speed.pack(side="right")
        tk.Label(head, text="档 / 32", bg=CARD, fg=DIM, font=("Microsoft YaHei UI", 9)).pack(side="right")
        row = tk.Frame(card2, bg=CARD)
        row.pack(fill="x", padx=14, pady=(2, 14))
        self.mkbtn(row, "－", self.speed_down, width=3, height=1).pack(side="left")
        self.scale = tk.Scale(row, from_=1, to=32, orient="horizontal", bg=CARD, fg=FG,
                              troughcolor="#2b323b", highlightthickness=0, bd=0,
                              showvalue=False, sliderrelief="flat", activebackground=ACCENT)
        self.scale.pack(side="left", fill="x", expand=True, padx=8)
        self.mkbtn(row, "＋", self.speed_up, width=3, height=1).pack(side="left")
        self.mkbtn(row, "应用", self.apply_speed, width=5, height=1).pack(side="left", padx=(8, 0))
        card3 = tk.Frame(self.root, bg=CARD)
        card3.pack(fill="x", padx=18, pady=10)
        tk.Label(card3, text="模式", bg=CARD, fg=DIM, anchor="w",
                 font=("Microsoft YaHei UI", 10)).pack(fill="x", padx=14, pady=(12, 6))
        mrow = tk.Frame(card3, bg=CARD)
        mrow.pack(fill="x", padx=10, pady=(0, 12))
        self.mode_btns = []
        for fid, name in MODES:
            b = self.mkbtn(mrow, name, lambda f=fid: self.set_mode(f), width=6, height=1)
            b.pack(side="left", expand=True, fill="x", padx=3)
            self.mode_btns.append((fid, b))
        card4 = tk.Frame(self.root, bg=CARD)
        card4.pack(fill="x", padx=18, pady=(10, 18))
        tk.Label(card4, text="定时关机", bg=CARD, fg=DIM, anchor="w",
                 font=("Microsoft YaHei UI", 10)).pack(fill="x", padx=14, pady=(12, 6))
        trow = tk.Frame(card4, bg=CARD)
        trow.pack(fill="x", padx=14, pady=(0, 14))
        self.timer = ttk.Combobox(trow, values=["关闭"] + ["%d 小时" % i for i in range(1, 13)],
                                  state="readonly", width=10)
        self.timer.current(0)
        self.timer.pack(side="left")
        self.mkbtn(trow, "设定", self.apply_timer, width=6, height=1).pack(side="left", padx=10)
        self.btn_off = self.mkbtn(trow, "关闭风扇", self.toggle_power, width=8, height=1)
        self.btn_off.pack(side="right")

    def toggle_conn(self):
        if self.link.connected:
            self.link.disconnect()
            self.btn_conn.config(text="连接")
            self.log("已断开")
        else:
            self.link.connect()
            self.btn_conn.config(text="断开")
        self.root.after(1200, lambda: self.dot.config(
            bg="#22c55e" if self.link.connected else "#ef4444"))

    def toggle_power(self):
        power = bool(self.state) and self.state[0] == 0x02
        self.link.set(0x01, [0x01 if power else 0x02])

    def speed_up(self):
        self.scale.set(min(32, int(self.scale.get()) + 1))
        self.apply_speed()

    def speed_down(self):
        self.scale.set(max(1, int(self.scale.get()) - 1))
        self.apply_speed()

    def apply_speed(self):
        self.link.set(0x02, [int(self.scale.get())])

    def set_mode(self, fid):
        self.link.set(0x04, [fid])

    def apply_timer(self):
        i = self.timer.current()
        self.link.set(0x08, [0x01 if i == 0 else 0xA0 + i])

    def tick(self):
        if self.link.connected:
            self.link.query()
        self.root.after(3000, self.tick)

if __name__ == "__main__":
    root = tk.Tk()
    App(root)
    root.mainloop()