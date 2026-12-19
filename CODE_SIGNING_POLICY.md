# Code signing policy / Chính sách ký số

> **Status / Trạng thái:** releases up to 1.0.24 are **not signed**. This policy takes effect once the project is accepted
> by SignPath Foundation. / Các bản tới 1.0.24 **chưa ký số**. Chính sách này có hiệu lực khi dự án được SignPath
> Foundation chấp nhận.

Free code signing provided by [SignPath.io](https://about.signpath.io), certificate by [SignPath Foundation](https://signpath.org).

## English

### Team roles

| Role | Members |
|---|---|
| Authors (committers) | [Sownpka](https://github.com/Sownpka) |
| Reviewers | [Sownpka](https://github.com/Sownpka) |
| Approvers | [Sownpka](https://github.com/Sownpka) |

Changes from anyone else arrive as pull requests and are reviewed by a Reviewer before they are merged. Every release is
approved manually by an Approver.

### What is signed

- `SkyAutoPlayer.exe`, the uninstaller and `SkyAutoPlayer-Setup.exe`, all built by the
  [release workflow](.github/workflows/release.yml) on GitHub-hosted runners from the source code in this repository.
- Third-party libraries shipped next to the app (pygame, Pillow, cryptography…) are **not** signed by this project. They
  come unmodified from PyPI, see [requirements.txt](requirements.txt).
- The optional PDF reader package that the app downloads on request is not covered by this signature.

The installer contains no sounds recorded from the game. Previews use a synthesizer included in the source
code. Recorded instrument sounds are a separate download: the app fetches them from the project's server only when the user asks
for them, or the user opens a `.zip` file. These packs contain only mp3 samples, are not part of the installer, are not open
source, are not signed and are not covered by this policy.

### Privacy

See the [privacy policy](PRIVACY.md). It lists all data the app sends to its server and when.
The installer shows it before installing.

### What the installer changes

It installs for the current user only, without administrator rights, and adds a Start menu entry (and a desktop icon if you
ask for it). Uninstall from Windows Settings → Apps. Your songs and settings are kept in the install folder; delete the
folder to remove them.

### Reporting a problem

If you find a signed file that misbehaves or does not match this repository, write to **hxnos.dev@gmail.com** or open an
[issue](https://github.com/Sownpka/Sky_tool/issues).

## Tiếng Việt

- **Ai làm gì:** [Sownpka](https://github.com/Sownpka) viết mã, duyệt thay đổi và duyệt từng bản phát hành trước khi ký.
  Thay đổi của người khác đi qua pull request và phải được duyệt trước khi gộp.
- **File được ký:** `SkyAutoPlayer.exe`, trình gỡ và `SkyAutoPlayer-Setup.exe`, build trên GitHub Actions từ đúng mã nguồn
  ở repo này. Thư viện bên thứ ba đi kèm và gói đọc PDF tải thêm không được dự án này ký.
- **Nhà phát hành** hiện trong Windows là *SignPath Foundation*, đơn vị cấp chứng chỉ miễn phí cho dự án mã nguồn mở.
- **Tiếng nhạc cụ:** bản cài không kèm tiếng thu từ game; nghe thử dùng tiếng tổng hợp có trong
  mã nguồn. Tiếng nhạc cụ thu sẵn là gói tải riêng: app chỉ tải từ máy chủ của dự án khi người dùng yêu cầu, hoặc người dùng
  tự mở file `.zip`. Gói chỉ gồm mp3, không thuộc bản cài, không phải mã nguồn mở, không được ký và không nằm trong chính sách này.
- **Quyền riêng tư:** xem [PRIVACY.md](PRIVACY.md); trình cài đặt cũng hiện chính sách này trước khi cài.
- **Trình cài** chỉ cài cho người dùng hiện tại, không cần quyền admin, thêm mục ở Start menu (và biểu tượng ngoài màn hình
  nếu bạn chọn). Gỡ ở Cài đặt Windows → Ứng dụng; bài hát và cài đặt còn lại trong thư mục cài, xoá thư mục là hết.
- **Báo sự cố:** hxnos.dev@gmail.com hoặc [Issues](https://github.com/Sownpka/Sky_tool/issues).
