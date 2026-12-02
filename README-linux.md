# AnalogPad на Linux (Omarchy / Hyprland) + NuPhy Air75 HE

## Встановлення
```bash
cd analogpad/linux
chmod +x install.sh && ./install.sh
```
Скрипт:
1. ставить `python-evdev` і компілятори;
2. ставить Wooting Analog SDK у `/usr/local/lib`;
3. збирає з коду Universal Analog Plugin (готовий реліз є тільки для Windows) і кладе його в
   `/usr/local/share/WootingAnalogPlugins/universal-analog-plugin/`;
4. додає udev-правило (`/dev/uinput` і hidraw для NuPhy), модуль `uinput` і групу `input`;
5. створює команду `analogpad`.

Після цього **перелогінься** і підключи клавіатуру **кабелем**: аналогові дані йдуть через USB.

## Запуск
```bash
analogpad
```
Щоб запускалось разом із Hyprland, додай у `~/.config/hypr/autostart.conf`:
```
exec-once = analogpad
```

## Як це працює на Linux
- **Сила натискання:** SDK + плагін читають NuPhy через `/dev/hidraw*`.
- **Геймпад:** через `/dev/uinput` створюється віртуальний Xbox 360 з оригінальними ID,
  тож його бачать Steam, Proton і SDL.
- **Блокування WASD:** програма захоплює клавіатуру (evdev grab) і пересилає все через
  віртуальну копію. Поки активна гра, W/A/S/D до неї не доходять.
  Решта клавіш працює як звичайно, F8 вмикає/вимикає, F9 перемикає пішки ↔ авто.
- **Автоувімкнення:** за класом вікна з `hyprctl activewindow`. Proton-ігри мають клас
  `steam_app_<ID>`. Свою гру додаєш у `games_linux` у `config.json`
  (клас вікна покаже `hyprctl activewindow`).

## Якщо щось не так
- `SDK запущено, але клавіатуру не знайдено`: перевір `ls -l /dev/hidraw*`
  (група має бути `input`), чи ти в групі (`groups`) і чи підключено кабелем.
- `Клавіатуру 'NuPhy' не знайдено`: подивись назву через `python -m evdev.evtest`
  і впиши її частину в `keyboard_name`.
- Якщо програма впала, клавіатура звільняється автоматично. Якщо ні, перепідключи кабель.
- У Steam увімкни Steam Input для Xbox-контролерів (Settings → Controller).

## Обмеження
- **GTA Online на Linux не запуститься:** BattlEye блокує Proton. Сюжетка працює.
  Для онлайну є Windows-версія (`start.bat`).
