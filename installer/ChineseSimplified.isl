; *** Inno Setup 6.5+ 简体中文语言包 (UTF-8) ***

[LangOptions]
LanguageName=简体中文
LanguageID=$0804
LanguageCodePage=936
DialogFontName=Microsoft YaHei UI
DialogFontSize=9
WelcomeFontName=Microsoft YaHei UI
WelcomeFontSize=13

[Messages]
SetupAppTitle=安装程序
SetupWindowTitle=安装 - %1
UninstallAppTitle=卸载程序
UninstallAppFullTitle=卸载 %1

InformationTitle=提示
ConfirmTitle=确认
ErrorTitle=错误

SetupLdrStartupMessage=即将安装 %1，是否继续？
LdrCannotCreateTemp=无法创建临时文件，安装已中止
LdrCannotExecTemp=无法在临时目录中执行文件，安装已中止
HelpTextNote=

LastErrorMessage=%1。%n%n错误代码 %2：%3
SetupFileMissing=安装目录中缺少文件 %1，请修复问题或重新获取安装包。
SetupFileCorrupt=安装文件已损坏，请重新获取完整安装包。
SetupFileCorruptOrWrongVer=安装文件已损坏或与当前安装程序版本不兼容，请重新获取安装包。
InvalidParameter=命令行包含无效参数：%n%n%1
SetupAlreadyRunning=安装程序已在运行中。
WindowsVersionNotSupported=本软件不支持您当前使用的 Windows 版本。
WindowsServicePackRequired=本软件需要 %1 Service Pack %2 或更高版本。
NotOnThisPlatform=本软件无法在 %1 上运行。
OnlyOnThisPlatform=本软件必须在 %1 上运行。
OnlyOnTheseArchitectures=本软件仅支持以下处理器架构的 Windows 系统：%n%n%1
WinVersionTooLowError=本软件需要 %1 %2 或更高版本。
WinVersionTooHighError=本软件无法在 %1 %2 或更高版本上运行。
AdminPrivilegesRequired=安装本软件需要管理员权限。
PowerUserPrivilegesRequired=安装本软件需要管理员或 Power Users 组权限。
SetupAppRunningError=安装程序检测到 %1 正在运行。%n%n请先关闭该程序的所有窗口，然后点击「确定」继续，或点击「取消」退出。
UninstallAppRunningError=卸载程序检测到 %1 正在运行。%n%n请先关闭该程序的所有窗口，然后点击「确定」继续，或点击「取消」退出。

PrivilegesRequiredOverrideTitle=选择安装范围
PrivilegesRequiredOverrideInstruction=请选择安装模式
PrivilegesRequiredOverrideText1=您可以为本计算机的所有用户安装 %1（需要管理员权限），或仅为当前用户安装。
PrivilegesRequiredOverrideText2=您可以仅为当前用户安装 %1，或为本计算机的所有用户安装（需要管理员权限）。
PrivilegesRequiredOverrideAllUsers=为所有用户安装(&A)
PrivilegesRequiredOverrideAllUsersRecommended=为所有用户安装（推荐）(&A)
PrivilegesRequiredOverrideCurrentUser=仅为当前用户安装(&M)
PrivilegesRequiredOverrideCurrentUserRecommended=仅为当前用户安装（推荐）(&M)

ErrorCreatingDir=无法创建目录 "%1"
ErrorTooManyFilesInDir=无法在目录 "%1" 中创建文件，因为该目录内文件数量过多

ExitSetupTitle=退出安装程序
ExitSetupMessage=安装尚未完成。如果现在退出，本软件将不会被安装。%n%n您之后可以随时重新运行安装程序完成安装。%n%n确定要退出安装程序吗？
AboutSetupMenuItem=关于安装程序(&A)...
AboutSetupTitle=关于安装程序
AboutSetupMessage=%1 版本 %2%n%3%n%n%1 主页：%n%4
AboutSetupNote=
TranslatorNote=

ButtonBack=< 上一步(&B)
ButtonNext=下一步(&N) >
ButtonInstall=立即安装(&I)
ButtonOK=确定
ButtonCancel=取消
ButtonYes=是(&Y)
ButtonYesToAll=全部为是(&A)
ButtonNo=否(&N)
ButtonNoToAll=全部为否(&O)
ButtonFinish=完成(&F)
ButtonBrowse=浏览(&B)...
ButtonWizardBrowse=浏览(&R)...
ButtonNewFolder=新建文件夹(&M)

SelectLanguageTitle=选择安装语言 / Select Setup Language
SelectLanguageLabel=请选择安装过程中使用的语言：

ClickNext=点击「下一步」继续，或点击「取消」退出安装。
BeveledLabel=
BrowseDialogTitle=浏览文件夹
BrowseDialogLabel=请在下方列表中选择目标文件夹，然后点击「确定」。
NewFolderName=新建文件夹

WelcomeLabel1=欢迎使用 [name] 安装向导
WelcomeLabel2=即将把 [name/ver] 安装到您的计算机。%n%n本程序深度原生融合 MuseScore 4.7.8 制谱核心、Rust 乐理引擎与离线 OMR 识谱，无需额外配置运行环境。建议继续前先关闭正在运行的相关程序。

WizardPassword=密码
PasswordLabel1=此安装程序受密码保护。
PasswordLabel3=请输入密码，然后点击「下一步」继续（区分大小写）。
PasswordEditLabel=密码(&P)：
IncorrectPassword=您输入的密码不正确，请重试。

WizardLicense=软件许可与开源声明
LicenseLabel=继续安装前请阅读以下重要条款。
LicenseLabel3=请仔细阅读以下许可协议，您必须接受协议条款后才能继续安装。
LicenseAccepted=我同意此协议(&A)
LicenseNotAccepted=我不同意此协议(&D)

WizardInfoBefore=重要说明
InfoBeforeLabel=继续安装前请阅读以下信息。
InfoBeforeClickLabel=阅读完成后请点击「下一步」继续。
WizardInfoAfter=安装说明
InfoAfterLabel=继续前请阅读以下信息。
InfoAfterClickLabel=准备就绪后请点击「下一步」。

WizardUserInfo=用户信息
UserInfoDesc=请输入您的信息。
UserInfoName=用户名(&U)：
UserInfoOrg=组织机构(&O)：
UserInfoSerial=序列号(&S)：
UserInfoNameRequired=必须输入用户名。

WizardSelectDir=选择安装位置
SelectDirDesc=您希望将 [name] 安装在何处？
SelectDirLabel3=安装程序将把 [name] 安装到以下文件夹中。
SelectDirBrowseLabel=点击「下一步」继续；如需更改安装位置，请点击「浏览」。
DiskSpaceGBLabel=至少需要 [gb] GB 可用磁盘空间。
DiskSpaceMBLabel=至少需要 [mb] MB 可用磁盘空间。
CannotInstallToNetworkDrive=无法安装到网络驱动器。
CannotInstallToUNCPath=无法安装到 UNC 网络路径。
InvalidPath=请输入包含盘符的完整路径，例如：%n%nC:\Program Files\Graceful Melody
InvalidDrive=所选驱动器不存在或无法访问，请选择其他路径。
DiskSpaceWarningTitle=磁盘空间不足
DiskSpaceWarning=安装至少需要 %1 KB 可用空间，但所选磁盘当前仅剩 %2 KB。%n%n是否仍要继续安装？
DirNameTooLong=文件夹路径过长。
InvalidDirName=文件夹名称无效。
BadDirName32=文件夹名称不能包含以下字符：%n%n%1
DirExistsTitle=文件夹已存在
DirExists=文件夹：%n%n%1%n%n已经存在。是否仍要安装到此目录？
DirDoesntExistTitle=文件夹不存在
DirDoesntExist=文件夹：%n%n%1%n%n尚不存在。是否立即创建？

WizardSelectComponents=选择安装组件
SelectComponentsDesc=请选择要安装的组件。
SelectComponentsLabel2=勾选需要安装的组件，取消勾选不需要的组件，然后点击「下一步」。
FullInstallation=完整安装
CompactInstallation=精简安装
CustomInstallation=自定义安装
NoUninstallWarningTitle=组件已存在
NoUninstallWarning=检测到以下组件已安装在本机：%n%n%1%n%n取消勾选不会卸载现有组件，是否继续？
ComponentSize1=%1 KB
ComponentSize2=%1 MB
ComponentsDiskSpaceGBLabel=当前所选组件至少需要 [gb] GB 可用空间。
ComponentsDiskSpaceMBLabel=当前所选组件至少需要 [mb] MB 可用空间。

WizardSelectTasks=选择附加任务
SelectTasksDesc=安装过程中需要执行哪些附加操作？
SelectTasksLabel2=请选择安装 [name] 时希望一并完成的附加任务，然后点击「下一步」。

WizardSelectProgramGroup=选择「开始」菜单文件夹
SelectStartMenuFolderDesc=快捷方式应放置在哪个「开始」菜单文件夹中？
SelectStartMenuFolderLabel3=安装程序将在以下「开始」菜单文件夹中创建程序快捷方式。
SelectStartMenuFolderBrowseLabel=点击「下一步」继续；如需更改文件夹，请点击「浏览」。
MustEnterGroupName=必须输入文件夹名称。
GroupNameTooLong=文件夹路径过长。
InvalidGroupName=文件夹名称无效。
BadGroupName=文件夹名称不能包含以下字符：%n%n%1
NoProgramGroupCheck2=不创建「开始」菜单文件夹(&D)

WizardReady=准备安装
ReadyLabel1=安装程序已准备就绪，即将开始将 [name] 安装到您的计算机。
ReadyLabel2a=点击「立即安装」开始安装，或点击「上一步」检查并修改设置。
ReadyLabel2b=点击「立即安装」开始安装。
ReadyMemoUserInfo=用户信息：
ReadyMemoDir=目标安装位置：
ReadyMemoType=安装类型：
ReadyMemoComponents=已选组件：
ReadyMemoGroup=「开始」菜单文件夹：
ReadyMemoTasks=附加任务：

DownloadingLabel2=正在下载文件...
ButtonStopDownload=停止下载(&S)
StopDownload=确定要停止下载吗？
ErrorDownloadAborted=下载已中止
ErrorDownloadFailed=下载失败：%1 %2
ErrorDownloadSizeFailed=获取文件大小失败：%1 %2
ErrorProgress=无效进度：%1 / %2
ErrorFileSize=文件大小校验失败：预期 %1，实际 %2

ExtractingLabel=正在解压组件...
ButtonStopExtraction=停止解压(&S)
StopExtraction=确定要停止解压吗？
ErrorExtractionAborted=解压已中止
ErrorExtractionFailed=解压失败：%1

ArchiveIncorrectPassword=压缩包密码错误
ArchiveIsCorrupted=压缩包已损坏
ArchiveUnsupportedFormat=不支持的压缩包格式

WizardPreparing=正在准备安装
PreparingDesc=安装程序正在准备将 [name] 安装到您的计算机。
PreviousInstallNotCompleted=上一次程序的安装或卸载尚未完成，请重启计算机后再运行本安装程序。
CannotContinue=安装无法继续，请点击「取消」退出。
ApplicationsFound=以下程序正在占用需要更新的文件，建议允许安装程序自动关闭它们。
ApplicationsFound2=以下程序正在占用需要更新的文件，建议允许安装程序自动关闭它们。安装完成后将尝试重新启动。
CloseApplications=自动关闭相关程序(&A)
DontCloseApplications=不关闭程序(&D)
ErrorCloseApplications=无法自动关闭所有占用程序，请手动关闭后继续。
PrepareToInstallNeedsRestart=需要重启计算机才能完成安装，是否立即重启？

WizardInstalling=正在安装
InstallingLabel=正在安装 [name]（含原生 MuseScore 4.7.8 制谱核心、Rust 引擎与本地基础识谱），请稍候...

FinishedHeadingLabel=[name] 安装完成
FinishedLabelNoIcons=[name] 已成功安装到您的计算机。
FinishedLabel=[name] 已成功安装到您的计算机。您可以通过桌面或「开始」菜单快捷方式启动软件。
ClickFinish=点击「完成」退出安装向导。
FinishedRestartLabel=必须重新启动计算机才能完成 [name] 的安装。是否立即重启？
FinishedRestartMessage=必须重新启动计算机才能完成 [name] 的安装。%n%n是否立即重启？
ShowReadmeCheck=查看使用说明文档
YesRadio=是，立即重新启动计算机(&Y)
NoRadio=否，稍后手动重启(&N)
RunEntryExec=启动 %1
RunEntryShellExec=打开 %1

ChangeDiskTitle=需要下一张磁盘
SelectDiskLabel2=请插入磁盘 %1 并点击「确定」。
PathLabel=路径(&P)：
FileNotInDir2=在 "%2" 中未找到文件 "%1"。
SelectDirectoryLabel=请指定下一张磁盘的位置。

SetupAborted=安装未完成。%n%n请解决问题后重新运行安装程序。
AbortRetryIgnoreSelectAction=选择操作
AbortRetryIgnoreRetry=重试(&T)
AbortRetryIgnoreIgnore=忽略错误并继续(&I)
AbortRetryIgnoreCancel=取消安装
RetryCancelSelectAction=选择操作
RetryCancelRetry=重试(&T)
RetryCancelCancel=取消

StatusClosingApplications=正在关闭相关运行进程...
StatusCreateDirs=正在创建目录...
StatusExtractFiles=正在释放程序与核心运行库...
StatusDownloadFiles=正在下载文件...
StatusCreateIcons=正在创建快捷方式...
StatusCreateIniEntries=正在写入配置文件...
StatusCreateRegistryEntries=正在注册文件关联与卸载信息...
StatusRegisterFiles=正在注册组件...
StatusSavingUninstall=正在写入标准卸载信息...
StatusRunProgram=正在完成最后配置...
StatusRestartingApplications=正在重新启动程序...
StatusRollback=正在回滚更改...

ErrorInternal2=内部错误：%1
ErrorFunctionFailedNoCode=%1 失败
ErrorFunctionFailed=%1 失败，错误代码 %2
ErrorFunctionFailedWithMessage=%1 失败，错误代码 %2。%n%3
ErrorExecutingProgram=无法执行文件：%n%1

ErrorRegOpenKey=打开注册表项失败：%n%1\%2
ErrorRegCreateKey=创建注册表项失败：%n%1\%2
ErrorRegWriteKey=写入注册表项失败：%n%1\%2
ErrorIniEntry=写入配置文件 "%1" 失败。

FileAbortRetryIgnoreSkipNotRecommended=跳过此文件（不推荐）(&S)
FileAbortRetryIgnoreIgnoreNotRecommended=忽略错误并继续（不推荐）(&I)
SourceIsCorrupted=源文件已损坏
SourceDoesntExist=源文件 "%1" 不存在
SourceVerificationFailed=源文件校验失败：%1
VerificationSignatureDoesntExist=签名文件 "%1" 不存在
VerificationSignatureInvalid=签名文件 "%1" 无效
VerificationKeyNotFound=签名文件 "%1" 使用了未知密钥
VerificationFileNameIncorrect=文件名不匹配
VerificationFileTagIncorrect=文件标记不匹配
VerificationFileSizeIncorrect=文件大小不匹配
VerificationFileHashIncorrect=文件哈希校验不匹配
ExistingFileReadOnly2=现有文件为只读属性，无法替换。
ExistingFileReadOnlyRetry=移除只读属性并重试(&R)
ExistingFileReadOnlyKeepExisting=保留现有文件(&K)
ErrorReadingExistingDest=读取现有文件时出错：
FileExistsSelectAction=选择操作
FileExists2=目标文件已存在。
FileExistsOverwriteExisting=覆盖现有文件(&O)
FileExistsKeepExisting=保留现有文件(&K)
FileExistsOverwriteOrKeepAll=对后续冲突均执行此操作(&D)
ExistingFileNewerSelectAction=选择操作
ExistingFileNewer2=现有文件比安装包中的文件更新。
ExistingFileNewerOverwriteExisting=覆盖现有文件(&O)
ExistingFileNewerKeepExisting=保留现有文件（推荐）(&K)
ExistingFileNewerOverwriteOrKeepAll=对后续冲突均执行此操作(&D)
ErrorChangingAttr=修改现有文件属性时出错：
ErrorCreatingTemp=在目标目录创建临时文件失败：
ErrorReadingSource=读取源文件失败：
ErrorCopying=复制文件失败：
ErrorDownloading=下载文件失败：
ErrorExtracting=解压文件失败：
ErrorReplacingExistingFile=替换现有文件失败：
ErrorRestartReplace=重启替换失败：
ErrorRenamingTemp=重命名临时文件失败：
ErrorRegisterServer=无法注册 DLL/OCX：%1
ErrorRegSvr32Failed=RegSvr32 执行失败，退出码 %1
ErrorRegisterTypeLib=无法注册类型库：%1

UninstallDisplayNameMark=%1 (%2)
UninstallDisplayNameMarks=%1 (%2, %3)
UninstallDisplayNameMark32Bit=32 位
UninstallDisplayNameMark64Bit=64 位
UninstallDisplayNameMarkAllUsers=所有用户
UninstallDisplayNameMarkCurrentUser=当前用户

ErrorOpeningReadme=打开说明文档失败。
ErrorRestartingComputer=无法自动重启计算机，请手动重启。

UninstallNotFound=文件 "%1" 不存在，无法执行卸载。
UninstallOpenError=无法打开文件 "%1"，卸载已中止
UninstallUnsupportedVer=卸载日志 "%1" 版本不受支持，无法执行卸载
UninstallUnknownEntry=卸载日志中存在未知条目 (%1)
ConfirmUninstall=确定要从您的计算机中彻底卸载 %1 及其内置组件吗？
UninstallOnlyOnWin64=此卸载程序仅支持 64 位 Windows。
OnlyAdminCanUninstall=此安装需要管理员权限才能卸载。
UninstallStatusLabel=正在从您的计算机中移除 %1，请稍候...
UninstalledAll=已成功从您的计算机中卸载 %1。
UninstalledMost=%1 已卸载完成。%n%n部分非安装包生成的文件未能自动移除，如有需要可手动清理。
UninstalledAndNeedsRestart=需要重启计算机才能完成 %1 的卸载，是否立即重启？
UninstallDataCorrupted=文件 "%1" 已损坏，无法卸载

ConfirmDeleteSharedFileTitle=移除共享文件？
ConfirmDeleteSharedFile2=系统提示以下共享文件已不再被其他程序使用，是否将其移除？
SharedFileNameLabel=文件名：
SharedFileLocationLabel=位置：
WizardUninstalling=卸载进度
StatusUninstalling=正在卸载 %1...

ShutdownBlockReasonInstallingApp=正在安装 %1。
ShutdownBlockReasonUninstallingApp=正在卸载 %1。

[CustomMessages]
NameAndVersion=%1 %2
AdditionalIcons=快捷方式与系统集成：
CreateDesktopIcon=创建桌面快捷方式(&D)
CreateQuickLaunchIcon=创建快速启动快捷方式(&Q)
ProgramOnTheWeb=%1 官方网站
UninstallProgram=卸载 %1
LaunchProgram=立即启动 %1
AssocFileExtension=将 %2 乐谱文件关联到 %1(&A)
AssocingFileExtension=正在注册 %2 文件关联...
AutoStartProgramGroupDescription=开机启动：
AutoStartProgram=开机自动启动 %1
AddonHostProgramNotFound=在所选目录中未找到 %1。%n%n是否仍要继续？
AssocScoreFiles=关联 .musicxml / .mxl / .mscz 乐谱文件（双击直接打开）
ConfirmRemoveUserData=是否同时删除本程序用户数据目录中的所有文件？%n%n其中可能包括已导出的乐谱、工作区、扩展、音色、设置和个人符号库。选择「是」会永久删除这些文件，请先确认已备份。%n%n选择「否」可保留这些文件。
