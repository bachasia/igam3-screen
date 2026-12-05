#!/usr/bin/env bash
# igam3-screen installer for macOS: the 3.5" screen (Turing Smart Screen / TURZX, USB 1a86:5722) plugged into a Mac.
#   git clone https://github.com/nguyenduchoai/igam3-screen.git && bash igam3-screen/install-macos.sh
# No sudo: the screen is a serial port every user can open, and it runs as a launchd agent of this user.
# Reinstall / upgrade: run it again, the settings, pictures and password are kept.
set -euo pipefail

SRC=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
DEST="$HOME/igam3-screen"
INIT_ARGS=()
SERVICE=1
case "$(defaults read -g AppleLanguages 2>/dev/null | sed -n 2p)" in *vi*) VI=1 ;; *) VI=0 ;; esac
for ((i = 1; i < $#; i++)); do  # --lang first: it decides the language of the messages below
    if [[ "${!i}" == "--lang" ]]; then j=$((i + 1)); [[ "${!j}" == "vi" ]] && VI=1 || VI=0; fi
done

t() { if (( VI )); then printf '%s' "$1"; else printf '%s' "$2"; fi; }  # t "Tiếng Việt" "English"
say() { printf '\033[1;36m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[!]\033[0m %s\n' "$*"; }
die() { printf '\033[1;31m[x]\033[0m %s\n' "$*" >&2; exit 1; }

usage() {
    if (( VI )); then
        cat <<'EOF'
Cách dùng: bash install-macos.sh [tuỳ chọn]
  --title "Chữ lớn"   chữ tiêu đề trên bảng thông số (mặc định: Hoài Nguyễn)
  --tag "NHÃN"        nhãn bên cạnh tiêu đề (mặc định: Bizino.AI)
  --lang vi|en        ngôn ngữ (mặc định: theo ngôn ngữ của máy)
  --dir THƯ_MỤC       nơi cài (mặc định: ~/igam3-screen)
  --skip-service      chỉ chép chương trình và chuẩn bị Python, không cài ứng dụng và không tự chạy
EOF
    else
        cat <<'EOF'
Usage: bash install-macos.sh [options]
  --title "Big text"  title of the dashboard (default: Hoài Nguyễn)
  --tag "TAG"         tag next to the title (default: Bizino.AI)
  --lang vi|en        language (default: the language of the system)
  --dir FOLDER        where to install (default: ~/igam3-screen)
  --skip-service      only copy the program and prepare Python, no application and no start at login
EOF
    fi
}

while [[ $# -gt 0 ]]; do
    case "$1" in
        --title) INIT_ARGS+=(--title "$2"); shift 2 ;;
        --tag) INIT_ARGS+=(--tag "$2"); shift 2 ;;
        --lang) [[ "$2" == vi || "$2" == en ]] || { usage; die "--lang vi|en"; }; INIT_ARGS+=(--language "$2"); shift 2 ;;
        --dir) DEST="$2"; shift 2 ;;
        --skip-service) SERVICE=0; shift ;;
        -h|--help) usage; exit 0 ;;
        *) usage; die "$(t "Tuỳ chọn không hợp lệ" "Invalid option"): $1" ;;
    esac
done

[[ "$(uname)" == "Darwin" ]] || die "$(t "Bộ cài này dành cho macOS. Ubuntu: install.sh" "This installer is for macOS. Ubuntu: install.sh")"
[[ $EUID -ne 0 ]] || die "$(t "Hãy chạy bằng tài khoản thường, không dùng sudo." "Run this as a normal user, without sudo.")"

# The libraries (Pillow, numpy) are published for Python 3.11 to 3.14: the newest python3 of Homebrew may be too new
PYTHON=""
for candidate in python3.13 python3.12 python3.14 python3.11 python3; do
    # In a subshell: a broken python that macOS kills must not print its "Killed" notice
    if command -v "$candidate" >/dev/null &&
        ("$candidate" -c 'import sys; sys.exit(not (3, 11) <= sys.version_info[:2] <= (3, 14))') >/dev/null 2>&1; then
        PYTHON=$(command -v "$candidate"); break
    fi
done
[[ -n "$PYTHON" ]] || die "$(t "Cần Python 3.11 đến 3.14. Cài: brew install python@3.13" \
                               "Python 3.11 to 3.14 is needed. Install it: brew install python@3.13")"
PYVER=$("$PYTHON" -c 'import sys; print("%d.%d" % sys.version_info[:2])')
if ! ls /dev/cu.usbmodemUSB35INCH* >/dev/null 2>&1; then
    warn "$(t "Chưa thấy màn hình USB 1a86:5722 (Turing/TURZX 3.5\"). Vẫn cài; màn sẽ chạy khi cắm vào." \
              "No USB screen 1a86:5722 (Turing/TURZX 3.5\") found. Installing anyway; it starts once plugged in.")"
fi

mkdir -p "$DEST"
DEST=$(cd "$DEST" && pwd)
say "igam3-screen $(cat "$SRC/VERSION") → $DEST"

# Upgrade: what the user set on this Mac is not in the copied files, so it stays as it is
KEEP=(app/config.yaml app/res/themes/iGam3/custom.yaml "app/res/themes/iGam3/photo.*" settings.yaml web.yaml
      telegram.yaml images uploads)
EXCLUDES=(--exclude=/.git --exclude=/dist --exclude=/.venv --exclude=/graphify-out --exclude=__pycache__)
if [[ -f "$DEST/tools/igam3_screen.py" ]]; then
    say "$(t "Đã có bản cài: nâng cấp, giữ nguyên cấu hình, ảnh và mật khẩu" \
             "Already installed: upgrading, keeping the settings, pictures and password")"
    if (( SERVICE )) && [[ -x "$DEST/.venv/bin/python" ]]; then
        "$DEST/igam3-screen" stop >/dev/null 2>&1 || true
    fi
    for item in "${KEEP[@]}"; do EXCLUDES+=("--exclude=/$item"); done
fi

say "$(t "Chép chương trình" "Copying the program")"
if [[ "$SRC" != "$DEST" ]]; then
    rsync -a "${EXCLUDES[@]}" "$SRC/" "$DEST/"
fi

say "$(t "Chuẩn bị Python $PYVER (tải thư viện từ Internet)" "Preparing Python $PYVER (downloading the libraries)")"
VENV="$DEST/.venv"
if [[ -x "$VENV/bin/python" ]] && [[ "$("$VENV/bin/python" -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null)" != "$PYVER" ]]; then
    rm -rf "$VENV"  # another Python than at the last install
fi
[[ -x "$VENV/bin/python" ]] || "$PYTHON" -m venv "$VENV"
"$VENV/bin/python" -m pip install --quiet --disable-pip-version-check -r "$DEST/requirements.txt" ||
    die "$(t "Không cài được thư viện Python. Kiểm tra mạng rồi chạy lại bộ cài." \
             "Cannot install the Python libraries. Check the network and run the installer again.")"

# The screen is driven through libusb on macOS: its serial port draws sheared pictures there
(cd "$DEST/app" && "$VENV/bin/python" -c 'import sys; from library.lcd.lcd_comm_rev_a_usb import libusb_backend; sys.exit(libusb_backend() is None)') >/dev/null 2>&1 ||
    die "$(t "Cần libusb để vẽ đúng trên macOS. Cài: brew install libusb  rồi chạy lại bộ cài." \
             "libusb is needed to draw correctly on macOS. Install it: brew install libusb  then run the installer again.")"

say "$(t "Cấu hình cho máy này" "Settings for this computer")"
"$DEST/igam3-screen" init ${INIT_ARGS[@]+"${INIT_ARGS[@]}"}

if (( SERVICE )); then
    say "$(t "Cài ứng dụng \"iGam3 Screen\", lệnh igam3-screen và bật màn hình (tự chạy khi đăng nhập)" \
             "Installing the \"iGam3 Screen\" application, the igam3-screen command and starting the screen (also at login)")"
    "$DEST/igam3-screen" install --enable
fi

echo
if (( VI )); then
    say "Xong! igam3-screen $(cat "$DEST/VERSION") đã cài ở $DEST"
    cat <<EOF
  - Màn hình nhỏ hiện bảng thông số sau khoảng 10 giây: CPU, RAM, SSD, mạng và token AI hôm nay (Claude Code, Codex).
  - Giao diện quản lý: mở ứng dụng "iGam3 Screen" (Launchpad / Spotlight), hoặc lệnh: igam3-screen panel
  - Màn bị ngược: igam3-screen rotate
  - Đổi các khối: igam3-screen blocks        Gỡ cài đặt: bash $DEST/uninstall.sh
  - Hướng dẫn đầy đủ: $DEST/README.vi.md
EOF
else
    say "Done! igam3-screen $(cat "$DEST/VERSION") is installed in $DEST"
    cat <<EOF
  - The small screen shows the dashboard in about 10 seconds: CPU, RAM, SSD, network and today's AI tokens (Claude Code, Codex).
  - Web panel: open the "iGam3 Screen" application (Launchpad / Spotlight), or the command: igam3-screen panel
  - Upside down: igam3-screen rotate
  - Change the blocks: igam3-screen blocks        Uninstall: bash $DEST/uninstall.sh
  - Full guide: $DEST/README.md
EOF
fi
