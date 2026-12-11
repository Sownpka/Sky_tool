#!/usr/bin/env bash
# Thêm một tên miền (mặc định license.hxnos.com) vào Cloudflare Tunnel "home-server" rồi khởi động lại cloudflared.
# Chạy trên máy chủ: sudo bash ~/server/sky-license/add-ingress.sh [tên-miền]
# Gỡ một tên miền khỏi tunnel: sudo bash ~/server/sky-license/add-ingress.sh <tên-miền> --remove
#   (bản ghi DNS của tên miền đó phải xoá riêng trong trang Cloudflare, mục DNS)
# Thử trên bản sao (không cần sudo, không khởi động lại): CONF=/tmp/config.yml bash add-ingress.sh [tên-miền] [--remove] --dry-run
set -euo pipefail

CONF="${CONF:-/etc/cloudflared/config.yml}"
HOST="license.hxnos.com"
for a in "$@"; do
  case "$a" in
    --dry-run|--remove) ;;
    *) HOST="$a" ;;
  esac
done
if ! [[ "$HOST" =~ ^[a-z0-9-]+(\.[a-z0-9-]+)+$ ]]; then
  echo "Tên miền không hợp lệ: $HOST"
  exit 1
fi
SERVICE="http://localhost:8790"
CATCH_ALL="  - service: http_status:404"
DRY_RUN=0
REMOVE=0
for a in "$@"; do
  if [ "$a" = "--dry-run" ]; then DRY_RUN=1; fi
  if [ "$a" = "--remove" ]; then REMOVE=1; fi
done

if [ "$DRY_RUN" -eq 0 ] && [ "$(id -u)" -ne 0 ]; then
  echo "Cần chạy bằng sudo: sudo bash $0 $*"
  exit 1
fi

if [ "$REMOVE" -eq 1 ]; then
  if ! grep -qx "  - hostname: $HOST" "$CONF"; then
    echo "$HOST không có trong $CONF, không sửa gì."
    exit 0
  fi
  BAK="$CONF.bak-skylicense-$(date +%Y%m%d%H%M%S)"
  cp -p "$CONF" "$BAK"
  # Remove the hostname line and the service line right after it.
  sed -i "/^  - hostname: ${HOST//./\.}\$/{N;d}" "$CONF"
  if grep -q "hostname: $HOST" "$CONF" || ! cloudflared tunnel --config "$CONF" ingress validate; then
    cp -p "$BAK" "$CONF"
    echo "Gỡ không thành công, đã khôi phục bản cũ. Không khởi động lại gì."
    exit 1
  fi
  echo "Đã gỡ $HOST (bản sao lưu: $BAK)"
elif grep -q "hostname: $HOST" "$CONF"; then
  echo "$HOST đã có trong $CONF, không sửa gì."
else
  if ! grep -qx "$CATCH_ALL" "$CONF"; then
    echo "Không tìm thấy dòng catch-all 404 trong $CONF, dừng lại để không làm hỏng cấu hình."
    exit 1
  fi
  BAK="$CONF.bak-skylicense-$(date +%Y%m%d%H%M%S)"
  cp -p "$CONF" "$BAK"
  sed -i "s|^$CATCH_ALL\$|  - hostname: $HOST\n    service: $SERVICE\n$CATCH_ALL|" "$CONF"
  if ! cloudflared tunnel --config "$CONF" ingress validate; then
    cp -p "$BAK" "$CONF"
    echo "Cấu hình mới không hợp lệ, đã khôi phục bản cũ. Không khởi động lại gì."
    exit 1
  fi
  echo "Đã thêm $HOST -> $SERVICE (bản sao lưu: $BAK)"
fi

[ "$REMOVE" -eq 1 ] || cloudflared tunnel --config "$CONF" ingress rule "https://$HOST/"

if [ "$DRY_RUN" -eq 1 ]; then
  echo "Chạy thử xong, không khởi động lại cloudflared."
  exit 0
fi

echo "Đang khởi động lại cloudflared. Các web mất kết nối vài giây; phiên SSH này có thể bị ngắt, cứ để vậy."
systemctl restart --no-block cloudflared
