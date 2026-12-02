"""
AnalogPad для Linux (Wayland/Hyprland, X11) — NuPhy Air75 HE та інші HE-клавіатури.

  читання сили натискання: Wooting Analog SDK + Universal Analog Plugin (через /dev/hidraw)
  вихід:                    віртуальний Xbox 360 геймпад через /dev/uinput
  блокування WASD:          evdev grab клавіатури + віртуальна копія, яка пересилає
                            все, крім заблокованих клавіш
  автоувімкнення:           hyprctl activewindow (клас/заголовок вікна гри)

Обробка сигналу (мертва зона, крива, плавний розгін) спільна з Windows-версією.
"""

import json
import select
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

import evdev
from evdev import UInput, ecodes as e

from analog_pad import Profile, WootingAnalog

KEY_CODES = {
    "w": e.KEY_W, "a": e.KEY_A, "s": e.KEY_S, "d": e.KEY_D,
    "space": e.KEY_SPACE, "left shift": e.KEY_LEFTSHIFT, "left ctrl": e.KEY_LEFTCTRL,
    "up": e.KEY_UP, "down": e.KEY_DOWN, "left": e.KEY_LEFT, "right": e.KEY_RIGHT,
    "f7": e.KEY_F7, "f8": e.KEY_F8, "f9": e.KEY_F9, "f10": e.KEY_F10,
}
for ch in "bcefghijklmnopqrtuvxyz":
    KEY_CODES[ch] = getattr(e, f"KEY_{ch.upper()}")

VIRT_NAME = "AnalogPad"


# --------------------------------------------------------------------------
# Віртуальний Xbox 360 геймпад
# --------------------------------------------------------------------------
class XboxPad:
    def __init__(self):
        stick = evdev.AbsInfo(0, -32768, 32767, 16, 128, 0)
        trig = evdev.AbsInfo(0, 0, 255, 0, 0, 0)
        hat = evdev.AbsInfo(0, -1, 1, 0, 0, 0)
        caps = {
            e.EV_KEY: [e.BTN_SOUTH, e.BTN_EAST, e.BTN_NORTH, e.BTN_WEST,
                       e.BTN_TL, e.BTN_TR, e.BTN_SELECT, e.BTN_START,
                       e.BTN_MODE, e.BTN_THUMBL, e.BTN_THUMBR],
            e.EV_ABS: [(e.ABS_X, stick), (e.ABS_Y, stick),
                       (e.ABS_RX, stick), (e.ABS_RY, stick),
                       (e.ABS_Z, trig), (e.ABS_RZ, trig),
                       (e.ABS_HAT0X, hat), (e.ABS_HAT0Y, hat)],
        }
        # ID справжнього Xbox 360 — так його впізнають SDL, Steam Input і Proton
        self.ui = UInput(caps, name="Microsoft X-Box 360 pad (AnalogPad)",
                         vendor=0x045E, product=0x028E, version=0x110,
                         bustype=e.BUS_USB)
        self.last = None

    def set(self, x, y, lt, rt):
        state = (int(x * 32767), int(-y * 32767),   # на Linux "вгору" = мінус
                 int(lt * 255), int(rt * 255))
        if state == self.last:
            return
        for code, val in zip((e.ABS_X, e.ABS_Y, e.ABS_Z, e.ABS_RZ), state):
            self.ui.write(e.EV_ABS, code, val)
        self.ui.syn()
        self.last = state

    def close(self):
        self.set(0, 0, 0, 0)
        self.ui.close()


# --------------------------------------------------------------------------
# Перехоплення клавіатури
# --------------------------------------------------------------------------
class KeyboardFilter(threading.Thread):
    """Захоплює фізичну клавіатуру й пересилає події у віртуальну,
    відкидаючи заблоковані клавіші. Також ловить гарячі клавіші."""

    def __init__(self, name_filter, hotkeys):
        super().__init__(daemon=True)
        self.devices = self.find(name_filter)
        if not self.devices:
            raise RuntimeError(
                f"Клавіатуру '{name_filter}' не знайдено в /dev/input. "
                "Перевір, що ти в групі input (див. README-linux.md).")
        for d in self.devices:
            print(f"✓ Клавіатура: {d.name} ({d.path})")
        self.out = UInput.from_device(*self.devices, name=f"{VIRT_NAME} keyboard")
        self.blocked = set()
        self.forwarded_down = set()   # що вже натиснуто у віртуальній клавіатурі
        self.hotkeys = hotkeys        # {keycode: callback}
        self.lock = threading.Lock()
        for d in self.devices:
            d.grab()

    @staticmethod
    def find(name_filter):
        found = []
        for path in evdev.list_devices():
            d = evdev.InputDevice(path)
            keys = d.capabilities().get(e.EV_KEY, [])
            if (VIRT_NAME not in d.name and e.KEY_W in keys
                    and name_filter.lower() in d.name.lower()):
                found.append(d)
            else:
                d.close()
        return found

    def set_blocked(self, codes):
        with self.lock:
            self.blocked = set(codes)

    def run(self):
        fds = {d.fd: d for d in self.devices}
        while True:
            r, _, _ = select.select(fds, [], [])
            for fd in r:
                try:
                    events = list(fds[fd].read())
                except OSError:
                    print("⚠ Клавіатуру відключено.")
                    return
                for ev in events:
                    self.handle(ev)

    def handle(self, ev):
        if ev.type == e.EV_KEY:
            if ev.value == 1 and ev.code in self.hotkeys:
                self.hotkeys[ev.code]()
            with self.lock:
                if ev.value == 0 and ev.code in self.forwarded_down:
                    self.forwarded_down.discard(ev.code)   # відпускання — завжди
                elif ev.code in self.blocked:
                    return                                 # гра цю клавішу не бачить
                elif ev.value == 1:
                    self.forwarded_down.add(ev.code)
                elif ev.value == 0:
                    return
        self.out.write_event(ev)

    def close(self):
        for d in self.devices:
            try:
                d.ungrab()
            except OSError:
                pass
        self.out.close()


# --------------------------------------------------------------------------
# Активне вікно
# --------------------------------------------------------------------------
def active_window():
    """Повертає 'клас заголовок' активного вікна в нижньому регістрі."""
    if shutil.which("hyprctl"):
        try:
            out = subprocess.run(["hyprctl", "activewindow", "-j"],
                                 capture_output=True, text=True, timeout=0.5).stdout
            w = json.loads(out or "{}")
            return f"{w.get('class', '')} {w.get('initialTitle', '')} {w.get('title', '')}".lower()
        except Exception:
            return ""
    return None   # невідомий композитор — вважаємо, що гра завжди активна


# --------------------------------------------------------------------------
# Головний цикл
# --------------------------------------------------------------------------
class App:
    def __init__(self, cfg_path: Path):
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        self.rate = cfg.get("update_hz", 250)
        self.profiles = {n: Profile(n, p) for n, p in cfg["profiles"].items()}
        self.games = {k.lower(): v for k, v in cfg.get("games_linux", {}).items()}

        self.sdk = WootingAnalog()
        self.pad = XboxPad()
        self.kbd = KeyboardFilter(cfg.get("keyboard_name", "NuPhy"), {
            KEY_CODES[cfg.get("hotkey_toggle", "f8")]: self.toggle,
            KEY_CODES[cfg.get("hotkey_switch", "f9")]: self.switch_mode,
        })
        self.enabled = True
        self.manual = None
        self.active = None

    def toggle(self):
        self.enabled = not self.enabled
        print("▶ Увімкнено" if self.enabled else "⏸ Вимкнено")

    def switch_mode(self):
        if self.active:
            names = list(self.profiles)
            self.manual = names[(names.index(self.active.name) + 1) % len(names)]
            print(f"⇄ Режим: {self.manual}")

    def pick_profile(self):
        if not self.enabled:
            return None
        win = active_window()
        if win is None:                      # не Hyprland — без автоперемикання
            auto = None
        else:
            auto = next((p for key, p in self.games.items() if key in win), None)
            if auto is None:
                self.manual = None
                return None
        return self.profiles[self.manual or auto or next(iter(self.profiles))]

    def run(self):
        self.kbd.start()
        print("AnalogPad працює. F8 — вкл/викл, F9 — пішки/авто, Ctrl+C — вихід.")
        period, last, check = 1.0 / self.rate, time.perf_counter(), 0.0
        try:
            while self.kbd.is_alive():
                now = time.perf_counter()
                dt, last = now - last, now
                check -= dt
                if check <= 0:
                    prof = self.pick_profile()
                    if prof is not self.active:
                        self.active = prof
                        print(f"• Профіль: {prof.name if prof else '— (звичайна клавіатура)'}")
                    self.kbd.set_blocked(
                        [KEY_CODES[k] for k in prof.blocked_keys()] if prof else [])
                    check = 0.25
                if self.active:
                    self.pad.set(*self.active.compute(self.sdk, dt))
                else:
                    self.pad.set(0, 0, 0, 0)
                time.sleep(max(0.0, period - (time.perf_counter() - now)))
        except KeyboardInterrupt:
            pass
        finally:
            self.kbd.close()
            self.pad.close()
            self.sdk.close()
            print("Зупинено.")


if __name__ == "__main__":
    cfg = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).parent / "config.json"
    App(cfg).run()
