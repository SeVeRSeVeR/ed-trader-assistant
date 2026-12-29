; EDTraderAssistant — установщик Windows (Inno Setup 6)
; Сборка: ISCC.exe tools\build\installer\EDTraderAssistant.iss
; или через обёртку: python tools\build\make_installer.py
; Источник файлов — готовая переносная папка dist\EDTraderAssistant\ (после make_dist.py).

#define MyAppName "EDTraderAssistant"
#define MyAppVersion "1.1.0"
#define MyAppPublisher "EliteDangerous project"
#define MyAppURL "https://elitedangerous.com/"

[Setup]
AppId={{7B4E9C21-5A3D-4F80-9E62-C1D8A0F35B74}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
VersionInfoVersion={#MyAppVersion}.0
VersionInfoDescription=EDTraderAssistant — помощник по торговле и добыче (Elite Dangerous)
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
OutputDir=..\..\..\dist\installer
OutputBaseFilename={#MyAppName}-Setup-{#MyAppVersion}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
; Установка без UAC в профиль пользователя ({autopf} => LocalAppData\Programs),
; но пользователь может выбрать «для всех пользователей» (запрос UAC).
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
SetupIconFile=app.ico
UninstallDisplayIcon={app}\app.ico
UninstallDisplayName={#MyAppName}
ShowLanguageDialog=no
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"

[Tasks]
Name: "desktopicon"; Description: "Создать ярлык на рабочем столе"; Flags: unchecked

[Files]
; Вся переносная папка сборки (exe + _internal + knowledge/data/tools/guide).
; Файлы логов не копируем — каталог logs\ создастся при первом запуске.
Source: "..\..\..\dist\EDTraderAssistant\*"; DestDir: "{app}"; \
  Flags: recursesubdirs createallsubdirs ignoreversion; Excludes: "logs\*.log"
; Иконка приложения для ярлыков и свойства установщика.
Source: "app.ico"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\EDTraderAssistant.exe"; \
  IconFilename: "{app}\app.ico"; Comment: "Помощник по торговле и добыче (Elite Dangerous)"
Name: "{group}\Гайд новичка (HTML)"; Filename: "{app}\guide\beginner-guide.html"; \
  Comment: "Открыть гайд в браузере"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\EDTraderAssistant.exe"; \
  IconFilename: "{app}\app.ico"; Tasks: desktopicon

[Run]
Filename: "{app}\EDTraderAssistant.exe"; Description: "Запустить {#MyAppName}"; \
  Flags: postinstall nowait skipifsilent

[UninstallDelete]
; Удалить каталог установки целиком, включая logs\ и иные файлы,
; созданные приложением после установки (иначе Inno оставляет непустые папки).
Type: filesandordirs; Name: "{app}"