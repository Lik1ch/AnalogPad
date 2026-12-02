#!/usr/bin/env bash
# AnalogPad — встановлення на Arch / Omarchy
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"
BUILD="$(mktemp -d)"
PLUGDIR=/usr/local/share/WootingAnalogPlugins

echo "==> 1/5 Пакети"
sudo pacman -S --needed --noconfirm python-evdev git clang lld php curl jq

echo "==> 2/5 Wooting Analog SDK"
if ! ldconfig -p | grep -q libwooting_analog_sdk; then
  url=$(curl -s https://api.github.com/repos/WootingKb/wooting-analog-sdk/releases/latest \
        | jq -r '.assets[].browser_download_url | select(test("x86_64-unknown-linux-gnu.tar.gz$"))' | head -1)
  [ -n "$url" ] || { echo "Не знайшов Linux-архів SDK, завантаж вручну з GitHub releases"; exit 1; }
  curl -sL "$url" | tar xz -C "$BUILD"
  so=$(find "$BUILD" -name 'libwooting_analog_sdk.so' | head -1)
  sudo install -Dm755 "$so" /usr/local/lib/libwooting_analog_sdk.so
  sudo ldconfig
else
  echo "    вже встановлено"
fi

echo "==> 3/5 Universal Analog Plugin (збірка з коду, ~2-5 хв)"
git clone -q --recursive --depth 1 https://github.com/AnalogSense/universal-analog-plugin "$BUILD/uap"
cd "$BUILD/uap/Soup" && php build_lib.php >/dev/null
cd "$BUILD/uap"
FLAGS="-std=c++17 -fno-rtti -O3 -fPIC -shared -ISoup -fuse-ld=lld"
LIBS="Soup/libsoup.a wooting_analog_common.a -lstdc++ -pthread -ldl -lm"
clang++ $FLAGS -DABI_VERSION_TARGET=0 main.cpp $LIBS -o abiv0.so
clang++ $FLAGS -DABI_VERSION_TARGET=1 main.cpp $LIBS -o abiv1.so
sudo install -Dm755 abiv0.so "$PLUGDIR/universal-analog-plugin/abiv0.so"
sudo install -Dm755 abiv1.so "$PLUGDIR/universal-analog-plugin/abiv1.so"

echo "==> 4/5 Права (uinput, hidraw, група input)"
sudo install -Dm644 "$HERE/99-analogpad.rules" /etc/udev/rules.d/99-analogpad.rules
echo uinput | sudo tee /etc/modules-load.d/uinput.conf >/dev/null
sudo modprobe uinput
sudo udevadm control --reload && sudo udevadm trigger
sudo usermod -aG input "$USER"

echo "==> 5/5 Команда analogpad"
mkdir -p ~/.local/bin
cat > ~/.local/bin/analogpad <<EOF
#!/usr/bin/env bash
exec python3 "$(dirname "$HERE")/analog_pad_linux.py" "\$@"
EOF
chmod +x ~/.local/bin/analogpad

rm -rf "$BUILD"
echo
echo "Готово. Перелогінься (щоб застосувалась група input), перепідключи клавіатуру кабелем"
echo "і запусти:  analogpad"
