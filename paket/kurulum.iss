; Altyazar kurulum dosyası (Inno Setup 6).
; Doğrudan derlemeyin: scripts\paket_olustur.py --kurulum önce dist\Altyazar\ paketini oluşturur,
; sonra bu dosyayı /DSurum, /DKaynak ve /DCikti değerleriyle derler.

#ifndef Surum
  #define Surum "0.0.0"
#endif
#ifndef Kaynak
  #define Kaynak "..\dist\Altyazar"
#endif
#ifndef Cikti
  #define Cikti "..\dist"
#endif
#define Ad "Altyazar"

[Setup]
AppId={{8F2C6A51-4B7E-4E0B-9C1D-3A5E7B9D2F14}
AppName={#Ad}
AppVersion={#Surum}
AppVerName={#Ad} {#Surum}
AppPublisher={#Ad}
; Kullanıcı klasörüne kurulur: yönetici izni gerekmez, GPU desteği ve modeller sonradan yazılabilir.
DefaultDirName={localappdata}\Programs\Altyazar
PrivilegesRequired=lowest
DisableProgramGroupPage=yes
OutputDir={#Cikti}
OutputBaseFilename=Altyazar-Kurulum-{#Surum}
SetupIconFile={#Kaynak}\simge.ico
UninstallDisplayIcon={app}\simge.ico
UninstallDisplayName={#Ad}
Compression=lzma2/max
SolidCompression=yes
LZMAUseSeparateProcess=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
WizardStyle=modern
CloseApplications=yes

[Languages]
Name: "turkish"; MessagesFile: "compiler:Languages\Turkish.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[InstallDelete]
; 0.3.0'a kadar uygulamanın adı OtoVideoAltyazı'ydı: eski adlı kısayollar ve başlatıcı kalmasın.
Type: files; Name: "{autoprograms}\OtoVideoAltyazı.lnk"
Type: files; Name: "{autodesktop}\OtoVideoAltyazı.lnk"
Type: files; Name: "{app}\OtoVideoAltyazi.bat"
; Güncellemede uygulamanın eski dosyaları kalmasın (kurulan GPU kütüphanelerine dokunulmaz).
Type: filesandordirs; Name: "{app}\python\Lib\site-packages\otoaltyazi"
; 0.2.0'a kadar paketlenen ffprobe artık kullanılmıyor (~230 MB).
Type: files; Name: "{app}\ffmpeg\ffprobe.exe"
; Araçlar → yt-dlp'yi güncelle ile kurulmuş daha yeni yt-dlp'nin kaydı (dist-info) paketteki sürümle
; karışmasın: paket kendi sürümünü temiz kurar, eskiyse sistem kontrolü yeniden güncellemeyi önerir.
Type: filesandordirs; Name: "{app}\python\Lib\site-packages\yt_dlp"
Type: filesandordirs; Name: "{app}\python\Lib\site-packages\yt_dlp-*.dist-info"

[Files]
Source: "{#Kaynak}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#Ad}"; Filename: "{app}\python\pythonw.exe"; Parameters: "-s -m otoaltyazi"; \
    WorkingDir: "{app}"; IconFilename: "{app}\simge.ico"; AppUserModelID: "Altyazar.Uygulama"
Name: "{autodesktop}\{#Ad}"; Filename: "{app}\python\pythonw.exe"; Parameters: "-s -m otoaltyazi"; \
    WorkingDir: "{app}"; IconFilename: "{app}\simge.ico"; AppUserModelID: "Altyazar.Uygulama"; \
    Tasks: desktopicon

[Run]
Filename: "{app}\python\pythonw.exe"; Parameters: "-s -m otoaltyazi"; WorkingDir: "{app}"; \
    Description: "{cm:LaunchProgram,{#Ad}}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; Sonradan kurulan GPU kütüphaneleri ve derlenmiş .pyc dosyaları da kaldırılsın.
; Ayarlar ve indirilen modeller (%APPDATA% / %LOCALAPPDATA%\OtoVideoAltyazi) yerinde kalır.
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\scripts"
