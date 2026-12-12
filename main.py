"""
main.py
-------
Entry point gộp chung các chức năng của Sky Auto Player.

Cách dùng:
    python main.py                      (mở giao diện)
    python main.py convert bai_hat.mid
    python main.py score ban_nhac.pdf      (bản nhạc piano: .musicxml / .mxl / ảnh / PDF)
    python main.py eop bai_hat.eop         (bản nhạc Everyone Piano)
    python main.py import sheet.txt
    python main.py play sheets/bai_hat.json
    python main.py gui
"""

import sys

import midi_converter
import player
import sky_importer


def print_usage():
    print(__doc__)


def main():
    if len(sys.argv) < 2:
        import gui
        gui.main()
        return
    if sys.argv[1] in ("-h", "--help", "help"):
        print_usage()
        return

    command = sys.argv[1]
    sys.argv = [sys.argv[0]] + sys.argv[2:]  # để argparse con xử lý phần còn lại

    if command in ("convert", "eop", "score", "import", "play"):
        import license_client
        license_client.require_login_cli()  # phải đăng nhập (trong app) trước

    if command == "convert":
        midi_converter.main()
    elif command == "eop":
        import eop_importer
        eop_importer.main()
    elif command == "score":
        import score_importer
        score_importer.main()
    elif command == "import":
        sky_importer.main()
    elif command == "play":
        player.main()
    elif command == "gui":
        import gui
        gui.main()
    else:
        print(f"Lệnh không hợp lệ: {command}")
        print_usage()
        sys.exit(1)


if __name__ == "__main__":
    main()
