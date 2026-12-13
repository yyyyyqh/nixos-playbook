# 美菱 MPF-DZ2624 空气循环扇 BLE 协议逆向

> 这个专题已经独立成仓库，后续更新都在那边：<https://gitee.com/ying-qihao/midea-fan-ble>
> 本文保留最初的记录，内容可能落后于独立仓库。

记录日期：2026-12-13

目标：风扇原本只能用微信小程序「质信物联」控制，希望绕开小程序、在电脑上直接通过 BLE 控制，最终做成独立 App。

结论：**协议已完全还原并实机验证通过**，可以直接用自己写的程序控制开关、风速、模式、定时。风扇的蓝牙芯片是启英泰伦（Chipintelli）CI23LC 系列，厂商把整套小程序交互协议公开在文档中心，逆向结果与官方文档逐字节吻合。

---

## 一、设备信息

| 项目 | 值 |
| --- | --- |
| 广播名 | `CI_BLE_D90A` |
| MAC | `0A:63:99:93:E9:D9` |
| 厂商数据 | `mfr 0x0002: 0609d6e7` |
| RSSI | 约 -64 dBm |
| 配对状态 | `CONNECTED / NOT BONDED`（不需要配对） |

GATT 结构（只有一个服务）：

| UUID | Handle | 属性 |
| --- | --- | --- |
| `0000ae3a-0000-1000-8000-00805f9b34fb` | 1 | PRIMARY Service |
| `0000ae3b-...` | 2 | **WRITE**（下发指令） |
| `0000ae3c-...` | 4 | **NOTIFY**（状态回报，带 CCCD 0x2902） |
| `0000ae3d-...` | 7 | **NOTIFY**（事件回报，带 CCCD 0x2902） |

三个特征都没有 READ 属性，所以 nRF Connect / BLE Explorer 里显示 `Value: Unreachable` 是正常的，不是连不上。

---

## 二、Windows 连接的两个坑

**坑 1：未配对不等于连不上。** `pair_async()` 返回 19（Failed），但 `unpair_async()` 返回 0。未配对状态下照样能连接、能订阅、能写入，不需要为了配对折腾。

**坑 2：GATT 缓存为空会导致特征枚举失败。** bedrock 直接用 bleak 连接时，`client.services` 是空的，`start_notify` 报 `BleakCharacteristicNotFoundError`。原因是 Windows 的 GATT 缓存里没有这个设备的服务表。

解法：先用 WinRT 以 CACHED 模式主动拉一次服务表，把缓存写进去，之后 bleak 就正常了。

```python
from winrt.windows.devices.bluetooth import BluetoothLEDevice, BluetoothCacheMode

dev = await BluetoothLEDevice.from_bluetooth_address_async(0x0A639993E9D9)
services = await dev.get_gatt_services_async(BluetoothCacheMode.CACHED)
for s in services:
    chars = await s.get_characteristics_async(BluetoothCacheMode.CACHED)
```

实测返回 1 个服务、3 个特征（handle 2/4/7）。执行完之后再上 bleak，`notify ok`、`write ok`。

注意 `BluetoothCacheMode` 在 `winrt.windows.devices.bluetooth` 里，不在 `genericattributeprofile` 里。

---

## 三、帧格式

```
A5 5A | 01 | 01 | 设备类型 | 设备编号 | 功能类型(高4位)|数据类型(低4位) | 功能ID | 长度高 | 长度低 | 数据(n) | CRC16高 | CRC16低
```

| 字段 | 说明 |
| --- | --- |
| `A5 5A` | 帧头 |
| `01` | 协议版本 v1.0 |
| `01` | 厂商 ID，0x01 = 启英泰伦 |
| 设备类型 | 0x06 = 风扇 |
| 设备编号 | 默认 0x01 |
| 功能类型 | `0x1` 属性设置 / `0x2` 事件上报 / `0x3` 状态查询 / `0x4` 应答消息 |
| 数据类型 | `0x1` 十六进制 / `0x2` JSON |
| 功能 ID | 见下方功能表 |
| 长度 | 2 字节，高字节在前 |
| CRC16 | MODBUS 风格查表，256 项表，高字节在前 |

**整帧加密（可逆，收发都要做）：** 取末字节作为种子 `s`，偶数位异或 `(172^s)>>1`，奇数位异或 `(172^s)>>2`。

```python
def crypt(b):
    a = bytearray(b)
    s = a[-1]
    for i in range(len(a) - 1):
        a[i] ^= (172 ^ s) >> 1 if i % 2 == 0 else (172 ^ s) >> 2
    return bytes(a)
```

CRC 和加密的顺序：先算 CRC 拼成完整帧，再把整帧加密后发出去；收到的通知同样是加密的，先解密再解帧。

---

## 四、风扇功能 ID（实机验证结果）

| 功能 | ID | 取值 | 验证 |
| --- | --- | --- | --- |
| 全属性查询 | `0x00` | 功能类型用 `0x3`，数据 `00` | ✅ |
| 电源开关 | `0x01` | `01` 关 / `02` 开 | ✅ |
| 风速 | `0x02` | `01`~`20`（本机 32 档） | ✅ |
| 风向 / 摇头 | `0x03` | `01`关 `02`开 `11`左右关 `12`左右开 `21`上下关 `22`上下开 | ❌ 本机不支持 |
| 模式 | `0x04` | `01`智能 `02`宝宝 `03`正常 `04`睡眠 `05`自然 `06`暴风 | ✅ |
| 左右摇头角度 | `0x05` | `1E`30° `2D`45° `3C`60° `5A`90° `78`120° | 见备注 |
| 上下摇头角度 | `0x06` | 同上 | ✅ 写入生效 |
| 负离子 | `0x07` | `01`关 `02`开 | 本机无 |
| 定时关机 | `0x08` | `01`关 / `A1`~`AC` 1~12 小时 | ✅ |
| 播报音量 | `0x09` | `01`关 `02`开 `F1`~`F4` 增减/最大/最小 | - |
| 语音识别 | `0x0A` | `01`关 `02`开 | - |
| 驱蚊 | `0x0E` | `01`关 `02`开 | ❌ 无响应 |
| 氛围灯 | `0x0F` | `01`关 `02`开 | ❌ 无响应 |

备注：`0x05` 写入后状态字节确实变了，但因为没有摇头电机，实际动作看不出来；`0x03` 摇头指令则被设备拒绝——写入后状态短暂变成设定值，0.5 秒内自动回到 `01`。

**这台机器的实际情况**：能控开关、风速（1~32 档）、模式（智能/宝宝/正常/暴风）、定时关机（1~12 小时）、上下角度设定；没有摇头电机，没有驱蚊和氛围灯。设备名是「语音智能设备」。

---

## 五、状态回报解析

`0xA5 0x5A 0x03 ...` 是全属性上报，`0x03` 后面是功能状态序列，顺序固定：

| 下标 | 含义 | 实测值 |
| --- | --- | --- |
| 0 | 电源开关 | `01` 关 / `02` 开 |
| 1 | 当前风速 | `01`~`20` |
| 2 | 风向 | `01` 关 |
| 3 | 模式 | `03` 正常风 |
| 4 | 上下摇头角度 | `1E` |
| 5 | 左右摇头角度 | `1E` |
| 6 | 负离子 | `01` |
| 7 | 定时关机 | `A2` 写入瞬间，随后变 `02` |
| 8 | 播报音量 | `00` |
| 9 | 语音识别 | `02` |
| 10~11 | 定时范围 | `A1 AC` = 1~12 小时 |
| 12~13 | 风速范围 | `01 20` = 1~32 档 |
| 14 | 模式设置范围 | `00` |
| 15~ | 各开关型功能 | `01`/`02` |

注意字节 1 是**当前实际转速**，切档或者刚开机时会有 1~2 秒的渐变抖动（比如开机瞬间读到 `01`，稳定后跳到 `10`），做 UI 时不要把这个当成用户设定值来显示，否则会闪。

另外设备会主动推两条配置帧：

- `A5 5A 05 <len> "语音智能设备" <crc>`：页面标题（0x05）
- `A5 5A 06 00 01 31 <crc>`：页面背景编号（0x06）
- `A5 5A 04 ...`：功能设置，决定小程序里显示哪些按钮。本机数据是 `02 FF 67 1D 5D 02 02 01...`，其中 `67` 是模式位图（bit0 智能 / bit1 宝宝 / bit2 正常 / bit5 暴风 置位），和上面实机验证的支持列表对得上。

---

## 六、最小可用代码

```python
import asyncio
from bleak import BleakClient

AE3B = "0000ae3b-0000-1000-8000-00805f9b34fb"
AE3C = "0000ae3c-0000-1000-8000-00805f9b34fb"

def crc16(data, table):
    n = 0
    for b in data:
        n = ((n << 8) ^ table[(n >> 8 ^ b) & 0xFF]) & 0xFFFF
    return n

def crypt(b):
    a = bytearray(b)
    s = a[-1]
    for i in range(len(a) - 1):
        a[i] ^= (172 ^ s) >> 1 if i % 2 == 0 else (172 ^ s) >> 2
    return bytes(a)

def frame(func_type, func_id, payload, table):
    f = [0xA5, 0x5A, 0x01, 0x01, 0x06, 0x01,
         (func_type << 4) | 0x01, func_id,
         len(payload) >> 8, len(payload) & 0xFF] + list(payload)
    crc = crc16(f, table)
    return crypt(f + [crc >> 8, crc & 0xFF])

async def main(table):
    async with BleakClient("0A:63:99:93:E9:D9", timeout=25) as c:
        await c.start_notify(AE3C, lambda s, d: print(crypt(bytes(d)).hex(" ")))
        await c.write_gatt_char(AE3B, frame(0x1, 0x01, [0x02], table))  # 开机
        await asyncio.sleep(3)
```

跑之前记得先按第二节刷一次 WinRT 缓存。

---

## 七、为什么没走「抓小程序包」这条路

试过解 PC 微信的小程序包（`wx4982a7d286de8662`，V1MMWX 加密，PBKDF2-SHA1 + AES-128-CBC 解前 1024 字节，其后按 `appid[-2]` 异或），确实拿到了组帧和加密代码，但风扇的具体 payload 在分包 `/control/Fan/electricFan/` 里，而 PC 微信小程序不支持 BLE（`wx.openBluetoothAdapter` 报 10001），导航不到控制页就触发不了分包下载。

最后是直接找到了启英泰伦公开的协议文档，比逆向更准：

<https://document.chipintelli.com/软件.../CI23LC系列小程序交互协议与功能说明/>

顺手确认了另一个发现：厂商给的协议是**通用**的，空调、灯控、茶吧机、取暖桌、取暖器、水暖毯、窗帘、加湿器、足浴盆全都在同一套帧格式下，区别只是设备类型字节和功能 ID。以后家里别的启英泰伦设备可以直接复用这套代码。

---

## 八、配套控制程序

仓库里 `scripts/fan/` 放了一套 Windows 桌面端实现，双击 `启动风扇控制.cmd` 就能用：

| 文件 | 说明 |
| --- | --- |
| `fan_app.py` | tkinter 界面 + bleak 通信，asyncio 跑在子线程，UI 线程只做渲染 |
| `crc_table.txt` | 256 项 CRC16 表，程序按脚本所在目录加载，整个文件夹可以随便挪 |
| `启动风扇控制.cmd` | 用 pythonw 启动，不留黑窗口 |

界面有电源开关、风速 1~32 档滑杆、四种模式（智能/宝宝/正常/暴风）、定时关机 1~12 小时，底部状态文字会显示连接情况。状态每 3 秒自动轮询一次，操作后立刻回读，所以界面上显示的永远是设备自己回报的值，不是前端猜的。

调试时发现一个细节：风速那一栏读的是**当前实际转速**，切档瞬间设备会有一两秒的渐变，如果直接拿它回填滑杆会造成抖动，所以滑杆只在 1~32 范围内才跟随，越界就保持用户拖到的值。

依赖只有一个：

```powershell
& "C:\Users\YING2\AppData\Local\Programs\Python\Python311\python.exe" -m pip install bleak
```

机器上原来的 Python 3.11 自带 Tk 8.6，直接可用。豆包沙箱里那套 Python 虽然能 import tkinter，但缺 Tcl 运行时，一开窗口就报 `Can't find a usable init.tcl`，注意别踩。

想做手机端的话，协议部分原样复用，把 `FanLink` 那几十行搬到 Android 的 `BluetoothGatt` 回调里即可；GATT 路径、CRC、异或加密、功能 ID 都不用改。