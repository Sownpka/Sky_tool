#!/usr/bin/env bash
# Quản lý tài khoản / code Sky Auto Player (chạy admin.py trong container sky-license).
#   bash ~/server/sky-license/admin.sh users
#   bash ~/server/sky-license/admin.sh issue <tài_khoản> --note "50k 19/11"
#   bash ~/server/sky-license/admin.sh issue <tài_khoản> --note "đổi máy"   # code cũ mất tác dụng
#   bash ~/server/sky-license/admin.sh revoke|history|disable|enable|passwd <tài_khoản>
#   bash ~/server/sky-license/admin.sh delete-user <tài_khoản>       # khách xin xoá dữ liệu (PRIVACY.md), hỏi xác nhận
#   bash ~/server/sky-license/admin.sh bugs|bug-show <số>|bug-done <số>  # báo lỗi khách gửi (xem ảnh / video ở trang #/admin)
#   bash ~/server/sky-license/admin.sh requests                      # khách xin cấp lại cho máy mới
#   bash ~/server/sky-license/admin.sh approve|reject <tài_khoản>
#   bash ~/server/sky-license/admin.sh upgrades                      # ảnh chuyển khoản nâng cấp đang chờ
#   bash ~/server/sky-license/admin.sh upgrade-approve <tài_khoản> --id <#> --note "50k 20/11"
#   bash ~/server/sky-license/admin.sh upgrade-reject <tài_khoản> --id <#> --reason "chưa nhận được tiền"
#   bash ~/server/sky-license/admin.sh payments [--all]               # giao dịch SePay không tự khớp được
#   bash ~/server/sky-license/admin.sh pay-assign <#> <tài_khoản>    # gán giao dịch (khách ghi sai nội dung)
#   bash ~/server/sky-license/admin.sh pay-resolve <#> --note "đã hoàn tiền"
#   (ảnh /data/payments/... trong container = ~/server/sky-license/data/payments/... trên máy chủ)
#   bash ~/server/sky-license/admin.sh release /data/incoming/<file cài>.exe --manifest /data/incoming/update.json
#   bash ~/server/sky-license/admin.sh release-info | release-withdraw   # bản cập nhật app đang phát hành
#   (installer/publish_update.ps1 trên máy build tự chép file vào data/incoming/ rồi chạy release)
#   bash ~/server/sky-license/admin.sh omr-release /data/incoming/<gói>.zip --manifest /data/incoming/omr.json
#   bash ~/server/sky-license/admin.sh omr-info                          # gói đọc ảnh / PDF đang phát hành
#   (installer/publish_omr_pack.ps1 làm hộ: ký gói, chép lên, chạy omr-release)
#   bash ~/server/sky-license/admin.sh sounds-info | sounds-withdraw     # gói tiếng nhạc cụ (withdraw = xoá hẳn khỏi máy chủ)
#   (installer/publish_sound_pack.ps1 làm hộ: ký gói, chép lên, chạy sounds-release)
set -euo pipefail
if [ -t 0 ]; then TTY=-it; else TTY=-i; fi
exec docker exec $TTY -e SKY_LICENSE_DATA=/data -e PYTHONIOENCODING=utf-8 -w /app sky-license python admin.py "$@"
