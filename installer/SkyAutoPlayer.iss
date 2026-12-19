; ===========================================================================
; Trình cài đặt Sky Auto Player (Inno Setup 6.5+)
;
; - Cho người dùng CHỌN NGÔN NGỮ CÀI ĐẶT ngay khi mở (hộp thoại chọn ngôn ngữ
;   của Inno Setup). Ngôn ngữ đã chọn được ghi ra {app}\lang.cfg để app chạy
;   đúng ngôn ngữ đó (app không còn nút đổi ngôn ngữ — xem app_config.load_language).
; - Cài theo người dùng hiện tại (%LOCALAPPDATA%\Programs\Sky Auto Player),
;   KHÔNG cần quyền admin, nên sheets\ và settings.json ghi được cạnh app.
;
; - Tự cập nhật (updater.py): app tải bản mới rồi chạy trình cài này với
;   /SILENT /UPDATE=1 → chờ app đóng hẳn, cài đè, rồi mở lại app.
;   Cài tay khi app đang mở → nhắc người dùng đóng app trước.
;
; Build: chạy build_installer.bat (cần đã có thư mục ..\dist\SkyAutoPlayer\ từ build.bat — bản Nuitka
; standalone, không dùng onefile vì exe tự giải nén vào %TEMP% hay bị antivirus / SmartScreen nghi ngờ).
; build_installer.bat truyền /DMyAppVersion=<APP_VERSION trong app_config.py>, và khi đã cấu hình chứng chỉ
; ký số (xem sign_files.ps1) thì truyền thêm /DSignToolName=sky + /Ssky=... để ký trình cài lẫn trình gỡ.
; ===========================================================================

; MyAppName / MyAppId ghi đè được bằng /D... chỉ để cài thử một bản tách biệt (không đụng bản đã cài thật)
#ifndef MyAppName
  #define MyAppName "Sky Auto Player"
#endif
#ifndef MyAppId
  #define MyAppId "{{A5E2C1D4-7B3F-4A6E-9C8D-2F1B0E4A7C33}"
#endif
#ifndef MyAppVersion
  #define MyAppVersion "1.0.0"
#endif
#define MyAppPublisher "Fernxel Studio"
#define MyAppExeName "SkyAutoPlayer.exe"

[Setup]
; GUID nhận dạng app — GIỮ NGUYÊN qua các phiên bản để nâng cấp đè đúng chỗ.
AppId={#MyAppId}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
VersionInfoVersion={#MyAppVersion}
; Cùng chuỗi với SkyAutoPlayer.exe (Nuitka ghi đủ 4 số) — SignPath đòi mọi file của 1 bản có product version giống nhau
VersionInfoProductTextVersion={#MyAppVersion}.0
; Cài không cần admin -> {autopf} = %LOCALAPPDATA%\Programs
PrivilegesRequired=lowest
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
UninstallDisplayIcon={app}\{#MyAppExeName}
SetupIconFile=..\assets\icon.ico
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
; Luôn hiện hộp thoại chọn ngôn ngữ khi mở trình cài đặt
ShowLanguageDialog=yes
; File .exe thành phẩm nằm ở dist\ cạnh thư mục SkyAutoPlayer\
OutputDir=..\dist
OutputBaseFilename=SkyAutoPlayer-Setup
#ifdef SignToolName
; Ký số trình cài + trình gỡ (unins000.exe) bằng lệnh build_installer.bat truyền qua /S<tên>=...
SignTool={#SignToolName}
SignedUninstaller=yes
#endif
#ifdef ExternalSigning
; Ký bằng dịch vụ ngoài (SignPath): Inno để trình gỡ ở thư mục này cho ta ký, rồi biên dịch lại lần 2
SignedUninstaller=yes
SignedUninstallerDir=..\dist\uninstaller
#endif

[Languages]
; InfoBeforeFile: trang chính sách quyền riêng tư trước khi cài (SignPath Foundation yêu cầu), build_privacy_rtf.py
; tạo từ PRIVACY.md. Tự cập nhật chạy /SILENT nên không hiện.
Name: "en"; MessagesFile: "compiler:Default.isl"; InfoBeforeFile: "..\dist\privacy-en.rtf"
Name: "vi"; MessagesFile: "Vietnamese.isl"; InfoBeforeFile: "..\dist\privacy-vi.rtf"

[Messages]
en.WizardInfoBefore=Privacy Policy
en.InfoBeforeLabel=Please read what data Sky Auto Player sends to its server, and when.
en.InfoBeforeClickLabel=Click Next to continue. You can read this again in the app: Account page, Privacy Policy.
vi.WizardInfoBefore=Chính sách quyền riêng tư
vi.InfoBeforeLabel=Vui lòng đọc app gửi dữ liệu gì lên máy chủ và khi nào.
vi.InfoBeforeClickLabel=Bấm Tiếp theo để tiếp tục. Có thể xem lại trong app: trang Tài khoản, Chính sách quyền riêng tư.

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[InstallDelete]
; Cài đè bản cũ: xoá file mã (dll / pyd) ở gốc thư mục app để không sót file thừa của bản trước.
; Chỉ gốc thư mục, không đệ quy — dữ liệu người dùng (sheets\, settings.json, omr-runtime\...) không bị đụng.
Type: files; Name: "{app}\*.dll"
Type: files; Name: "{app}\*.pyd"

[Files]
; Cả thư mục Nuitka standalone (exe + dll/pyd + assets) chép vào {app}; exe vẫn nằm ngay {app} nên
; BASE_DIR (sheets\, settings.json cạnh exe) giữ nguyên chỗ cũ khi nâng cấp từ bản onefile.
Source: "..\dist\SkyAutoPlayer\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
; Công cụ đọc ảnh / PDF KHÔNG nằm trong bộ cài (~300 MB): app tự tải gói dựng sẵn khi người dùng bấm
; «Cài công cụ đọc PDF» (omr_pack.py → {app}\omr-runtime), người dùng không phải cài Python hay gì khác

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{group}\{cm:UninstallProgram,{#MyAppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[CustomMessages]
en.CloseAppFirst=Sky Auto Player is running. Close it, then click Retry.
vi.CloseAppFirst=Sky Auto Player đang mở. Hãy đóng app rồi bấm Thử lại (Retry).

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#MyAppName}}"; Flags: nowait postinstall skipifsilent
; Cập nhật từ trong app (/UPDATE=1, chạy /SILENT): cài xong tự mở lại app
Filename: "{app}\{#MyAppExeName}"; Flags: nowait; Check: IsUpdateMode

[UninstallDelete]
; lang.cfg do [Code] tạo nên phải tự xoá khi gỡ (settings.json và sheets\ là
; dữ liệu người dùng -> giữ lại để không mất bài hát đã lưu).
Type: files; Name: "{app}\lang.cfg"
; Công cụ đọc ảnh / PDF: gói app tự tải (omr_pack.py) + môi trường cũ của setup_omr.bat — cài lại được
Type: filesandordirs; Name: "{app}\omr-runtime"
Type: filesandordirs; Name: "{app}\.venv-omr"
; Gói tiếng nhạc cụ người dùng tự thêm (sound_pack.py) — cài lại được từ file .zip
Type: filesandordirs; Name: "{app}\assets\sounds"
; Ảnh bìa bài hát tải từ máy chủ (cover_cache.py) — chỉ là bộ nhớ đệm
Type: filesandordirs; Name: "{app}\covers"

[Code]
function IsUpdateMode(): Boolean;
begin
  Result := ExpandConstant('{param:UPDATE|0}') = '1';
end;

{ App còn chạy không? Hỏi WMI theo tên tiến trình — bắt được cả tiến trình mồi lẫn tiến trình con
  của bản onefile cũ (≤ 1.0.6, cùng tên file) khi nó tự cập nhật lên bản standalone. WMI lỗi thì coi như không chạy. }
function IsAppRunning(): Boolean;
var
  Locator, Service, Procs: Variant;
begin
  Result := False;
  try
    Locator := CreateOleObject('WbemScripting.SWbemLocator');
    Service := Locator.ConnectServer('.', 'root\CIMV2');
    Procs := Service.ExecQuery('SELECT ProcessId FROM Win32_Process WHERE Name = ''{#MyAppExeName}''');
    Result := Procs.Count > 0;
  except
    Result := False;
  end;
end;

function InitializeSetup(): Boolean;
var
  Waited: Integer;
begin
  Result := True;
  if IsUpdateMode() then
  begin
    { App vừa tự đóng để cập nhật: chờ tối đa ~30 giây cho tiến trình thoát hẳn }
    Waited := 0;
    while IsAppRunning() and (Waited < 60) do
    begin
      Sleep(500);
      Waited := Waited + 1;
    end;
    Sleep(500);  { chờ Windows nhả khoá file dll / pyd (bản onefile cũ còn dọn thư mục tạm) sau khi tiến trình thoát }
  end;
  while IsAppRunning() do
  begin
    if MsgBox(CustomMessage('CloseAppFirst'), mbError, MB_RETRYCANCEL) <> IDRETRY then
    begin
      Result := False;
      Exit;
    end;
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
    { ActiveLanguage() trả về 'en' hoặc 'vi' — đúng mã app dùng }
    SaveStringToFile(ExpandConstant('{app}\lang.cfg'), ActiveLanguage(), False);
end;
