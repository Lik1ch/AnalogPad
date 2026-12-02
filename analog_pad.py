"""
AnalogPad — аналогові клавіші магнітної клавіатури -> віртуальний Xbox-геймпад.

Як працює:
  1. Читає силу натискання кожної клавіші через Wooting Analog SDK
     (Wooting нативно; Razer, NuPhy, DrunkDeer, Keychron, Lemokey, Madlions —
     через Universal Analog Plugin).
  2. Перетворює її на стік/тригери з мертвою зоною, кривою і плавним розгоном.
  3. Подає в гру як Xbox 360 геймпад (ViGEmBus) — гра думає, що це джойстик.
  4. Блокує звичайні натискання WASD, поки активний профіль, щоб гра не бачила
     "цифрову" W (інакше персонаж завжди бігтиме на повну).

Профіль вмикається автоматично за .exe активного вікна (див. config.json).
Гарячі клавіші: F8 — увімкнути/вимкнути, F9 — пішки <-> авто.
"""

import ctypes
import json
import os
import sys
import time
from ctypes import c_float, c_int, c_uint, c_ushort, POINTER
from pathlib import Path

# HID-коди клавіш (режим за замовчуванням у Wooting Analog SDK)
HID = {
    "a": 0x04, "b": 0x05, "c": 0x06, "d": 0x07, "e": 0x08, "f": 0x09,
    "g": 0x0A, "h": 0x0B, "i": 0x0C, "j": 0x0D, "k": 0x0E, "l": 0x0F,
    "m": 0x10, "n": 0x11, "o": 0x12, "p": 0x13, "q": 0x14, "r": 0x15,
    "s": 0x16, "t": 0x17, "u": 0x18, "v": 0x19, "w": 0x1A, "x": 0x1B,
    "y": 0x1C, "z": 0x1D, "space": 0x2C, "left shift": 0xE1,
    "left ctrl": 0xE0, "up": 0x52, "down": 0x51, "left": 0x50, "right": 0x4F,
}


# --------------------------------------------------------------------------
# Читання аналогових значень
# --------------------------------------------------------------------------
class WootingAnalog:
    DLL_CANDIDATES = [
        "wooting_analog_sdk.dll",
        r"C:\Program Files\WootingAnalogSDK\wooting_analog_sdk.dll",
        r"C:\Program Files\wooting-analog-sdk\wooting_analog_sdk.dll",
        "libwooting_analog_sdk.so",
        "/usr/lib/libwooting_analog_sdk.so",
    ]

    def __init__(self):
        self.lib = None
        errors = []
        for path in self.DLL_CANDIDATES:
            try:
                self.lib = ctypes.CDLL(path)
                break
            except OSError as e:
                errors.append(f"{path}: {e}")
        if self.lib is None:
            raise RuntimeError(
                "Не знайдено Wooting Analog SDK. Встанови його:\n"
                "https://github.com/WootingKb/wooting-analog-sdk/releases\n"
                + "\n".join(errors)
            )
        self.lib.wooting_analog_initialise.restype = c_int
        self.lib.wooting_analog_read_analog.argtypes = [c_ushort]
        self.lib.wooting_analog_read_analog.restype = c_float
        self.lib.wooting_analog_set_keycode_mode.argtypes = [c_uint]
        self.lib.wooting_analog_set_keycode_mode.restype = c_int

        n = self.lib.wooting_analog_initialise()
        if n < 0:
            raise RuntimeError(f"SDK не ініціалізувався (код {n}).")
        if n == 0:
            print("⚠ SDK запущено, але клавіатуру не знайдено. "
                  "Перевір плагін (Universal Analog Plugin для не-Wooting) "
                  "і для Razer — що Synapse запущений.")
        else:
            print(f"✓ Знайдено аналогових пристроїв: {n}")
        self.lib.wooting_analog_set_keycode_mode(0)  # HID

    def read(self, key: str) -> float:
        v = self.lib.wooting_analog_read_analog(HID[key])
        return v if v > 0 else 0.0  # від'ємні = коди помилок

    def close(self):
        try:
            self.lib.wooting_analog_uninitialise()
        except Exception:
            pass


# --------------------------------------------------------------------------
# Обробка сигналу
# --------------------------------------------------------------------------
def shape(raw: float, deadzone: float, maxzone: float, curve: float) -> float:
    """Мертва зона внизу, "стеля" вгорі, крива відгуку.
    curve > 1 — більше контролю на малому ході (повільна хода),
    curve < 1 — швидше виходить на максимум."""
    if raw <= deadzone:
        return 0.0
    v = (raw - deadzone) / max(maxzone - deadzone, 1e-6)
    v = min(max(v, 0.0), 1.0)
    return v ** curve


class Smoother:
    """Плавний розгін: вихід тягнеться до цілі не швидше за rise/fall за секунду.
    rise=2.0 означає, що від 0 до 100% — за 0.5 с."""

    def __init__(self, rise: float, fall: float):
        self.rise, self.fall, self.value = rise, fall, 0.0

    def step(self, target: float, dt: float) -> float:
        diff = target - self.value
        # рух від нуля — розгін, до нуля — гальмування (окремі швидкості)
        moving_away = abs(target) > abs(self.value) and target * self.value >= 0
        rate = self.rise if moving_away else self.fall
        limit = rate * dt if rate > 0 else abs(diff)
        self.value += max(-limit, min(limit, diff))
        return self.value


def circular(x: float, y: float):
    """Діагональ (W+D) не повинна давати швидше, ніж пряма."""
    m = (x * x + y * y) ** 0.5
    return (x / m, y / m) if m > 1 else (x, y)


# --------------------------------------------------------------------------
# Профілі
# --------------------------------------------------------------------------
class Profile:
    def __init__(self, name: str, cfg: dict):
        self.name = name
        self.kind = cfg["type"]          # "onfoot" | "racing"
        self.keys = cfg["keys"]
        self.dz = cfg.get("deadzone", 0.08)
        self.mz = cfg.get("maxzone", 0.92)
        self.curve = cfg.get("curve", 1.0)
        sm = cfg.get("smoothing", {})
        self.sx = Smoother(sm.get("rise", 4.0), sm.get("fall", 8.0))
        self.sy = Smoother(sm.get("rise", 4.0), sm.get("fall", 8.0))
        tr = cfg.get("trigger_smoothing", {"rise": 3.0, "fall": 10.0})
        self.srt = Smoother(tr["rise"], tr["fall"])
        self.slt = Smoother(tr["rise"], tr["fall"])

    def blocked_keys(self):
        return list(self.keys.values())

    def compute(self, sdk, dt):
        """Повертає (stick_x, stick_y, left_trigger, right_trigger)."""
        k = self.keys
        val = lambda name: shape(sdk.read(k[name]), self.dz, self.mz, self.curve)

        if self.kind == "onfoot":
            x = val("right") - val("left")
            y = val("forward") - val("back")
            x, y = circular(x, y)
            return self.sx.step(x, dt), self.sy.step(y, dt), 0.0, 0.0

        # racing: газ = RT, гальмо/задній = LT, кермо = стік X
        steer = val("right") - val("left")
        gas = val("forward")
        brake = val("back")
        return (self.sx.step(steer, dt), 0.0,
                self.slt.step(brake, dt), self.srt.step(gas, dt))


# --------------------------------------------------------------------------
# Активне вікно (Windows)
# --------------------------------------------------------------------------
def foreground_exe():
    if os.name != "nt":
        return None
    try:
        import psutil
        hwnd = ctypes.windll.user32.GetForegroundWindow()
        pid = ctypes.c_ulong()
        ctypes.windll.user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return psutil.Process(pid.value).name().lower()
    except Exception:
        return None


# --------------------------------------------------------------------------
# Головний цикл
# --------------------------------------------------------------------------
class App:
    def __init__(self, cfg_path: Path):
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        self.rate = cfg.get("update_hz", 250)
        self.profiles = {n: Profile(n, p) for n, p in cfg["profiles"].items()}
        self.games = {exe.lower(): prof for exe, prof in cfg["games"].items()}
        self.hk_toggle = cfg.get("hotkey_toggle", "f8")
        self.hk_mode = cfg.get("hotkey_switch", "f9")

        import vgamepad as vg
        import keyboard
        self.kb = keyboard
        self.pad = vg.VX360Gamepad()
        self.sdk = WootingAnalog()

        self.enabled = True
        self.manual = None        # профіль, вибраний F9 (поверх авто)
        self.active = None        # поточний Profile або None
        self.blocked = []
        keyboard.add_hotkey(self.hk_toggle, self.toggle)
        keyboard.add_hotkey(self.hk_mode, self.switch_mode)

    # --- гарячі клавіші ---
    def toggle(self):
        self.enabled = not self.enabled
        print("▶ Увімкнено" if self.enabled else "⏸ Вимкнено (клавіатура як звичайна)")

    def switch_mode(self):
        if not self.active:
            return
        names = list(self.profiles)
        cur = names.index(self.active.name)
        self.manual = names[(cur + 1) % len(names)]
        print(f"⇄ Режим: {self.manual}")

    # --- блокування цифрових натискань ---
    def set_blocked(self, keys):
        if keys == self.blocked:
            return
        for k in self.blocked:
            self.kb.unblock_key(k)
        for k in keys:
            self.kb.block_key(k)
        self.blocked = keys

    def pick_profile(self):
        if not self.enabled:
            return None
        exe = foreground_exe()
        auto = self.games.get(exe) if exe else None
        if auto is None and exe is not None:
            self.manual = None     # вийшли з гри — скидаємо ручний режим
            return None
        name = self.manual or auto or next(iter(self.profiles))
        return self.profiles[name]

    def run(self):
        print(f"AnalogPad працює. {self.hk_toggle.upper()} — вкл/викл, "
              f"{self.hk_mode.upper()} — пішки/авто. Ctrl+C — вихід.")
        period = 1.0 / self.rate
        last = time.perf_counter()
        check_win = 0.0
        try:
            while True:
                now = time.perf_counter()
                dt, last = now - last, now

                check_win -= dt
                if check_win <= 0:
                    prof = self.pick_profile()
                    if prof is not self.active:
                        self.active = prof
                        print(f"• Профіль: {prof.name if prof else '— (звичайна клавіатура)'}")
                    self.set_blocked(prof.blocked_keys() if prof else [])
                    check_win = 0.25

                if self.active:
                    x, y, lt, rt = self.active.compute(self.sdk, dt)
                else:
                    x = y = lt = rt = 0.0
                self.pad.left_joystick_float(x_value_float=x, y_value_float=y)
                self.pad.left_trigger_float(value_float=lt)
                self.pad.right_trigger_float(value_float=rt)
                self.pad.update()

                time.sleep(max(0.0, period - (time.perf_counter() - now)))
        except KeyboardInterrupt:
            pass
        finally:
            self.set_blocked([])
            self.pad.reset()
            self.pad.update()
            self.sdk.close()
            print("Зупинено.")


if __name__ == "__main__":
    cfg = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parent / "config.json"
    App(cfg).run()
